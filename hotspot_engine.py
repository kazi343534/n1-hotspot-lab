"""
N1 crash hotspot engine.

This is the clustering/map/KML mechanism from ``n1_hotspots_v2.py`` refactored
into an importable module.  The maths, defaults, map styling and output file
names are intentionally kept the same as the original agent, so a CSV built
here produces the same kind of results as running the script directly.

Typical use::

    from hotspot_engine import BuildConfig, build_hotspots
    result = build_hotspots("crashes_2023.csv", "out/", BuildConfig(top=7))

The returned dict is JSON-friendly and is what the website stores in its
dataset index.  All generated files are written into ``out_dir``.
"""
from __future__ import annotations

import concurrent.futures as cf
import html as _html
import io
import json as _json
import logging
import math
import os
import re
import time
import urllib.request
from dataclasses import asdict, dataclass, fields

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Circle
import numpy as np
import pandas as pd
from PIL import Image
from sklearn.cluster import DBSCAN
from sklearn.metrics.pairwise import haversine_distances

from historical_imagery import (
    CURRENT_TILE_URL,
    choose_imagery,
    fetch_tile,
)

log = logging.getLogger(__name__)

R = 6371.0
ESRI_IMAGERY = CURRENT_TILE_URL


# --------------------------------------------------------------------------- config
@dataclass
class BuildConfig:
    eps_km: float = 2.0
    min_events: int = 2
    max_snap_m: float = 1500.0
    death_weight: float = 3.0
    top: int = 7
    only_n1: bool = False
    no_dedupe: bool = False
    method: str = "auto"            # auto | dbscan | windows
    window_km: float = 1.0
    min_radius: float = 500.0
    max_radius: float = 1000.0
    no_tiles: bool = False
    no_zoom_pngs: bool = False
    segment_closeups: bool = True
    imagery_year: int | None = None
    ignore_placeholder_times: bool = False
    snap_to_n1: bool = False
    tile_url: str = ESRI_IMAGERY

    @classmethod
    def from_dict(cls, values: dict | None) -> "BuildConfig":
        values = values or {}
        valid = {f.name for f in fields(cls)}
        picked = {k: v for k, v in values.items() if k in valid}
        cfg = cls(**picked)
        cfg.eps_km = max(0.05, float(cfg.eps_km))
        cfg.min_events = max(1, int(cfg.min_events))
        cfg.max_snap_m = max(0.0, float(cfg.max_snap_m))
        cfg.death_weight = max(0.0, float(cfg.death_weight))
        cfg.top = max(1, int(cfg.top))
        cfg.window_km = max(0.05, float(cfg.window_km))
        cfg.min_radius = max(50.0, float(cfg.min_radius))
        cfg.max_radius = max(cfg.min_radius, float(cfg.max_radius))
        cfg.method = cfg.method if cfg.method in ("auto", "dbscan", "windows") else "auto"
        if cfg.imagery_year is not None:
            try:
                cfg.imagery_year = int(cfg.imagery_year)
            except (TypeError, ValueError):
                cfg.imagery_year = None
            if cfg.imagery_year is not None and not (2000 <= cfg.imagery_year <= 2100):
                cfg.imagery_year = None
        return cfg

    def to_dict(self) -> dict:
        return asdict(self)


class BuildError(RuntimeError):
    """A user-facing build failure."""


# --------------------------------------------------------------------------- loading
COLUMN_ALIASES = {
    "latitude": ("latitude", "lat", "y"),
    "longitude": ("longitude", "lon", "lng", "long", "x"),
    "accident_date": ("accident_date", "date", "crash_date", "accident date"),
    "accident_time": ("accident_time", "time", "accident time", "timestamp", "accident_timestamp"),
    "death_count": ("death_count", "deaths", "killed", "fatalities", "number_of_deaths"),
    "injury_count": ("injury_count", "injuries", "injured", "number_of_injuries"),
    "district": ("district",),
    "police_station": ("police_station", "thana", "police station"),
    "village_area": ("village_area", "place", "location", "area"),
    "vehicle_type": ("vehicle_type", "vehicle", "vehicles"),
    "accident_type": ("accident_type", "crash_type", "type"),
    "division": ("division",),
    "road_name": ("road_name", "road", "highway"),
    "snap_distance_m": ("snap_distance_m", "snap_distance", "snapped_distance_m"),
    "source_url": ("source_url", "url", "link"),
}
TEXT_COLS = ("district", "police_station", "village_area", "vehicle_type", "accident_type", "division")


def _read_csv(path: str) -> pd.DataFrame:
    last = None
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return pd.read_csv(path, encoding=enc)
        except UnicodeDecodeError as exc:  # try the next encoding
            last = exc
        except pd.errors.EmptyDataError:
            raise BuildError("The CSV file is empty.") from None
        except Exception as exc:
            last = exc
    raise BuildError(f"Could not read the CSV file: {last}")


def _canonical_columns(df: pd.DataFrame) -> pd.DataFrame:
    lower = {str(c).strip().lower(): c for c in df.columns}
    rename: dict[str, str] = {}
    for canon, aliases in COLUMN_ALIASES.items():
        if canon in df.columns:
            continue
        for al in aliases:
            src = lower.get(al)
            if src is not None and src in df.columns and src not in rename and src != canon:
                rename[src] = canon
                break
    return df.rename(columns=rename)


def _mode_text(series: pd.Series, fallback: str = "Unknown") -> str:
    s = series.dropna().astype(str).str.strip()
    s = s[(s != "") & (s.str.lower() != "nan")]
    return str(s.mode().iloc[0]) if len(s) else fallback


def _mode_vehicle(series: pd.Series) -> str:
    s = series.dropna().astype(str).str.split(r",| and ").explode().str.strip()
    s = s[(s != "") & (s.str.lower() != "nan")]
    return str(s.mode().iloc[0]) if len(s) else "Unknown"


def parse_date(s) -> pd.Timestamp | pd.NaT:
    s = str(s).strip()
    if re.match(r"\d{4}-\d{2}-\d{2}", s):
        return pd.to_datetime(s[:10], errors="coerce")
    if re.match(r"\d{1,2}/\d{1,2}/\d{4}", s):
        return pd.to_datetime(s.split()[0], format="%d/%m/%Y", errors="coerce")
    return pd.NaT


def parse_date_series(s: pd.Series) -> pd.Series:
    return s.map(parse_date)


def _parse_injuries(s) -> int:
    nums = [int(x) for x in re.findall(r"\d+", str(s))]
    return max(nums) if nums else 0  # "11-12" -> 12


def _make_hour_parser(ignore_placeholder: bool):
    def parse_hour(s) -> float:
        m = re.search(r"(\d{1,2}):(\d{2})(?::\d{2})?\s*(AM|PM)?", str(s), re.I)
        if not m:
            return np.nan
        h = int(m.group(1))
        ap = (m.group(3) or "").upper()
        if ignore_placeholder and not ap and m.group(2) == "00" and h in (0, 12):
            return np.nan
        if ap == "PM" and h < 12:
            h += 12
        if ap == "AM" and h == 12:
            h = 0
        return h

    return parse_hour


