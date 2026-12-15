"""Choose the satellite imagery that matches a dataset's year.

Esri publishes dated snapshots of World Imagery through the Wayback service.
A 2015 crash dataset should be drawn on 2015 imagery, not on today's roads and
buildings, so this module resolves a year to the newest Wayback release for
that year and checks that every hotspot crop is actually covered before the
build starts.  If no historical release covers the hotspots completely the
build falls back to current imagery and records why.

The public helpers are intentionally small:

    load_catalog(cache_dir)                 -> list of releases
    choose_imagery(year, hotspots, cache_dir) -> dict describing the source
    fetch_tile(cache_dir, source_key, ...)  -> cached PIL image

Nothing here imports Flask or torch, so the engine and the optional
segmentation step can both use it.
"""
from __future__ import annotations

import concurrent.futures as cf
import io
import json
import logging
import math
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

log = logging.getLogger(__name__)

CURRENT_TILE_URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
WAYBACK_TILE_URL = (
    "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/"
    "{release}/{z}/{y}/{x}"
)
WAYBACK_CONFIG_URL = "https://s3-us-west-2.amazonaws.com/config.maptiles.arcgis.com/waybackconfig.json"
USER_AGENT = "n1-hotspot-web/1.0"

# The close-up crop is 2.5x the hotspot radius.  These are the zooms the
# Wayback layer served for the N1 corridor when this feature was added; lower
# zooms remain usable when a release stops at 16.
PROBE_ZOOMS = (17, 16)
MAX_CANDIDATES = 5
PAD_FACTOR = 1.25


# --------------------------------------------------------------------------- catalogue
def _catalog_path(cache_dir: str | None) -> Path | None:
    if not cache_dir:
        return None
    return Path(cache_dir) / "wayback_releases.json"


def load_catalog(cache_dir: str | None = None, max_age_days: float = 7.0) -> list[dict]:
    """Return Wayback releases, newest first, using a small local cache."""
    path = _catalog_path(cache_dir)
    cached: list[dict] | None = None
    if path and path.exists():
        try:
            age = time.time() - path.stat().st_mtime
            with path.open(encoding="utf-8") as f:
                cached = json.load(f).get("releases") or []
            if age <= max_age_days * 86400 and cached:
                return cached
        except Exception:
            cached = None

    try:
        req = urllib.request.Request(WAYBACK_CONFIG_URL, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=45) as response:
            raw = json.load(response)
        releases: list[dict] = []
        for release_id, item in (raw or {}).items():
            title = str((item or {}).get("itemTitle") or "")
            match = re.search(r"Wayback\s+(\d{4}-\d{2}-\d{2})", title, re.I)
            if not match:
                continue
            releases.append({
                "release": str(release_id),
                "date": match.group(1),
                "year": int(match.group(1)[:4]),
                "title": title,
            })
        releases.sort(key=lambda item: item["date"], reverse=True)
        if path:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(path.suffix + ".tmp")
                with tmp.open("w", encoding="utf-8") as f:
                    json.dump({"fetched_at": time.time(), "releases": releases}, f)
                os.replace(tmp, path)
            except Exception:
                log.debug("Could not cache the Wayback release list", exc_info=True)
        return releases
    except Exception as exc:
        log.warning("Could not read the Esri Wayback release list: %s", exc)
        return cached or []


# --------------------------------------------------------------------------- tile cache
def _cache_key(value: str | None) -> str:
    value = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value or "current")).strip("-")
    return value or "current"


def tile_cache_path(cache_dir: str, source_key: str, z: int, x: int, y: int) -> str:
    return os.path.join(cache_dir, f"{_cache_key(source_key)}_{z}_{x}_{y}.tile")


def _download(url: str, timeout: int = 20) -> bytes | None:
    """Download one tile, retrying temporary failures but not genuine 404s."""
    attempts = 3
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            if exc.code in (403, 429, 500, 502, 503, 504) and attempt + 1 < attempts:
                time.sleep(0.6 * (attempt + 1))
                continue
            log.debug("Tile request failed (%s): %s", exc.code, url)
            return None
        except Exception as exc:
            log.debug("Tile request failed (%s): %s", exc, url)
            if attempt + 1 < attempts:
                time.sleep(0.5 * (attempt + 1))
    return None


