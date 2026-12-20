"""Build matched non-hotspot N1 control sites for the research comparison module.

Feature 2 of the research suite compares the existing hotspot sites with
comparable non-hotspot road locations on the Dhaka-Chattogram Highway (N1).
This script selects those controls and writes
``data/research/control_sites.json``.  It is read-only with respect to the
application store and existing dataset outputs.

Selection rules
---------------
* Candidates are points resampled every ~0.5 km along the cached N1 centreline
  (``road_cache_N1.json``) inside the crash-study corridor.
* Every candidate must be more than 2 km from every tracked hotspot site, and
  selected controls must be at least 2 km from one another.
* Each hotspot site is matched 1:1 to a candidate in the same district,
  highway section (fixed latitude bands) and urban/rural setting (the same OSM
  POI proxy used for hotspots).
* District for a selected candidate comes from OpenStreetMap Nominatim reverse
  geocoding (cached in ``data/research/nominatim_cache.json``, 1 request/sec);
  if Nominatim is unreachable the nearest-crash district is used and labelled
  as an estimate.
* Road geometry, infrastructure counts and the urban/rural proxy are computed
  with the same functions as the hotspot sites.
* Land cover for each control uses the existing satellite segmentation model
  with the matched hotspot's circle radius and imagery year (Esri Wayback tile
  release).  Results are cached in ``data/research/control_landcover_cache.json``
  so repeated runs do not re-segment.  Failures are recorded as unavailable.

Usage
-----
    python research_build_controls.py                 # full build
    python research_build_controls.py --no-landcover  # skip model segmentation
    python research_build_controls.py --force-geocode # ignore Nominatim cache
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

import research_analysis as ra

BASE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("N1_DATA_DIR") or (BASE / "data")).expanduser().resolve()

CORRIDOR = {"lat_min": 22.25, "lat_max": 23.76, "lon_min": 90.36, "lon_max": 92.03}
ROAD_STEP_KM = 0.5
DEDUPE_DEG = 0.002            # ~220 m grid used to drop near-duplicate road points
MIN_HOTSPOT_KM = 2.0          # control must be at least this far from any hotspot site
MIN_CONTROL_KM = 2.0          # separation between selected controls
NOMINATIM_DELAY = 1.1
NOMINATIM_USER_AGENT = "n1-hotspot-lab-research/1.0 (local academic road-safety analysis)"
_LAST_GEOCODE = [0.0]


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- candidates
def generate_candidates(road: dict, sites: list[dict]) -> list[dict]:
    """Resample the N1 centreline inside the corridor and drop points near hotspots."""
    pts = []
    for arr in road.get("polylines") or []:
        if len(arr) < 2:
            continue
        u = ra.unit_vectors(arr[:, 0], arr[:, 1])
        seg_km = ra.chord_to_km(np.linalg.norm(u[:-1] - u[1:], axis=1))
        for i in range(len(arr) - 1):
            length = float(seg_km[i])
            if length <= 0:
                continue
            parts = max(1, int(math.ceil(length / ROAD_STEP_KM)))
            for j in range(parts):
                f = j / parts
                lat = float(arr[i, 0] + (arr[i + 1, 0] - arr[i, 0]) * f)
                lon = float(arr[i, 1] + (arr[i + 1, 1] - arr[i, 1]) * f)
                if (CORRIDOR["lat_min"] <= lat <= CORRIDOR["lat_max"]
                        and CORRIDOR["lon_min"] <= lon <= CORRIDOR["lon_max"]):
                    pts.append((lat, lon))
    if not pts:
        return []
    arr = np.asarray(pts, dtype=float)
    key = np.round(arr / DEDUPE_DEG).astype(int)
    _, uniq = np.unique(key, axis=0, return_index=True)
    arr = arr[np.sort(uniq)]
    if not sites:
        return [{"lat": float(a), "lon": float(b)} for a, b in arr]
    d = ra.haversine_matrix_km([s["lat"] for s in sites], [s["lon"] for s in sites],
                               arr[:, 0], arr[:, 1])
    nearest_i = d.argmin(axis=0)
    nearest_km = d[nearest_i, np.arange(len(arr))]
    out = []
    for i, (lat, lon) in enumerate(arr):
        if nearest_km[i] <= MIN_HOTSPOT_KM:
            continue
        out.append({
            "lat": float(lat), "lon": float(lon),
            "hotspot_min_distance_km": round(float(nearest_km[i]), 2),
            "nearest_hotspot_site_id": sites[int(nearest_i[i])]["id"],
        })
    return out


def annotate_candidates(cands: list[dict], infra: dict | None, trusted: pd.DataFrame) -> None:
    """Attach section, setting proxy and a rough (nearest-crash) district estimate."""
    if not cands:
        return
    lats = np.array([c["lat"] for c in cands])
    lons = np.array([c["lon"] for c in cands])
    units = ra.unit_vectors(lats, lons)
    indexes = (infra or {}).get("indexes") if (infra or {}).get("status") == "ok" else None
    if indexes:
        poi = np.zeros(len(cands), dtype=int)
        for key in ra.POI_TYPES:
            poi += indexes[key].count_within(units, 0.5)
        setting = np.where(poi >= ra.URBAN_POI_500_THRESHOLD, "urban", "rural")
    else:
        poi = np.zeros(len(cands), dtype=int)
        setting = np.array(["unknown"] * len(cands), dtype=object)
    if trusted is not None and len(trusted):
        t_units = ra.unit_vectors(trusted["latitude"].values, trusted["longitude"].values)
        t_dist = ra.haversine_matrix_km(lats, lons, trusted["latitude"].values, trusted["longitude"].values)
        idx = t_dist.argmin(axis=1)
        near_km = t_dist[np.arange(len(cands)), idx]
        districts = trusted["district"].to_numpy()
        villages = (trusted["village_area"].fillna("").astype(str).to_numpy()
                    if "village_area" in trusted.columns else np.array([""] * len(trusted)))
    else:
        idx = np.full(len(cands), -1)
        near_km = np.full(len(cands), np.inf)
        districts = np.array([""] * len(cands))
        villages = np.array([""] * len(cands))
    for i, c in enumerate(cands):
        c["section"] = ra.section_for_lat(c["lat"])
        c["setting"] = str(setting[i])
        c["poi_500"] = int(poi[i])
        if idx[i] >= 0 and near_km[i] <= 20.0:
            c["rough_district"] = str(districts[idx[i]])
            c["rough_district_km"] = round(float(near_km[i]), 2)
            c["rough_village"] = str(villages[idx[i]] or "")
        else:
            c["rough_district"] = None
            c["rough_district_km"] = None
            c["rough_village"] = ""


# --------------------------------------------------------------------------- Nominatim
def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def reverse_geocode(lat: float, lon: float, cache: dict, cache_path: Path,
                    delay: float = NOMINATIM_DELAY, force: bool = False,
                    timeout: int = 20) -> dict:
    """Reverse-geocode one coordinate with Nominatim, caching by ~1 m key."""
    key = f"{lat:.5f},{lon:.5f}"
    if not force and key in cache and cache[key].get("district"):
        return cache[key]
    wait = delay - (time.time() - _LAST_GEOCODE[0])
    if wait > 0:
        time.sleep(wait)
    params = urllib.parse.urlencode({
        "format": "jsonv2", "lat": f"{lat:.6f}", "lon": f"{lon:.6f}",
        "zoom": 10, "addressdetails": 1, "accept-language": "en",
    })
    url = "https://nominatim.openstreetmap.org/reverse?" + params
    req = urllib.request.Request(url, headers={"User-Agent": NOMINATIM_USER_AGENT})
    _LAST_GEOCODE[0] = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return {"error": str(exc), "district": None, "district_raw": None}
    address = raw.get("address") or {}
    raw_district = address.get("state_district") or address.get("city_district") or ""
    if not raw_district and address.get("state") and "Division" not in str(address.get("state")):
        raw_district = address.get("state")
    district = ra.normalize_district(raw_district) if raw_district else "Unspecified"
    if district == "Unspecified":
        # Some rural points fall back to the division's district-level county.
        raw_district = address.get("county") or raw_district
    entry = {
        "district": district,
        "district_raw": raw_district or None,
        "county": address.get("county"),
        "state": address.get("state"),
        "display_name": raw.get("display_name"),
        "lat": raw.get("lat"), "lon": raw.get("lon"),
        "fetched_at": _iso_now(),
    }
    cache[key] = entry
    _save_json(cache_path, cache)
    return entry


def _geom_key(lat: float, lon: float) -> str:
    return f"{lat:.5f},{lon:.5f}"


# --------------------------------------------------------------------------- selection
def select_controls(sites: list[dict], cands: list[dict], geocode_fn,
                    attempts_per_site: int = 25) -> tuple[list[dict], list[dict]]:
    """Greedy 1:1 matching on Nominatim-verified district + section + setting.

    ``geocode_fn(candidate)`` returns ``{"district": ..., "district_raw": ...}``
    (or an error dict / ``{"district": None}``).  A candidate whose reverse
    geocode names an explicit different district is rejected permanently and is
    never used as a fallback, even when its rough (nearest-crash) district
    matches the site.  The rough nearest-crash estimate is only used, flagged
    as ``nearest_crash_estimate``, when geocoding is unavailable (error or no
    district) for a candidate whose rough district does match.
    """
    selected: list[dict] = []
    unmatched: list[dict] = []
    used_ids: set[int] = set()
    geocoded: dict[int, dict] = {}

    def far_from_selected(c) -> bool:
        for s in selected:
            o = s["candidate"]
            if ra.haversine_km(c["lat"], c["lon"], o["lat"], o["lon"]) < MIN_CONTROL_KM:
                return False
        return True

    for site in sorted(sites, key=lambda s: s["id"]):
        pool = [(i, c) for i, c in enumerate(cands)
                if i not in used_ids and far_from_selected(c)
                and c["section"] == site.get("section")
                and c["setting"] == site.get("setting")]
        if not pool:
            unmatched.append({"site_id": site["id"], "reason": "no candidate in same section + setting"})
            continue
        pool.sort(key=lambda ic: (0 if ic[1].get("rough_district") == site["district"] else 1,
                                   ra.haversine_km(ic[1]["lat"], ic[1]["lon"], site["lat"], site["lon"])))
        chosen = None
        fallback = None
        conflicts = 0
        for ci, c in pool[:attempts_per_site]:
            if ci in geocoded:
                geo = geocoded[ci]
            else:
                geo = geocode_fn(c) or {}
                geocoded[ci] = geo
            district = geo.get("district")
            if district:
                if district == site["district"]:
                    chosen = (c, district, geo.get("district_raw"), "nominatim")
                    break
                conflicts += 1
                continue
            # Geocoding unavailable for this candidate.  It may serve as a
            # flagged rough-district estimate only if the rough district matches.
            if fallback is None and c.get("rough_district") == site["district"]:
                fallback = c
        if chosen is None and fallback is not None:
            chosen = (fallback, fallback["rough_district"], None, "nearest_crash_estimate")
        if chosen is None:
            reason = ("no Nominatim-verified candidate in same district (rough estimate rejected: geocode contradicted)"
                      if conflicts else "no geocoded candidate matched district")
            unmatched.append({"site_id": site["id"], "reason": reason})
            continue
        c, district, district_raw, source = chosen
        c_idx = next(i for i, cc in enumerate(cands) if cc is c)
        used_ids.add(c_idx)
        selected.append({"site": site, "candidate": c, "district": district,
                         "district_raw": district_raw, "district_source": source})
    return selected, unmatched


# --------------------------------------------------------------------------- land cover
def _control_clean_crop(lat: float, lon: float, radius_m: float, imagery: dict,
                        cache_dir: Path, tmp_dir: Path, name: str) -> dict | None:
    """Fetch Wayback tiles and save a pin-free crop around a control circle.

    Mirrors ``hotspot_engine._Renderer.save_clean_crop`` for hotspots.
    """
    import hotspot_engine as he

    tile_url = imagery.get("tile_url")
    if not tile_url:
        return None
    half = max(300.0, 1.25 * float(radius_m))
    dlat = half / 110540.0
    dlon = half / (111320.0 * math.cos(math.radians(lat)))
    lon_min, lon_max = lon - dlon, lon + dlon
    lat_min, lat_max = lat - dlat, lat + dlat
    tiles = he._Tiles(str(cache_dir), True, tile_url,
                      cache_key=imagery.get("cache_key") or "current",
                      max_zoom=imagery.get("max_zoom") or 17)
    z = he._pick_zoom(lon_min, lat_min, lon_max, lat_max, 24, zmax=tiles.max_zoom)
    bm = tiles.basemap(lon_min, lat_min, lon_max, lat_max, z)
    lat0 = (lat_min + lat_max) / 2.0
    x0, x1 = float(he._merc_x(lon_min)), float(he._merc_x(lon_max))
    y0, y1 = float(he._merc_y(lat_min)), float(he._merc_y(lat_max))
    crop = he._crop_basemap(bm, x0, y0, x1, y1)
    if crop is None:
        return None
    tmp_dir.mkdir(parents=True, exist_ok=True)
    path = tmp_dir / f"{name}_segment_source.jpg"
    crop.save(str(path), "JPEG", quality=95, optimize=True)
    return {
        "clean_path": str(path), "width_m": (x1 - x0) * math.cos(math.radians(lat0)),
        "height_m": (y1 - y0) * math.cos(math.radians(lat0)), "zoom": z,
        "pixels": crop.size,
    }


def _landcover_from_row(row: dict, radius_m: float, imagery: dict) -> dict:
    seg = {
        "scope": "control radius (matched hotspot circle)",
        "near_m": row.get("near_m"), "model": row.get("model"),
        "imagery_year": imagery.get("year"), "imagery_date": imagery.get("date"),
        "imagery_source": imagery.get("source"),
        "analysis_area_m2": row.get("analysis_area_m2"),
    }
    for key in ("share_road_pct", "share_building_pct", "share_water_pct", "share_tree_pct",
                "share_grass_pct", "share_bare_land_pct", "share_cropland_pct",
                "share_paved_other_developed_pct", "share_other_background_pct"):
        if key in row:
            seg[key] = row[key]
    lc = ra.landcover_from_seg(seg, radius_m,
                               scope="control radius (matched hotspot circle)",
                               fallback_reason="Segmentation row had no land-cover shares.")
    return lc


def attach_control_landcover(controls: list[dict], site_by_id: dict, store: dict,
                             data_dir: Path, cache_path: Path, tmp_dir: Path,
                             enabled: bool = True, limit: int | None = None,
                             progress=print) -> dict:
    """Segment control circles with the same model/radius/imagery year as hotspots."""
    cache = _load_json(cache_path, {})
    if not isinstance(cache, dict):
        cache = {}
    dataset_by_id = {d.get("id"): d for d in (store.get("datasets") or [])}
    summary = Counter()
    segmenter = None
    loaded_error = None
    processed = 0
    for c in controls:
        site = site_by_id.get(c.get("matched_site_id"))
        lc_site = (site or {}).get("landcover") or {}
        lc_year = (site or {}).get("landcover_year") or lc_site.get("imagery_year")
        radius_m = lc_site.get("radius_m")
        if not site or lc_site.get("status") != "ok" or not radius_m or lc_year is None:
            c["landcover"] = {"status": "unavailable", "reason": "Matched hotspot has no circle/land-cover metadata."}
            summary["no_hotspot_circle"] += 1
            continue
        member = (site.get("members") or {}).get(str(lc_year)) or {}
        ds = dataset_by_id.get(member.get("dataset_id"))
        imagery = {} if ds is None else ((ds.get("build") or {}).get("imagery") or {})
        if not imagery or imagery.get("status") != "ok" or not imagery.get("tile_url"):
            c["landcover"] = {"status": "unavailable",
                              "reason": f"No archived imagery metadata for the matched hotspot's {lc_year} segmentation imagery."}
            summary["no_imagery"] += 1
            continue
        sig = json.dumps({
            "lat": round(c["lat"], 5), "lon": round(c["lon"], 5), "radius_m": int(round(radius_m)),
            "imagery_year": imagery.get("year"), "release": imagery.get("release"),
            "cache_key": imagery.get("cache_key"), "tile_url": imagery.get("tile_url"),
        }, sort_keys=True)
        if sig in cache:
            c["landcover"] = cache[sig]
            summary["cached"] += 1
            if enabled and cache[sig].get("status") != "ok":
                pass
            continue
        if not enabled:
            c["landcover"] = {"status": "unavailable",
                              "reason": "Control land-cover segmentation skipped (--no-landcover)."}
            summary["skipped"] += 1
            continue
        if limit is not None and processed >= limit:
            c["landcover"] = {"status": "unavailable",
                              "reason": "Control land-cover segmentation deferred (limit reached); rerun without --landcover-limit."}
            summary["deferred"] += 1
            continue
        if loaded_error:
            c["landcover"] = {"status": "unavailable", "reason": loaded_error}
            summary["unavailable"] += 1
            continue
        try:
            if segmenter is None:
                import satellite_segmentation as ss
                seg = ss.Segmenter(progress=lambda pct, msg: None)
                seg.load()
                segmenter = seg
            import satellite_segmentation as ss
            progress(f"  land cover {c['site_id']} ({processed + 1}): {c['lat']:.4f}, {c['lon']:.4f} "
                     f"r={int(round(radius_m))} m · {imagery.get('year')} imagery")
            crop = _control_clean_crop(c["lat"], c["lon"], radius_m, imagery,
                                       data_dir / "tile_cache", tmp_dir, c["site_id"])
            if crop is None:
                c["landcover"] = {"status": "unavailable",
                                  "reason": "Satellite tiles for the matched imagery release are unavailable for this control."}
                summary["tiles_unavailable"] += 1
                continue
            out_dir = tmp_dir / c["site_id"]
            out_dir.mkdir(parents=True, exist_ok=True)
            item = {
                "rank": int(str(c["site_id"]).lstrip("C") or 0),
                "hotspot": c.get("name") or c["site_id"],
                "main_place": c.get("name") or c["site_id"],
                "district": c.get("district"), "crashes": 0, "deaths": 0, "injuries": 0,
                "lat": c["lat"], "lon": c["lon"], "radius_m": int(round(radius_m)),
                "clean_path": crop["clean_path"], "width_m": crop["width_m"],
                "height_m": crop["height_m"], "zoom": crop["zoom"],
                "imagery": {k: imagery.get(k) for k in ("year", "kind", "source", "release", "date", "label")},
            }
            row = ss.generate_hotspot(segmenter, item, str(out_dir))
            lc = _landcover_from_row(row, radius_m, imagery)
            lc["matched_hotspot_radius_m"] = int(round(radius_m))
            lc["control_segmentation"] = True
            c["landcover"] = lc
            cache[sig] = lc
            _save_json(cache_path, cache)
            summary["segmented" if lc.get("status") == "ok" else "failed"] += 1
            processed += 1
        except Exception as exc:  # keep going: land cover is a best-effort enrichment
            loaded_error = None
            c["landcover"] = {"status": "unavailable", "reason": f"Control segmentation failed: {exc}"}
            summary["failed"] += 1
            progress(f"  segmentation failed for {c['site_id']}: {exc}")
    return {"counts": dict(summary), "cache_path": str(cache_path)}


# --------------------------------------------------------------------------- main
def build(data_dir: Path | None = None, use_landcover: bool = True, force_geocode: bool = False,
          geocode_delay: float = NOMINATIM_DELAY, landcover_limit: int | None = None,
          verbose: bool = True) -> dict:
    data_dir = Path(data_dir or DATA_DIR).expanduser().resolve()
    research = data_dir / "research"
    research.mkdir(parents=True, exist_ok=True)
    log = print if verbose else (lambda *a, **k: None)

    log("Loading existing datasets and research inputs…")
    bundle = ra.get_bundle(data_dir)
    store = _load_json(data_dir / "datasets.json", {"datasets": []})
    sites = bundle["sites"]
    if not sites:
        raise SystemExit("No tracked hotspot sites were found in the existing builds; cannot match controls.")
    infra = bundle.get("infra") or {}
    road = ra._load_road()
    if not road.get("polylines"):
        raise SystemExit("road_cache_N1.json is missing; cannot place controls along N1.")
    events = bundle["events"]
    trusted = events[events["spatial_ok"]].reset_index(drop=True) if not events.empty else events

    log("Resampling the N1 centreline for candidate control locations…")
    cands = generate_candidates(road, sites)
    annotate_candidates(cands, infra, trusted)
    log(f"  {len(cands)} candidates outside the {MIN_HOTSPOT_KM:g} km hotspot exclusion zone")

    cache_path = research / "nominatim_cache.json"
    geo_cache = _load_json(cache_path, {})
    if not isinstance(geo_cache, dict):
        geo_cache = {}
    calls = {"network": 0, "cached": 0}

    def geocode_fn(c):
        key = _geom_key(c["lat"], c["lon"])
        if not force_geocode and key in geo_cache and geo_cache[key].get("district"):
            calls["cached"] += 1
            return geo_cache[key]
        calls["network"] += 1
        log(f"  reverse geocoding candidate {c['lat']:.4f}, {c['lon']:.4f}…")
        res = reverse_geocode(c["lat"], c["lon"], geo_cache, cache_path, delay=geocode_delay,
                              force=force_geocode)
        if res.get("error"):
            log(f"    Nominatim failed: {res['error']}")
        return res

    log("Matching each hotspot site 1:1 to a control in the same district + section + setting…")
    selected, unmatched = select_controls(sites, cands, geocode_fn)
    log(f"  matched {len(selected)} of {len(sites)} hotspot sites; unmatched {len(unmatched)}")

    site_by_id = {s["id"]: s for s in sites}
    controls = []
    for i, sel in enumerate(selected, 1):
        site = sel["site"]
        c = sel["candidate"]
        proxy = ra.urban_proxy(c["lat"], c["lon"], infra)
        sep_km = ra.haversine_km(site["lat"], site["lon"], c["lat"], c["lon"])
        nearest = None
        if len(trusted):
            dd = ra.haversine_matrix_km([c["lat"]], [c["lon"]],
                                        trusted["latitude"].values, trusted["longitude"].values)[0]
            j = int(dd.argmin())
            nearest = (float(dd[j]), trusted.iloc[j])
        village = c.get("rough_village") or ""
        if not village and nearest is not None:
            row = nearest[1]
            village = str(row.get("village_area") or row.get("subdistrict") or row.get("police_station") or "")
        district = sel["district"]
        name = f"N1 control near {village}" if village else f"N1 control {i:02d} ({district})"
        controls.append({
            "site_id": f"C{i:02d}",
            "matched_site_id": site["id"],
            "lat": round(float(c["lat"]), 6),
            "lon": round(float(c["lon"]), 6),
            "name": name,
            "district": district,
            "district_source": sel["district_source"],
            "district_raw": sel.get("district_raw"),
            "section": c["section"],
            "setting": c["setting"],
            "setting_detail": proxy,
            "hotspot_min_distance_km": round(float(c["hotspot_min_distance_km"]), 2),
            "nearest_hotspot_site_id": c.get("nearest_hotspot_site_id"),
            "matched_distance_km": round(float(sep_km), 2),
            "control_separation_km": round(float(sep_km), 2),
            "nearest_crash_estimate": {
                "district": c.get("rough_district"),
                "distance_km": c.get("rough_district_km"),
                "village": c.get("rough_village") or None,
            },
            "road_geometry": ra.road_geometry(c["lat"], c["lon"], road),
            "infra": ra.infra_counts_at(c["lat"], c["lon"], infra),
            "landcover": {"status": "unavailable", "reason": "Land cover not yet processed."},
        })
    # Safety: enforce control-control separation (select_controls already does).
    for i, a in enumerate(controls):
        for b in controls[:i]:
            d = ra.haversine_km(a["lat"], a["lon"], b["lat"], b["lon"])
            if d < MIN_CONTROL_KM - 1e-6:
                log(f"WARNING: {a['site_id']} and {b['site_id']} are only {d:.2f} km apart")

    lc_info = {"counts": {}, "cache_path": None}
    if controls:
        log("Land cover for controls (same segmentation model, circle radius and imagery year as matched hotspots)…")
        lc_info = attach_control_landcover(
            controls, site_by_id, store, data_dir,
            research / "control_landcover_cache.json",
            data_dir / "tmp" / "research_controls",
            enabled=use_landcover, limit=landcover_limit, progress=log,
        )
        log(f"  land-cover summary: {lc_info['counts']}")

    counts = {
        "hotspot_sites": len(sites),
        "controls": len(controls),
        "unmatched_sites": len(unmatched),
        "candidates_outside_exclusion": len(cands),
        "district_sources": dict(Counter(c["district_source"] for c in controls)),
        "landcover_status": dict(Counter((c.get("landcover") or {}).get("status") or "unavailable"
                                         for c in controls)),
        "nominatim_cache_calls": calls["cached"],
        "nominatim_network_calls": calls["network"],
    }
    method = {
        "candidate_source": "road_cache_N1.json centreline resampled every ~0.5 km, deduplicated to a ~0.2 km grid, corridor bounds applied",
        "corridor": CORRIDOR,
        "min_distance_to_hotspot_km": MIN_HOTSPOT_KM,
        "min_separation_between_controls_km": MIN_CONTROL_KM,
        "matching": "1:1 on district + highway section + urban/rural OSM-proxy setting; nearest candidate to the matched hotspot preferred",
        "district_source": "Nominatim reverse geocoding (zoom=10, state_district). A candidate whose explicit Nominatim geocode names a different district is rejected and never used as a fallback; nearest-crash district is used, labelled nearest_crash_estimate, only when geocoding is unavailable for that candidate",
        "setting_proxy": f"urban if mapped school/market/bus stop/fuel/commercial features within 500 m >= {ra.URBAN_POI_500_THRESHOLD}, else rural (same deduplicated OSM snapshot and exact geometry distances as hotspot sites)",
        "road_geometry": "same function as hotspot sites (N1 centreline within a 2 km buffer, degrees per km)",
        "infrastructure": "same deduplicated OSM snapshot and exact great-circle 250/500/1000 m catchment counts as hotspot sites",
        "landcover": "satellite_segmentation model, circle radius and imagery year of the matched hotspot's latest segmentation row (cached)",
    }
    payload = {
        "schema": 1,
        "generated_at": _iso_now(),
        "match_km": MIN_HOTSPOT_KM,
        "method": method,
        "corridor": CORRIDOR,
        "counts": counts,
        "unmatched": unmatched,
        "landcover_run": lc_info.get("counts") or {},
        "notes": [
            "Controls are non-hotspot N1 road locations matched to hotspot sites on district, highway section and OSM-proxy urban/rural setting; they are not certified 'safe' sites.",
            "Each control is at least 2 km from every tracked hotspot site and at least 2 km from other selected controls.",
            "District match requires a Nominatim reverse-geocode result equal to the hotspot site's district; an explicit conflicting geocode rejects the candidate, and the nearest-crash estimate is used only when geocoding is unavailable.",
            "Land cover uses the matched hotspot circle radius and imagery year so shares are comparable; cached under data/research/control_landcover_cache.json.",
        ],
        "sites": controls,
    }
    out_path = research / "control_sites.json"
    _save_json(out_path, payload)
    log(f"Wrote {out_path} ({len(controls)} controls)")
    return payload


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", default=str(DATA_DIR))
    parser.add_argument("--no-landcover", action="store_true",
                        help="skip satellite land-cover segmentation of control circles")
    parser.add_argument("--landcover-limit", type=int, default=None,
                        help="segment at most N controls this run (cached results are reused)")
    parser.add_argument("--force-geocode", action="store_true",
                        help="ignore cached Nominatim results")
    parser.add_argument("--geocode-delay", type=float, default=NOMINATIM_DELAY)
    args = parser.parse_args(argv)
    payload = build(data_dir=Path(args.data_dir), use_landcover=not args.no_landcover,
                    force_geocode=args.force_geocode, geocode_delay=args.geocode_delay,
                    landcover_limit=args.landcover_limit)
    print(json.dumps(payload["counts"], indent=1))
    if payload.get("unmatched"):
        print("Unmatched sites:", json.dumps(payload["unmatched"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