# --------------------------------------------------------------------------- snapping
def snap_dataframe_to_road(df: pd.DataFrame, road_cache_path: str, progress=None) -> pd.DataFrame:
    """Snap coordinates onto the cached N1 centreline (same method as snap_to_highway.py)."""
    if not os.path.exists(road_cache_path):
        raise BuildError(
            "Snap-to-road was requested, but the N1 road cache is missing "
            f"({road_cache_path})."
        )
    with open(road_cache_path, encoding="utf-8") as f:
        cache = _json.load(f)
    # The cache can be either a list of ways, or one flat polyline of [lat, lon]
    # points (the format produced by the bundled road_cache_N1.json).
    if (isinstance(cache, list) and cache and isinstance(cache[0], (list, tuple))
            and cache[0] and isinstance(cache[0][0], (int, float))):
        ways = [cache]
    else:
        ways = cache
    segs = []
    for w in ways:
        for (la1, lo1), (la2, lo2) in zip(w, w[1:]):
            segs.append((la1, lo1, la2, lo2))
    if not segs:
        raise BuildError("The N1 road cache is empty, so coordinates cannot be snapped.")
    seg = np.asarray(segs, dtype="float64")
    la1, lo1, la2, lo2 = seg[:, 0], seg[:, 1], seg[:, 2], seg[:, 3]

    df = df.copy()
    df["original_latitude"] = df["latitude"]
    df["original_longitude"] = df["longitude"]
    df["snap_distance_m"] = np.nan
    df["review"] = "ok"
    total = len(df)
    for pos, (idx, row) in enumerate(df.iterrows()):
        lat, lon = float(row["latitude"]), float(row["longitude"])
        kx = 111320.0 * math.cos(math.radians(lat))
        ky = 110540.0
        ax = (lo1 - lon) * kx
        ay = (la1 - lat) * ky
        bx = (lo2 - lon) * kx
        by = (la2 - lat) * ky
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        with np.errstate(divide="ignore", invalid="ignore"):
            t = np.where(L2 > 0, -(ax * dx + ay * dy) / L2, 0.0)
        t = np.clip(t, 0.0, 1.0)
        px, py = ax + t * dx, ay + t * dy
        dist = np.hypot(px, py)
        j = int(np.argmin(dist))
        d = float(dist[j])
        df.at[idx, "latitude"] = round(lat + py[j] / ky, 6)
        df.at[idx, "longitude"] = round(lon + px[j] / kx, 6)
        df.at[idx, "snap_distance_m"] = round(d)
        df.at[idx, "review"] = "CHECK" if d > 2000 else "ok"
        if progress and pos % 250 == 0 and total:
            progress(8 + 6 * pos / total, f"Snapping coordinates to N1 ({pos}/{total})")
    return df


# --------------------------------------------------------------------------- clustering
def _cluster_dbscan(d: pd.DataFrame, cfg: BuildConfig) -> np.ndarray:
    if len(d) == 0:
        return np.array([], dtype=int)
    X = np.radians(d[["latitude", "longitude"]].values)
    return DBSCAN(eps=cfg.eps_km / R, min_samples=cfg.min_events, metric="haversine").fit_predict(X)


def _cluster_windows(d: pd.DataFrame, radius_km: float, min_events: int, how_many: int) -> np.ndarray:
    """Greedy: take the busiest circle of radius_km, remove its crashes, repeat."""
    n = len(d)
    labels = -np.ones(n, dtype=int)
    if n == 0:
        return labels
    D = haversine_distances(np.radians(d[["latitude", "longitude"]].values)) * R
    W = (D <= radius_km).astype(np.float32)
    sev = d["severity"].values.astype(np.float32)
    avail = np.ones(n, dtype=np.float32)
    allowed = np.ones(n, dtype=bool)
    for k in range(how_many):
        count = W.dot(avail)
        score = W.dot(sev * avail)
        score[~allowed | (count < min_events)] = -1
        i = int(np.argmax(score))
        if score[i] < 0:
            break
        members = (W[i] > 0) & (avail > 0)
        labels[members] = k
        avail[members] = 0
        allowed &= D[i] > 2 * radius_km
    return labels


# --------------------------------------------------------------------------- satellite rendering
class _Tiles:
    def __init__(self, cache_dir: str, enabled: bool, tile_url: str,
                 cache_key: str = "current", max_zoom: int = 17):
        self.cache_dir = cache_dir
        self.on = enabled
        self.tile_url = tile_url
        self.cache_key = cache_key
        self.max_zoom = max(3, min(19, int(max_zoom)))
        self.ok = 0
        self.fail = 0

    def fetch(self, job):
        if not self.on:
            return None
        z, x, y = job
        img = fetch_tile(
            self.cache_dir, self.cache_key,
            self.tile_url.format(z=z, x=x, y=y), z, x, y,
        )
        if img is not None:
            self.ok += 1
            return img
        self.fail += 1
        if self.ok == 0 and self.fail >= 6 and self.on:
            self.on = False
            log.warning("Could not download satellite tiles; maps will use a plain background.")
        return None

    def basemap(self, lon_min, lat_min, lon_max, lat_max, z):
        if not self.on:
            return None
        n = 2 ** z
        xa, ya = _tile_xy(lon_min, lat_max, z)
        xb, yb = _tile_xy(lon_max, lat_min, z)
        x0, x1 = max(0, math.floor(xa)), min(n - 1, math.floor(xb))
        y0, y1 = max(0, math.floor(ya)), min(n - 1, math.floor(yb))
        jobs = [(z, tx, ty) for ty in range(y0, y1 + 1) for tx in range(x0, x1 + 1)]
        with cf.ThreadPoolExecutor(8) as ex:
            imgs = list(ex.map(self.fetch, jobs))
        if not any(i is not None for i in imgs):
            return None
        canvas = Image.new("RGB", ((x1 - x0 + 1) * 256, (y1 - y0 + 1) * 256), (28, 36, 40))
        for (zz, tx, ty), img in zip(jobs, imgs):
            if img is not None:
                if img.size != (256, 256):
                    img = img.resize((256, 256))
                canvas.paste(img, ((tx - x0) * 256, (ty - y0) * 256))
        world = 2 * math.pi * 6378137.0
        tile_m = world / n
        extent = (
            x0 * tile_m - world / 2,
            (x1 + 1) * tile_m - world / 2,
            world / 2 - (y1 + 1) * tile_m,
            world / 2 - y0 * tile_m,
        )
        return np.asarray(canvas), extent


def _merc_x(lon):
    return np.radians(lon) * 6378137.0


def _merc_y(lat):
    return 6378137.0 * np.log(np.tan(np.pi / 4 + np.radians(lat) / 2))


def _tile_xy(lon, lat, z):
    n = 2 ** z
    return (lon + 180.0) / 360.0 * n, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n


def _pick_zoom(lon_min, lat_min, lon_max, lat_max, max_side, zmax=17):
    for z in range(zmax, 3, -1):
        xa, ya = _tile_xy(lon_min, lat_max, z)
        xb, yb = _tile_xy(lon_max, lat_min, z)
        if (math.floor(xb) - math.floor(xa) + 1) <= max_side and (math.floor(yb) - math.floor(ya) + 1) <= max_side:
            return z
    return 4


def _nice_km(width_km):
    return min([0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100], key=lambda v: abs(v - width_km / 5))


def _crop_basemap(bm, x0, y0, x1, y1):
    """Crop a basemap array to the exact Web-Mercator bounds the map shows."""
    if bm is None:
        return None
    array, (mx0, mx1, my0, my1) = bm
    height, width = array.shape[:2]
    if width < 2 or height < 2 or mx1 <= mx0 or my1 <= my0:
        return None
    px0 = max(0, min(width - 1, round((x0 - mx0) / (mx1 - mx0) * width)))
    px1 = max(px0 + 1, min(width, round((x1 - mx0) / (mx1 - mx0) * width)))
    py0 = max(0, min(height - 1, round((my1 - y1) / (my1 - my0) * height)))
    py1 = max(py0 + 1, min(height, round((my1 - y0) / (my1 - my0) * height)))
    if px1 - px0 < 2 or py1 - py0 < 2:
        return None
    return Image.fromarray(array[py0:py1, px0:px1].copy())