def fetch_tile(cache_dir: str, source_key: str, url: str, z: int, x: int, y: int,
               timeout: int = 20) -> Image.Image | None:
    """Return a cached RGB tile, downloading and storing it when needed."""
    path = tile_cache_path(cache_dir, source_key, z, x, y)
    data: bytes | None = None
    if os.path.exists(path):
        try:
            with open(path, "rb") as f:
                data = f.read()
            image = Image.open(io.BytesIO(data)).convert("RGB")
            if image.size == (256, 256):
                return image
            data = None
        except Exception:
            data = None
    if data is None:
        data = _download(url, timeout=timeout)
        if not data:
            return None
        try:
            image = Image.open(io.BytesIO(data)).convert("RGB")
        except Exception:
            return None
        if image.size != (256, 256):
            image = image.resize((256, 256))
        try:
            os.makedirs(cache_dir, exist_ok=True)
            tmp = f"{path}.tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except Exception:
            log.debug("Could not cache tile %s", path, exc_info=True)
        return image
    return None


# --------------------------------------------------------------------------- coverage
def crop_bounds(hotspot: dict, pad_factor: float = PAD_FACTOR, minimum_half_m: float = 300.0) -> tuple:
    """Square lon/lat bounds around a hotspot's true radius."""
    radius = max(float(hotspot.get("radius_m") or 500.0), 50.0)
    half = max(minimum_half_m, radius * pad_factor)
    lat = float(hotspot["lat"])
    dlat = half / 110540.0
    dlon = half / (111320.0 * math.cos(math.radians(lat)))
    lon = float(hotspot["lon"])
    return lon - dlon, lat - dlat, lon + dlon, lat + dlat


def closeup_bounds(hotspot: dict) -> tuple:
    """Bounds of the full context close-up (at least 4 km across)."""
    radius = max(float(hotspot.get("radius_m") or 500.0), 50.0)
    half = max(2000.0, 2.5 * radius)
    lat = float(hotspot["lat"])
    dlat = half / 110540.0
    dlon = half / (111320.0 * math.cos(math.radians(lat)))
    lon = float(hotspot["lon"])
    return lon - dlon, lat - dlat, lon + dlon, lat + dlat