class _Renderer:
    def __init__(self, ev: pd.DataFrame, H: pd.DataFrame, tiles: _Tiles):
        self.ev = ev
        self.H = H
        self.tiles = tiles

    def render(self, path, lon_min, lat_min, lon_max, lat_max, title, max_side, marker,
               label_offset, imagery_label=None, dpi=200):
        lat0 = (lat_min + lat_max) / 2
        kx = 1 / math.cos(math.radians(lat0))
        x0, x1 = float(_merc_x(lon_min)), float(_merc_x(lon_max))
        y0, y1 = float(_merc_y(lat_min)), float(_merc_y(lat_max))
        z = _pick_zoom(lon_min, lat_min, lon_max, lat_max, max_side, zmax=self.tiles.max_zoom)
        bm = self.tiles.basemap(lon_min, lat_min, lon_max, lat_max, z)
        fig_w = 11.0
        fig_h = min(16.0, max(5.0, fig_w * (y1 - y0) / (x1 - x0) + 0.7))
        fig, ax = plt.subplots(figsize=(fig_w, fig_h))
        try:
            if bm is not None:
                ax.imshow(bm[0], extent=bm[1], interpolation="bilinear")
            else:
                ax.set_facecolor("#1c2428")
            inside = lambda d: d[
                (d.longitude >= lon_min) & (d.longitude <= lon_max)
                & (d.latitude >= lat_min) & (d.latitude <= lat_max)
            ]
            bad, good = inside(self.ev[~self.ev["trusted"]]), inside(self.ev[self.ev["trusted"]])
            if len(bad):
                ax.scatter(_merc_x(bad.longitude), _merc_y(bad.latitude), s=marker, facecolors="none",
                           edgecolors="white", linewidths=0.9, zorder=3)
            if len(good):
                ax.scatter(_merc_x(good.longitude), _merc_y(good.latitude), s=marker, c="#fde047",
                           edgecolors="black", linewidths=0.5, zorder=4)
            for _, h in self.H.iterrows():
                if not (lon_min <= h.lon <= lon_max and lat_min <= h.lat <= lat_max):
                    continue
                cx, cy = float(_merc_x(h.lon)), float(_merc_y(h.lat))
                ax.add_patch(Circle((cx, cy), h.radius_m * kx, facecolor="#ff5a1f", alpha=0.22,
                                    edgecolor="none", zorder=5))
                ax.add_patch(Circle((cx, cy), h.radius_m * kx, fill=False, edgecolor="#ff5a1f",
                                    linewidth=1.8, zorder=6))
                ax.annotate(str(int(h["rank"])), (cx, cy), xytext=label_offset, textcoords="offset points",
                            ha="center", va="center", fontsize=11, fontweight="bold", color="#7c2d12", zorder=8,
                            bbox=dict(boxstyle="circle,pad=0.25", fc="white", ec="#ff5a1f", lw=1.5),
                            arrowprops=dict(arrowstyle="-", color="white", lw=1.2, shrinkA=0, shrinkB=0))
            ax.set_xlim(x0, x1)
            ax.set_ylim(y0, y1)
            ax.set_aspect("equal")
            ax.set_xticks([])
            ax.set_yticks([])
            width_km = (x1 - x0) / kx / 1000.0
            km = _nice_km(width_km)
            sx, sy = x0 + 0.03 * (x1 - x0), y0 + 0.045 * (y1 - y0)
            L_m = km * 1000 * kx
            ax.plot([sx, sx + L_m], [sy, sy], color="black", lw=6, solid_capstyle="butt", zorder=9)
            ax.plot([sx, sx + L_m], [sy, sy], color="white", lw=3.5, solid_capstyle="butt", zorder=10)
            ax.text(sx + L_m / 2, sy + 0.012 * (y1 - y0), f"{km:g} km", color="white", ha="center",
                    va="bottom", fontsize=9, fontweight="bold", zorder=10,
                    bbox=dict(fc="black", ec="none", alpha=0.45, pad=1.5))
            handles = [
                Line2D([], [], marker="o", ls="", mfc="#fde047", mec="black", label="crash (reliable location)"),
                Line2D([], [], marker="o", ls="", mfc="none", mec="white", label="crash (location needs checking)"),
                Line2D([], [], marker="o", ls="", mfc="#ff5a1f", mec="#ff5a1f", alpha=0.6, ms=11,
                       label="hotspot (true radius)"),
            ]
            ax.legend(handles=handles, loc="upper right", fontsize=8, framealpha=0.85)
            note = imagery_label or ("Imagery: Esri World Imagery" if bm is not None else "No satellite picture (offline)")
            ax.text(0.995, 0.005, note, transform=ax.transAxes, ha="right", va="bottom", color="white",
                    fontsize=6.5, zorder=10, bbox=dict(fc="black", ec="none", alpha=0.4, pad=1))
            ax.set_title(title, fontsize=12, loc="left")
            fig.tight_layout()
            fig.savefig(path, dpi=dpi)
        finally:
            plt.close(fig)

    def save_clean_crop(self, path, lon_min, lat_min, lon_max, lat_max,
                        max_tiles: int = 24):
        """Save a pin-free, high-resolution crop for segmentation.

        Returns ``{"width_m", "height_m", "zoom", "pixels"}`` or ``None`` when
        the tiles are unavailable.  The bounds are square in Mercator metres,
        so the hotspot circle is a true circle in the saved image.
        """
        lat0 = (lat_min + lat_max) / 2
        kx = 1 / math.cos(math.radians(lat0))
        x0, x1 = float(_merc_x(lon_min)), float(_merc_x(lon_max))
        y0, y1 = float(_merc_y(lat_min)), float(_merc_y(lat_max))
        z = _pick_zoom(lon_min, lat_min, lon_max, lat_max, max_tiles, zmax=self.tiles.max_zoom)
        bm = self.tiles.basemap(lon_min, lat_min, lon_max, lat_max, z)
        crop = _crop_basemap(bm, x0, y0, x1, y1)
        if crop is None:
            return None
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        if str(path).lower().endswith((".jpg", ".jpeg")):
            crop.save(path, "JPEG", quality=95, optimize=True)
        else:
            crop.save(path, "PNG", optimize=True)
        return {
            "width_m": (x1 - x0) * math.cos(math.radians(lat0)),
            "height_m": (y1 - y0) * math.cos(math.radians(lat0)),
            "zoom": z,
            "pixels": crop.size,
        }


# --------------------------------------------------------------------------- web helpers
def _make_previews(out_dir: str, H: pd.DataFrame) -> dict:
    """Small JPEG versions so the website stays fast (the full PNGs remain downloadable)."""
    web = os.path.join(out_dir, "web")
    os.makedirs(web, exist_ok=True)
    previews: dict[str, str] = {}

    def shrink(src: str, dst: str, max_w: int, quality: int = 82):
        try:
            with Image.open(src) as im:
                im = im.convert("RGB")
                if im.width > max_w:
                    h = max(1, round(im.height * max_w / im.width))
                    im = im.resize((max_w, h), Image.LANCZOS)
                im.save(dst, "JPEG", quality=quality, optimize=True, progressive=True)
            return True
        except Exception:
            log.exception("Could not create preview for %s", src)
            return False

    main = os.path.join(out_dir, "n1_hotspot_map.png")
    if os.path.exists(main):
        if shrink(main, os.path.join(web, "overview.jpg"), 1800):
            previews["map_preview"] = "web/overview.jpg"
        if shrink(main, os.path.join(web, "thumb.jpg"), 720, 80):
            previews["thumb"] = "web/thumb.jpg"
    zoomed = []
    for _, h in H.iterrows():
        rank = int(h["rank"])
        src = os.path.join(out_dir, f"n1_hotspot_{rank}.png")
        if os.path.exists(src) and shrink(src, os.path.join(web, f"hotspot_{rank}.jpg"), 1400):
            zoomed.append({"rank": rank, "png": f"n1_hotspot_{rank}.png", "web": f"web/hotspot_{rank}.jpg"})
    previews["zoom_web"] = zoomed
    return previews


def _top_counts(series: pd.Series, n: int = 8, split: bool = False) -> list[dict]:
    s = series.dropna().astype(str)
    if split:
        s = s.str.split(r",| and ").explode().str.strip()
    s = s.str.strip()
    s = s[(s != "") & (s.str.lower() != "nan") & (s.str.lower() != "unknown")]
    return [{"name": str(k), "count": int(v)} for k, v in s.value_counts().head(n).items()]


def _json_number(v):
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except Exception:
        pass
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return float(v)
    return v


def _sanitize(rows: list[dict]) -> list[dict]:
    out = []
    for row in rows:
        clean = {}
        for k, v in row.items():
            if isinstance(v, (np.integer,)):
                clean[k] = int(v)
            elif isinstance(v, (np.floating, float)):
                clean[k] = None if pd.isna(v) else float(v)
            elif isinstance(v, (np.bool_,)):
                clean[k] = bool(v)
            elif v is pd.NaT:
                clean[k] = None
            elif v is None:
                clean[k] = None
            else:
                try:
                    if pd.isna(v):
                        clean[k] = None
                        continue
                except Exception:
                    pass
                clean[k] = v if isinstance(v, (str, int, bool, list, dict)) else str(v)
        out.append(clean)
    return out


# --------------------------------------------------------------------------- interactive map
STREETMAP_CURRENT_TILE_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
)


def streetmap_imagery(imagery: dict | None) -> dict:
    """Base-map descriptor embedded in a build's standalone interactive street map.

    A build that resolved a dated Esri Wayback release uses that exact tile URL
    (the same imagery as its close-ups and land-cover segmentation).  A build
    without historical metadata falls back to current Esri World Imagery and
    says so explicitly in the visible badge.
    """
    im = dict(imagery or {})
    kind = str(im.get("kind") or "current").lower()
    release = im.get("release")
    date = im.get("date")
    try:
        max_zoom = int(im.get("max_zoom") or 17)
    except (TypeError, ValueError):
        max_zoom = 17
    year = im.get("year")
    try:
        year = int(year) if year not in (None, "") else None
    except (TypeError, ValueError):
        year = None
    if kind == "historical" and release not in (None, ""):
        label = im.get("label") or (f"{year} imagery" if year else "Dated imagery")
        if date and "Wayback" not in str(label):
            label = f"{label} · Wayback {date}"
        return {
            "kind": "historical",
            "status": im.get("status") or "ok",
            "year": year,
            "release": str(release),
            "date": date,
            "label": str(label),
            "source": im.get("source") or "Esri World Imagery Wayback",
            "tile_url": str(im.get("tile_url") or STREETMAP_CURRENT_TILE_URL),
            "max_zoom": max_zoom,
            "attribution": "Imagery &copy; Esri" + (f" · Wayback {date}" if date else ""),
        }
    return {
        "kind": "current",
        "status": im.get("status") or "current",
        "year": year,
        "release": None,
        "date": None,
        "label": str(im.get("label") or "Current Esri imagery"),
        "source": im.get("source") or "Esri World Imagery",
        "tile_url": STREETMAP_CURRENT_TILE_URL,
        "max_zoom": max_zoom,
        "attribution": "Imagery &copy; Esri",
    }


def hotspot_year_qualified_name(name, year_label) -> str:
    """Return ``Name (Year)`` unless the name already carries that suffix.

    Used for visible hotspot labels in the standalone street map and on the
    per-year page so the same place in different years is unambiguous.
    """
    clean = str(name or "").strip()
    label = str(year_label or "").strip()
    if not clean or not label:
        return clean
    suffix = f" ({label})"
    return clean if clean.endswith(suffix) else clean + suffix


def qualify_streetmap_hotspots(hs: list, year_label) -> list:
    """Return copies of streetmap ``H`` entries with year-qualified names.

    Both the hover tooltip (``title``) and the first popup heading in ``info``
    receive ``(year_label)`` so the year travels with the hotspot name.
    Entries that already end with the label are left untouched.
    """
    label = str(year_label or "").strip()
    if not label or not isinstance(hs, list):
        return hs
    safe_label = _html.escape(label)
    out = []
    for item in hs:
        if not isinstance(item, dict):
            out.append(item)
            continue
        entry = dict(item)
        title = str(entry.get("title") or "").strip()
        if title:
            qualified = hotspot_year_qualified_name(title, safe_label)
            if qualified != title:
                entry["title"] = qualified
                info = str(entry.get("info") or "")
                rank = entry.get("rank")
                old_head = f"<b>#{rank} {title}</b>" if rank not in (None, "") else None
                if old_head and old_head in info:
                    new_head = f"<b>#{rank} {qualified}</b>"
                    entry["info"] = info.replace(old_head, new_head, 1)
                elif info:
                    entry["info"] = re.sub(
                        r"<b>(.*?)</b>",
                        lambda m: "<b>" + hotspot_year_qualified_name(m.group(1), safe_label) + "</b>",
                        info,
                        count=1,
                    )
        out.append(entry)
    return out


def qualify_streetmap_html(html_text: str, year_label) -> str:
    """Return standalone streetmap HTML with year-qualified hotspot names.

    Operates on the generated HTML text without editing the file on disk, so
    existing datasets served by the Flask app show the same year-qualified
    labels as newly built ones. Malformed or unrelated HTML is unchanged.
    """
    label = str(year_label or "").strip()
    if not label or not isinstance(html_text, str):
        return html_text
    marker = "var H="
    pos = html_text.find(marker)
    if pos < 0:
        return html_text
    start = pos + len(marker)
    try:
        hs, end = _json.JSONDecoder().raw_decode(html_text, start)
    except (TypeError, ValueError):
        return html_text
    if not isinstance(hs, list):
        return html_text
    updated = qualify_streetmap_hotspots(hs, label)
    if updated == hs:
        return html_text
    hs_json = _json.dumps(updated).replace("</", "<\\/")
    return html_text[:start] + hs_json + html_text[end:]