def _tile_xy(lon: float, lat: float, z: int) -> tuple[float, float]:
    n = 2 ** z
    return ((lon + 180.0) / 360.0 * n,
            (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)


def tiles_for_bounds(bounds: tuple, z: int) -> list[tuple[int, int, int]]:
    lon_min, lat_min, lon_max, lat_max = bounds
    n = 2 ** z
    xa, ya = _tile_xy(lon_min, lat_max, z)
    xb, yb = _tile_xy(lon_max, lat_min, z)
    x0, x1 = max(0, math.floor(xa)), min(n - 1, math.floor(xb))
    y0, y1 = max(0, math.floor(ya)), min(n - 1, math.floor(yb))
    return [(z, x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]


def _looks_blank(image: Image.Image, wire_size: int) -> bool:
    """Detect the flat placeholder tiles some older releases return."""
    array = np.asarray(image, dtype=np.float32)
    if float(array.std()) < 1.5:
        return True
    # A 256px photo tile is normally tens of KB; a flat placeholder is tiny.
    return wire_size < 1800 and float(array.std()) < 3.0


def check_release(release: dict, hotspots: list[dict], cache_dir: str, zoom: int,
                  workers: int = 12, check_closeups: bool = True) -> dict:
    """Check every tile under every hotspot crop for one Wayback release."""
    jobs: dict[tuple[int, int, int], None] = {}
    for hotspot in hotspots:
        bounds = [crop_bounds(hotspot)]
        if check_closeups:
            bounds.append(closeup_bounds(hotspot))
        for item in bounds:
            for job in tiles_for_bounds(item, zoom):
                jobs[job] = None
    if not jobs:
        return {"ok": True, "checked": 0, "missing": 0, "blank": 0, "failures": []}

    def fetch(job):
        z, x, y = job
        path = tile_cache_path(cache_dir, f"wayback-{release['release']}", z, x, y)
        try:
            if os.path.exists(path):
                with open(path, "rb") as f:
                    data = f.read()
                image = Image.open(io.BytesIO(data)).convert("RGB")
            else:
                url = WAYBACK_TILE_URL.format(release=release["release"], z=z, y=y, x=x)
                data = _download(url)
                if not data:
                    return job, "missing", 0
                image = Image.open(io.BytesIO(data)).convert("RGB")
                try:
                    os.makedirs(cache_dir, exist_ok=True)
                    with open(path, "wb") as f:
                        f.write(data)
                except Exception:
                    pass
            if _looks_blank(image, len(data)):
                return job, "blank", 0
            return job, "ok", len(data)
        except Exception:
            return job, "missing", 0

    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(fetch, list(jobs)))
    failures = [(z, x, y, state) for (z, x, y), state, _ in results if state != "ok"]
    missing = sum(1 for item in failures if item[3] == "missing")
    blank = sum(1 for item in failures if item[3] == "blank")
    return {
        "ok": not failures,
        "checked": len(results),
        "missing": missing,
        "blank": blank,
        "failures": failures[:8],
    }


def _resolution_m(hotspots: list[dict], z: int) -> float | None:
    if not hotspots:
        return None
    lat = sum(float(h["lat"]) for h in hotspots) / len(hotspots)
    return 156543.03392 * math.cos(math.radians(lat)) / (2 ** z)


def choose_imagery(year: int | None, hotspots: list[dict], cache_dir: str,
                   progress=None, check_closeups: bool = True) -> dict:
    """Pick the best complete Wayback release for ``year``.

    The returned dict always contains a usable ``tile_url``, ``cache_key`` and
    ``max_zoom``, plus human-readable metadata for the website and build JSON.
    """
    progress = progress or (lambda pct, msg: None)
    result = {
        "requested_year": int(year) if year else None,
        "year": int(year) if year else None,
        "kind": "current",
        "status": "current",
        "source": "Esri World Imagery",
        "release": None,
        "date": None,
        "label": "Current Esri imagery",
        "tile_url": CURRENT_TILE_URL,
        "cache_key": "current",
        "max_zoom": 17,
        "resolution_m": _resolution_m(hotspots, 17),
        "note": None,
        "tiles_checked": 0,
        "tiles_missing": 0,
    }
    if year is None:
        result["note"] = "This file covers several years or has no dates, so current imagery is used."
        return result
    if not hotspots:
        result["note"] = "No ranked hotspots, so there was nothing to check for historical coverage."
        return result

    try:
        catalog = load_catalog(cache_dir)
    except Exception as exc:
        log.warning("Wayback catalogue unavailable: %s", exc)
        catalog = []
    candidates = [item for item in catalog if item.get("year") == int(year)][:MAX_CANDIDATES]
    if not candidates:
        result["note"] = f"No Esri Wayback release was found for {year}; current imagery is used."
        return result

    note_bits: list[str] = []
    for release in candidates:
        for zoom in PROBE_ZOOMS:
            progress(46, f"Checking {year} imagery ({release['date']})…")
            check = check_release(release, hotspots, cache_dir, zoom,
                                  check_closeups=check_closeups)
            result["tiles_checked"] = int(check["checked"])
            result["tiles_missing"] = int(check["missing"]) + int(check["blank"])
            if check["ok"]:
                result.update({
                    "kind": "historical",
                    "status": "ok",
                    "source": "Esri World Imagery Wayback",
                    "release": release["release"],
                    "date": release["date"],
                    "label": f"{year} imagery · Wayback {release['date']}",
                    "tile_url": WAYBACK_TILE_URL.format(
                        release=release["release"], z="{z}", y="{y}", x="{x}"
                    ),
                    "cache_key": f"wayback-{release['release']}",
                    "max_zoom": zoom,
                    "resolution_m": _resolution_m(hotspots, zoom),
                    "note": None,
                })
                return result
            note_bits.append(
                f"{release['date']} z{zoom}: "
                f"{check['missing']} missing, {check['blank']} blank"
            )
        # If the newest release is incomplete, try the previous one before
        # dropping all the way back to current imagery.

    result["status"] = "current_fallback"
    result["note"] = (
        f"No {year} Wayback release covered every hotspot completely; "
        "current imagery is used instead. " + "; ".join(note_bits[:4])
    )
    return result