def build_streetmap_html(hs: list[dict], pts: list[dict], imagery: dict | None = None,
                         year_label: str | None = None) -> str:
    """Return the standalone Leaflet map HTML using the build's dated imagery."""
    im = streetmap_imagery(imagery)
    if year_label:
        hs = qualify_streetmap_hotspots(hs, year_label)
    hs_json = _json.dumps(hs).replace("</", "<\\/")
    pts_json = _json.dumps(pts).replace("</", "<\\/")
    im_json = _json.dumps(im).replace("</", "<\\/")
    is_hist = im["kind"] == "historical"
    badge_class = "ib is-historical" if is_hist else "ib is-current"
    year_attr = "" if im["year"] is None else str(im["year"])
    release_attr = im.get("release") or ""
    if is_hist:
        badge_note = (
            f"Dated Esri Wayback tiles · release {release_attr}"
            + (f" ({im['date']})" if im.get("date") else "")
            + ". Esri reuses unchanged tiles, so some years or low zoom levels can look identical — zoom in for detail."
        )
    else:
        badge_note = "No dated historical imagery was recorded for this build, so current Esri imagery is shown."
    badge = (
        '<div id="imgBadge" class="' + badge_class + '" role="status"'
        ' data-imagery-status="' + _html.escape(str(im["status"]), quote=True) + '"'
        ' data-imagery-kind="' + _html.escape(im["kind"], quote=True) + '"'
        ' data-imagery-year="' + _html.escape(year_attr, quote=True) + '"'
        ' data-imagery-release="' + _html.escape(release_attr, quote=True) + '"'
        ' data-tile-url="' + _html.escape(im["tile_url"], quote=True) + '">'
        '<span class="ib-k">Base imagery</span>'
        '<strong class="ib-l">' + _html.escape(im["label"]) + '</strong>'
        '<span class="ib-n">' + _html.escape(badge_note) + '</span></div>'
    )
    page = """<!doctype html><html><head><meta charset="utf-8"><title>N1 crash hotspots</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>html,body,#m{height:100%;margin:0}.rk{background:#ff5a1f;color:#fff;border:2px solid #fff;border-radius:50%;
text-align:center;font:700 14px/26px sans-serif;width:26px;height:26px;box-shadow:0 0 4px rgba(0,0,0,.6)}
.lg{background:#fff;padding:8px 10px;font:12px sans-serif;line-height:1.6;border-radius:6px;box-shadow:0 1px 4px rgba(0,0,0,.3)}
.ib{position:absolute;z-index:1000;top:10px;left:56px;max-width:min(320px,calc(100vw - 76px));display:flex;flex-direction:column;gap:1px;
padding:6px 9px 7px;border:1px solid #cfc8b8;border-left:3px solid #146b5e;border-radius:8px;background:rgba(255,253,248,.95);
box-shadow:0 2px 10px rgba(0,0,0,.18);font:11px/1.35 sans-serif;color:#12211e;pointer-events:none}
.ib.is-current{border-left-color:#e2542c}.ib-k{font-size:8px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:#6f7a74}
.ib-l{font-size:11px}.ib-n{font-size:9px;color:#3d4a45}</style></head>
<body><div id="m"></div>__BADGE__<script>
var H=__H__, P=__P__, IM=__IM__;
var m=L.map('m',{preferCanvas:true});
var sat=L.tileLayer(IM.tile_url,{maxNativeZoom:IM.max_zoom,maxZoom:19,attribution:IM.attribution}).addTo(m);
var names=L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Boundaries_and_Places/MapServer/tile/{z}/{y}/{x}',
 {maxNativeZoom:17,maxZoom:19}).addTo(m);
var streets=L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}',
 {maxNativeZoom:17,maxZoom:19,attribution:'Tiles &copy; Esri'});
var gHot=L.layerGroup().addTo(m), gBad=L.layerGroup().addTo(m), gOk=L.layerGroup().addTo(m);
H.forEach(function(h){
 L.circle([h.lat,h.lon],{radius:h.r,color:'#ff5a1f',weight:2.5,fillColor:'#ff5a1f',fillOpacity:0.2}).bindPopup(h.info).addTo(gHot);
 L.marker([h.lat,h.lon],{icon:L.divIcon({className:'',html:'<div class="rk">'+h.rank+'</div>',iconSize:[26,26],iconAnchor:[13,13]})})
  .bindPopup(h.info).bindTooltip(h.title).addTo(gHot);});
var all=[];
P.forEach(function(p){
 var mk=L.circleMarker([p.lat,p.lon],{radius:p.ok?4:3.5,color:p.ok?'#000':'#fff',weight:p.ok?0.8:1.2,
  fillColor:p.ok?'#fde047':'#fff',fillOpacity:p.ok?0.95:0.15}).bindPopup(p.info);
 (p.ok?gOk:gBad).addLayer(mk); all.push([p.lat,p.lon]);});
if(all.length){m.fitBounds(all,{padding:[30,30]});}else{m.setView([23.2,91.2],8);}
var baseName='Satellite · '+(IM.kind==='historical'?(IM.year?IM.year+' imagery':'dated'):'current');
var baseLayers={};baseLayers[baseName]=sat;baseLayers['Streets']=streets;
L.control.layers(baseLayers,{'Place names':names,'Hotspot circles':gHot,'Crashes (reliable)':gOk,'Crashes (needs checking)':gBad},{collapsed:false}).addTo(m);
L.control.scale({imperial:false}).addTo(m);
var lg=L.control({position:'bottomleft'});lg.onAdd=function(){var d=L.DomUtil.create('div','lg');
d.innerHTML='<b>N1 crash hotspots</b> ('+P.length+' crashes)<br><span style="color:#ff5a1f">&#9679;</span> numbered circle = hotspot, true radius<br>'+
'<span style="color:#c9a800">&#9679;</span> crash, reliable location<br><span style="color:#777">&#9675;</span> crash, location needs checking<br>Click any dot for details';return d;};lg.addTo(m);
</script></body></html>"""
    return (page.replace("__H__", hs_json).replace("__P__", pts_json)
                .replace("__IM__", im_json).replace("__BADGE__", badge))


# --------------------------------------------------------------------------- build
def build_hotspots(
    csv_path: str,
    out_dir: str,
    config: BuildConfig | dict | None = None,
    cache_dir: str | None = None,
    road_cache_path: str | None = None,
    progress=None,
    year_label: str | None = None,
) -> dict:
    """Run the full hotspot agent and return a JSON-friendly result summary."""
    started = time.time()
    cfg = config if isinstance(config, BuildConfig) else BuildConfig.from_dict(config)
    os.makedirs(out_dir, exist_ok=True)
    cache_dir = cache_dir or os.path.join(out_dir, "tile_cache")
    report = progress or (lambda pct, msg: None)

    def here(name):
        return os.path.join(out_dir, name)

    # ---------------------------------------------------------------- load
    report(3, "Reading the CSV")
    df = _read_csv(csv_path)
    df.columns = [str(c).strip().lstrip("\ufeff") for c in df.columns]
    n_raw = len(df)
    if n_raw == 0:
        raise BuildError("The CSV has a header but no data rows.")
    df = _canonical_columns(df)

    if "latitude" not in df.columns or "longitude" not in df.columns:
        raise BuildError(
            "The file needs latitude and longitude columns. "
            f"Columns found: {', '.join(str(c) for c in df.columns[:12])}"
            + ("…" if len(df.columns) > 12 else "")
        )
    if "accident_time" not in df.columns:
        alt = next((c for c in ("timestamp", "time", "accident_timestamp") if c in df.columns), None)
        df["accident_time"] = df[alt] if alt else ""
    if "accident_date" not in df.columns:
        alt = next((c for c in ("date", "timestamp") if c in df.columns), None)
        df["accident_date"] = df[alt] if alt else ""
    for text_col in TEXT_COLS:
        if text_col not in df.columns:
            df[text_col] = "Unknown"
    for num_col in ("death_count", "injury_count"):
        if num_col not in df.columns:
            df[num_col] = 0
    if "snap_distance_m" not in df.columns:
        df["snap_distance_m"] = np.nan
    df["latitude"] = pd.to_numeric(df["latitude"], errors="coerce")
    df["longitude"] = pd.to_numeric(df["longitude"], errors="coerce")
    df["snap_distance_m"] = pd.to_numeric(df["snap_distance_m"], errors="coerce")
    n_nocoord = int(df[["latitude", "longitude"]].isna().any(axis=1).sum())
    df = df.dropna(subset=["latitude", "longitude"]).copy()
    if len(df) == 0:
        raise BuildError(
            "No rows have usable latitude/longitude values, so nothing can be mapped. "
            "Check that coordinates are decimal numbers (for example 23.8103, 90.4125)."
        )

    if cfg.snap_to_n1:
        if df["snap_distance_m"].notna().any():
            report(8, "Coordinates were already snapped — keeping them")
        else:
            report(8, "Snapping coordinates to the N1 centreline")
            df = snap_dataframe_to_road(df, road_cache_path or "road_cache_N1.json", progress=report)
            n_nocoord = int(n_raw - len(df))
    if "snap_distance_m" in df.columns:
        df["snap_distance_m"] = pd.to_numeric(df["snap_distance_m"], errors="coerce").fillna(0)
    else:
        df["snap_distance_m"] = 0

    if cfg.only_n1 and "road_name" in df.columns:
        df = df[df["road_name"].astype(str).str.contains(
            "Dhaka-Chittagong|Dhaka-Chattogram|N1", na=False, case=False)].copy()
    n_n1 = len(df)
    if len(df) == 0:
        raise BuildError("No rows remain after the road filter. Try turning off 'Only N1 road'.")

    # ---------------------------------------------------------------- clean
    report(16, "Cleaning dates and duplicate reports")
    df["date"] = parse_date_series(df["accident_date"])
    df["injuries"] = df["injury_count"].map(_parse_injuries)
    df["deaths"] = pd.to_numeric(df["death_count"], errors="coerce").fillna(0).astype(int)
    df["hour"] = df["accident_time"].map(_make_hour_parser(cfg.ignore_placeholder_times))

    df["_ck"] = df["latitude"].round(3).astype(str) + "|" + df["longitude"].round(3).astype(str)
    df["_dk"] = df["date"].dt.strftime("%Y-%m-%d").fillna("NA")
    df["_pk"] = df["village_area"].astype(str).str.lower().str.replace(r"[^a-z]", "", regex=True).str[:18]
    df["_md"] = df["date"].dt.strftime("%m-%d").fillna("NA")
    dup = df.duplicated(["_ck", "_dk"]) | (df.duplicated(["_pk", "_md"]) & (df["_md"] != "NA"))
    if cfg.no_dedupe:
        dup = dup & False
    n_dup = int(dup.sum())
    ev = df[~dup].copy().reset_index(drop=True)

    ev["trusted"] = ev["snap_distance_m"] <= cfg.max_snap_m
    ev["severity"] = ev["deaths"] * cfg.death_weight + ev["injuries"]

    # ---------------------------------------------------------------- cluster
    report(27, "Finding crash hotspots")
    trusted_df = ev[ev["trusted"]]
    method = cfg.method
    labels_db = None
    if method in ("auto", "dbscan"):
        labels_db = _cluster_dbscan(trusted_df, cfg)
        biggest = int(np.bincount(labels_db[labels_db >= 0]).max()) if (labels_db >= 0).any() else 0
        share = biggest / max(len(trusted_df), 1)
        if method == "auto":
            span_km = 0.0
            if (labels_db >= 0).any():
                big = trusted_df[labels_db == np.bincount(labels_db[labels_db >= 0]).argmax()]
                span_km = max(big.latitude.max() - big.latitude.min(),
                              big.longitude.max() - big.longitude.min()) * 111.0
            if (share > 0.30 and biggest >= 20) or span_km > 6:
                method = "windows"
                log.info("dense data (%.0f%% in one cluster, %.0f km); using windows", share * 100, span_km)
            else:
                method = "dbscan"
    labels = labels_db if method == "dbscan" else _cluster_windows(trusted_df, cfg.window_km, cfg.min_events, 50)
    ev["hotspot"] = -1
    ev.loc[trusted_df.index, "hotspot"] = labels

    def summarize(g, cid):
        known = g.hour.notna()
        night = ((g.hour >= 18) | (g.hour < 6))[known].mean() if known.any() else float("nan")
        return dict(
            hotspot=int(cid),
            lat=round(float(g.latitude.mean()), 6),
            lon=round(float(g.longitude.mean()), 6),
            crashes=int(len(g)),
            deaths=int(g.deaths.sum()),
            injuries=int(g.injuries.sum()),
            severity=int(g.severity.sum()),
            district=_mode_text(g.district),
            police_station=_mode_text(g.police_station),
            main_place=_mode_text(g.village_area, "Unnamed location"),
            night_share=round(float(night), 2) if not math.isnan(night) else None,
            top_vehicle=_mode_vehicle(g.vehicle_type),
        )

    report(34, "Ranking hotspots by severity")
    rows = [summarize(g, c) for c, g in ev[ev["hotspot"] >= 0].groupby("hotspot")]
    H = pd.DataFrame(rows)
    if len(H):
        H = H.sort_values(["severity", "crashes"], ascending=False).reset_index(drop=True)
        H.insert(0, "rank", H.index + 1)
    else:
        H = pd.DataFrame(columns=["rank", "hotspot", "lat", "lon", "crashes", "deaths", "injuries",
                                  "severity", "district", "police_station", "main_place",
                                  "night_share", "top_vehicle"])
    n_found = len(H)
    H = H.head(cfg.top).copy()

    if len(H):
        smin, smax = H["severity"].min(), H["severity"].max()
        if smax > smin:
            H["radius_m"] = (cfg.min_radius + (cfg.max_radius - cfg.min_radius)
                             * (H["severity"] - smin) / (smax - smin)).round().astype(int)
        else:
            H["radius_m"] = int(round((cfg.min_radius + cfg.max_radius) / 2))
    else:
        H["radius_m"] = pd.Series(dtype=int)
    rank_of = dict(zip(H["hotspot"], H["rank"]))
    ev["hotspot_rank"] = ev["hotspot"].map(rank_of)

    # ---------------------------------------------------------------- hold-out
    hold = None
    dd = ev[ev["trusted"] & ev["date"].notna()].sort_values("date")
    if len(dd) >= 10:
        cut = dd["date"].quantile(0.6)
        train, test = dd[dd["date"] <= cut], dd[dd["date"] > cut]
        if method == "dbscan":
            lab = _cluster_dbscan(train, cfg)
            reach = cfg.eps_km
        else:
            lab = _cluster_windows(train, cfg.window_km, cfg.min_events, cfg.top)
            reach = cfg.window_km
        tr = train.assign(c=lab)
        cent = tr[tr.c >= 0].groupby("c")[["latitude", "longitude"]].mean().values
        if len(cent) and len(test):
            dist = haversine_distances(
                np.radians(test[["latitude", "longitude"]].values), np.radians(cent)) * R
            hit = dist.min(axis=1) <= reach
            hold = {
                "hit": int(hit.sum()),
                "tested": int(len(test)),
                "hotspots": int(len(cent)),
                "cut_date": str(cut.date()),
                "share": round(float(hit.mean()), 3),
                "reach_km": float(reach),
            }

    # ---------------------------------------------------------------- save tables
    report(40, "Writing ranked tables")
    H.to_csv(here("n1_hotspots_ranked.csv"), index=False)
    ev_out = ev.drop(columns=[c for c in ev.columns if c.startswith("_")])
    ev_out.to_csv(here("n1_events_clean.csv"), index=False)

    hotspots = _sanitize(H.to_dict(orient="records"))

    # ---------------------------------------------------------------- imagery year
    # A single-year file is drawn on that year's satellite imagery.  Wayback
    # coverage is verified around every hotspot before it is accepted; if a
    # release is incomplete the build records the fallback to current imagery.
    years = sorted({int(y) for y in df["date"].dropna().dt.year.unique()})
    imagery_year = cfg.imagery_year
    if imagery_year is None and len(years) == 1:
        imagery_year = years[0]
    cfg.imagery_year = imagery_year
    if cfg.no_tiles:
        imagery = {
            "requested_year": imagery_year,
            "year": imagery_year,
            "kind": "off",
            "status": "off",
            "source": None,
            "release": None,
            "date": None,
            "label": "No satellite imagery",
            "tile_url": cfg.tile_url,
            "cache_key": "current",
            "max_zoom": 17,
            "resolution_m": None,
            "note": "Satellite imagery was switched off for this build.",
            "tiles_checked": 0,
            "tiles_missing": 0,
        }
    else:
        imagery = choose_imagery(imagery_year, hotspots, cache_dir, progress=report,
                                 check_closeups=not cfg.no_zoom_pngs)
        if imagery.get("note"):
            log.info("Imagery: %s", imagery["note"])

    # ---------------------------------------------------------------- analytics
    monthly = []
    dated = ev.dropna(subset=["date"])
    if len(dated):
        period = dated["date"].dt.to_period("M")
        grouped = dated.assign(_period=period).groupby("_period").agg(
            crashes=("date", "size"), deaths=("deaths", "sum"), injuries=("injuries", "sum"))
        full = pd.period_range(period.min(), period.max(), freq="M")
        grouped = grouped.reindex(full, fill_value=0)
        monthly = [{"month": str(ix), "crashes": int(row.crashes), "deaths": int(row.deaths),
                    "injuries": int(row.injuries)} for ix, row in grouped.iterrows()]
    yearly = []
    if len(dated):
        yg = dated.assign(_year=dated["date"].dt.year).groupby("_year").agg(
            crashes=("date", "size"), deaths=("deaths", "sum"), injuries=("injuries", "sum"))
        yearly = [{"year": int(y), "crashes": int(r.crashes), "deaths": int(r.deaths),
                   "injuries": int(r.injuries)} for y, r in yg.iterrows()]
    hour_counts = ev["hour"].dropna().astype(int).value_counts()
    hourly = [{"hour": h, "crashes": int(hour_counts.get(h, 0))} for h in range(24)]
    unknown_hour = int(ev["hour"].isna().sum())

    analytics = {
        "monthly": monthly,
        "yearly": yearly,
        "hourly": hourly,
        "unknown_hour": unknown_hour,
        "top_vehicles": _top_counts(ev["vehicle_type"], 8, split=True),
        "top_accident_types": _top_counts(ev["accident_type"], 8),
        "top_districts": _top_counts(ev["district"], 8),
    }

    totals = {
        "crashes": int(len(ev)),
        "deaths": int(ev["deaths"].sum()),
        "injuries": int(ev["injuries"].sum()),
        "severity": int(ev["severity"].sum()),
    }
    night_known = ev["hour"].notna()
    night_share = (float(((ev.loc[night_known, "hour"] >= 18) | (ev.loc[night_known, "hour"] < 6)).mean())
                   if night_known.any() else None)

    # ---------------------------------------------------------------- satellite PNGs
    report(46, "Drawing the satellite overview map")
    tiles = _Tiles(
        cache_dir, not cfg.no_tiles, imagery["tile_url"],
        cache_key=imagery.get("cache_key") or "current",
        max_zoom=imagery.get("max_zoom") or 17,
    )
    renderer = _Renderer(ev, H, tiles)
    imagery_note = ("No satellite picture (offline)" if cfg.no_tiles
                    else f"Imagery: {imagery.get('label') or 'Esri World Imagery'}")
    if len(ev):
        pad_lat = max((ev.latitude.max() - ev.latitude.min()) * 0.06, 0.02)
        pad_lon = max((ev.longitude.max() - ev.longitude.min()) * 0.06, 0.02)
        renderer.render(
            here("n1_hotspot_map.png"),
            ev.longitude.min() - pad_lon, ev.latitude.min() - pad_lat,
            ev.longitude.max() + pad_lon, ev.latitude.max() + pad_lat,
            f"N1 crashes: {len(ev)} points, top {len(H)} hotspots",
            max_side=10, marker=9, label_offset=(15, 15),
            imagery_label=imagery_note,
        )

    closeups: list[dict] = []
    if not cfg.no_zoom_pngs:
        total = max(len(H), 1)
        for i, (_, h) in enumerate(H.iterrows()):
            report(50 + 30 * i / total, f"Drawing hotspot close-up {i + 1} of {len(H)}")
            half = max(2000.0, 2.5 * h.radius_m)
            dlat = half / 110540.0
            dlon = half / (111320.0 * math.cos(math.radians(h.lat)))
            rank = int(h["rank"])
            title = (f"Hotspot #{rank}: {str(h.main_place)[:50]}   |   {int(h.crashes)} crashes, "
                     f"{int(h.deaths)} deaths, {int(h.injuries)} injured   |   circle radius {int(h.radius_m)} m")
            renderer.render(
                here(f"n1_hotspot_{rank}.png"),
                h.lon - dlon, h.lat - dlat, h.lon + dlon, h.lat + dlat,
                title, max_side=20, marker=55, label_offset=(22, 22),
                imagery_label=imagery_note, dpi=160,
            )
            if not cfg.segment_closeups:
                continue
            # A tight, pin-free crop around the true radius is what the model
            # sees.  At z17 the circle gets roughly four times more pixels than
            # the old whole-close-up crop, and only the circle is measured.
            seg_half = max(300.0, 1.25 * float(h.radius_m))
            sdlat = seg_half / 110540.0
            sdlon = seg_half / (111320.0 * math.cos(math.radians(h.lat)))
            clean_name = f"n1_hotspot_{rank}_segment_source.jpg"
            crop_info = renderer.save_clean_crop(
                here(clean_name),
                h.lon - sdlon, h.lat - sdlat, h.lon + sdlon, h.lat + sdlat,
                max_tiles=24,
            )
            if crop_info:
                closeups.append({
                    "rank": rank,
                    "hotspot": h.main_place,
                    "main_place": h.main_place,
                    "district": h.district,
                    "crashes": int(h.crashes),
                    "deaths": int(h.deaths),
                    "injuries": int(h.injuries),
                    "lat": float(h.lat),
                    "lon": float(h.lon),
                    "radius_m": int(h.radius_m),
                    "clean_path": here(clean_name),
                    "width_m": float(crop_info["width_m"]),
                    "height_m": float(crop_info["height_m"]),
                    "zoom": crop_info["zoom"],
                    "imagery": {
                        key: imagery.get(key) for key in
                        ("year", "kind", "source", "release", "date", "label")
                    },
                })

    # ---------------------------------------------------------------- interactive HTML
    report(84, "Building the interactive street map")
    def fmt_night(v):
        return "unknown" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{int(round(v * 100))}%"

    hs = []
    for h in hotspots:
        hs.append(dict(
            rank=h["rank"], lat=h["lat"], lon=h["lon"], r=h["radius_m"],
            title=_html.escape(str(h["main_place"])),
            info=(f"<b>#{h['rank']} {_html.escape(str(h['main_place']))}</b><br>"
                  f"{_html.escape(str(h['district']))} / {_html.escape(str(h['police_station']))}<br>"
                  f"{h['crashes']} crashes, {h['deaths']} deaths, {h['injuries']} injured"
                  f"<br>At night: {fmt_night(h['night_share'])}<br>Circle radius: {h['radius_m']} m<br>"
                  f"<a target='_blank' href='https://www.google.com/maps?q={h['lat']},{h['lon']}'>Open in Google Maps</a>"),
        ))
    pts = []
    for _, r in ev.iterrows():
        hr = "" if pd.isna(r.hotspot_rank) else f" | hotspot #{int(r.hotspot_rank)}"
        pts.append(dict(
            lat=round(float(r.latitude), 6), lon=round(float(r.longitude), 6), ok=bool(r.trusted),
            info=_html.escape(f"{r.village_area} | {r.deaths} dead, {r.injuries} injured | {r.accident_date}{hr}"),
        ))

    page = build_streetmap_html(hs, pts, imagery, year_label=year_label)
    with open(here("n1_hotspot_streetmap.html"), "w", encoding="utf-8") as f:
        f.write(page)

    # ---------------------------------------------------------------- KML
    report(89, "Writing the KML layer")

    def circle_coords(lat, lon, r_m, n=72):
        coords = []
        for i in range(n + 1):
            th = 2 * math.pi * i / n
            dlat = r_m * math.sin(th) / 110540.0
            dlon = r_m * math.cos(th) / (111320.0 * math.cos(math.radians(lat)))
            coords.append(f"{lon + dlon:.6f},{lat + dlat:.6f},0")
        return " ".join(coords)

    def cdata(s):
        return "<![CDATA[" + str(s).replace("]]>", "]] >") + "]]>"

    def point_placemark(r, style):
        place = _html.escape(str(r.village_area)[:45])
        date = _html.escape(str(r.accident_date))
        hr = "" if pd.isna(r.hotspot_rank) else f"<br>Hotspot #{int(r.hotspot_rank)}"
        src = ""
        su = str(r.get("source_url", "")) if "source_url" in ev.columns else ""
        if su.startswith("http"):
            src = f"<br><a href='{_html.escape(su, quote=True)}'>Source article</a>"
        desc = (f"{_html.escape(str(r.village_area))}<br>{date}<br>{int(r.deaths)} dead, {int(r.injuries)} injured<br>"
                f"{_html.escape(str(r.accident_type))}<br>{_html.escape(str(r.vehicle_type))}<br>"
                f"Moved {int(r.snap_distance_m) if pd.notna(r.snap_distance_m) else '?'} m when snapped to the road{hr}{src}")
        return (f"<Placemark><name>{place} ({date})</name><description>{cdata(desc)}</description>"
                f"<styleUrl>#{style}</styleUrl><Point><coordinates>{r.longitude:.6f},{r.latitude:.6f},0"
                f"</coordinates></Point></Placemark>")

    icon = "http://maps.google.com/mapfiles/kml/shapes/placemark_circle.png"
    kml = ['<?xml version="1.0" encoding="UTF-8"?><kml xmlns="http://www.opengis.net/kml/2.2">'
           '<Document><name>N1 crash hotspots</name>',
           '<Style id="hotCircle"><LineStyle><color>ff1f5aff</color><width>3</width></LineStyle>'
           '<PolyStyle><color>551f5aff</color></PolyStyle></Style>',
           '<Style id="hotCentre"><IconStyle><color>ff1f5aff</color><scale>1.2</scale><Icon>'
           '<href>http://maps.google.com/mapfiles/kml/shapes/target.png</href></Icon></IconStyle></Style>',
           f'<Style id="crashOk"><IconStyle><color>ff47e0fd</color><scale>0.45</scale><Icon><href>{icon}</href>'
           '</Icon></IconStyle><LabelStyle><scale>0</scale></LabelStyle></Style>',
           f'<Style id="crashCheck"><IconStyle><color>ffcfcfcf</color><scale>0.4</scale><Icon><href>{icon}</href>'
           '</Icon></IconStyle><LabelStyle><scale>0</scale></LabelStyle></Style>']
    kml.append("<Folder><name>Hotspot circles</name>")
    for h in hotspots:
        desc = (f"{_html.escape(str(h['district']))} / {_html.escape(str(h['police_station']))}<br>"
                f"{h['crashes']} crashes, {h['deaths']} deaths, {h['injuries']} injured<br>"
                f"Circle radius {h['radius_m']} m")
        kml.append(f"<Placemark><name>#{h['rank']} {_html.escape(str(h['main_place']))}</name>"
                   f"<description>{cdata(desc)}</description><styleUrl>#hotCircle</styleUrl>"
                   f"<Polygon><tessellate>1</tessellate><outerBoundaryIs><LinearRing><coordinates>"
                   f"{circle_coords(h['lat'], h['lon'], h['radius_m'])}</coordinates></LinearRing>"
                   f"</outerBoundaryIs></Polygon></Placemark>")
    kml.append("</Folder><Folder><name>Hotspot centres</name>")
    for h in hotspots:
        desc = (f"{_html.escape(str(h['district']))} / {_html.escape(str(h['police_station']))}<br>"
                f"{h['crashes']} crashes, {h['deaths']} deaths, {h['injuries']} injured<br>"
                f"Circle radius {h['radius_m']} m")
        kml.append(f"<Placemark><name>#{h['rank']} {_html.escape(str(h['main_place']))}</name>"
                   f"<description>{cdata(desc)}</description><styleUrl>#hotCentre</styleUrl>"
                   f"<Point><coordinates>{h['lon']:.6f},{h['lat']:.6f},0</coordinates></Point></Placemark>")
    kml.append("</Folder>")
    chunk = 2000
    for label, mask, style in (("Crashes (reliable location)", ev["trusted"], "crashOk"),
                               ("Crashes (location needs checking)", ~ev["trusted"], "crashCheck")):
        sub = ev[mask]
        parts = max(1, math.ceil(len(sub) / chunk))
        for i in range(parts):
            piece = sub.iloc[i * chunk:(i + 1) * chunk]
            suffix = f" part {i + 1} of {parts}" if parts > 1 else ""
            kml.append(f"<Folder><name>{label}{suffix}</name>")
            kml.extend(point_placemark(r, style) for _, r in piece.iterrows())
            kml.append("</Folder>")
    kml.append("</Document></kml>")
    with open(here("n1_hotspots.kml"), "w", encoding="utf-8") as f:
        f.write("".join(kml))

    # ---------------------------------------------------------------- web previews
    report(94, "Preparing web previews")
    previews = _make_previews(out_dir, H)

    # ------------------------------------------------------ land-cover segmentation
    segmentation = {"status": "off", "error": None, "rows": []}
    if cfg.segment_closeups:
        if cfg.no_tiles:
            segmentation = {
                "status": "no_satellite",
                "error": "Land-cover segmentation needs the satellite basemap. This build used a plain background.",
                "rows": [],
            }
        elif cfg.no_zoom_pngs:
            segmentation = {
                "status": "no_closeups",
                "error": "Close-up PNGs were switched off, so there was nothing to segment.",
                "rows": [],
            }
        elif not closeups:
            segmentation = {
                "status": "no_satellite",
                "error": "No clean satellite crop could be downloaded for these hotspots.",
                "rows": [],
            }
        else:
            report(95, "Running satellite land-cover segmentation")
            try:
                from satellite_segmentation import segment_closeups
                segmentation = segment_closeups(closeups, out_dir, progress=report)
            except Exception as exc:
                log.exception("Satellite segmentation could not run")
                segmentation = {
                    "status": "unavailable",
                    "error": f"Satellite segmentation could not run: {exc}",
                    "rows": [],
                }
        if segmentation.get("status") in ("ok", "partial"):
            by_rank = {int(row["rank"]): row for row in segmentation.get("rows", [])}
            for h in hotspots:
                h["landcover"] = by_rank.get(int(h["rank"]))

    outputs = {
        "map_png": "n1_hotspot_map.png",
        "streetmap_html": "n1_hotspot_streetmap.html",
        "kml": "n1_hotspots.kml",
        "ranked_csv": "n1_hotspots_ranked.csv",
        "events_csv": "n1_events_clean.csv",
        "map_preview": previews.get("map_preview"),
        "thumb": previews.get("thumb"),
        "zoom_pngs": previews.get("zoom_web", []),
        "segmentation": segmentation,
    }

    summary = {
        "rows_in_file": int(n_raw),
        "missing_coordinate_rows": int(n_nocoord),
        "filtered_by_road": int((n_raw - n_nocoord) - n_n1),
        "duplicates_merged": int(n_dup),
        "crashes_used": int(len(ev)),
        "reliable": int(ev["trusted"].sum()),
        "needs_check": int((~ev["trusted"]).sum()),
        "hotspots_found": int(n_found),
        "hotspots_shown": int(len(H)),
        "method": method,
        "method_requested": cfg.method,
        "night_share": round(night_share, 2) if night_share is not None else None,
        "holdout": hold,
        "years": years,
        "tiles_used": tiles.ok > 0,
        "duration_sec": round(time.time() - started, 1),
    }

    result = {
        "summary": summary,
        "metrics": {**totals, "hotspots": int(n_found), "shown": int(len(H))},
        "config": cfg.to_dict(),
        "hotspots": hotspots,
        "imagery": imagery,
        "analytics": analytics,
        "outputs": outputs,
        "generated_at": pd.Timestamp.utcnow().isoformat(),
    }
    report(100, "Build complete")
    return result
