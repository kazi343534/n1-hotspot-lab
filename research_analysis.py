"""Research analysis for N1 Hotspot Lab.

Four optional research modules are computed from the existing clean event tables
and hotspot builds.  Nothing here changes stored datasets: the original fields,
JSON store and CSVs are read-only inputs.

    Feature 1  Accident-type classification analysis
    Feature 2  Hotspot vs non-hotspot comparison along N1
    Feature 3  Year-by-year hotspot change and ranking
    Feature 4  Accident type and road-infrastructure proximity

All spatial work uses latitude/longitude with one fixed rule per module.
Unreliable geocodes (``trusted == False``) are excluded from spatial
aggregations and counted separately.  Missing years and unavailable inputs are
reported explicitly; nothing is interpolated or invented.
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

try:  # optional: exploratory group tests
    from scipy import stats as _scipy_stats
except Exception:  # pragma: no cover
    _scipy_stats = None

try:  # optional: fast nearest-neighbour lookups
    from scipy.spatial import cKDTree as _cKDTree
except Exception:  # pragma: no cover
    _cKDTree = None

BASE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("N1_DATA_DIR") or (BASE / "data")).expanduser().resolve()
ROAD_CACHE = BASE / "road_cache_N1.json"
EARTH_RADIUS_KM = 6371.0088

PERIOD_START = 2015
PERIOD_END = 2026
YEARS = list(range(PERIOD_START, PERIOD_END + 1))

# Current Esri World Imagery tile URL (same template as historical_imagery.py).
# Built years use the dated Wayback tile URL stored in that dataset's build.json;
# missing years and the all-built-years view use this current base map.
CURRENT_IMAGERY_TILE_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
)

# --------------------------------------------------------------------------- rules
SITE_MATCH_KM = 1.0              # hotspot rows within 1 km are the same site
SITE_AREA_RADIUS_KM = 1.0        # fixed 1 km catchment for site area crash counts
LEGACY_SITE_MAX_YEAR = 2019      # years used to number the fixed control snapshot's S01–S22 sites
CATCHMENTS_M = (250, 500, 1000)  # location-level road/infrastructure catchments
PRIMARY_CATCHMENT_M = 500
THRESHOLDS_M = (100, 250, 500, 1000)
PRIMARY_THRESHOLD_M = 500
DECLINE_RATIO = 0.8              # latest hotspot crashes < 80% of peak -> declining

# Highway sections by latitude (documented, fixed bands)
LAT_NORTH = 23.25                # Dhaka - Cumilla
LAT_CENTRAL = 22.90              # Cumilla south - Feni
SECTION_DEFS = [
    {"key": "north", "label": "North (≥23.25°N)", "short": "North",
     "range": "lat ≥ 23.25"},
    {"key": "central", "label": "Central (22.90–23.25°N)", "short": "Central",
     "range": "22.90 ≤ lat < 23.25"},
    {"key": "south", "label": "South (<22.90°N)", "short": "South",
     "range": "lat < 22.90"},
]
SECTION_LABELS = {s["key"]: s["label"] for s in SECTION_DEFS}
SECTION_ORDER = [s["key"] for s in SECTION_DEFS]

# Built-environment proxy for urban / rural setting (OSM mapped points of interest).
URBAN_POI_500_THRESHOLD = 3
POI_TYPES = ("school", "market", "bus_stop", "fuel_station", "commercial_area")
SETTING_LABELS = {"urban": "Urban (OSM proxy)", "rural": "Rural (OSM proxy)"}

INFRA_TYPES = [
    {"key": "flyover", "label": "Flyovers / overpasses", "short": "Flyover",
     "coverage": "Mapped bridge ways on major roads named flyover/overpass or link roads; OSM coverage is partial."},
    {"key": "foot_overbridge", "label": "Foot overbridges", "short": "Foot overbridge",
     "coverage": "Mapped footway/pedestrian/steps bridges; OSM coverage is partial."},
    {"key": "uturn", "label": "U-turns / turning loops", "short": "U-turn",
     "coverage": "Tagged turning_loop/turning_circle elements plus N1 median U-turns mapped as paired one-way *_link crossovers between the opposing N1 carriageways (20-120 m links, merged per site); unmapped U-turns and lone unnamed crossover links are not counted."},
    {"key": "bridge", "label": "Road bridges", "short": "Bridge",
     "coverage": "Mapped bridge ways on major roads; OSM coverage is partial."},
    {"key": "toll_plaza", "label": "Toll plazas / gantries", "short": "Toll plaza",
     "coverage": "Mapped toll_booth nodes/ways and toll_gantry; OSM coverage is partial."},
    {"key": "intersection", "label": "Junctions / intersections", "short": "Junction",
     "coverage": "Mapped traffic signals, roundabouts, motorway junctions and junction=yes; minor at-grade junctions are under-mapped."},
    {"key": "railway_crossing", "label": "Railway level crossings", "short": "Railway crossing",
     "coverage": "Mapped railway=level_crossing nodes restricted to crossings where an N1 highway way and a railway way share the level-crossing node (dual-carriageway crossings within 100 m merged); side-road crossings are excluded."},
    {"key": "bus_stop", "label": "Bus stops", "short": "Bus stop",
     "coverage": "Mapped highway=bus_stop features; OSM coverage is partial."},
    {"key": "market", "label": "Markets / bazaars", "short": "Market",
     "coverage": "Mapped amenity=marketplace features; many roadside bazaars are not mapped as marketplaces."},
    {"key": "school", "label": "Schools / colleges", "short": "School",
     "coverage": "Mapped amenity=school/college/university/kindergarten; OSM coverage is partial."},
    {"key": "fuel_station", "label": "Fuel stations", "short": "Fuel station",
     "coverage": "Mapped amenity=fuel features; OSM coverage is partial."},
    {"key": "commercial_area", "label": "Commercial areas", "short": "Commercial area",
     "coverage": "Low coverage: only landuse=commercial/retail polygons; roadside shops are rarely mapped as polygons."},
]
INFRA_KEYS = [t["key"] for t in INFRA_TYPES]
INFRA_BY_KEY = {t["key"]: t for t in INFRA_TYPES}
# Year-specific OSM infrastructure snapshots.  Any period year may carry a
# dated snapshot at data/research/infrastructure_osm_<year>.json (e.g.
# infrastructure_osm_2015.json for the 2015 Geofabrik extract); year 2026
# keeps the existing base snapshot file (infrastructure_osm.json).  Years
# with no dated snapshot file explicitly fall back to the current one.
INFRA_BASE_FILE = "infrastructure_osm.json"
INFRA_CURRENT_YEAR = 2026
LOW_COVERAGE_TYPES = {"uturn", "commercial_area", "intersection", "market"}
# Distinct map colours (one per infrastructure type) shared by the API and the
# F4 Leaflet map; kept here so the table/legend/map stay consistent.
INFRA_COLORS = {
    "flyover": "#f4b942",
    "foot_overbridge": "#ff7aa2",
    "uturn": "#c77dff",
    "bridge": "#35c8f5",
    "toll_plaza": "#fff176",
    "intersection": "#ff8c42",
    "railway_crossing": "#ff3ea5",
    "bus_stop": "#2fe0b8",
    "market": "#9be564",
    "school": "#6ea8ff",
    "fuel_station": "#ff5f5f",
    "commercial_area": "#d9a6ff",
}

CATEGORY_DEFS = [
    {"key": "pedestrian", "label": "Pedestrian-related", "color": "#e2542c",
     "description": "A pedestrian was hit or run over (raw value mentions pedestrian, hit pedestrian or run over)."},
    {"key": "head_on", "label": "Head-on", "color": "#146b5e",
     "description": "Head-on collision is the only mechanism cue."},
    {"key": "rear_end", "label": "Rear-end", "color": "#d9a441",
     "description": "Rear-end collision / hit from behind is the only mechanism cue."},
    {"key": "motorcycle", "label": "Motorcycle-related", "color": "#3f6d9e",
     "description": "Motorcycle is named and no conflicting collision geometry cue is present."},
    {"key": "sideswipe", "label": "Sideswipe / overtaking", "color": "#8d5b8c",
     "description": "Sideswipe cue, or overtaking mentioned with no other mechanism cue."},
    {"key": "loss_of_control", "label": "Loss of control / overturning", "color": "#7a8f3a",
     "description": "Loss of control, overturn/rollover, hit median/divider (takes precedence over run-off-road when both are reported)."},
    {"key": "run_off_road", "label": "Run-off-road", "color": "#b4553c",
     "description": "Plunge into ditch/ravine, skid off road or roadside tree, without a loss-of-control cue."},
    {"key": "other", "label": "Other / mixed / unspecified", "color": "#7c8580",
     "description": "Generic collision with no mechanism cue, missing value, or a report naming conflicting mechanisms."},
]
CATEGORY_ORDER = [c["key"] for c in CATEGORY_DEFS]
CATEGORY_BY_KEY = {c["key"]: c for c in CATEGORY_DEFS}
CATEGORY_LABELS = {c["key"]: c["label"] for c in CATEGORY_DEFS}

DISTRICT_ALIASES = {
    "chittagong": "Chattogram",
    "chattogram": "Chattogram",
    "comilla": "Cumilla",
    "cumilla": "Cumilla",
    "dhaka": "Dhaka",
    "munshiganj": "Munshiganj",
    "narayanganj": "Narayanganj",
    "feni": "Feni",
}


def normalize_district(value) -> str:
    """Normalise spelling variants while preserving the raw field elsewhere."""
    text = "" if value is None else str(value).strip()
    if not text or text.lower() in ("nan", "none", "unknown", "—"):
        return "Unspecified"
    key = re.sub(r"\s+district\s*$", "", text, flags=re.I).strip()
    return DISTRICT_ALIASES.get(key.lower(), key)


def section_for_lat(lat) -> str:
    try:
        lat = float(lat)
    except (TypeError, ValueError):
        return "unknown"
    if lat >= LAT_NORTH:
        return "north"
    if lat >= LAT_CENTRAL:
        return "central"
    return "south"


# --------------------------------------------------------------------------- classifier
def _rx(pattern: str):
    return re.compile(pattern, re.I)


_CUE_PATTERNS = [
    ("pedestrian", _rx(r"\bpedestrians?\b|\brun[\s_-]?over\b|\bran over\b")),
    ("head_on", _rx(r"\bhead[\s-]?on\b")),
    ("rear_end", _rx(r"\brear[\s-]?end\b|\bfrom behind\b")),
    ("motorcycle", _rx(r"\bmotor\s?cycles?\b|\bmotorbikes?\b")),
    ("sideswipe", _rx(r"\bside[\s-]?swip\w*")),
    ("loss_of_control", _rx(
        r"\boverturn\w*|\broll[\s-]?overs?\b|\brolled over\b|\blost control\b|\bloss of control\b|"
        r"\bhit (?:the )?(?:road )?(?:median|divider)\b")),
    ("run_off_road", _rx(
        r"\bditch\b|\bplung\w*|\bravine\b|\bskids? off\b|\bskidded off\b|\boff (?:the )?road\b|"
        r"\broadside tree\b|\bhit (?:a )?roadside tree\b")),
]
_OVERTAKING_RX = _rx(r"\bovertak\w*")
_GENERIC_WORDS_RX = _rx(r"\bcollision\b|\bcrash\w*|\baccident\b|\brammed\b|\bcrushed\b|\bhit\b|\bstruck\b")

_CLASSIFY_CACHE: dict[str, dict] = {}
_CLASSIFY_LOCK = threading.RLock()


def _label_list(keys) -> str:
    return ", ".join(CATEGORY_LABELS[k] for k in sorted(keys, key=CATEGORY_ORDER.index))


def classify_accident_type(raw) -> dict:
    """Deterministic rule-based classification of ``accident_type``.

    Returns a dict with the category key/label, a basis (rule / mixed /
    unspecified / empty), the cues found and a short explanation.  The raw
    value is never modified.
    """
    text = "" if raw is None else str(raw).strip()
    cache_key = text.lower()
    with _CLASSIFY_LOCK:
        hit = _CLASSIFY_CACHE.get(cache_key)
    if hit is not None:
        return {**hit, "cues": list(hit.get("cues") or [])}

    norm = re.sub(r"\s+", " ", text.lower()).strip()
    if not norm or norm in ("nan", "none"):
        out = {
            "key": "other", "label": CATEGORY_LABELS["other"], "basis": "empty",
            "cues": [], "reason": "Missing accident type — left in Other / unspecified",
        }
    else:
        flags = {key for key, rx in _CUE_PATTERNS if rx.search(norm)}
        primary = flags & {"pedestrian", "head_on", "rear_end", "motorcycle", "sideswipe"}
        single = flags & {"loss_of_control", "run_off_road"}
        key = None
        basis = "rule"
        reason = ""

        if not flags:
            if _OVERTAKING_RX.search(norm):
                key = "sideswipe"
                flags = {"sideswipe"}
                reason = "Overtaking mentioned with no other mechanism cue"
            else:
                key = "other"
                basis = "unspecified"
                reason = ("Generic collision wording with no mechanism cue"
                          if _GENERIC_WORDS_RX.search(norm) else "No mechanism cue recognised")
        elif "pedestrian" in flags and len(flags) > 1:
            key, basis = "other", "mixed"
            reason = f"Conflicting cues: {_label_list(flags)}"
        elif "motorcycle" in flags and (flags - {"motorcycle"}):
            other_geom = flags & {"head_on", "rear_end", "sideswipe"}
            if other_geom:
                key, basis = "other", "mixed"
                reason = f"Conflicting cues: {_label_list(flags)}"
            else:
                key = "motorcycle"
                extra = flags - {"motorcycle"}
                reason = "Motorcycle named" + (f"; report also mentions {_label_list(extra)}" if extra else "")
        elif len(primary) >= 2:
            key, basis = "other", "mixed"
            reason = f"Conflicting collision cues: {_label_list(primary & flags)}"
        elif primary and single:
            key, basis = "other", "mixed"
            reason = f"Conflicting cues: {_label_list(primary | single)}"
        elif primary:
            key = sorted(primary, key=CATEGORY_ORDER.index)[0]
            reason = f"{CATEGORY_LABELS[key]} cue in raw type"
        elif single:
            key = "loss_of_control" if "loss_of_control" in single else "run_off_road"
            if len(single) == 2:
                reason = "Lost control / overturn and run-off both reported; loss of control takes precedence"
            else:
                reason = f"{CATEGORY_LABELS[key]} cue in raw type"
        else:  # pragma: no cover - flags only contains known keys
            key, basis = "other", "unspecified"
            reason = "No mechanism cue recognised"

        out = {
            "key": key, "label": CATEGORY_LABELS[key], "basis": basis,
            "cues": sorted(flags, key=CATEGORY_ORDER.index),
            "reason": reason or CATEGORY_LABELS.get(key, key),
        }
    with _CLASSIFY_LOCK:
        _CLASSIFY_CACHE[cache_key] = {**out, "cues": list(out["cues"])}
    return {**out, "cues": list(out["cues"])}


def classify_series(series: pd.Series) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Classify a whole raw accident_type column; returns (keys, reasons, basis)."""
    raw = series if series is not None else pd.Series([], dtype=str)
    unique = {str(v) if v is not None and not pd.isna(v) else "" for v in raw.unique()}
    mapping = {v: classify_accident_type(v) for v in unique}
    cleaned = raw.fillna("").astype(str)
    keys = cleaned.map(lambda v: mapping.get(v, classify_accident_type(v))["key"])
    reasons = cleaned.map(lambda v: mapping.get(v, classify_accident_type(v))["reason"])
    basis = cleaned.map(lambda v: mapping.get(v, classify_accident_type(v))["basis"])
    return keys, reasons, basis


STATUS_DEFS = [
    {"key": "persistent", "label": "Persistent", "color": "#e2542c",
     "definition": "Hotspot in the latest available year and in the previous available year; latest hotspot crashes are at least 80% of its peak."},
    {"key": "declining", "label": "Declining", "color": "#d9a441",
     "definition": "Hotspot in the latest available year and in the previous available year; latest hotspot crashes are below 80% of its peak hotspot crashes."},
    {"key": "emerging", "label": "Emerging", "color": "#146b5e",
     "definition": "Hotspot in the latest available year but not in the previous available year (new or returning to the ranked list)."},
    {"key": "disappeared", "label": "Disappeared from top list", "color": "#7c8580",
     "definition": "Was a ranked hotspot in an earlier year but is not in the latest available year's top list. Area crash counts are still shown — leaving the top list is not proof of safety."},
    {"key": "no_data", "label": "No data yet", "color": "#b9b3a6",
     "definition": "No built crash data is available for the latest year of the period."},
]
STATUS_BY_KEY = {s["key"]: s for s in STATUS_DEFS}
STATUS_ORDER = [s["key"] for s in STATUS_DEFS]


# --------------------------------------------------------------------------- cache helpers
_BUNDLE_LOCK = threading.RLock()
_BUNDLE_CACHE: dict[str, tuple[tuple, dict]] = {}
_INFRA_LOCK = threading.RLock()
_INFRA_CACHE: dict[str, tuple[tuple, dict | None]] = {}
_CONTROL_LOCK = threading.RLock()
_CONTROL_CACHE: dict[str, tuple[tuple, dict | None]] = {}
_ROAD_LOCK = threading.RLock()
_ROAD_CACHE: dict[str, tuple[tuple, dict]] = {}


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _stat_sig(path) -> tuple | None:
    try:
        st = os.stat(path)
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return None


def _num(series, default=0.0):
    if series is None:
        return None
    return pd.to_numeric(series, errors="coerce").fillna(default)


def _label_year(label) -> int | None:
    m = re.search(r"(19|20)\d{2}", str(label or ""))
    return int(m.group(0)) if m else None


def _dataset_years_range(meta: dict) -> tuple[int | None, int | None]:
    y0 = meta.get("year_start")
    y1 = meta.get("year_end")
    try:
        y0 = int(y0) if y0 is not None else None
    except (TypeError, ValueError):
        y0 = None
    try:
        y1 = int(y1) if y1 is not None else None
    except (TypeError, ValueError):
        y1 = None
    if y0 is None:
        y0 = _label_year(meta.get("label"))
    if y0 is not None and y1 is None:
        y1 = y0
    if y0 is not None and y1 is not None and y1 < y0:
        y0, y1 = y1, y0
    return y0, y1


def _prepare_events(path: Path, meta: dict) -> pd.DataFrame:
    """Read one dataset's clean event CSV and standardise the research columns."""
    if not path.exists():
        return pd.DataFrame()
    try:
        df = pd.read_csv(path, encoding="utf-8-sig", low_memory=False)
    except Exception:
        return pd.DataFrame()
    if df.empty:
        return pd.DataFrame()
    out = pd.DataFrame(index=df.index)

    def col(name):
        return df[name] if name in df.columns else None

    rid = col("record_id")
    out["record_id"] = (rid.fillna("").astype(str) if rid is not None
                        else pd.Series([f"row_{i + 1}" for i in range(len(df))], index=df.index))
    if rid is not None:
        blank = out["record_id"].str.strip() == ""
        out.loc[blank, "record_id"] = [f"row_{i + 1}" for i in df.index[blank]]

    raw_date = pd.Series("", index=df.index, dtype=object)
    for c in ("accident_date", "date"):
        s = col(c)
        if s is None:
            continue
        s = s.astype(str).str.slice(0, 10).replace({"nan": "", "None": "", "NaT": ""})
        raw_date = raw_date.mask((raw_date == "") & (s != ""), s)
    out["date"] = raw_date
    dt = pd.to_datetime(raw_date, errors="coerce")
    y0, y1 = _dataset_years_range(meta)
    ev_year = pd.to_numeric(dt.dt.year, errors="coerce")
    if y0 is not None:
        ev_year = ev_year.where(ev_year.between(y0, y1), y0).fillna(y0)
    else:
        ev_year = ev_year.fillna(0)
    out["year"] = ev_year.astype(int)

    out["division"] = (col("division").fillna("").astype(str) if col("division") is not None
                       else pd.Series("", index=df.index))
    raw_district = (col("district").fillna("").astype(str) if col("district") is not None
                    else pd.Series("", index=df.index))
    out["district_raw"] = raw_district
    out["district"] = raw_district.map(normalize_district)
    for name in ("subdistrict", "police_station", "village_area", "vehicle_type", "source_url", "geocode_level"):
        s = col(name)
        out[name] = s.fillna("").astype(str) if s is not None else pd.Series("", index=df.index)

    raw_type = (col("accident_type").fillna("").astype(str) if col("accident_type") is not None
                else pd.Series("", index=df.index))
    out["accident_type"] = raw_type
    cats, reasons, bases = classify_series(raw_type)
    out["category"] = cats.values
    out["category_label"] = cats.map(CATEGORY_LABELS).values
    out["category_reason"] = reasons.values
    out["category_basis"] = bases.values

    deaths = col("deaths")
    if deaths is None:
        deaths = col("death_count")
    out["deaths"] = _num(deaths, 0).round().astype(int).values if deaths is not None else 0
    injuries = col("injuries")
    if injuries is None:
        injuries = col("injury_count")
    out["injuries"] = _num(injuries, 0).round().astype(int).values if injuries is not None else 0
    out["severity"] = _num(col("severity"), 0).values
    out["latitude"] = _num(col("latitude"), np.nan).values
    out["longitude"] = _num(col("longitude"), np.nan).values
    out["snap_distance_m"] = _num(col("snap_distance_m"), np.nan).values
    out["hour"] = _num(col("hour"), np.nan).values

    trusted = col("trusted")
    if trusted is not None:
        out["trusted"] = trusted.astype(str).str.strip().str.lower().isin(("true", "1", "yes", "1.0")).values
    else:
        out["trusted"] = True
    rank = _num(col("hotspot_rank"), np.nan)
    out["hotspot_rank"] = rank.values if rank is not None else np.nan
    out["in_hotspot"] = out["hotspot_rank"].notna().values
    out["spatial_ok"] = (out["trusted"]
                         & out["latitude"].between(-90, 90)
                         & out["longitude"].between(-180, 180)).values
    out["dataset_id"] = meta.get("id")
    out["dataset_label"] = meta.get("label")
    return out


_SEG_KEEP = (
    "scope", "analysis_area_m2", "near_m", "model", "imagery_year", "imagery_date",
    "imagery_source", "share_road_pct", "share_building_pct", "share_water_pct",
    "share_tree_pct", "share_grass_pct", "share_bare_land_pct", "share_cropland_pct",
    "share_paved_other_developed_pct", "share_other_background_pct",
)


def _trim_seg_row(row: dict) -> dict:
    out = {}
    for k in _SEG_KEEP:
        if k in row:
            v = row[k]
            if isinstance(v, (float, np.floating)) and (math.isnan(float(v))):
                v = None
            out[k] = v
    for k in ("share_road_pct", "share_building_pct", "share_water_pct", "share_tree_pct",
              "share_grass_pct", "share_bare_land_pct", "share_cropland_pct",
              "share_paved_other_developed_pct", "share_other_background_pct"):
        if k in out and out[k] is not None:
            try:
                out[k] = round(float(out[k]), 2)
            except (TypeError, ValueError):
                out[k] = None
    return out


def _collect_hotspots(datasets: list[dict]) -> list[dict]:
    rows: list[dict] = []
    for ds in datasets:
        build = ds.get("build") or {}
        y0, _y1 = _dataset_years_range(ds)
        year = y0 or 0
        seg_rows = {}
        seg = (build.get("outputs") or {}).get("segmentation") or {}
        for sr in seg.get("rows") or []:
            try:
                seg_rows[int(sr.get("rank"))] = sr
            except (TypeError, ValueError):
                continue
        imagery = build.get("imagery") or {}
        for h in build.get("hotspots") or []:
            try:
                lat, lon = float(h.get("lat")), float(h.get("lon"))
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(lat) and math.isfinite(lon)):
                continue
            try:
                rank = int(float(h.get("rank")))
            except (TypeError, ValueError):
                rank = None
            if rank is None:
                continue
            seg_row = seg_rows.get(rank)
            rows.append({
                "dataset_id": ds.get("id"),
                "dataset_label": ds.get("label"),
                "year": year,
                "rank": rank,
                "lat": lat,
                "lon": lon,
                "radius_m": float(h.get("radius_m") or 0) or None,
                "crashes": int(h.get("crashes") or 0),
                "deaths": int(h.get("deaths") or 0),
                "injuries": int(h.get("injuries") or 0),
                "severity": float(h.get("severity") or 0),
                "district_raw": str(h.get("district") or ""),
                "district": normalize_district(h.get("district")),
                "police_station": str(h.get("police_station") or ""),
                "main_place": str(h.get("main_place") or h.get("hotspot") or "Unnamed location"),
                "night_share": h.get("night_share"),
                "top_vehicle": h.get("top_vehicle"),
                "imagery": {
                    "kind": imagery.get("kind"), "source": imagery.get("source"),
                    "date": imagery.get("date"), "release": imagery.get("release"),
                    "status": imagery.get("status"),
                },
                "seg": _trim_seg_row(seg_row) if seg_row else None,
            })
    return rows


def _dedupe_hotspot_rows(hotspots: list[dict], match_km: float = SITE_MATCH_KM) -> list[dict]:
    """Keep one hotspot row per site and calendar year across overlapping datasets.

    Rows arrive in ready-dataset order, the same order used for event dedupe
    (keep first).  When two uploaded datasets cover the same year (e.g. a
    duplicate rebuild), a row from the later dataset is dropped if an already
    kept row for that year lies within the site-match radius.  Without this,
    the year-skip rule in ``_cluster_hotspots`` would turn a duplicate-year
    upload into phantom duplicate sites and double-counted rankings.
    """
    kept: list[dict] = []
    by_year: dict = defaultdict(list)
    for h in hotspots:
        y = h.get("year")
        if any(haversine_km(h["lat"], h["lon"], k["lat"], k["lon"]) <= match_km
               for k in by_year[y]):
            continue
        by_year[y].append(h)
        kept.append(h)
    return kept


def _cluster_hotspots(hotspots: list[dict], match_km: float = SITE_MATCH_KM) -> list[dict]:
    """Group yearly hotspot rows into unique sites (at most one row per year)."""
    ordered = sorted(
        hotspots,
        key=lambda h: (h["year"] if h["year"] else 9999, h["rank"], h["dataset_id"] or ""),
    )
    clusters: list[dict] = []
    for h in ordered:
        best = None
        best_d = None
        for st in clusters:
            if h["year"] in st["_years"]:
                continue
            d = haversine_km(h["lat"], h["lon"], st["lat"], st["lon"])
            if d <= match_km and (best_d is None or d < best_d):
                best, best_d = st, d
        if best is None:
            best = {"lat": float(h["lat"]), "lon": float(h["lon"]), "members": {},
                    "_years": set(), "_weight": 0.0}
            clusters.append(best)
        w = max(1, int(h["crashes"] or 1))
        total = best["_weight"] + w
        best["lat"] = (best["lat"] * best["_weight"] + float(h["lat"]) * w) / total
        best["lon"] = (best["lon"] * best["_weight"] + float(h["lon"]) * w) / total
        best["_weight"] = total
        best["_years"].add(h["year"])
        prev = best["members"].get(str(h["year"]))
        if prev is None or h["crashes"] > prev["crashes"]:
            best["members"][str(h["year"])] = h

    # Stable site numbering: the fixed research snapshot in control_sites.json
    # was matched against the 2015–2019 cluster set (S01–S22, ordered north to
    # south by their 2015–2019 weighted centroid).  Later datasets (e.g. 2026)
    # can add members to those sites or add brand-new sites; they must not
    # renumber the historical sites or their matched controls would silently
    # point at different places.  Sort historical clusters by their legacy
    # centroid and append newer-only clusters afterwards.
    def _legacy_anchor(st):
        legacy = [m for y, m in st["members"].items() if int(y) <= LEGACY_SITE_MAX_YEAR]
        if not legacy:
            return None
        weights = [max(1, int(m.get("crashes") or 1)) for m in legacy]
        total = float(sum(weights))
        llat = sum(float(m["lat"]) * w for m, w in zip(legacy, weights)) / total
        llon = sum(float(m["lon"]) * w for m, w in zip(legacy, weights)) / total
        return (llat, llon)

    def _sort_key(st):
        anchor = _legacy_anchor(st)
        if anchor is not None:
            return (0, -round(anchor[0], 4), anchor[1])
        return (1, -round(st["lat"], 4), st["lon"])

    clusters.sort(key=_sort_key)
    sites: list[dict] = []
    for idx, st in enumerate(clusters, 1):
        members = dict(sorted(st["members"].items(), key=lambda kv: int(kv[0])))
        years = sorted(int(y) for y in members)
        if not years:
            continue
        latest = members[str(years[-1])]
        first = members[str(years[0])]
        district_counts = Counter(m["district"] for m in members.values())
        district = latest["district"] if latest["district"] != "Unspecified" else district_counts.most_common(1)[0][0]
        ps_counts = Counter(m["police_station"] for m in members.values() if m["police_station"])
        peak_crashes = max(int(m["crashes"]) for m in members.values())
        peak_year = max(years, key=lambda y: (int(members[str(y)]["crashes"]), y))
        # Keep the fixed control snapshot's matching variables (section and
        # urban/rural setting) anchored to the 2015–2019 site location for
        # historical sites.  Later members can nudge the combined centroid by
        # tens of metres (S11 crosses the 3-POI urban threshold), which would
        # otherwise invalidate the 1:1 district + section + setting pairing.
        anchor = _legacy_anchor(st)
        anchor_lat, anchor_lon = anchor if anchor is not None else (st["lat"], st["lon"])
        sec = section_for_lat(anchor_lat)
        sites.append({
            "id": f"S{idx:02d}",
            "lat": round(st["lat"], 6),
            "lon": round(st["lon"], 6),
            "anchor_lat": round(anchor_lat, 6),
            "anchor_lon": round(anchor_lon, 6),
            "name": latest["main_place"] or first["main_place"],
            "district": district,
            "police_station": latest["police_station"] or (ps_counts.most_common(1)[0][0] if ps_counts else ""),
            "section": sec,
            "section_label": SECTION_LABELS.get(sec, sec),
            "first_year": years[0],
            "last_year": years[-1],
            "years_seen": years,
            "years_seen_count": len(years),
            "members": members,
            "peak_hotspot_crashes": peak_crashes,
            "peak_hotspot_year": peak_year,
            "latest_hotspot_crashes": int(latest["crashes"]),
            "latest_hotspot_rank": int(latest["rank"]),
            "all_hotspot_crashes": int(sum(int(m["crashes"]) for m in members.values())),
            "all_hotspot_deaths": int(sum(int(m["deaths"]) for m in members.values())),
            "all_hotspot_injuries": int(sum(int(m["injuries"]) for m in members.values())),
        })
    return sites


def _event_year_maps(frames: list[dict]) -> tuple[list[int], dict[str, list[str]]]:
    """Map calendar years 2015–2026 to the ready datasets that cover them."""
    sources: dict[int, list[str]] = defaultdict(list)
    for meta in frames:
        y0, y1 = _dataset_years_range(meta)
        if y0 is None:
            continue
        if y1 is None:
            y1 = y0
        for y in range(max(PERIOD_START, y0), min(PERIOD_END, y1) + 1):
            sources[y].append(str(meta.get("label") or meta.get("id")))
    available = sorted(y for y in YEARS if y in sources)
    return available, {str(k): v for k, v in sorted(sources.items())}


# --------------------------------------------------------------------------- spatial helpers
def haversine_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
    dphi = p2 - p1
    dlambda = math.radians(float(lon2) - float(lon1))
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2
    return 2.0 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(max(0.0, a))))


def unit_vectors(lats, lons) -> np.ndarray:
    lat = np.radians(np.asarray(lats, dtype=float))
    lon = np.radians(np.asarray(lons, dtype=float))
    cl = np.cos(lat)
    return np.stack([cl * np.cos(lon), cl * np.sin(lon), np.sin(lat)], axis=-1)


def chord_to_km(chord):
    chord = np.asarray(chord, dtype=float)
    return 2.0 * EARTH_RADIUS_KM * np.arcsin(np.clip(chord / 2.0, 0.0, 1.0))


def haversine_matrix_km(lats_a, lons_a, lats_b, lons_b) -> np.ndarray:
    a = unit_vectors(lats_a, lons_a).reshape(-1, 3)
    b = unit_vectors(lats_b, lons_b).reshape(-1, 3)
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)), dtype=float)
    dot = np.clip(a @ b.T, -1.0, 1.0)
    chord = np.sqrt(np.maximum(0.0, 2.0 - 2.0 * dot))
    return chord_to_km(chord)


def _within_chord(km: float) -> float:
    return float(2.0 * math.sin(min(math.pi, max(0.0, float(km) / EARTH_RADIUS_KM)) / 2.0))


def _angle_km(ua: np.ndarray, ub: np.ndarray) -> np.ndarray:
    """Great-circle distance (km) between unit vectors (stable for short arcs)."""
    return chord_to_km(np.linalg.norm(ua - ub, axis=-1))


class _GeometryIndex:
    """Exact radius / nearest queries against point, line and polygon geometry.

    Every feature carries a geometry type (``point``, ``line`` or ``polygon``)
    and a coordinate sequence (``coords``, ``[lat, lon]`` pairs).  Distances
    from a query point to a mapped way are the shortest great-circle distance
    to any segment of the way (and zero when a query lies inside a mapped
    polygon), not the distance to a centroid or arbitrary vertex.

    Candidate features are pre-filtered with a conservative bounding-box lower
    bound and (for nearest queries) an upper bound from a k-d tree of feature
    vertices; candidate distances are then computed exactly on the sphere.
    """

    def __init__(self, features: list[dict]):
        self.features = features
        n_feat = len(features)
        self._n = n_feat
        lat_min = np.full(n_feat, np.inf)
        lat_max = np.full(n_feat, -np.inf)
        lon_min = np.full(n_feat, np.inf)
        lon_max = np.full(n_feat, -np.inf)
        poly_rings: list[list[np.ndarray]] = [[] for _ in range(n_feat)]
        # A feature is either single-part (``coords`` + ``geometry_type``) or
        # multi-part (``parts``: a list of {type, coords} geometries, e.g. the
        # member ways of one deduplicated physical bridge or junction).
        all_seg_a: list[np.ndarray] = []
        all_seg_b: list[np.ndarray] = []
        all_seg_fid: list[np.ndarray] = []
        all_vert_u: list[np.ndarray] = []
        all_vert_fid: list[np.ndarray] = []
        for i, f in enumerate(features):
            parts: list[tuple[str, object]] = []
            raw_parts = f.get("parts")
            if isinstance(raw_parts, list) and raw_parts:
                for p in raw_parts:
                    if not isinstance(p, dict):
                        continue
                    pc = p.get("coords")
                    if not pc:
                        continue
                    pg = str(p.get("type") or p.get("geometry_type") or "line").lower()
                    parts.append((pg, pc))
            if not parts:
                coords = f.get("coords")
                if not coords:
                    coords = [[f["lat"], f["lon"]]]
                parts = [(str(f.get("geometry_type") or "point").lower(), coords)]
            feat_a: list[np.ndarray] = []
            feat_b: list[np.ndarray] = []
            feat_u: list[np.ndarray] = []
            for gtype, coords in parts:
                try:
                    arr = np.asarray(coords, dtype=float).reshape(-1, 2)
                except (TypeError, ValueError):
                    continue
                if len(arr):
                    arr = arr[np.isfinite(arr).all(axis=1)]
                if not len(arr):
                    continue
                lat_min[i] = min(lat_min[i], float(arr[:, 0].min()))
                lat_max[i] = max(lat_max[i], float(arr[:, 0].max()))
                lon_min[i] = min(lon_min[i], float(arr[:, 1].min()))
                lon_max[i] = max(lon_max[i], float(arr[:, 1].max()))
                u = unit_vectors(arr[:, 0], arr[:, 1]).reshape(-1, 3)
                feat_u.append(u)
                if len(arr) == 1:
                    # A single point: degenerate segment.
                    sa, sb = np.array([arr[0]]), np.array([arr[0]])
                else:
                    closed = bool(np.allclose(arr[0], arr[-1], atol=1e-12))
                    polygon = gtype == "polygon" and len(arr) >= 4
                    if polygon:
                        if not closed:
                            arr = np.vstack([arr, arr[0]])
                            u = unit_vectors(arr[:, 0], arr[:, 1]).reshape(-1, 3)
                            feat_u[-1] = u
                        poly_rings[i].append(arr)
                        closed = True
                    sa, sb = arr[:-1], arr[1:]
                    if len(sa) == 0:
                        sa, sb = np.array([arr[0]]), np.array([arr[0]])
                feat_a.append(unit_vectors(sa[:, 0], sa[:, 1]).reshape(-1, 3))
                feat_b.append(unit_vectors(sb[:, 0], sb[:, 1]).reshape(-1, 3))
            if not feat_a:
                # Fallback for a feature without usable geometry: its point.
                lat = float(f.get("lat", 0.0))
                lon = float(f.get("lon", 0.0))
                lat_min[i] = lat_max[i] = lat
                lon_min[i] = lon_max[i] = lon
                u1 = np.array([lat, lon])
                feat_a.append(unit_vectors(u1[:1], u1[1:]).reshape(-1, 3))
                feat_b.append(feat_a[-1])
                feat_u.append(feat_a[-1])
            sa_cat = np.vstack(feat_a)
            sb_cat = np.vstack(feat_b)
            feat_seg_count = len(sa_cat)
            all_seg_a.append(sa_cat)
            all_seg_b.append(sb_cat)
            all_seg_fid.append(np.full(feat_seg_count, i, dtype=np.int64))
            for u in feat_u:
                all_vert_u.append(u)
                all_vert_fid.append(np.full(len(u), i, dtype=np.int64))
        self._lat_min, self._lat_max = lat_min, lat_max
        self._lon_min, self._lon_max = lon_min, lon_max
        self._is_poly = np.array([bool(rings) for rings in poly_rings], dtype=bool)
        self._poly_rings = poly_rings
        if n_feat:
            self._seg_a = np.vstack(all_seg_a)
            self._seg_b = np.vstack(all_seg_b)
            self._seg_fid = np.concatenate(all_seg_fid)
            cross_ab = np.cross(self._seg_a, self._seg_b)
            cross_norm = np.linalg.norm(cross_ab, axis=1)
            dot_ab = np.einsum("ij,ij->i", self._seg_a, self._seg_b)
            self._seg_same = cross_norm < 1e-15
            self._seg_n = np.zeros_like(cross_ab)
            ok = ~self._seg_same
            self._seg_n[ok] = cross_ab[ok] / cross_norm[ok, None]
            self._seg_alpha = np.zeros(len(cross_norm))
            self._seg_alpha[ok] = np.arctan2(cross_norm[ok], dot_ab[ok])
            all_units = np.vstack(all_vert_u)
            all_fid = np.concatenate(all_vert_fid)
            self._vert_tree = _cKDTree(all_units) if _cKDTree is not None else None
            self._vert_units = all_units
            self._vert_fid = all_fid
        else:
            self._seg_a = np.zeros((0, 3))
            self._seg_b = np.zeros((0, 3))
            self._seg_fid = np.zeros(0, dtype=np.int64)
            self._seg_same = np.zeros(0, dtype=bool)
            self._seg_n = np.zeros((0, 3))
            self._seg_alpha = np.zeros(0)
            self._vert_tree = None
            self._vert_units = np.zeros((0, 3))
            self._vert_fid = np.zeros(0, dtype=np.int64)

    def __len__(self):
        return self._n

    def _bbox_lb_km(self, q_lat: float, q_lon: float) -> np.ndarray:
        """Conservative lower bound (km) from a query to each feature bbox."""
        if not self._n:
            return np.zeros(0)
        dlat = np.maximum(0.0, np.maximum(self._lat_min - q_lat, q_lat - self._lat_max))
        dlon = np.maximum(0.0, np.maximum(self._lon_min - q_lon, q_lon - self._lon_max))
        if not (dlat.any() or dlon.any()):
            return np.zeros(self._n)
        max_abs_lat = np.minimum(
            89.0,
            np.maximum(np.abs(q_lat), np.maximum(np.abs(self._lat_min), np.abs(self._lat_max))) + 0.01,
        )
        km_per_lon = 111.32 * np.cos(np.radians(max_abs_lat))
        # 0.99 keeps this safely below the true spherical distance in this region.
        return 0.99 * np.hypot(dlat * 110.57, dlon * km_per_lon)

    def _inside_polygon(self, fi: int, q_lat: float, q_lon: float) -> bool:
        """Even-odd ray casting in a local tangent-plane projection."""
        rings = self._poly_rings[fi]
        if not rings:
            return False
        coslat = math.cos(math.radians(q_lat))
        for ring in rings:
            x = (ring[:, 1] - q_lon) * coslat
            y = ring[:, 0] - q_lat
            inside = False
            xj, yj = x[-1], y[-1]
            for xi, yi in zip(x, y):
                if (yi > 0.0) != (yj > 0.0):
                    x_cross = xi + (xj - xi) * (0.0 - yi) / (yj - yi)
                    if x_cross > 0.0:
                        inside = not inside
                xj, yj = xi, yi
            if inside:
                return True
        return False

    def _seg_distances_km(self, q: np.ndarray, mask: np.ndarray) -> np.ndarray:
        """Exact distance (km) from query unit vector to the selected segments."""
        a = self._seg_a[mask]
        b = self._seg_b[mask]
        same = self._seg_same[mask]
        da = _angle_km(q[None, :], a)
        db = _angle_km(q[None, :], b)
        dist = np.minimum(da, db)
        if (~same).any():
            idx = ~same
            n = self._seg_n[mask][idx]
            alpha = self._seg_alpha[mask][idx]
            ai, bi = a[idx], b[idx]
            qn = n @ q
            q_proj = q[None, :] - qn[:, None] * n
            proj_norm = np.linalg.norm(q_proj, axis=1)
            safe = proj_norm > 1e-12
            if safe.any():
                p = q_proj[safe] / proj_norm[safe, None]
                ns = n[safe]
                beta = np.arctan2(
                    np.einsum("ij,ij->i", np.cross(ai[safe], p), ns),
                    np.einsum("ij,ij->i", ai[safe], p),
                )
                inside = (beta >= 0.0) & (beta <= alpha[safe])
                if inside.any():
                    d_plane = np.arcsin(np.clip(np.abs(qn[safe][inside]), 0.0, 1.0)) * EARTH_RADIUS_KM
                    pos = np.flatnonzero(idx)[safe][inside]
                    dist[pos] = np.minimum(dist[pos], d_plane)
        return dist

    def nearest(self, q_units: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Return (distance_km, feature_index) for each query point."""
        q = np.asarray(q_units, dtype=float).reshape(-1, 3)
        n = len(q)
        if not self._n or not n:
            return np.full(n, np.inf), np.full(n, -1, dtype=int)
        out_d = np.full(n, np.inf)
        out_i = np.full(n, -1, dtype=int)
        for qi in range(n):
            qv = q[qi]
            q_lat = math.degrees(math.asin(max(-1.0, min(1.0, float(qv[2])))))
            q_lon = math.degrees(math.atan2(float(qv[1]), float(qv[0])))
            lb = self._bbox_lb_km(q_lat, q_lon)
            if self._vert_tree is not None:
                chord, vi = self._vert_tree.query(qv, k=1)
                ub = float(chord_to_km(chord))
            else:
                ub = float(np.min(_angle_km(qv[None, :], self._vert_units)))
            cand = lb <= ub + 1e-9
            fids = np.flatnonzero(cand)
            if not len(fids):
                continue
            seg_mask = cand[self._seg_fid]
            best_d = ub
            best_f = int(self._vert_fid[int(vi)]) if self._vert_tree is not None else -1
            if self._vert_tree is None:
                vd = _angle_km(qv[None, :], self._vert_units)
                j = int(np.argmin(vd))
                best_d, best_f = float(vd[j]), int(self._vert_fid[j])
            if seg_mask.any():
                sd = self._seg_distances_km(qv, seg_mask)
                sf = self._seg_fid[seg_mask]
                j = int(np.argmin(sd))
                if float(sd[j]) < best_d - 1e-12 or (abs(float(sd[j]) - best_d) <= 1e-12 and int(sf[j]) < best_f):
                    best_d, best_f = float(sd[j]), int(sf[j])
            # A query inside a polygon has distance zero.
            for fi in fids[self._is_poly[fids]]:
                if self._is_poly[fi] and self._inside_polygon(int(fi), q_lat, q_lon):
                    best_d, best_f = 0.0, int(fi)
                    break
            out_d[qi], out_i[qi] = best_d, best_f
        return out_d, out_i

    def count_within(self, q_units: np.ndarray, km: float) -> np.ndarray:
        """Number of features whose geometry lies within ``km`` of each query."""
        q = np.asarray(q_units, dtype=float).reshape(-1, 3)
        n = len(q)
        out = np.zeros(n, dtype=int)
        if not self._n or not n:
            return out
        radius = float(km)
        for qi in range(n):
            qv = q[qi]
            q_lat = math.degrees(math.asin(max(-1.0, min(1.0, float(qv[2])))))
            q_lon = math.degrees(math.atan2(float(qv[1]), float(qv[0])))
            lb = self._bbox_lb_km(q_lat, q_lon)
            cand = lb <= radius + 1e-9
            if not cand.any():
                continue
            hit = np.zeros(self._n, dtype=bool)
            seg_mask = cand[self._seg_fid]
            if seg_mask.any():
                sd = self._seg_distances_km(qv, seg_mask)
                hit[self._seg_fid[seg_mask][sd <= radius + 1e-12]] = True
            for fi in np.flatnonzero(cand & self._is_poly):
                if not hit[fi] and self._inside_polygon(int(fi), q_lat, q_lon):
                    hit[fi] = True
            out[qi] = int(hit.sum())
        return out


_PointIndex = _GeometryIndex  # backwards-compatible alias


# --------------------------------------------------------------------------- road geometry
def _load_road() -> dict:
    path = ROAD_CACHE
    sig = _stat_sig(path)
    with _ROAD_LOCK:
        cached = _ROAD_CACHE.get(str(path))
        if cached and cached[0] == sig:
            return cached[1]
    polylines = []
    total_km = 0.0
    if sig is not None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            for seg in raw or []:
                pts = []
                for p in seg or []:
                    try:
                        lat, lon = float(p[0]), float(p[1])
                    except (TypeError, ValueError, IndexError):
                        continue
                    if math.isfinite(lat) and math.isfinite(lon):
                        pts.append((lat, lon))
                if len(pts) >= 2:
                    arr = np.asarray(pts, dtype=float)
                    polylines.append(arr)
                    total_km += _polyline_length_km(arr)
        except Exception:
            polylines = []
            total_km = 0.0
    road = {"polylines": polylines, "polyline_count": len(polylines), "total_km": round(total_km, 1),
            "status": "ok" if polylines else "unavailable"}
    with _ROAD_LOCK:
        _ROAD_CACHE[str(path)] = (sig, road)
    return road


def _polyline_length_km(arr: np.ndarray) -> float:
    if len(arr) < 2:
        return 0.0
    a = unit_vectors(arr[:-1, 0], arr[:-1, 1])
    b = unit_vectors(arr[1:, 0], arr[1:, 1])
    chord = np.linalg.norm(a - b, axis=1)
    return float(chord_to_km(chord).sum())


def _bearing_deg(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return math.degrees(math.atan2(y, x))


def road_geometry(lat: float, lon: float, road: dict | None = None, radius_km: float = 2.0) -> dict:
    """N1 centreline curvature from ``road_cache_N1.json`` inside ``radius_km``.

    Metric: sum of absolute bearing changes at consecutive N1 vertices inside
    the buffer divided by N1 centreline length inside the buffer (degrees per
    km).  Computed identically for hotspot and control sites.  Both mapped
    carriageways are included as separate polylines, as stored in the cache.
    """
    road = road or _load_road()
    if not road or not road.get("polylines"):
        return {"status": "unavailable", "reason": "N1 centreline cache (road_cache_N1.json) is missing."}
    q = unit_vectors(lat, lon).reshape(1, 3)
    r_chord = _within_chord(radius_km)
    total_deg = 0.0
    sharp_turns = 0
    turns = 0
    length_km = 0.0
    nearest_km = float("inf")
    for arr in road["polylines"]:
        units = unit_vectors(arr[:, 0], arr[:, 1])
        chord = np.linalg.norm(units - q, axis=1)
        dist_km = chord_to_km(chord)
        inside = dist_km <= radius_km
        if not inside.any():
            # A long segment could still cross the buffer; check midpoints too.
            mid = (units[:-1] + units[1:]) / 2.0
            mid_norm = np.linalg.norm(mid, axis=1, keepdims=True)
            mid_unit = mid / np.maximum(mid_norm, 1e-12)
            mid_inside = chord_to_km(np.linalg.norm(mid_unit - q, axis=1)) <= radius_km
            if not mid_inside.any():
                nearest_km = min(nearest_km, float(dist_km.min()))
                continue
        nearest_km = min(nearest_km, float(dist_km.min()))
        # length: segments whose midpoint lies inside the buffer
        mid = (units[:-1] + units[1:]) / 2.0
        mid_unit = mid / np.maximum(np.linalg.norm(mid, axis=1, keepdims=True), 1e-12)
        mid_inside = chord_to_km(np.linalg.norm(mid_unit - q, axis=1)) <= radius_km
        seg_km = chord_to_km(np.linalg.norm(units[:-1] - units[1:], axis=1))
        length_km += float(seg_km[mid_inside].sum())
        # deflection at vertices inside the buffer
        idx = np.nonzero(inside)[0]
        for i in idx:
            if i == 0 or i == len(arr) - 1:
                continue
            if seg_km[i - 1] < 0.002 or seg_km[i] < 0.002:
                continue
            b1 = _bearing_deg(arr[i - 1, 0], arr[i - 1, 1], arr[i, 0], arr[i, 1])
            b2 = _bearing_deg(arr[i, 0], arr[i, 1], arr[i + 1, 0], arr[i + 1, 1])
            diff = abs((b2 - b1 + 180.0) % 360.0 - 180.0)
            if diff > 0.05:
                total_deg += diff
                turns += 1
                if diff >= 30.0:
                    sharp_turns += 1
    if length_km <= 0:
        return {"status": "unavailable", "reason": "No N1 centreline inside the buffer."}
    return {
        "status": "ok",
        "radius_km": radius_km,
        "n1_length_km": round(length_km, 2),
        "turn_deg_total": round(total_deg, 1),
        "turns_ge_0_05deg": int(turns),
        "sharp_turns_ge_30deg": int(sharp_turns),
        "curvature_deg_per_km": round(total_deg / length_km, 2),
        "n1_nearest_m": round(nearest_km * 1000.0, 1) if math.isfinite(nearest_km) else None,
        "source": "road_cache_N1.json (OpenStreetMap N1 centreline)",
    }


# --------------------------------------------------------------------------- infrastructure snapshot
def research_dir(data_dir=None) -> Path:
    if data_dir is None:
        return DATA_DIR / "research"
    return Path(data_dir).expanduser().resolve() / "research"


def _read_infrastructure_snapshot(path: Path) -> dict:
    """Read and index one OSM infrastructure snapshot file (cached by path+sig)."""
    sig = _stat_sig(path)
    key = str(path)
    with _INFRA_LOCK:
        cached = _INFRA_CACHE.get(key)
        if cached and cached[0] == sig:
            return cached[1]
    payload = None
    if sig is not None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            feats = []
            def _parse_coords(raw_coords):
                out: list[list[float]] = []
                if isinstance(raw_coords, list):
                    for c in raw_coords:
                        try:
                            clat, clon = float(c[0]), float(c[1])
                        except (TypeError, ValueError, IndexError):
                            continue
                        if math.isfinite(clat) and math.isfinite(clon):
                            out.append([clat, clon])
                return out

            for f in raw.get("features") or []:
                try:
                    lat, lon = float(f["lat"]), float(f["lon"])
                except (KeyError, TypeError, ValueError):
                    lat = lon = float("nan")
                coords = _parse_coords(f.get("coords"))
                if not coords:
                    if not (math.isfinite(lat) and math.isfinite(lon)):
                        continue
                    coords = [[lat, lon]]
                if not (math.isfinite(lat) and math.isfinite(lon)):
                    lat, lon = coords[0]
                gtype = str(f.get("geometry_type") or ("point" if len(coords) == 1 else "line")).lower()
                if gtype not in ("point", "line", "polygon"):
                    gtype = "point" if len(coords) == 1 else "line"
                if gtype == "point":
                    coords = [[coords[0][0], coords[0][1]]]
                parts: list[dict] = []
                raw_parts = f.get("parts")
                if isinstance(raw_parts, list):
                    for p in raw_parts:
                        if not isinstance(p, dict):
                            continue
                        pc = _parse_coords(p.get("coords"))
                        if not pc:
                            continue
                        pg = str(p.get("type") or p.get("geometry_type") or "line").lower()
                        if pg not in ("point", "line", "polygon"):
                            pg = "point" if len(pc) == 1 else "line"
                        if pg == "point":
                            pc = [pc[0]]
                        parts.append({"type": pg, "coords": pc})
                if not parts:
                    parts = [{"type": gtype, "coords": coords}]
                if len(parts) == 1:
                    # Primary geometry and sole part coincide: store once.
                    gtype, coords = parts[0]["type"], parts[0]["coords"]
                    part_list = None
                else:
                    part_list = parts
                feats.append({
                    "osm_type": f.get("osm_type"), "osm_id": f.get("osm_id"),
                    "type": f.get("type"), "subtype": f.get("subtype"),
                    "lat": lat, "lon": lon, "name": f.get("name") or "",
                    "tags": f.get("tags") if isinstance(f.get("tags"), dict) else {},
                    "geometry_type": gtype, "coords": coords,
                    "parts": part_list,
                    "n_members": int(f.get("n_members") or 1),
                })
            by_type: dict[str, list[dict]] = defaultdict(list)
            for f in feats:
                by_type[f["type"]].append(f)
            indexes = {t: _GeometryIndex(by_type.get(t, [])) for t in
                       list(INFRA_KEYS) + ["_residential", "_place_town"]}
            geom_summary: dict[str, dict[str, int]] = {}
            for f in feats:
                block = geom_summary.setdefault(f["type"], {"point": 0, "line": 0, "polygon": 0, "multipart": 0})
                block[f["geometry_type"]] = block.get(f["geometry_type"], 0) + 1
                if f.get("parts"):
                    block["multipart"] = block.get("multipart", 0) + 1
            payload = {
                "status": "ok",
                "path": str(path),
                "schema": raw.get("schema"),
                "fetched_at": raw.get("fetched_at"),
                "osm_base_timestamps": raw.get("osm_base_timestamps") or [],
                "pbf": raw.get("pbf") or {},
                "source": raw.get("source"),
                "license": raw.get("license"),
                "attribution": raw.get("attribution"),
                "corridor": raw.get("corridor"),
                "near_road_km": raw.get("near_road_km"),
                "counts_by_type": raw.get("counts_by_type") or {},
                "raw_counts_by_type": raw.get("raw_counts_by_type") or {},
                "dedupe": raw.get("dedupe") or {},
                "feature_types": raw.get("feature_types") or {},
                "n1_ways_seen": raw.get("n1_ways_seen"),
                "n1_lanes_tag_counts": raw.get("n1_lanes_tag_counts") or {},
                "feature_count": len(feats),
                "geometry_summary": geom_summary,
                "features_by_type": {k: list(v) for k, v in by_type.items()},
                "indexes": indexes,
            }
        except Exception as exc:  # corrupt snapshot -> report unavailable
            payload = {"status": "unavailable", "reason": f"Could not read infrastructure snapshot: {exc}"}
    else:
        payload = {"status": "unavailable",
                   "reason": "No OSM infrastructure snapshot found. Run research_osm_fetch.py to build data/research/infrastructure_osm.json."}
    with _INFRA_LOCK:
        _INFRA_CACHE[key] = (sig, payload)
    return payload


def _infra_year_request(year) -> int | None:
    if year in (None, "", "all", "All"):
        return None
    try:
        y = int(str(year).strip())
    except (TypeError, ValueError):
        return None
    return y if PERIOD_START <= y <= PERIOD_END else None


def _infra_osm_date(infra: dict | None) -> str | None:
    d = infra or {}
    stamps = d.get("osm_base_timestamps") or []
    ts = stamps[0] if stamps else None
    if not ts:
        try:
            pbf = d.get("pbf") or {}
            name = str(pbf.get("file") or (d.get("source_file") or ""))
            m = re.search(r"-(\d{6})\.osm\.pbf", name)
            if m and len(m.group(1)) == 6:
                # Geofabrik extracts use YYMMDD (e.g. bangladesh-200101 -> 2020-01-01).
                y = 2000 + int(m.group(1)[:2])
                mo = int(m.group(1)[2:4])
                dy = int(m.group(1)[4:6])
                if 1 <= mo <= 12 and 1 <= dy <= 31:
                    return f"{y:04d}-{mo:02d}-{dy:02d}"
        except Exception:
            pass
    if not ts:
        return None
    return str(ts)[:10]


def _infra_snapshot_label(snapshot_year, kind, date) -> str:
    sy = snapshot_year if snapshot_year is not None else "unknown"
    if kind == "year_specific" and snapshot_year is not None:
        if int(snapshot_year) < 2020:
            return f"OSM {sy} snapshot · Geofabrik extract {date or 'date unknown'}"
        return f"OSM {sy} snapshot · OSM data {date or 'date unknown'}"
    return f"Current OSM snapshot ({sy}) · OSM data {date or 'date unknown'}"


def load_infrastructure(data_dir=None, year=None) -> dict | None:
    """Load the OSM infrastructure snapshot for the requested year.

    ``year=None`` / ``"all"`` returns the existing base snapshot (2026, the
    latest built year) unchanged.  Any period year with its own dated snapshot
    file (data/research/infrastructure_osm_<year>.json) loads that snapshot;
    a requested year without one explicitly falls back to the base 2026
    snapshot with ``is_year_specific=False`` and a ``snapshot_fallback_reason``.
    """
    requested = _infra_year_request(year)
    research = research_dir(data_dir)
    base_path = research / INFRA_BASE_FILE
    fallback_reason = None
    if requested is None:
        path, actual_year, kind = base_path, INFRA_CURRENT_YEAR, "current"
    elif requested == INFRA_CURRENT_YEAR:
        path, actual_year, kind = base_path, requested, "year_specific"
    else:
        # Any period year (2015-2025) may have data/research/infrastructure_osm_<year>.json.
        candidate = research / f"infrastructure_osm_{requested}.json"
        if _stat_sig(candidate) is not None:
            path, actual_year, kind = candidate, requested, "year_specific"
        else:
            path, actual_year, kind = base_path, INFRA_CURRENT_YEAR, "fallback"
            fallback_reason = (
                f"No dated OSM snapshot file was found for {requested}; the current "
                f"{INFRA_CURRENT_YEAR} OSM snapshot is shown instead."
            )
    raw = _read_infrastructure_snapshot(path)
    payload = dict(raw or {})
    payload["path"] = str(path)
    payload["snapshot_file"] = path.name
    payload["requested_year"] = requested
    payload["snapshot_year"] = actual_year
    payload["snapshot_kind"] = kind
    payload["is_year_specific"] = kind == "year_specific"
    payload["snapshot_label"] = _infra_snapshot_label(actual_year, kind, _infra_osm_date(raw))
    payload["snapshot_fallback_reason"] = fallback_reason
    return payload


def _infra_snapshot_payload(infra_data: dict | None, detail: bool = True) -> dict:
    """Public metadata block describing which OSM snapshot a view uses."""
    d = infra_data or {}
    raw_counts = d.get("raw_counts_by_type") or {}
    out = {
        "status": d.get("status"), "source": d.get("source"),
        "schema": d.get("schema"), "fetched_at": d.get("fetched_at"),
        "osm_base_timestamps": d.get("osm_base_timestamps") or [],
        "pbf": d.get("pbf") or {},
        "snapshot_file": d.get("snapshot_file"),
        "requested_year": d.get("requested_year"),
        "snapshot_year": d.get("snapshot_year"),
        "snapshot_kind": d.get("snapshot_kind"),
        "is_year_specific": bool(d.get("is_year_specific")),
        "snapshot_label": d.get("snapshot_label"),
        "snapshot_fallback_reason": d.get("snapshot_fallback_reason"),
        "feature_count": d.get("feature_count"),
        "raw_feature_count": (sum(int(v) for v in raw_counts.values()) if raw_counts else None),
        "counts_by_type": d.get("counts_by_type") or {},
        "raw_counts_by_type": raw_counts,
        "geometry_summary": d.get("geometry_summary") or {},
        "license": d.get("license"), "attribution": d.get("attribution"),
        "near_road_km": d.get("near_road_km"),
        "n1_ways_seen": d.get("n1_ways_seen"),
        "n1_lanes_tag_counts": d.get("n1_lanes_tag_counts") or {},
        "reason": d.get("reason"),
    }
    if detail:
        out["dedupe"] = d.get("dedupe") or {}
    return out


def _infra_snapshot_note(infra_data: dict | None) -> str:
    d = infra_data or {}
    label = d.get("snapshot_label") or "OSM infrastructure snapshot"
    kind = d.get("snapshot_kind")
    sy = d.get("snapshot_year") or INFRA_CURRENT_YEAR
    if kind == "year_specific":
        if d.get("snapshot_year") == INFRA_CURRENT_YEAR:
            return (
                f"OSM infrastructure layers use the {label} for this selected year "
                "(year-specific base 2026 snapshot)."
            )
        return (
            f"OSM infrastructure layers use the {label} for this selected year "
            f"(year-specific OSM snapshot, not the current {INFRA_CURRENT_YEAR} snapshot)."
        )
    if kind == "fallback":
        reason = d.get("snapshot_fallback_reason") or f"The current {sy} OSM snapshot is shown."
        return f"OSM infrastructure layers use the current {sy} OSM snapshot as an explicit fallback. {reason}"
    return (
        f"OSM infrastructure layers use the {label} — current snapshot, not year-specific "
        "in the all-built-years/default view."
    )


def load_controls(data_dir=None) -> dict | None:
    path = research_dir(data_dir) / "control_sites.json"
    sig = _stat_sig(path)
    key = str(path)
    with _CONTROL_LOCK:
        cached = _CONTROL_CACHE.get(key)
        if cached and cached[0] == sig:
            return cached[1]
    payload = None
    if sig is not None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            sites = raw.get("sites")
            if isinstance(sites, list) and sites:
                payload = raw
                payload["status"] = "ok"
            else:
                payload = {"status": "unavailable", "reason": "control_sites.json contains no sites."}
        except Exception as exc:
            payload = {"status": "unavailable", "reason": f"Could not read control sites: {exc}"}
    else:
        payload = {"status": "unavailable",
                   "reason": "No control-site file found. Run research_build_controls.py to build data/research/control_sites.json."}
    with _CONTROL_LOCK:
        _CONTROL_CACHE[key] = (sig, payload)
    return payload


def infra_counts_at(lat: float, lon: float, infra: dict | None) -> dict | None:
    if not infra or infra.get("status") != "ok":
        return None
    q = unit_vectors(lat, lon).reshape(1, 3)
    out = {}
    indexes = infra["indexes"]
    for km in CATCHMENTS_M:
        out[str(km)] = {t: int(indexes[t].count_within(q, km / 1000.0)[0]) for t in INFRA_KEYS}
    return out


def urban_proxy(lat: float, lon: float, infra: dict | None) -> dict:
    """OSM built-environment proxy used to match hotspot and control settings."""
    if not infra or infra.get("status") != "ok":
        return {"setting": "unknown", "reason": "Infrastructure snapshot unavailable.",
                "threshold": URBAN_POI_500_THRESHOLD}
    q = unit_vectors(lat, lon).reshape(1, 3)
    indexes = infra["indexes"]
    breakdown = {t: int(indexes[t].count_within(q, 0.5)[0]) for t in POI_TYPES}
    poi_500 = int(sum(breakdown.values()))
    residential_1km = int(indexes["_residential"].count_within(q, 1.0)[0])
    town_2_5km = int(indexes["_place_town"].count_within(q, 2.5)[0])
    setting = "urban" if poi_500 >= URBAN_POI_500_THRESHOLD else "rural"
    return {
        "setting": setting,
        "poi_500": poi_500,
        "poi_breakdown": breakdown,
        "residential_1km": residential_1km,
        "town_within_2_5km": town_2_5km,
        "threshold": URBAN_POI_500_THRESHOLD,
        "rule": f"urban if mapped school/market/bus stop/fuel/commercial POIs within 500 m ≥ {URBAN_POI_500_THRESHOLD}; otherwise rural",
    }


LANDCOVER_FIELDS = [
    ("building", "share_building_pct", "Buildings", "#e2542c"),
    ("tree", "share_tree_pct", "Trees", "#3b7a3f"),
    ("water", "share_water_pct", "Water", "#3f6d9e"),
    ("cropland", "share_cropland_pct", "Cropland / agriculture", "#d9a441"),
    ("grass", "share_grass_pct", "Grass / open vegetation", "#8fb35a"),
    ("road", "share_road_pct", "Road", "#5f6663"),
    ("paved_other", "share_paved_other_developed_pct", "Other paved / developed", "#a89f8f"),
    ("bare_land", "share_bare_land_pct", "Bare land", "#cbb994"),
]


def landcover_from_seg(seg: dict | None, radius_m, scope=None, fallback_reason=None) -> dict:
    if not seg:
        return {"status": "unavailable", "reason": fallback_reason or "No land-cover segmentation row."}
    shares = {}
    for key, src, _label, _color in LANDCOVER_FIELDS:
        v = seg.get(src)
        if v is not None:
            try:
                shares[key] = round(float(v), 2)
            except (TypeError, ValueError):
                pass
    if not shares:
        return {"status": "unavailable", "reason": "Segmentation row has no share fields."}
    return {
        "status": "ok",
        "shares": shares,
        "unit": "percent of analysed circle",
        "scope": scope or seg.get("scope") or "hotspot radius",
        "radius_m": round(float(radius_m)) if radius_m else None,
        "imagery_year": seg.get("imagery_year"),
        "imagery_date": seg.get("imagery_date"),
        "imagery_source": seg.get("imagery_source"),
        "model": seg.get("model"),
        "near_m": seg.get("near_m"),
        "analysis_area_m2": seg.get("analysis_area_m2"),
    }


def _site_area_stats(sites: list[dict], events: pd.DataFrame, available_years: list[int]) -> dict:
    """Trusted crash counts within the fixed 1 km site area, per year."""
    years_all = sorted(set(available_years) | set(int(y) for y in events["year"].dropna().unique()))
    for st in sites:
        st["area_by_year"] = {str(y): {"crashes": 0, "deaths": 0, "injuries": 0, "severity": 0,
                                       "fatal_crashes": 0, "categories": {}} for y in years_all}
    if not sites or events.empty:
        return {"years": years_all, "tracked": {str(y): {"crashes": 0, "deaths": 0, "injuries": 0} for y in years_all}}
    trusted = events[events["spatial_ok"]].reset_index(drop=True)
    if trusted.empty:
        return {"years": years_all, "tracked": {str(y): {"crashes": 0, "deaths": 0, "injuries": 0} for y in years_all}}
    site_lats = [s["lat"] for s in sites]
    site_lons = [s["lon"] for s in sites]
    d = haversine_matrix_km(site_lats, site_lons, trusted["latitude"].values, trusted["longitude"].values)
    ev_year = trusted["year"].to_numpy()
    ev_cat = trusted["category"].to_numpy()
    ev_deaths = trusted["deaths"].to_numpy()
    ev_injuries = trusted["injuries"].to_numpy()
    ev_sev = trusted["severity"].to_numpy()
    any_mask = (d <= SITE_AREA_RADIUS_KM).any(axis=0)
    tracked = {}
    for y in years_all:
        ym = ev_year == y
        m = ym & any_mask
        tracked[str(y)] = {
            "crashes": int(m.sum()),
            "deaths": int(ev_deaths[m].sum()),
            "injuries": int(ev_injuries[m].sum()),
            "n1_crashes": int(ym.sum()),
        }
    for i, st in enumerate(sites):
        mask = d[i] <= SITE_AREA_RADIUS_KM
        for y in years_all:
            m = mask & (ev_year == y)
            n = int(m.sum())
            if not n:
                continue
            cats = Counter(ev_cat[m])
            st["area_by_year"][str(y)] = {
                "crashes": n,
                "deaths": int(ev_deaths[m].sum()),
                "injuries": int(ev_injuries[m].sum()),
                "severity": round(float(ev_sev[m].sum()), 1),
                "fatal_crashes": int((ev_deaths[m] > 0).sum()),
                "categories": dict(cats),
            }
    return {"years": years_all, "tracked": tracked}


def compute_site_status(site: dict, latest_year: int | None, available_years: list[int]) -> str:
    if latest_year is None:
        return "no_data"
    if str(latest_year) not in site.get("members", {}):
        return "disappeared"
    prev_years = [y for y in available_years if y < latest_year]
    prev_year = max(prev_years) if prev_years else None
    seen = set(int(y) for y in site.get("years_seen", []))
    if prev_year is None or prev_year not in seen:
        return "emerging"
    latest_c = int(site["members"][str(latest_year)].get("crashes") or 0)
    peak = int(site.get("peak_hotspot_crashes") or 0)
    if peak > 0 and latest_c < DECLINE_RATIO * peak:
        return "declining"
    return "persistent"


def _enrich_sites(sites: list[dict], events: pd.DataFrame, available_years: list[int],
                  infra: dict | None, road: dict, latest_year: int | None,
                  controls: dict | None) -> dict:
    tracked = _site_area_stats(sites, events, available_years)
    for st in sites:
        st["infra"] = infra_counts_at(st["lat"], st["lon"], infra)
        st["road_geometry"] = road_geometry(st["lat"], st["lon"], road)
        proxy = urban_proxy(st.get("anchor_lat", st["lat"]), st.get("anchor_lon", st["lon"]), infra)
        st["setting"] = proxy.get("setting", "unknown")
        st["setting_detail"] = proxy
        status = compute_site_status(st, latest_year, available_years)
        st["status"] = status
        st["status_label"] = STATUS_BY_KEY[status]["label"]
        st["status_color"] = STATUS_BY_KEY[status]["color"]
        # Latest available land-cover segmentation row among this site's hotspot rows.
        lc = None
        lc_year = None
        for y in sorted((int(k) for k in st["members"]), reverse=True):
            member = st["members"][str(y)]
            if member.get("seg"):
                lc = landcover_from_seg(member["seg"], member.get("radius_m"),
                                        fallback_reason="No segmentation row for this site's hotspot years.")
                lc["year"] = y
                lc["datasetId"] = member.get("dataset_id")
                lc["hotspot_rank"] = member.get("rank")
                lc_year = y
                break
        if lc is None:
            lc = {"status": "unavailable", "reason": "No land-cover segmentation row for this site."}
        st["landcover"] = lc
        st["landcover_year"] = lc_year
        # Area-crash summary across the years with data
        area = st["area_by_year"]
        peak_year = None
        peak_crashes = 0
        total_crashes = 0
        for y in sorted(area, key=int):
            n = int(area[y]["crashes"])
            total_crashes += n
            if n > peak_crashes:
                peak_crashes, peak_year = n, int(y)
        st["area_peak_year"] = peak_year
        st["area_peak_crashes"] = peak_crashes
        st["area_crashes_total"] = total_crashes
        if latest_year is not None:
            ly = area.get(str(latest_year), {})
            st["area_latest_year"] = latest_year
            st["area_latest_crashes"] = int(ly.get("crashes", 0))
            st["area_latest_deaths"] = int(ly.get("deaths", 0))
            st["area_latest_injuries"] = int(ly.get("injuries", 0))
        else:
            st["area_latest_year"] = None
            st["area_latest_crashes"] = 0
        # Attach matched control id if present
        ctrl = None
        if controls and controls.get("status") == "ok":
            for c in controls.get("sites") or []:
                if c.get("matched_site_id") == st["id"]:
                    ctrl = c.get("site_id")
                    break
        st["control_site_id"] = ctrl
    return tracked


def _site_public(site: dict, include_profile: bool = True) -> dict:
    keys = [
        "id", "lat", "lon", "name", "district", "police_station", "section", "section_label",
        "first_year", "last_year", "years_seen", "years_seen_count", "peak_hotspot_crashes",
        "peak_hotspot_year", "latest_hotspot_crashes", "latest_hotspot_rank",
        "all_hotspot_crashes", "all_hotspot_deaths", "all_hotspot_injuries",
        "status", "status_label", "status_color", "area_peak_year", "area_peak_crashes",
        "area_crashes_total", "area_latest_year", "area_latest_crashes",
        "area_latest_deaths", "area_latest_injuries", "setting", "control_site_id",
        "landcover_year",
    ]
    out = {k: site.get(k) for k in keys}
    out["members"] = site.get("members", {})
    out["area_by_year"] = site.get("area_by_year", {})
    out["area_latest_year_stats"] = site.get("area_by_year", {}).get(str(site.get("area_latest_year")), {})
    if include_profile:
        out["infra"] = site.get("infra")
        out["road_geometry"] = site.get("road_geometry")
        out["landcover"] = site.get("landcover")
        out["setting_detail"] = site.get("setting_detail")
    return out


# --------------------------------------------------------------------------- bundle loader
_EVENT_COLUMNS_FINAL = [
    "record_id", "date", "year", "division", "district_raw", "district", "subdistrict",
    "police_station", "village_area", "accident_type", "category", "category_label",
    "category_reason", "category_basis", "vehicle_type", "deaths", "injuries", "severity",
    "latitude", "longitude", "trusted", "spatial_ok", "hour", "hotspot_rank", "in_hotspot",
    "snap_distance_m", "geocode_level", "source_url", "dataset_id", "dataset_label",
]


def _empty_events() -> pd.DataFrame:
    data = {
        "record_id": pd.Series(dtype=str), "date": pd.Series(dtype=str),
        "year": pd.Series(dtype=int), "division": pd.Series(dtype=str),
        "district_raw": pd.Series(dtype=str), "district": pd.Series(dtype=str),
        "subdistrict": pd.Series(dtype=str), "police_station": pd.Series(dtype=str),
        "village_area": pd.Series(dtype=str), "accident_type": pd.Series(dtype=str),
        "category": pd.Series(dtype=str), "category_label": pd.Series(dtype=str),
        "category_reason": pd.Series(dtype=str), "category_basis": pd.Series(dtype=str),
        "vehicle_type": pd.Series(dtype=str), "deaths": pd.Series(dtype=int),
        "injuries": pd.Series(dtype=int), "severity": pd.Series(dtype=float),
        "latitude": pd.Series(dtype=float), "longitude": pd.Series(dtype=float),
        "trusted": pd.Series(dtype=bool), "spatial_ok": pd.Series(dtype=bool),
        "hour": pd.Series(dtype=float), "hotspot_rank": pd.Series(dtype=float),
        "in_hotspot": pd.Series(dtype=bool), "snap_distance_m": pd.Series(dtype=float),
        "geocode_level": pd.Series(dtype=str), "source_url": pd.Series(dtype=str),
        "dataset_id": pd.Series(dtype=str), "dataset_label": pd.Series(dtype=str),
    }
    return pd.DataFrame(data)


def _ready_datasets(store: dict) -> list[dict]:
    rows = [d for d in (store.get("datasets") or [])
            if d.get("status") == "ready" and d.get("build")]
    rows.sort(key=lambda d: (_dataset_years_range(d)[0] or 9999, _dataset_years_range(d)[1] or 9999,
                             str(d.get("built_at") or ""), str(d.get("id") or "")))
    return rows


def _research_sig(data_dir: Path, store_path: Path) -> tuple:
    parts: list = [str(data_dir), _stat_sig(store_path)]
    ready = []
    try:
        store = json.loads(store_path.read_text(encoding="utf-8"))
        ready = _ready_datasets(store)
    except Exception:
        store = None
    for d in ready:
        ev = data_dir / "datasets" / str(d.get("id")) / "outputs" / "n1_events_clean.csv"
        parts.append((d.get("id"), _stat_sig(ev)))
    research = data_dir / "research"
    names = {INFRA_BASE_FILE}
    if research.is_dir():
        names.update(p.name for p in research.glob("infrastructure_osm_*.json"))
    for fname in sorted(names):
        parts.append(_stat_sig(data_dir / "research" / fname))
    parts.append(_stat_sig(data_dir / "research" / "control_sites.json"))
    return tuple(parts)


def get_bundle(data_dir=None) -> dict:
    """Load (and cache) everything the research modules need from ``data/``."""
    data_dir = Path(data_dir).expanduser().resolve() if data_dir else DATA_DIR
    store_path = data_dir / "datasets.json"
    sig = _research_sig(data_dir, store_path)
    key = str(data_dir)
    with _BUNDLE_LOCK:
        cached = _BUNDLE_CACHE.get(key)
        if cached and cached[0] == sig:
            return cached[1]
    bundle = _build_bundle(data_dir, store_path)
    with _BUNDLE_LOCK:
        _BUNDLE_CACHE[key] = (sig, bundle)
    return bundle


def _build_bundle(data_dir: Path, store_path: Path) -> dict:
    store: dict = {"datasets": []}
    store_error = None
    try:
        store = json.loads(store_path.read_text(encoding="utf-8"))
    except Exception as exc:
        store_error = str(exc)
    ready = _ready_datasets(store)
    available_years, year_sources = _event_year_maps(ready)
    missing_years = [y for y in YEARS if y not in available_years]

    frames = []
    raw_event_total = 0
    dataset_meta = []
    read_errors = []
    for ds in ready:
        ds_id = str(ds.get("id"))
        ev_path = data_dir / "datasets" / ds_id / "outputs" / "n1_events_clean.csv"
        df = _prepare_events(ev_path, ds)
        raw_event_total += int(len(df))
        if df.empty and not ev_path.exists():
            read_errors.append(f"{ds.get('label') or ds_id}: n1_events_clean.csv missing")
        seg = ((ds.get("build") or {}).get("outputs") or {}).get("segmentation") or {}
        dataset_meta.append({
            "id": ds_id, "label": ds.get("label"),
            "year_start": ds.get("year_start"), "year_end": ds.get("year_end"),
            "built_at": ds.get("built_at"),
            "hotspots": len((ds.get("build") or {}).get("hotspots") or []),
            "segmentation_status": seg.get("status"),
            "segmentation_rows": len(seg.get("rows") or []),
            "events_in_csv": int(len(df)),
            "imagery": _dataset_imagery_meta((ds.get("build") or {}).get("imagery")),
        })
        if not df.empty:
            frames.append(df)

    if frames:
        all_events = pd.concat(frames, ignore_index=True)
        all_events["_k_lat"] = all_events["latitude"].round(6)
        all_events["_k_lon"] = all_events["longitude"].round(6)
        bad_coord = all_events["_k_lat"].isna() | all_events["_k_lon"].isna()
        all_events["_k_extra"] = ""
        all_events.loc[bad_coord, "_k_extra"] = all_events.loc[bad_coord, "record_id"].astype(str)
        dedupe_cols = ["date", "accident_type", "deaths", "injuries", "_k_lat", "_k_lon", "_k_extra"]
        dup_mask = all_events.duplicated(subset=dedupe_cols, keep="first")
        dup_rows = all_events.loc[dup_mask, ["dataset_id", "dataset_label", "record_id", "date",
                                             "district", "accident_type", "latitude", "longitude"]]
        duplicates = json.loads(dup_rows.head(50).to_json(orient="records"))
        events = all_events.loc[~dup_mask].drop(columns=["_k_lat", "_k_lon", "_k_extra"]).reset_index(drop=True)
        duplicates_removed = int(dup_mask.sum())
    else:
        events = _empty_events()
        duplicates = []
        duplicates_removed = 0

    for meta in dataset_meta:
        meta["events_used"] = int((events["dataset_id"] == meta["id"]).sum()) if not events.empty else 0

    raw_hotspots = _dedupe_hotspot_rows(_collect_hotspots(ready))
    sites = _cluster_hotspots(raw_hotspots)
    # A site has at most one hotspot row per calendar year.  Flatten the
    # canonical members kept by clustering so rankings, catalogs and counts
    # never show duplicate rows when uploads overlap the same year.
    hotspots = sorted(
        (m for s in sites for m in s["members"].values()),
        key=lambda h: (h["year"], h["rank"], h["dataset_id"] or ""),
    )
    infra = load_infrastructure(data_dir)
    infra_by_year = {str(y): load_infrastructure(data_dir, year=y) for y in YEARS}
    road = _load_road()
    controls = load_controls(data_dir)
    latest_year = max(available_years) if available_years else None
    tracked = _enrich_sites(sites, events, available_years, infra, road, latest_year, controls)

    trusted_n = int(events["trusted"].sum()) if not events.empty else 0
    spatial_ok_n = int(events["spatial_ok"].sum()) if not events.empty else 0
    counts = {
        "raw_events_in_files": raw_event_total,
        "events_after_dedupe": int(len(events)),
        "duplicates_removed": duplicates_removed,
        "untrusted_events": int(len(events) - trusted_n),
        "spatial_events_used": spatial_ok_n,
        "excluded_from_spatial": int(len(events) - spatial_ok_n),
        "hotspot_rows": len(hotspots),
        "hotspot_sites": len(sites),
        "years_available": len(available_years),
        "years_missing": len(missing_years),
    }
    bundle = {
        "generated_at": _iso_now(),
        "data_dir": str(data_dir),
        "store_error": store_error,
        "read_errors": read_errors,
        "datasets": dataset_meta,
        "events": events,
        "hotspots": hotspots,
        "sites": sites,
        "tracked_area": tracked,
        "available_years": available_years,
        "missing_years": missing_years,
        "year_sources": year_sources,
        "latest_year": latest_year,
        "duplicates_removed": duplicates_removed,
        "duplicate_examples": duplicates,
        "counts": counts,
        "infra": infra,
        "infra_by_year": infra_by_year,
        "road": {"polyline_count": road.get("polyline_count"), "total_km": road.get("total_km"),
                 "status": road.get("status")},
        "controls": controls,
    }
    return bundle


def year_catalog(bundle: dict) -> list[dict]:
    """One row per calendar year 2015–2026 with availability and totals."""
    events = bundle["events"]
    available = set(bundle.get("available_years") or [])
    sources = bundle.get("year_sources") or {}
    hotspots = bundle.get("hotspots") or []
    out = []
    for y in YEARS:
        has = y in available
        ev = events[events["year"] == y] if (has and not events.empty) else events.iloc[0:0]
        hs = [h for h in hotspots if h.get("year") == y] if has else []
        out.append({
            "year": y,
            "available": has,
            "sources": sources.get(str(y), []),
            "crashes": int(len(ev)),
            "deaths": int(ev["deaths"].sum()) if len(ev) else 0,
            "injuries": int(ev["injuries"].sum()) if len(ev) else 0,
            "hotspots": len(hs),
            "trusted": int(ev["trusted"].sum()) if len(ev) else 0,
            "untrusted": int(len(ev) - ev["trusted"].sum()) if len(ev) else 0,
        })
    return out


def _dataset_imagery_meta(imagery: dict | None) -> dict:
    """Compact read-only imagery metadata copied from a dataset's build.json."""
    im = dict(imagery or {})
    if not im:
        return {}
    return {
        "requested_year": im.get("requested_year"),
        "year": im.get("year"),
        "kind": im.get("kind"),
        "status": im.get("status"),
        "source": im.get("source"),
        "release": im.get("release"),
        "date": im.get("date"),
        "label": im.get("label"),
        "tile_url": im.get("tile_url"),
        "cache_key": im.get("cache_key"),
        "max_zoom": im.get("max_zoom"),
        "note": im.get("note"),
    }


def _current_imagery_base(year=None, available: bool = True, status: str = "all_built_years",
                          label: str | None = None, note: str | None = None) -> dict:
    """Descriptor for the current Esri base map (all-years or missing-year view)."""
    if label is None:
        if year is None:
            label = "Current Esri imagery"
        elif available:
            label = "Current Esri imagery"
        else:
            label = f"Current Esri imagery (no built dataset for {year})"
    return {
        "year": int(year) if year is not None else None,
        "available": bool(available),
        "status": status,
        "kind": "current",
        "source": "Esri World Imagery",
        "release": None,
        "date": None,
        "label": label,
        "tile_url": CURRENT_IMAGERY_TILE_URL,
        "cache_key": "current",
        "max_zoom": 17,
        "attribution": "Imagery &copy; Esri",
        "note": note,
        "is_year_specific": False,
    }


def _imagery_for_year(year: int, meta: dict | None) -> dict:
    """Descriptor for one built year's base imagery from its build.json metadata."""
    im = dict(meta or {})
    kind = str(im.get("kind") or ("historical" if im.get("release") else "current")).lower()
    if kind not in ("historical", "current"):
        kind = "current"
    release = im.get("release")
    date = im.get("date")
    status = im.get("status") or ("ok" if kind == "historical" else "current")
    if kind == "historical" and release not in (None, ""):
        tile_url = str(im.get("tile_url") or CURRENT_IMAGERY_TILE_URL)
        cache_key = im.get("cache_key") or f"wayback-{release}"
        source = im.get("source") or "Esri World Imagery Wayback"
        label = im.get("label") or f"{year} imagery · Wayback {date or release}"
        attribution = "Imagery &copy; Esri" + (f" · Wayback {date}" if date else "")
        is_year_specific = True
    else:
        kind = "current"
        release = None
        date = None
        tile_url = CURRENT_IMAGERY_TILE_URL
        cache_key = "current"
        source = im.get("source") or "Esri World Imagery"
        label = im.get("label") or "Current Esri imagery"
        status = status if status in ("current", "current_fallback") else "current_fallback"
        attribution = "Imagery &copy; Esri"
        is_year_specific = False
    try:
        max_zoom = int(im.get("max_zoom") or 17)
    except (TypeError, ValueError):
        max_zoom = 17
    return {
        "year": int(year),
        "available": True,
        "status": status,
        "kind": kind,
        "source": source,
        "release": str(release) if release not in (None, "") else None,
        "date": date,
        "label": label,
        "tile_url": tile_url,
        "cache_key": cache_key,
        "max_zoom": max_zoom,
        "attribution": attribution,
        "note": im.get("note"),
        "is_year_specific": is_year_specific,
    }


def dataset_imagery_descriptor(ds: dict) -> dict:
    """Base-imagery descriptor for one stored dataset from its build.json metadata.

    Used by the standalone year pages and the main Compare map so they show the
    same dated Esri Wayback release recorded for that build instead of current
    imagery. A dataset whose build recorded no historical metadata falls back to
    current Esri imagery with an explicit ``current_fallback`` status.
    """
    meta = ds.get("imagery")
    if not meta:
        meta = (ds.get("build") or {}).get("imagery") or {}
    y0, y1 = _dataset_years_range(ds)
    year = int(y0) if y0 is not None else (int(y1) if y1 is not None else None)
    if year is None:
        return _current_imagery_base(
            None, True, "all_built_years", "Current Esri imagery · all built years",
            "No dataset year is recorded for this build, so current Esri imagery is used.",
        )
    if not meta:
        return _current_imagery_base(
            year, True, "current_fallback", "Current Esri imagery",
            f"No dated historical imagery metadata was recorded for {year}; "
            "current Esri imagery is used.",
        )
    return _imagery_for_year(year, meta)


def year_imagery_catalog(bundle: dict) -> dict:
    """Year-keyed base-map descriptors for the research maps.

    ``all`` is the current Esri base map used when every built year is shown
    together.  Each built year gets the dated Esri Wayback tile URL recorded
    in its own build.json (the same imagery used for its land-cover
    segmentation).  Years with no built dataset explicitly use the current
    base map and are never assigned a fabricated historical map.
    """
    available = {int(y) for y in (bundle.get("available_years") or [])}
    by_year: dict[int, dict] = {}
    for ds in bundle.get("datasets") or []:
        im = ds.get("imagery") or {}
        if not im:
            continue
        y0, y1 = _dataset_years_range(ds)
        if y0 is None:
            continue
        if y1 is None:
            y1 = y0
        for y in range(max(PERIOD_START, int(y0)), min(PERIOD_END, int(y1)) + 1):
            if y in available and y not in by_year:
                by_year[y] = im
    out = {
        "all": _current_imagery_base(
            None, True, "all_built_years", "Current Esri imagery · all built years",
            "All built years are shown together, so the base map is current Esri imagery. "
            "Choose one built year for that year's dated Esri Wayback imagery.",
        )
    }
    for y in YEARS:
        if y not in available:
            out[str(y)] = _current_imagery_base(
                y, False, "no_built_dataset",
                f"Current Esri imagery (no built dataset for {y})",
                f"No built dataset exists for {y}; no historical map is assigned. "
                "Current Esri imagery is shown; OSM infrastructure follows that year's own snapshot.",
            )
        elif y in by_year:
            out[str(y)] = _imagery_for_year(y, by_year[y])
        else:
            out[str(y)] = _current_imagery_base(
                y, True, "current_fallback", "Current Esri imagery",
                f"Built dataset for {y} has no recorded historical imagery metadata; current Esri imagery is used.",
            )
    return out


def scope_meta(bundle: dict) -> dict:
    return {
        "period_start": PERIOD_START,
        "period_end": PERIOD_END,
        "years": YEARS,
        "available_years": bundle.get("available_years") or [],
        "missing_years": bundle.get("missing_years") or [],
        "year_catalog": year_catalog(bundle),
        "latest_year": bundle.get("latest_year"),
        "counts": bundle.get("counts"),
        "datasets": bundle.get("datasets"),
        "read_errors": bundle.get("read_errors") or [],
        "rules": {
            "site_match_km": SITE_MATCH_KM,
            "site_area_radius_km": SITE_AREA_RADIUS_KM,
            "catchments_m": list(CATCHMENTS_M),
            "thresholds_m": list(THRESHOLDS_M),
            "primary_threshold_m": PRIMARY_THRESHOLD_M,
            "decline_ratio": DECLINE_RATIO,
            "sections": SECTION_DEFS,
            "section_bands": {"north_min_lat": LAT_NORTH, "central_min_lat": LAT_CENTRAL},
            "urban_poi_500_threshold": URBAN_POI_500_THRESHOLD,
            "trusted_only_for_spatial": True,
        },
        "sources": {
            "events": "Existing built datasets: outputs/n1_events_clean.csv (read-only)",
            "hotspots": "Existing builds: build.json hotspots (read-only)",
            "segmentation": "Existing builds: outputs.segmentation rows (read-only)",
            "infrastructure": {
                "status": (bundle.get("infra") or {}).get("status"),
                "fetched_at": (bundle.get("infra") or {}).get("fetched_at"),
                "osm_base_timestamps": (bundle.get("infra") or {}).get("osm_base_timestamps"),
                "feature_count": (bundle.get("infra") or {}).get("feature_count"),
                "counts_by_type": (bundle.get("infra") or {}).get("counts_by_type"),
                "license": (bundle.get("infra") or {}).get("license"),
                "attribution": (bundle.get("infra") or {}).get("attribution"),
                "reason": (bundle.get("infra") or {}).get("reason"),
            },
            "controls": {
                "status": (bundle.get("controls") or {}).get("status"),
                "generated_at": (bundle.get("controls") or {}).get("generated_at"),
                "site_count": len((bundle.get("controls") or {}).get("sites") or []),
                "reason": (bundle.get("controls") or {}).get("reason"),
            },
            "road": bundle.get("road"),
        },
    }


# --------------------------------------------------------------------------- filter helpers
def _pct(n, d) -> float:
    try:
        d = float(d)
        return round(100.0 * float(n) / d, 1) if d > 0 else 0.0
    except (TypeError, ValueError):
        return 0.0


def parse_year(value, default=None) -> int | None:
    if value in (None, "", "all", "All"):
        return default
    try:
        y = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return y if PERIOD_START <= y <= PERIOD_END else default


def events_section(events: pd.DataFrame) -> pd.Series:
    lat = pd.to_numeric(events.get("latitude"), errors="coerce")
    return pd.Series(
        np.select([lat >= LAT_NORTH, lat >= LAT_CENTRAL], ["north", "central"], default="south"),
        index=events.index,
    ).where(lat.notna(), "unknown")


def filter_events(events: pd.DataFrame, year=None, district=None, category=None,
                  hotspot=None, section=None, ignore=()) -> pd.DataFrame:
    df = events
    if df is None or df.empty:
        return events.iloc[0:0] if events is not None else df
    if year is not None and "year" not in ignore:
        df = df[df["year"] == int(year)]
    if district and district != "all" and "district" not in ignore:
        df = df[df["district"] == district]
    if category and category != "all" and "category" not in ignore:
        df = df[df["category"] == category]
    if hotspot in ("in", "out") and "hotspot" not in ignore:
        df = df[df["in_hotspot"] == (hotspot == "in")]
    if section and section != "all" and "section" not in ignore:
        df = df[events_section(df) == section]
    return df


def _district_options(events: pd.DataFrame) -> list[dict]:
    if events.empty:
        return []
    grp = events.groupby("district").agg(crashes=("record_id", "size"), deaths=("deaths", "sum")).reset_index()
    grp = grp.sort_values(["crashes", "district"], ascending=[False, True])
    return [{"value": r.district, "label": r.district, "crashes": int(r.crashes)}
            for r in grp.itertuples()]


def _selected_year_missing(bundle: dict, year: int | None) -> bool:
    return year is not None and year not in set(bundle.get("available_years") or [])


def _crumb_meta(bundle: dict, extra: dict | None = None) -> dict:
    meta = {
        "period_start": PERIOD_START, "period_end": PERIOD_END,
        "available_years": bundle.get("available_years") or [],
        "missing_years": bundle.get("missing_years") or [],
        "latest_year": bundle.get("latest_year"),
        "rules": {
            "site_match_km": SITE_MATCH_KM,
            "site_area_radius_km": SITE_AREA_RADIUS_KM,
            "catchments_m": list(CATCHMENTS_M),
            "thresholds_m": list(THRESHOLDS_M),
            "decline_ratio": DECLINE_RATIO,
            "urban_poi_500_threshold": URBAN_POI_500_THRESHOLD,
            "trusted_only_for_spatial": True,
        },
        "sections": SECTION_DEFS,
        "setting_labels": SETTING_LABELS,
        "sources": scope_meta(bundle).get("sources"),
        "counts": bundle.get("counts"),
    }
    if extra:
        meta.update(extra)
    return meta


# --------------------------------------------------------------------------- Feature 1
def payload_accident_types(bundle: dict, year=None, district=None, category=None,
                           hotspot=None) -> dict:
    events = bundle["events"]
    year_sel = parse_year(year, None)
    if district in ("", "all", None):
        district_sel = "all"
    else:
        district_sel = str(district)
    cat_sel = category if category in CATEGORY_BY_KEY else "all"
    hs_sel = hotspot if hotspot in ("in", "out") else "all"
    year_missing = _selected_year_missing(bundle, year_sel)
    available = set(bundle.get("available_years") or [])

    view = filter_events(events, year=year_sel, district=district_sel, category=cat_sel, hotspot=hs_sel)
    n = int(len(view))
    deaths = int(view["deaths"].sum()) if n else 0
    injuries = int(view["injuries"].sum()) if n else 0
    basis_counts = {k: int((view["category_basis"] == k).sum()) for k in ("rule", "mixed", "unspecified", "empty")} if n else \
        {"rule": 0, "mixed": 0, "unspecified": 0, "empty": 0}
    rule_n = basis_counts["rule"]

    category_table = []
    for c in CATEGORY_DEFS:
        sub = view[view["category"] == c["key"]] if n else view
        cn = int(len(sub))
        category_table.append({
            "key": c["key"], "label": c["label"], "color": c["color"],
            "description": c["description"], "crashes": cn,
            "share_pct": _pct(cn, n),
            "deaths": int(sub["deaths"].sum()) if cn else 0,
            "injuries": int(sub["injuries"].sum()) if cn else 0,
            "fatal_crashes": int((sub["deaths"] > 0).sum()) if cn else 0,
            "mean_severity": round(float(sub["severity"].mean()), 2) if cn else 0.0,
            "deaths_per_100_crashes": round(100.0 * float(sub["deaths"].sum()) / cn, 1) if cn else 0.0,
            "in_hotspot": int(sub["in_hotspot"].sum()) if cn else 0,
            "in_hotspot_share_pct": _pct(int(sub["in_hotspot"].sum()) if cn else 0, cn),
            "basis_rule": int((sub["category_basis"] == "rule").sum()) if cn else 0,
        })

    top = max(category_table, key=lambda r: (r["crashes"], -CATEGORY_ORDER.index(r["key"]))) if category_table else None

    # ---- trend across years (year filter deliberately not applied)
    trend_base = filter_events(events, district=district_sel, category=cat_sel, hotspot=hs_sel)
    t_avail = set(bundle.get("available_years") or [])
    by_year = []
    series_counts = {k: [] for k in CATEGORY_ORDER}
    total_series = []
    for y in YEARS:
        has = (y in t_avail) and (not _selected_year_missing(bundle, year_sel) or True)
        if y not in t_avail:
            by_year.append({"year": y, "available": False, "total": None, "deaths": None,
                            "injuries": None, "categories": {}, "shares": {}})
            for k in CATEGORY_ORDER:
                series_counts[k].append(None)
            total_series.append(None)
            continue
        sub = trend_base[trend_base["year"] == y]
        yn = int(len(sub))
        cats = {k: int((sub["category"] == k).sum()) for k in CATEGORY_ORDER}
        for k in CATEGORY_ORDER:
            series_counts[k].append(cats[k])
        total_series.append(yn)
        by_year.append({
            "year": y, "available": True, "total": yn,
            "deaths": int(sub["deaths"].sum()), "injuries": int(sub["injuries"].sum()),
            "categories": cats, "shares": {k: _pct(cats[k], yn) for k in CATEGORY_ORDER},
        })
    trend = {
        "labels": [str(y) for y in YEARS],
        "available": [y in t_avail for y in YEARS],
        "totals": total_series,
        "by_year": by_year,
        "series": [{"key": c["key"], "label": c["label"], "color": c["color"],
                    "counts": series_counts[c["key"]]} for c in CATEGORY_DEFS],
        "note": "Year filter is not applied to the trend; district, category and hotspot-status filters are.",
    }

    # ---- district comparison (district filter not applied)
    dist_base = filter_events(events, year=year_sel, category=cat_sel, hotspot=hs_sel)
    by_district = []
    if not dist_base.empty:
        for dist, g in dist_base.groupby("district"):
            gn = int(len(g))
            cats = {k: int((g["category"] == k).sum()) for k in CATEGORY_ORDER}
            top_key = max(CATEGORY_ORDER, key=lambda k: (cats.get(k, 0), -CATEGORY_ORDER.index(k))) if gn else None
            by_district.append({
                "district": dist, "crashes": gn,
                "deaths": int(g["deaths"].sum()), "injuries": int(g["injuries"].sum()),
                "deaths_per_100_crashes": round(100.0 * float(g["deaths"].sum()) / gn, 1) if gn else 0.0,
                "in_hotspot": int(g["in_hotspot"].sum()),
                "categories": cats,
                "shares": {k: _pct(cats[k], gn) for k in CATEGORY_ORDER},
                "top_category": top_key,
                "top_category_label": CATEGORY_LABELS.get(top_key) if top_key else None,
            })
        by_district.sort(key=lambda r: (-r["crashes"], r["district"]))

    # ---- hotspot-status comparison (hotspot filter not applied)
    hs_base = filter_events(events, year=year_sel, district=district_sel, category=cat_sel)
    by_hotspot = []
    for key, label in (("in", "In exported top hotspots"), ("out", "Outside exported top hotspots")):
        sub = hs_base[hs_base["in_hotspot"] == (key == "in")] if not hs_base.empty else hs_base
        gn = int(len(sub))
        cats = {k: int((sub["category"] == k).sum()) for k in CATEGORY_ORDER} if gn else {k: 0 for k in CATEGORY_ORDER}
        by_hotspot.append({
            "key": key, "label": label, "crashes": gn,
            "share_pct": _pct(gn, int(len(hs_base))) if len(hs_base) else 0.0,
            "deaths": int(sub["deaths"].sum()) if gn else 0,
            "injuries": int(sub["injuries"].sum()) if gn else 0,
            "deaths_per_100_crashes": round(100.0 * float(sub["deaths"].sum()) / gn, 1) if gn else 0.0,
            "injuries_per_100_crashes": round(100.0 * float(sub["injuries"].sum()) / gn, 1) if gn else 0.0,
            "fatal_share_pct": _pct(int((sub["deaths"] > 0).sum()) if gn else 0, gn),
            "mean_severity": round(float(sub["severity"].mean()), 2) if gn else 0.0,
            "categories": cats, "shares": {k: _pct(cats[k], gn) for k in CATEGORY_ORDER},
        })

    # ---- raw value table (preserve original wording)
    raw_table = []
    if n:
        for raw_val, g in view.groupby("accident_type", dropna=False):
            raw_text = "" if raw_val is None or (isinstance(raw_val, float) and math.isnan(raw_val)) else str(raw_val)
            cl = classify_accident_type(raw_text)
            yrs = sorted(int(y) for y in g["year"].unique())
            raw_table.append({
                "raw": raw_text, "raw_display": raw_text if raw_text else "(empty)",
                "category": cl["key"], "category_label": cl["label"], "basis": cl["basis"],
                "reason": cl["reason"], "cues": cl["cues"],
                "crashes": int(len(g)), "share_pct": _pct(len(g), n),
                "deaths": int(g["deaths"].sum()), "injuries": int(g["injuries"].sum()),
                "years": yrs,
            })
        raw_table.sort(key=lambda r: (-r["crashes"], r["raw"]))

    notes = [
        "Classification is rule-based on the raw accident_type text only; the original field is kept unchanged and shown in the raw-values table.",
        "Generic collision wording with no mechanism cue stays in Other / unspecified — the classifier does not guess a mechanism.",
        "Reports naming conflicting mechanisms (for example pedestrian + run-off, rear-end + overturn) are placed in Other / mixed with the cues listed.",
        "A category with zero crashes in the current selection is still shown with a count of 0.",
    ]
    if year_missing and year_sel is not None:
        notes.insert(0, f"No built crash dataset covers {year_sel}. Totals are empty until that year is uploaded and built.")
    elif year_sel is None and available:
        notes.insert(0, f"All filters apply to the {min(available)}–{max(available)} available data; missing years "
                        f"({', '.join(str(y) for y in bundle.get('missing_years') or [])}) are marked 'No data' in trends.")

    return {
        "module": "accident_types",
        "meta": _crumb_meta(bundle, {"generated_at": bundle.get("generated_at")}),
        "filters": {"year": year_sel if year_sel is not None else "all", "district": district_sel,
                    "category": cat_sel, "hotspot": hs_sel,
                    "selected_year_missing": year_missing},
        "options": {
            "years": year_catalog(bundle),
            "districts": _district_options(events),
            "categories": CATEGORY_DEFS,
            "hotspot": [
                {"value": "all", "label": "All crashes"},
                {"value": "in", "label": "In exported top hotspots"},
                {"value": "out", "label": "Outside exported top hotspots"},
            ],
        },
        "headline": {
            "total_crashes": n, "deaths": deaths, "injuries": injuries,
            "rule_classified": rule_n, "rule_classified_pct": _pct(rule_n, n),
            "other_crashes": n - rule_n, "other_pct": _pct(n - rule_n, n),
            "mixed": basis_counts["mixed"], "unspecified": basis_counts["unspecified"],
            "empty": basis_counts["empty"], "basis": basis_counts,
            "raw_unique_values": len(raw_table),
            "top_category": ({"key": top["key"], "label": top["label"], "crashes": top["crashes"],
                              "share_pct": top["share_pct"]} if top and top["crashes"] else None),
            "selected_year_missing": year_missing,
            "coverage_note": ("No built data for selected year." if year_missing else
                              (f"{min(available)}–{max(available)} built data" if available else "No built datasets yet.")),
        },
        "category_table": category_table,
        "trend": trend,
        "by_district": by_district,
        "by_hotspot": by_hotspot,
        "raw_table": raw_table,
        "notes": notes,
    }


# --------------------------------------------------------------------------- Feature 3 helpers
def _site_yearly(site: dict, available_years: list[int]) -> list[dict]:
    avail = set(available_years)
    area_map = site.get("area_by_year") or {}
    members = site.get("members") or {}
    rows = []
    for y in YEARS:
        if y not in avail:
            rows.append({
                "year": y, "available": False, "is_hotspot": False, "rank": None,
                "hotspot_crashes": None, "hotspot_deaths": None, "hotspot_injuries": None,
                "hotspot_severity": None, "radius_m": None, "hotspot_main_place": None,
                "area_crashes": None, "area_deaths": None, "area_injuries": None,
                "area_fatal_crashes": None, "categories": {},
            })
            continue
        m = members.get(str(y))
        a = area_map.get(str(y)) or {}
        rows.append({
            "year": y, "available": True, "is_hotspot": m is not None,
            "rank": int(m["rank"]) if m else None,
            "hotspot_crashes": int(m["crashes"]) if m else None,
            "hotspot_deaths": int(m["deaths"]) if m else None,
            "hotspot_injuries": int(m["injuries"]) if m else None,
            "hotspot_severity": round(float(m.get("severity") or 0), 1) if m else None,
            "radius_m": round(float(m["radius_m"])) if m and m.get("radius_m") else None,
            "hotspot_main_place": m.get("main_place") if m else None,
            "area_crashes": int(a.get("crashes", 0)),
            "area_deaths": int(a.get("deaths", 0)),
            "area_injuries": int(a.get("injuries", 0)),
            "area_fatal_crashes": int(a.get("fatal_crashes", 0)),
            "categories": a.get("categories") or {},
        })
    return rows


def _site_status_note(site: dict, latest_year: int | None) -> str:
    status = site.get("status")
    if latest_year is None or status == "no_data":
        return "No built crash data is available yet."
    area = (site.get("area_by_year") or {}).get(str(latest_year), {})
    lc = int(area.get("crashes", 0))
    pk = int(site.get("area_peak_crashes") or 0)
    pky = site.get("area_peak_year")
    peak_txt = f"peak {pk} in {pky}" if pky else "no area crashes recorded"
    member = (site.get("members") or {}).get(str(latest_year))
    if status == "disappeared":
        return (f"Not in the {latest_year} exported top list (last ranked in {site.get('last_year')} at "
                f"#{site.get('latest_hotspot_rank')}). Area crashes within 1 km: {lc} in {latest_year} ({peak_txt}). "
                f"Leaving the top list is not proof of safety.")
    if status == "emerging":
        return (f"Hotspot in {latest_year} only at rank #{member['rank']} ({member['crashes']} crashes); not a hotspot in "
                f"the preceding available year. Area crashes within 1 km: {lc} in {latest_year} ({peak_txt}).")
    if status == "declining":
        ratio = int(round(100.0 * float(member["crashes"]) / max(1, site.get("peak_hotspot_crashes") or 1)))
        return (f"Still a hotspot in {latest_year} (#{member['rank']}, {member['crashes']} crashes) but the latest count "
                f"is {ratio}% of its peak of {site.get('peak_hotspot_crashes')} in {site.get('peak_hotspot_year')}. "
                f"Area crashes within 1 km: {lc} in {latest_year} ({peak_txt}).")
    if status == "persistent":
        return (f"Hotspot in {latest_year} (#{member['rank']}, {member['crashes']} crashes) and in the preceding available year; "
                f"latest count is at least 80% of its peak ({site.get('peak_hotspot_crashes')} in {site.get('peak_hotspot_year')}). "
                f"Area crashes within 1 km: {lc} in {latest_year} ({peak_txt}).")
    return ""


def _site_research_payload(site: dict, available_years: list[int], latest_year: int | None) -> dict:
    base = _site_public(site, include_profile=False)
    area_map = site.get("area_by_year") or {}
    agg = {"crashes": 0, "deaths": 0, "injuries": 0, "fatal_crashes": 0, "categories": {}}
    for y in available_years:
        a = area_map.get(str(y)) or {}
        agg["crashes"] += int(a.get("crashes", 0))
        agg["deaths"] += int(a.get("deaths", 0))
        agg["injuries"] += int(a.get("injuries", 0))
        agg["fatal_crashes"] += int(a.get("fatal_crashes", 0))
        for k, v in (a.get("categories") or {}).items():
            agg["categories"][k] = agg["categories"].get(k, 0) + int(v)
    base["yearly"] = _site_yearly(site, available_years)
    base["status_note"] = _site_status_note(site, latest_year)
    base["profile"] = {
        "infra": site.get("infra"),
        "road_geometry": site.get("road_geometry"),
        "landcover": site.get("landcover"),
        "setting_detail": site.get("setting_detail"),
        "control_site_id": site.get("control_site_id"),
        "area_totals": agg,
        "area_by_year": area_map,
    }
    return base


def _rankings_by_year(bundle: dict) -> list[dict]:
    sites = bundle.get("sites") or []
    hotspots = bundle.get("hotspots") or []
    available = bundle.get("available_years") or []
    lookup = {}
    site_by_id = {s["id"]: s for s in sites}
    for s in sites:
        for y, m in (s.get("members") or {}).items():
            lookup[(int(y), int(m["rank"]), m.get("dataset_id"))] = s["id"]
    catalog = {c["year"]: c for c in year_catalog(bundle)}
    out = []
    for y in YEARS:
        cat = catalog.get(y, {})
        if y not in available:
            out.append({"year": y, "available": False, "hotspots": [], "count": 0,
                        "n1_crashes": None, "n1_spatial_crashes": None, "n1_untrusted": None,
                        "n1_deaths": None, "n1_injuries": None,
                        "tracked": None})
            continue
        rows = [h for h in hotspots if h.get("year") == y]
        rows.sort(key=lambda h: (h["rank"] if h["rank"] is not None else 9999, -h["crashes"]))
        ranked = []
        for h in rows:
            sid = lookup.get((y, int(h["rank"]), h.get("dataset_id")))
            site = site_by_id.get(sid) if sid else None
            area = (site.get("area_by_year") or {}).get(str(y), {}) if site else {}
            ranked.append({
                "rank": h["rank"], "site_id": sid,
                "name": site.get("name") if site else h["main_place"],
                "main_place": h["main_place"], "district": h.get("district"),
                "lat": h["lat"], "lon": h["lon"], "radius_m": h.get("radius_m"),
                "crashes": h["crashes"], "deaths": h["deaths"], "injuries": h["injuries"],
                "severity": h.get("severity"),
                "area_crashes": int(area.get("crashes")) if area else None,
            })
        tracked = (bundle.get("tracked_area") or {}).get("tracked", {}).get(str(y))
        out.append({
            "year": y, "available": True, "hotspots": ranked, "count": len(ranked),
            "n1_crashes": cat.get("crashes"),
            # Trusted (spatially usable) crashes in the built year; this is the
            # denominator for the tracked-area share because untrusted rows
            # have no usable coordinates and cannot be placed in or out.
            "n1_spatial_crashes": (tracked or {}).get("n1_crashes"),
            "n1_untrusted": (int(cat.get("crashes") or 0) - int((tracked or {}).get("n1_crashes") or 0)),
            "n1_deaths": cat.get("deaths"), "n1_injuries": cat.get("injuries"),
            "tracked": tracked,
        })
    return out


def payload_hotspot_trends(bundle: dict, year=None, status=None, district=None,
                           section=None, only=None) -> dict:
    sites_all = bundle.get("sites") or []
    available = bundle.get("available_years") or []
    avail_set = set(available)
    latest_year = bundle.get("latest_year")
    focus_year = parse_year(year, latest_year)
    if focus_year is None:
        focus_year = latest_year
    focus_available = focus_year is not None and focus_year in avail_set
    status_sel = status if status in STATUS_BY_KEY else "all"
    district_sel = str(district) if district not in (None, "", "all") else "all"
    section_sel = section if section in SECTION_LABELS else "all"
    only_sel = only if only in ("hotspots",) else "all"

    def keep(s):
        if status_sel != "all" and s.get("status") != status_sel:
            return False
        if district_sel != "all" and s.get("district") != district_sel:
            return False
        if section_sel != "all" and s.get("section") != section_sel:
            return False
        if only_sel == "hotspots":
            if not focus_available or str(focus_year) not in (s.get("members") or {}):
                return False
        return True

    sites = [s for s in sites_all if keep(s)]
    site_payloads = [_site_research_payload(s, available, latest_year) for s in sites]

    rankings = _rankings_by_year(bundle)
    focus_ranking = next((r for r in rankings if r["year"] == focus_year), None) if focus_year is not None else None
    prev_years = [y for y in available if focus_year is not None and y < focus_year]
    prev_year = max(prev_years) if prev_years else None
    prev_ranking = next((r for r in rankings if r["year"] == prev_year), None) if prev_year else None
    cur_ids = {h["site_id"] for h in (focus_ranking or {}).get("hotspots", []) if h.get("site_id")}
    prev_ids = {h["site_id"] for h in (prev_ranking or {}).get("hotspots", []) if h.get("site_id")}
    new_ids = sorted(cur_ids - prev_ids) if focus_available and prev_year else []
    dropped_ids = sorted(prev_ids - cur_ids) if focus_available and prev_year else []

    # Tracked-area trend for the filtered sites (unique trusted crashes within 1 km of any of these sites)
    avail = set(available)
    events = bundle["events"]
    tracked_by_year = []
    tracked_cats = {c["key"]: [] for c in CATEGORY_DEFS}
    if not events.empty and sites:
        trusted = events[events["spatial_ok"]].reset_index(drop=True)
        if not trusted.empty:
            d = haversine_matrix_km([s["lat"] for s in sites], [s["lon"] for s in sites],
                                    trusted["latitude"].values, trusted["longitude"].values)
            near_any = (d <= SITE_AREA_RADIUS_KM).any(axis=0)
            near_ev = trusted[near_any]
        else:
            near_ev = trusted
        for y in YEARS:
            if y not in avail:
                tracked_by_year.append({"year": y, "available": False, "crashes": None,
                                        "deaths": None, "injuries": None, "categories": {}})
                for k in CATEGORY_ORDER:
                    tracked_cats[k].append(None)
                continue
            sub = near_ev[near_ev["year"] == y]
            n = int(len(sub))
            cats = {k: int((sub["category"] == k).sum()) for k in CATEGORY_ORDER}
            for k in CATEGORY_ORDER:
                tracked_cats[k].append(cats[k])
            tracked_by_year.append({
                "year": y, "available": True, "crashes": n,
                "deaths": int(sub["deaths"].sum()), "injuries": int(sub["injuries"].sum()),
                "categories": cats,
            })
    else:
        for y in YEARS:
            if y not in avail:
                tracked_by_year.append({"year": y, "available": False, "crashes": None,
                                        "deaths": None, "injuries": None, "categories": {}})
                for k in CATEGORY_ORDER:
                    tracked_cats[k].append(None)
                continue
            tracked_by_year.append({"year": y, "available": True, "crashes": 0, "deaths": 0,
                                    "injuries": 0, "categories": {k: 0 for k in CATEGORY_ORDER}})
            for k in CATEGORY_ORDER:
                tracked_cats[k].append(0)

    status_counts = {s["key"]: 0 for s in STATUS_DEFS}
    for s in sites_all:
        status_counts[s.get("status", "no_data")] = status_counts.get(s.get("status", "no_data"), 0) + 1
    filtered_status_counts = {s["key"]: 0 for s in STATUS_DEFS}
    for s in sites:
        filtered_status_counts[s.get("status", "no_data")] = filtered_status_counts.get(s.get("status", "no_data"), 0) + 1

    catalog = year_catalog(bundle)
    n1_by_year = [{"year": c["year"], "available": c["available"],
                   "crashes": c["crashes"] if c["available"] else None,
                   "deaths": c["deaths"] if c["available"] else None,
                   "injuries": c["injuries"] if c["available"] else None,
                   "hotspots": c["hotspots"] if c["available"] else None,
                   "trusted": c["trusted"] if c["available"] else None,
                   "untrusted": c["untrusted"] if c["available"] else None} for c in catalog]

    focus_view_tracked = None
    if focus_available:
        fv_row = next((r for r in tracked_by_year if r["year"] == focus_year and r.get("available")), None)
        if fv_row is not None:
            focus_view_tracked = {
                "year": focus_year, "crashes": fv_row["crashes"],
                "deaths": fv_row["deaths"], "injuries": fv_row["injuries"],
            }
    focus_geo_n1 = (focus_ranking or {}).get("n1_spatial_crashes") if focus_available else None
    area_share_focus_view = (_pct(focus_view_tracked["crashes"], focus_geo_n1)
                             if (focus_view_tracked is not None and focus_geo_n1) else 0.0)

    districts = sorted({s["district"] for s in sites_all if s.get("district")})
    district_options = [{"value": d, "label": d,
                         "count": sum(1 for s in sites_all if s.get("district") == d)} for d in districts]
    notes = [
        "Hotspots are matched across years by coordinates: rows within 1 km form one site, with at most one hotspot row per year (the higher-crash row wins if a year has two).",
        "Status is judged at the latest available year " + (f"({latest_year})" if latest_year else "") +
        ": persistent/declining compare the latest hotspot count with the site's peak; emerging was absent in the previous available year.",
        "Area crash counts use all trusted crashes (not only hotspot-ranked ones) within 1 km of the site centroid for each year, so a drop out of the top list can be read against actual crashes.",
        "The tracked-area share uses trusted geocoded crashes for both numerator and denominator. Untrusted reports have no usable coordinates and are excluded from both; their count is shown per ranking year.",
        "Focus-year tracked-area counts and share reflect the current site filters (district, section, status, only). The exported yearly ranking always lists every site's rank for that year.",
        "Leaving the top-N hotspot list is not proof of safety — rankings depend on how many hotspots the build exported and on that year's crash total.",
    ]
    year_imagery = year_imagery_catalog(bundle)
    focus_imagery = (year_imagery.get(str(focus_year)) if focus_year is not None else None) or year_imagery["all"]
    focus_infra = _bundle_infra_for_year(bundle, focus_year)
    notes.append(
        "Base-map imagery follows the selected focus year: built years use that year's dated Esri "
        "World Imagery Wayback tile URL from their build.json; years without a built dataset use current "
        "Esri imagery without inventing a historical map."
    )
    notes.append(_infra_snapshot_note(focus_infra))
    if _selected_year_missing(bundle, focus_year) and focus_year is not None:
        notes.insert(0, f"No built dataset covers {focus_year}. The yearly ranking for that year is empty; status still refers to the latest available year ({latest_year}).")

    infra_layers, all_infra_mapped_total = _bundle_infra_layers(bundle, focus_year)

    return {
        "module": "hotspot_trends",
        "meta": _crumb_meta(bundle, {"generated_at": bundle.get("generated_at")}),
        "filters": {"year": focus_year, "status": status_sel, "district": district_sel,
                    "section": section_sel, "only": only_sel,
                    "focus_year_available": focus_available},
        "options": {
            "years": catalog,
            "statuses": STATUS_DEFS,
            "districts": district_options,
            "sections": SECTION_DEFS,
            "only": [{"value": "all", "label": "All tracked sites"},
                     {"value": "hotspots", "label": "Only hotspots in selected year"}],
            "categories": CATEGORY_DEFS,
            "infra_types": INFRA_TYPES,
        },
        "headline": {
            "sites_total": len(sites_all),
            "sites_in_view": len(sites),
            "focus_year": focus_year,
            "focus_year_available": focus_available,
            "hotspots_in_focus_year": len(cur_ids) if focus_available else 0,
            "status_counts_all": status_counts,
            "status_counts_filtered": filtered_status_counts,
            "new_site_ids": new_ids,
            "dropped_site_ids": dropped_ids,
            "prev_year": prev_year,
            "latest_year": latest_year,
            "area_radius_km": SITE_AREA_RADIUS_KM,
            "match_km": SITE_MATCH_KM,
            # Share of trusted geocoded N1 crashes in the focus year within 1 km
            # of any tracked site IN VIEW (current filters).  Same population in
            # numerator and denominator; untrusted rows without usable
            # coordinates are excluded.
            "area_share_of_n1_focus_pct": area_share_focus_view,
            "area_share_basis": "Within the current site filter, share of trusted geocoded N1 crashes in the focus year within 1 km of any filtered tracked site; untrusted rows (no usable location) are excluded from both numerator and denominator.",
            "tracked_in_view_focus": focus_view_tracked,
            "focus_year_geocoded_crashes": focus_geo_n1,
        },
        "focus_year": dict(
            focus_ranking or {"year": focus_year, "available": False, "hotspots": [], "count": 0},
            tracked_in_view=focus_view_tracked,
            area_share_of_n1_pct=area_share_focus_view,
        ),
        "yearly_rankings": rankings,
        "status_definitions": STATUS_DEFS,
        "sites": site_payloads,
        "n1_by_year": n1_by_year,
        "tracked_trend": {
            "labels": [str(y) for y in YEARS],
            "available": [y in avail for y in YEARS],
            "by_year": tracked_by_year,
            "series": [{"key": c["key"], "label": c["label"], "color": c["color"],
                        "counts": tracked_cats[c["key"]]} for c in CATEGORY_DEFS],
            "site_ids": [s["id"] for s in sites],
            "note": "Unique trusted crashes within 1 km of any site in the current filter (year filter not applied).",
        },
        "map": {
            "infra_layers": infra_layers,
            "all_infra_mapped_total": all_infra_mapped_total,
            "infra_snapshot": _infra_snapshot_payload(focus_infra, detail=False),
            "imagery": focus_imagery,
            "default_imagery": year_imagery["all"],
            "year_imagery": year_imagery,
        },
        "notes": notes,
    }


# --------------------------------------------------------------------------- stats helpers
def _chi_square(table) -> dict:
    if _scipy_stats is None:
        return {"valid": False, "reason": "scipy is not installed"}
    try:
        arr = np.asarray(table, dtype=float)
        if arr.ndim != 2 or arr.shape[0] < 2:
            return {"valid": False, "reason": "Not enough groups"}
        arr = arr[:, arr.sum(axis=0) > 0]
        if arr.shape[1] < 2 or arr.sum() <= 0:
            return {"valid": False, "reason": "Not enough non-empty categories"}
        chi2, p, dof, expected = _scipy_stats.chi2_contingency(arr, correction=False)
        return {
            "valid": True, "test": "Chi-square test of independence",
            "chi2": round(float(chi2), 2), "dof": int(dof), "p": round(float(p), 5),
            "expected_lt_5_pct": round(float((expected < 5).mean() * 100.0), 1),
            "note": "Exploratory test; expected counts below 5 are common at these sample sizes.",
        }
    except Exception as exc:
        return {"valid": False, "reason": str(exc)}


def _mann_whitney(a, b) -> dict:
    if _scipy_stats is None:
        return {"valid": False, "reason": "scipy is not installed"}
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    a = a[np.isfinite(a)]
    b = b[np.isfinite(b)]
    if len(a) < 2 or len(b) < 2:
        return {"valid": False, "reason": "Not enough observations"}
    try:
        res = _scipy_stats.mannwhitneyu(a, b, alternative="two-sided")
        return {"valid": True, "test": "Mann–Whitney U (two-sided)", "statistic": round(float(res.statistic), 2),
                "p": round(float(res.pvalue), 5), "n_a": int(len(a)), "n_b": int(len(b))}
    except Exception as exc:
        return {"valid": False, "reason": str(exc)}


def _bh_fdr(pvals) -> list[float | None]:
    """Benjamini-Hochberg adjusted q-values aligned with the input list."""
    valid = [i for i, v in enumerate(pvals) if v is not None and math.isfinite(float(v))]
    m = len(valid)
    q: list[float | None] = [None] * len(pvals)
    if not m:
        return q
    order = sorted(valid, key=lambda i: (float(pvals[i]), i))
    running = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        val = min(running, float(pvals[i]) * m / rank)
        running = val
        q[i] = round(min(1.0, max(0.0, val)), 6)
    return q


def _wilcoxon(diffs) -> dict:
    if _scipy_stats is None:
        return {"valid": False, "reason": "scipy is not installed"}
    d = np.asarray(diffs, dtype=float)
    d = d[np.isfinite(d)]
    nz = d[np.abs(d) > 1e-12]
    if len(nz) < 5:
        return {"valid": False, "reason": f"Only {len(nz)} non-zero pairs (need 5+)"}
    try:
        res = _scipy_stats.wilcoxon(nz, alternative="two-sided", zero_method="wilcox")
        return {"valid": True, "test": "Wilcoxon signed-rank (two-sided, paired)", "statistic": round(float(res.statistic), 2),
                "p": round(float(res.pvalue), 6), "n_pairs": int(len(nz))}
    except Exception as exc:
        return {"valid": False, "reason": str(exc)}


# --------------------------------------------------------------------------- Feature 4
# Curated tags carried in the F4 map payload so clicking any mapped feature can
# show its name, OSM provenance and basic identifying tags.  They do not change
# any count or distance statistic.
_INFRA_MAP_TAG_KEYS = (
    "ref", "operator", "brand", "highway", "amenity", "landuse", "railway", "barrier",
    "junction", "public_transport", "building", "shop", "surface", "layer", "lanes",
    "oneway", "bridge", "toll", "place",
)
_INFRA_NAME_VARIANT_KEYS = (
    "name", "name:en", "name:bn", "alt_name", "old_name", "official_name", "short_name",
)


def _infra_map_feature(f: dict) -> dict:
    """Lightweight map payload for one deduplicated OSM infrastructure feature."""
    gtype = str(f.get("geometry_type") or "point").lower()
    if gtype not in ("point", "line", "polygon"):
        gtype = "point"
    coords = f.get("coords") or [[f["lat"], f["lon"]]]
    parts = f.get("parts")
    raw_tags = f.get("tags") if isinstance(f.get("tags"), dict) else {}
    name = str(f.get("name") or "").strip()
    variants = []
    for key in _INFRA_NAME_VARIANT_KEYS:
        val = str(raw_tags.get(key) or "").strip()
        if val and val != name and val not in variants:
            variants.append(val)
    tags = {}
    for key in _INFRA_MAP_TAG_KEYS:
        val = raw_tags.get(key)
        if val is None:
            continue
        sval = str(val).strip()
        if sval:
            tags[key] = sval[:80]
    feat = {
        "lat": f["lat"], "lon": f["lon"], "name": name,
        "name_variants": variants, "tags": tags,
        "osm_type": f.get("osm_type"), "osm_id": f.get("osm_id"),
        "subtype": f.get("subtype"), "geometry_type": gtype, "coords": coords,
        "n_members": int(f.get("n_members") or 1),
    }
    if isinstance(parts, list) and parts:
        feat["parts"] = parts
    return feat


def _infra_mapped_counts(infra_data: dict) -> dict:
    """Physical mapped feature count per infrastructure type (deduplicated)."""
    if infra_data.get("status") != "ok":
        return {}
    indexes = infra_data.get("indexes") or {}
    if indexes:
        return {t: int(len(indexes.get(t, []))) for t in INFRA_KEYS}
    features_by_type = infra_data.get("features_by_type") or {}
    return {t: int(len(features_by_type.get(t, []))) for t in INFRA_KEYS}


def _infra_layers_payload(infra_data: dict, mapped_counts: dict | None = None) -> tuple[list[dict], int]:
    """All 12 mapped OSM infrastructure layers with real geometry + popup details.

    Shared by F4, F2 and F3 so every research map draws the same 12 clickable
    infrastructure types from the read-only OSM snapshot.  Adding popup details
    never changes any count or distance statistic.
    """
    if mapped_counts is None:
        mapped_counts = _infra_mapped_counts(infra_data)
    features_by_type = infra_data.get("features_by_type") or {}
    layers = []
    for t in INFRA_TYPES:
        key = t["key"]
        layers.append({
            "key": key, "label": t["label"], "short": t["short"],
            "color": INFRA_COLORS[key], "low_coverage": key in LOW_COVERAGE_TYPES,
            "mapped_count": int(mapped_counts.get(key, 0)),
            "features": [_infra_map_feature(f) for f in features_by_type.get(key, [])],
        })
    total = sum(int(v) for v in mapped_counts.values())
    return layers, total


def _bundle_infra_for_year(bundle: dict, year=None) -> dict:
    """Return the OSM infrastructure snapshot bundle entry for a map year."""
    if year in (None, "", "all", "All"):
        return bundle.get("infra") or {}
    y = _infra_year_request(year)
    if y is None:
        return bundle.get("infra") or {}
    infra_by_year = bundle.get("infra_by_year") or {}
    if infra_by_year.get(str(y)) is not None:
        return infra_by_year[str(y)]
    data_dir = bundle.get("data_dir")
    return (load_infrastructure(data_dir, year=y) if data_dir else None) or {}


def _bundle_infra_layers(bundle: dict, year=None) -> tuple[list[dict], int]:
    infra_data = _bundle_infra_for_year(bundle, year)
    if infra_data.get("status") != "ok":
        return [], 0
    return _infra_layers_payload(infra_data, _infra_mapped_counts(infra_data))


def payload_infrastructure(bundle: dict, year=None, district=None, category=None,
                           hotspot=None, infra=None, threshold=None) -> dict:
    """Accident-type and road-infrastructure spatial-association module.

    Crash-level straight-line distances (km) from every trusted crash to the
    nearest mapped feature of each type.  Thresholds are fixed at 100 m / 250 m
    / 500 m / 1 km.  Association is descriptive only — no causal claim is made.
    """
    events = bundle["events"]
    year_sel = parse_year(year, None)
    infra_data = _bundle_infra_for_year(bundle, year_sel)
    district_sel = str(district) if district not in (None, "", "all") else "all"
    cat_sel = category if category in CATEGORY_BY_KEY else "all"
    hs_sel = hotspot if hotspot in ("in", "out") else "all"
    infra_sel = infra if infra in INFRA_BY_KEY else "market"
    try:
        thr_sel = int(threshold) if int(threshold) in THRESHOLDS_M else PRIMARY_THRESHOLD_M
    except (TypeError, ValueError):
        thr_sel = PRIMARY_THRESHOLD_M
    year_missing = _selected_year_missing(bundle, year_sel)

    view = filter_events(events, year=year_sel, district=district_sel, category=cat_sel, hotspot=hs_sel)
    n_view = int(len(view))
    spatial = view[view["spatial_ok"]].reset_index(drop=True) if n_view else view
    n_spatial = int(len(spatial))
    excluded_untrusted = int((~view["trusted"]).sum()) if n_view else 0
    excluded_invalid = int((view["trusted"] & ~view["spatial_ok"]).sum()) if n_view else 0

    catalog = year_catalog(bundle)
    year_imagery = year_imagery_catalog(bundle)
    selected_imagery = (year_imagery.get(str(year_sel)) if year_sel is not None else year_imagery["all"]) or year_imagery["all"]
    mapped_counts = _infra_mapped_counts(infra_data)
    raw_mapped_counts = {t: int((infra_data.get("raw_counts_by_type") or {}).get(t, 0))
                         for t in INFRA_KEYS} if infra_data.get("raw_counts_by_type") else {}
    options = {
        "years": catalog,
        "districts": _district_options(events),
        "categories": CATEGORY_DEFS,
        "hotspot": [
            {"value": "all", "label": "All crashes"},
            {"value": "in", "label": "In exported top hotspots"},
            {"value": "out", "label": "Outside exported top hotspots"},
        ],
        "infra_types": [{
            "key": t["key"], "label": t["label"], "short": t["short"],
            "color": INFRA_COLORS[t["key"]],
            "low_coverage": t["key"] in LOW_COVERAGE_TYPES,
            "coverage_note": t["coverage"], "mapped_count": mapped_counts.get(t["key"], 0),
            "raw_mapped_count": raw_mapped_counts.get(t["key"], mapped_counts.get(t["key"], 0)),
        } for t in INFRA_TYPES],
        "thresholds": [{"value": t, "label": f"{t} m"} for t in THRESHOLDS_M],
    }
    base_filters = {"year": year_sel if year_sel is not None else "all", "district": district_sel,
                    "category": cat_sel, "hotspot": hs_sel, "infra": infra_sel,
                    "threshold": thr_sel, "selected_year_missing": year_missing}
    meta = _crumb_meta(bundle, {"generated_at": bundle.get("generated_at")})

    if infra_data.get("status") != "ok":
        reason = infra_data.get("reason") or "Infrastructure snapshot unavailable."
        return {
            "module": "infrastructure", "available": False, "reason": reason,
            "meta": meta, "filters": base_filters, "options": options,
            "headline": {
                "crashes_in_view": n_view, "spatial_crashes_used": n_spatial,
                "excluded_untrusted": excluded_untrusted, "excluded_invalid_coordinates": excluded_invalid,
                "infra_available": False, "selected_year_missing": year_missing,
                "infra_snapshot": _infra_snapshot_payload(infra_data),
            },
            "infra_table": [], "selected": None, "by_category": [], "by_district": [],
            "by_hotspot": [], "trend": None,
            "map": {
                "crashes": [], "infra_features": [], "infra_layers": [],
                "infra_snapshot": _infra_snapshot_payload(infra_data, detail=False),
                "imagery": selected_imagery,
                "default_imagery": year_imagery["all"],
                "year_imagery": year_imagery,
            },
            "limitations": [reason, "Spatial association only — no causal claims are made."],
            "notes": [reason],
        }

    indexes = infra_data["indexes"]
    units = (unit_vectors(spatial["latitude"].values, spatial["longitude"].values).reshape(-1, 3)
             if n_spatial else np.zeros((0, 3)))
    years_avail = set(bundle.get("available_years") or [])
    spatial_deaths = spatial["deaths"].to_numpy() if n_spatial else np.zeros(0)
    spatial_injuries = spatial["injuries"].to_numpy() if n_spatial else np.zeros(0)
    spatial_cat = spatial["category"].to_numpy() if n_spatial else np.zeros(0, dtype=object)
    spatial_hs = spatial["in_hotspot"].to_numpy() if n_spatial else np.zeros(0, dtype=bool)

    def _near_stats(mask):
        cnt = int(mask.sum())
        return {
            "crashes": cnt, "share_pct": _pct(cnt, n_spatial),
            "deaths": int(spatial_deaths[mask].sum()),
            "injuries": int(spatial_injuries[mask].sum()),
            "fatal_crashes": int((spatial_deaths[mask] > 0).sum()),
            "in_hotspot": int(spatial_hs[mask].sum()),
            "categories": {k: int((spatial_cat[mask] == k).sum()) for k in CATEGORY_ORDER},
        }

    infra_table = []
    selected_dist = None
    for t in INFRA_TYPES:
        key = t["key"]
        idx = indexes[key]
        if n_spatial and len(idx):
            d_km, _nearest_idx = idx.nearest(units)
        else:
            d_km = np.full(n_spatial, np.inf)
        if key == infra_sel:
            selected_dist = d_km
        near = {}
        for thr in THRESHOLDS_M:
            near[str(thr)] = _near_stats(d_km <= thr / 1000.0)
        finite = d_km[np.isfinite(d_km)] if n_spatial else np.zeros(0)
        infra_table.append({
            "key": key, "label": t["label"], "short": t["short"],
            "coverage_note": t["coverage"], "low_coverage": key in LOW_COVERAGE_TYPES,
            "mapped_count": int(len(idx)),
            "raw_mapped_count": raw_mapped_counts.get(key, int(len(idx))),
            "dedupe_removed": max(0, raw_mapped_counts.get(key, int(len(idx))) - int(len(idx))),
            "nearest_km": {
                "mean": round(float(finite.mean()), 3) if len(finite) else None,
                "median": round(float(np.median(finite)), 3) if len(finite) else None,
                "p25": round(float(np.percentile(finite, 25)), 3) if len(finite) else None,
                "p75": round(float(np.percentile(finite, 75)), 3) if len(finite) else None,
                "max": round(float(finite.max()), 3) if len(finite) else None,
            },
            "near": near,
        })

    d_sel = selected_dist if selected_dist is not None else np.full(n_spatial, np.inf)
    near_mask = d_sel <= thr_sel / 1000.0 if n_spatial else np.zeros(0, dtype=bool)
    sel_meta = INFRA_BY_KEY[infra_sel]
    near_sel_total = int(near_mask.sum())

    # ---- by category for the selected feature + threshold
    by_category = []
    group_rows = [("all", "All crashes", "#12211e",
                   np.ones(n_spatial, dtype=bool) if n_spatial else np.zeros(0, dtype=bool))]
    for c in CATEGORY_DEFS:
        group_rows.append((c["key"], c["label"], c["color"],
                           (spatial_cat == c["key"]) if n_spatial else np.zeros(0, dtype=bool)))
    for key, label, color, grp in group_rows:
        tot = int(grp.sum())
        nr = int((grp & near_mask).sum())
        dist = d_sel[grp] if n_spatial else np.zeros(0)
        dist = dist[np.isfinite(dist)]
        by_category.append({
            "key": key, "label": label, "color": color,
            "all_crashes": tot, "all_share_pct": _pct(tot, n_spatial),
            "near_crashes": nr, "near_share_pct": _pct(nr, n_spatial),
            "share_of_category_near_pct": _pct(nr, tot),
            "all_deaths": int(spatial_deaths[grp].sum()) if n_spatial else 0,
            "near_deaths": int(spatial_deaths[grp & near_mask].sum()) if n_spatial else 0,
            "near_injuries": int(spatial_injuries[grp & near_mask].sum()) if n_spatial else 0,
            "near_fatal_crashes": int((spatial_deaths[grp & near_mask] > 0).sum()) if n_spatial else 0,
            "near_within_100m": int((grp & (d_sel <= 0.1)).sum()) if n_spatial else 0,
            "median_nearest_km": round(float(np.median(dist)), 3) if len(dist) else None,
        })
    cat_counts = np.array([[int((near_mask & (spatial_cat == c["key"])).sum()),
                            int((~near_mask & (spatial_cat == c["key"])).sum())]
                           for c in CATEGORY_DEFS], dtype=float) if n_spatial else np.zeros((0, 2))
    mix_test = _chi_square(cat_counts.T) if n_spatial and near_sel_total else \
        {"valid": False, "reason": "No crashes within the selected threshold"}
    cat_mix_note = ("Exploratory chi-square compares the accident-type mix of crashes within the threshold with "
                    "crashes farther away. It measures spatial association only and does not establish causation.")

    # ---- by district and hotspot status
    by_district = []
    if n_spatial:
        dist_arr = spatial["district"].to_numpy()
        for dist_name in sorted(set(dist_arr)):
            mask_d = dist_arr == dist_name
            tot = int(mask_d.sum())
            nr = int((mask_d & near_mask).sum())
            dd = d_sel[mask_d & np.isfinite(d_sel)]
            by_district.append({
                "district": dist_name, "crashes": tot, "near_crashes": nr,
                "near_share_pct": _pct(nr, tot),
                "deaths": int(spatial_deaths[mask_d].sum()),
                "near_deaths": int(spatial_deaths[mask_d & near_mask].sum()),
                "median_nearest_km": round(float(np.median(dd)), 3) if len(dd) else None,
            })
        by_district.sort(key=lambda r: (-r["crashes"], r["district"]))
    by_hotspot = []
    for key, label in (("in", "In exported top hotspots"), ("out", "Outside exported top hotspots")):
        mask_h = spatial_hs == (key == "in") if n_spatial else np.zeros(0, dtype=bool)
        tot = int(mask_h.sum())
        nr = int((mask_h & near_mask).sum())
        dd = d_sel[mask_h & np.isfinite(d_sel)] if n_spatial else np.zeros(0)
        by_hotspot.append({
            "key": key, "label": label, "crashes": tot, "near_crashes": nr,
            "near_share_pct": _pct(nr, tot),
            "deaths": int(spatial_deaths[mask_h].sum()) if n_spatial else 0,
            "near_deaths": int(spatial_deaths[mask_h & near_mask].sum()) if n_spatial else 0,
            "median_nearest_km": round(float(np.median(dd)), 3) if len(dd) else None,
        })

    # ---- yearly trend for selected infra type (year filter deliberately ignored)
    trend_view = filter_events(events, district=district_sel, category=cat_sel, hotspot=hs_sel)
    trend_spatial = trend_view[trend_view["spatial_ok"]].reset_index(drop=True) if not trend_view.empty else trend_view
    t_units = (unit_vectors(trend_spatial["latitude"].values, trend_spatial["longitude"].values).reshape(-1, 3)
               if len(trend_spatial) else np.zeros((0, 3)))
    if len(trend_spatial) and len(indexes[infra_sel]):
        t_dist, _ = indexes[infra_sel].nearest(t_units)
    else:
        t_dist = np.full(len(trend_spatial), np.inf)
    t_years = trend_spatial["year"].to_numpy() if len(trend_spatial) else np.zeros(0, dtype=int)
    trend_thresholds = {}
    for thr in THRESHOLDS_M:
        near_series, total_series, deaths_series, injuries_series = [], [], [], []
        for y in YEARS:
            if y not in years_avail:
                near_series.append(None); total_series.append(None)
                deaths_series.append(None); injuries_series.append(None)
                continue
            ym = t_years == y
            near_ym = ym & (t_dist <= thr / 1000.0)
            near_series.append(int(near_ym.sum()) if len(trend_spatial) else 0)
            total_series.append(int(ym.sum()) if len(trend_spatial) else 0)
            deaths_series.append(int(trend_spatial.loc[near_ym, "deaths"].sum()) if len(trend_spatial) else 0)
            injuries_series.append(int(trend_spatial.loc[near_ym, "injuries"].sum()) if len(trend_spatial) else 0)
        trend_thresholds[str(thr)] = {"near": near_series, "total": total_series,
                                      "near_deaths": deaths_series, "near_injuries": injuries_series}
    trend = {
        "infra": infra_sel, "infra_label": sel_meta["label"], "years": YEARS,
        "labels": [str(y) for y in YEARS],
        "available": [y in years_avail for y in YEARS],
        "thresholds": trend_thresholds,
        "note": "Year filter is not applied to the trend; district, category and hotspot-status filters are.",
    }

    # ---- map payload (crashes used in spatial stats + every mapped infrastructure type)
    map_crashes = []
    for i, row in spatial.iterrows():
        dval = float(d_sel[i])
        map_crashes.append({
            "lat": round(float(row["latitude"]), 6), "lon": round(float(row["longitude"]), 6),
            "category": row["category"], "category_label": row["category_label"],
            "year": int(row["year"]), "district": row["district"],
            "deaths": int(row["deaths"]), "injuries": int(row["injuries"]),
            "nearest_km": round(dval, 3) if math.isfinite(dval) else None,
            "near": bool(near_mask[i]),
            "place": row["village_area"] or row["police_station"] or "",
        })
    features_by_type = infra_data.get("features_by_type") or {}
    selected_features = [_infra_map_feature(f) for f in features_by_type.get(infra_sel, [])]
    infra_layers, all_infra_mapped_total = _infra_layers_payload(infra_data, mapped_counts)

    low_cov = [f"{INFRA_BY_KEY[k]['short']} ({mapped_counts.get(k, 0)} mapped)" for k in
               ("uturn", "commercial_area", "intersection", "market")]
    limitations = [
        "Spatial association only: distances are straight-line from crash coordinates to mapped features; nothing here shows that a feature caused a crash.",
        "No traffic-volume or exposure denominator is available, so 'near' crash shares cannot be converted into crash risk per vehicle or per trip.",
        f"OSM mapping completeness varies by type and place. The {mapped_counts.get(infra_sel, 0)} physical {sel_meta['short'].lower()} features"
        + (f" (deduplicated from {int((infra_data.get('raw_counts_by_type') or {}).get(infra_sel, 0))} raw OSM elements)" if infra_data.get("raw_counts_by_type") else "")
        + " in the snapshot are what OSM maps, not a verified field inventory.",
        "Railway level crossings are restricted to mapped railway=level_crossing nodes shared by both an N1 highway way and a railway way; crossings on side, service or yard roads near N1 are excluded, and dual-carriageway N1 crossings within 100 m are merged into one physical crossing.",
        "U-turns combine tagged turning_loop/turning_circle elements with N1 median U-turns mapped as paired one-way *_link crossovers between opposing one-way N1 carriageways (20-120 m links, merged per site); a lone unnamed crossover link is treated as a junction slip and excluded, so unmapped or differently mapped U-turns are not counted.",
        "Features are deduplicated physical items with representative point/line/polygon geometry; distances are exact great-circle point-to-geometry distances (not centroid distances) and don't prove a feature caused or prevented a crash.",
        "Manual pins added on the map are user annotations stored separately from the OSM snapshot; they are never included in OSM counts, distance indexes, charts or any statistic, and the OSM snapshot stays read-only.",
        "Low-coverage types to read with caution: " + ", ".join(low_cov) + ".",
        "Distances are straight-line, not travel distance along the highway.",
        f"Spatial statistics use trusted geocodes only; {excluded_untrusted + excluded_invalid} crash(es) in this view were excluded "
        f"({excluded_untrusted} untrusted geocode, {excluded_invalid} invalid coordinates).",
        "Trends ignore the year filter; all other filters apply. Years without a built dataset are shown as 'No data'.",
        "An accident type near a feature describes where crashes happen — it does not estimate what would change if the feature were removed or added.",
        "Base-map imagery follows the selected map year: built years use that year's dated Esri World Imagery "
        "Wayback tile URL recorded in its own build.json, while the all-built-years view and years without a built dataset "
        "use current Esri imagery.",
        _infra_snapshot_note(infra_data),
    ]
    if year_missing and year_sel is not None:
        limitations.insert(0, f"No built crash dataset covers {year_sel}; the view is empty for that year.")
    if infra_data.get("snapshot_kind") == "fallback":
        snap_note = _infra_snapshot_note(infra_data)
        if snap_note in limitations:
            limitations.remove(snap_note)
        limitations.insert(1 if (year_missing and year_sel is not None) else 0, snap_note)

    return {
        "module": "infrastructure",
        "available": True,
        "meta": meta,
        "filters": base_filters,
        "options": options,
        "headline": {
            "crashes_in_view": n_view, "spatial_crashes_used": n_spatial,
            "excluded_untrusted": excluded_untrusted, "excluded_invalid_coordinates": excluded_invalid,
            "selected_infra": infra_sel, "selected_infra_label": sel_meta["label"],
            "selected_threshold_m": thr_sel,
            "near_crashes": near_sel_total, "near_share_pct": _pct(near_sel_total, n_spatial),
            "near_deaths": int(spatial_deaths[near_mask].sum()) if n_spatial else 0,
            "near_injuries": int(spatial_injuries[near_mask].sum()) if n_spatial else 0,
            "selected_infra_mapped_count": mapped_counts.get(infra_sel, 0),
            "selected_infra_low_coverage": infra_sel in LOW_COVERAGE_TYPES,
            "selected_year_missing": year_missing,
            "infra_snapshot": _infra_snapshot_payload(infra_data),
            "coverage_note": ("No built data for selected year." if year_missing else
                              (f"{min(years_avail)}–{max(years_avail)} built data" if years_avail else "No built datasets yet.")),
        },
        "infra_table": infra_table,
        "selected": {
            "infra": infra_sel, "label": sel_meta["label"], "threshold_m": thr_sel,
            "low_coverage": infra_sel in LOW_COVERAGE_TYPES, "coverage_note": sel_meta["coverage"],
            "near_crashes": near_sel_total, "mix_test": mix_test, "mix_test_note": cat_mix_note,
            "median_nearest_km": next((r["nearest_km"]["median"] for r in infra_table if r["key"] == infra_sel), None),
        },
        "by_category": by_category,
        "by_district": by_district,
        "by_hotspot": by_hotspot,
        "trend": trend,
        "map": {
            "crashes": map_crashes,
            "infra_features": selected_features,
            "infra_layers": infra_layers,
            "infra_snapshot": _infra_snapshot_payload(infra_data, detail=False),
            "selected_infra": infra_sel,
            "selected_infra_color": INFRA_COLORS[infra_sel],
            "threshold_m": thr_sel,
            "infra_mapped_total": mapped_counts.get(infra_sel, 0),
            "all_infra_mapped_total": all_infra_mapped_total,
            "imagery": selected_imagery,
            "default_imagery": year_imagery["all"],
            "year_imagery": year_imagery,
        },
        "limitations": limitations,
        "notes": limitations[:4],
    }


# --------------------------------------------------------------------------- Feature 2
def _dist_stats(values) -> dict:
    vals = []
    for v in values:
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if math.isfinite(f):
            vals.append(f)
    n = len(vals)
    if not n:
        return {"n": 0, "mean": None, "median": None, "p25": None, "p75": None,
                "min": None, "max": None, "sum": 0.0}
    arr = np.asarray(vals, dtype=float)
    return {
        "n": n, "mean": round(float(arr.mean()), 3), "median": round(float(np.median(arr)), 3),
        "p25": round(float(np.percentile(arr, 25)), 3), "p75": round(float(np.percentile(arr, 75)), 3),
        "min": round(float(arr.min()), 3), "max": round(float(arr.max()), 3),
        "sum": round(float(arr.sum()), 3),
    }


def _paired_comparison(pairs: list[dict], get_h, get_c) -> dict:
    hs, cs, diffs = [], [], []
    higher = lower = ties = 0
    for p in pairs:
        try:
            a = get_h(p)
            b = get_c(p)
        except Exception:
            a = b = None
        if a is None or b is None:
            continue
        try:
            a = float(a)
            b = float(b)
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(a) and math.isfinite(b)):
            continue
        hs.append(a)
        cs.append(b)
        d = a - b
        diffs.append(d)
        if abs(d) <= 1e-12:
            ties += 1
        elif d > 0:
            higher += 1
        else:
            lower += 1
    out = {
        "n_pairs": len(pairs), "n_available": len(hs),
        "hotspot": _dist_stats(hs), "control": _dist_stats(cs),
        "hotspot_higher": higher, "hotspot_lower": lower, "ties": ties,
        "diff_median": None, "diff_mean": None, "pct_diff_median": None,
        "test": None,
    }
    if hs:
        mh = float(np.median(hs))
        mc = float(np.median(cs))
        out["diff_median"] = round(mh - mc, 3)
        out["diff_mean"] = round(float(np.mean(hs)) - float(np.mean(cs)), 3)
        out["pct_diff_median"] = round(100.0 * (mh - mc) / mc, 1) if abs(mc) > 1e-12 else None
        out["test"] = _wilcoxon(diffs)
    return out


def _lc_pct(side: dict, *keys) -> float | None:
    lc = side.get("landcover") or {}
    if lc.get("status") != "ok":
        return None
    shares = lc.get("shares") or {}
    vals = []
    for k in keys:
        v = shares.get(k)
        if v is None:
            return None
        try:
            vals.append(float(v))
        except (TypeError, ValueError):
            return None
    return round(sum(vals), 2)


def _infra_total_500(side: dict) -> float | None:
    inf = side.get("infra") or {}
    block = inf.get("500")
    if not isinstance(block, dict):
        return None
    return float(sum(int(block.get(k) or 0) for k in INFRA_KEYS))


def _median_metric(pairs: list[dict], side: str, getter):
    vals = []
    for p in pairs:
        try:
            v = getter(p[side], p)
        except Exception:
            v = None
        if v is not None:
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            if math.isfinite(v):
                vals.append(v)
    return round(float(np.median(vals)), 2) if vals else None


ROAD_COMPARISON_SPECS = [
    {"key": "curvature_deg_per_km", "label": "N1 curvature", "unit": "degrees of bend per km",
     "source": "OSM N1 centreline (road_cache_N1.json), 2 km buffer",
     "help": "Total absolute bearing change along mapped N1 centreline vertices per km of centreline inside a 2 km buffer. Both mapped carriageways are included."},
    {"key": "sharp_turns_ge_30deg", "label": "Sharp turns (≥30°)", "unit": "turns in 2 km buffer",
     "source": "OSM N1 centreline (road_cache_N1.json), 2 km buffer",
     "help": "Count of N1 centreline vertices inside the buffer with a bearing change of at least 30°."},
    {"key": "n1_length_km", "label": "N1 mapped length", "unit": "km in 2 km buffer",
     "source": "OSM N1 centreline (road_cache_N1.json), 2 km buffer", "context_only": True,
     "help": "Length of mapped N1 centreline inside the 2 km buffer around the site coordinate (context for curvature, which is normalised per km). Context only, not tested: controls lie on the resampled centreline while hotspot coordinates are crash centroids, so this length is a construction artifact."},
    {"key": "n1_nearest_m", "label": "Distance to N1 centreline", "unit": "metres",
     "source": "OSM N1 centreline (road_cache_N1.json)", "context_only": True,
     "help": "Straight-line distance from the site coordinate to the nearest cached N1 vertex (grid spacing ~10–100 m). Context only: hotspot site coordinates are crash centroids while control coordinates lie on the resampled N1 centreline, so the difference is a construction artifact and is not tested as a road-geometry contrast."},
]

UNAVAILABLE_COMPARISONS = [
    {"key": "road_width_m", "label": "Carriageway width", "group": "road_geometry",
     "reason": "Not available: neither the crash data nor the OSM N1 centreline cache has road-width measurements, and OSM width tags are too sparse to measure."},
    {"key": "median_width_m", "label": "Median / divider width", "group": "road_geometry",
     "reason": "Not available: no median-width measurements exist for hotspot or control sites."},
    {"key": "traffic_volume", "label": "Traffic volume / exposure", "group": "exposure",
     "reason": "Not available: no traffic counts, pedestrian counts or exposure denominators exist in the uploaded data."},
    {"key": "speed_limit", "label": "Posted speed limit", "group": "exposure",
     "reason": "Not available: speed-limit data are not in the crash fields or the OSM snapshot."},
]

LANDCOVER_COMPARISON_SPECS = [
    {"key": "building", "label": "Built-up: building cover", "keys": ("building",), "unit": "% of circle", "derived": False},
    {"key": "built_up_proxy", "label": "Built-up: buildings + other paved", "keys": ("building", "paved_other"), "unit": "% of circle", "derived": True},
    {"key": "tree", "label": "Tree cover", "keys": ("tree",), "unit": "% of circle", "derived": False},
    {"key": "vegetation_proxy", "label": "Vegetation: trees + grass", "keys": ("tree", "grass"), "unit": "% of circle", "derived": True},
    {"key": "grass", "label": "Grass / open vegetation", "keys": ("grass",), "unit": "% of circle", "derived": False},
    {"key": "water", "label": "Water", "keys": ("water",), "unit": "% of circle", "derived": False},
    {"key": "cropland", "label": "Cropland / agriculture", "keys": ("cropland",), "unit": "% of circle", "derived": False},
    {"key": "road", "label": "Road surface", "keys": ("road",), "unit": "% of circle", "derived": False},
    {"key": "bare_land", "label": "Bare land", "keys": ("bare_land",), "unit": "% of circle", "derived": False},
]


def _crash_level_compare(events: pd.DataFrame, district_sel: str, section_sel: str) -> dict:
    """Crash-level contrast: crashes inside exported hotspot circles vs outside."""
    df = events[events["spatial_ok"]] if not events.empty else events
    excluded_untrusted = int((~events["trusted"]).sum()) if not events.empty else 0
    if not df.empty:
        if district_sel != "all":
            df = df[df["district"] == district_sel]
        if section_sel != "all":
            sec = events_section(df)
            df = df[sec == section_sel]
    groups = []
    for key, label in (("in", "Inside exported hotspot circles"),
                       ("out", "Outside exported hotspot circles")):
        sub = df[df["in_hotspot"] == (key == "in")] if not df.empty else df
        n = int(len(sub))
        cats = {k: int((sub["category"] == k).sum()) for k in CATEGORY_ORDER} if n else {k: 0 for k in CATEGORY_ORDER}
        deaths = int(sub["deaths"].sum()) if n else 0
        injuries = int(sub["injuries"].sum()) if n else 0
        groups.append({
            "key": key, "label": label, "crashes": n,
            "deaths": deaths, "injuries": injuries,
            "fatal_crashes": int((sub["deaths"] > 0).sum()) if n else 0,
            "deaths_per_100_crashes": _pct(deaths, n),
            "injuries_per_100_crashes": _pct(injuries, n),
            "mean_severity": round(float(sub["severity"].mean()), 2) if n else None,
            "categories": cats,
            "shares": {k: _pct(cats[k], n) for k in CATEGORY_ORDER},
        })
    g_in = df[df["in_hotspot"]] if not df.empty else df
    g_out = df[~df["in_hotspot"]] if not df.empty else df
    table = np.array([[int(g_in["category"].eq(k).sum()), int(g_out["category"].eq(k).sum())]
                      for k in CATEGORY_ORDER], dtype=float) if len(df) else np.zeros((0, 2))
    tests = {
        "category_mix": _chi_square(table.T) if len(g_in) and len(g_out) else
        {"valid": False, "reason": "Need crashes in both groups"},
        "deaths_per_crash": _mann_whitney(g_in["deaths"].to_numpy(), g_out["deaths"].to_numpy())
        if len(g_in) >= 2 and len(g_out) >= 2 else {"valid": False, "reason": "Need crashes in both groups"},
        "severity": _mann_whitney(g_in["severity"].to_numpy(), g_out["severity"].to_numpy())
        if len(g_in) >= 2 and len(g_out) >= 2 else {"valid": False, "reason": "Need crashes in both groups"},
    }
    for t in tests.values():
        t["descriptive_only"] = True
        t["inferential"] = False
    return {
        "groups": groups,
        "tests": tests,
        "crashes_used": int(len(df)),
        "excluded_untrusted": excluded_untrusted,
        "descriptive_only": True,
        "inferential": False,
        "note": ("Crash-level contrast compares trusted crashes inside exported hotspot circles with trusted crashes "
                 "elsewhere on N1 (district and highway-section filters apply; urban/rural setting does not). "
                 "The 'outside' group includes crashes near hotspots that fell outside the exported circles, and "
                 "hotspots were selected for crash clustering, so this contrast is descriptive only — the p-values "
                 "describe separation between groups and are not inferential significance tests."),
    }


_F2_SEGMENTATION_NOTE = (
    "Hotspot land-cover shares in a year view come from that ranked year's hotspot segmentation row "
    "(members[year].seg), so they are year-specific. Matched controls were segmented once with the matched "
    "hotspot's latest circle radius and imagery year; control land cover in every year view is that same "
    "latest-matched value, is not year-specific, and appears only in years when the hotspot site was ranked."
)


def _f2_year_hotspot_landcover(member: dict, site_id: str, year: int) -> dict:
    seg = member.get("seg") or None
    lc = dict(landcover_from_seg(
        seg, member.get("radius_m"), scope="hotspot radius",
        fallback_reason=f"No land-cover segmentation row for {site_id} in {year}.",
    ))
    lc["year"] = int(year)
    lc["hotspot_rank"] = int(member["rank"]) if member.get("rank") is not None else None
    lc["year_specific"] = True
    lc["segmentation_source"] = "hotspot_member_year_seg"
    if lc.get("status") == "ok":
        lc["note"] = (
            f"Year-specific segmentation for the {year} ranked hotspot circle "
            f"(imagery year {lc.get('imagery_year') or '—'}, radius {lc.get('radius_m') or '—'} m)."
        )
    else:
        lc["note"] = "No year-specific segmentation row for this ranked year; shares are not estimated."
    return lc


def _f2_control_landcover_payload(raw) -> dict:
    lc = dict(raw) if isinstance(raw, dict) else {
        "status": "unavailable", "reason": "No control-site land cover.",
    }
    lc["control_segmentation"] = True
    lc["year_specific"] = False
    lc["segmentation_source"] = "control_singleton_latest_matched"
    lc["note"] = (
        "Latest-matched control segmentation (imagery year "
        f"{lc.get('imagery_year') or '—'}, radius {lc.get('radius_m') or '—'} m) reused from the matched "
        "hotspot's latest circle; NOT segmented for this specific year and not year-specific."
    )
    return lc


def payload_hotspot_controls(bundle: dict, district=None, section=None, setting=None) -> dict:
    """Feature 2 — hotspot sites vs matched non-hotspot N1 control sites."""
    events = bundle["events"]
    infra_data = bundle.get("infra") or {}
    controls = bundle.get("controls") or {}
    sites = bundle.get("sites") or []
    available_years = bundle.get("available_years") or []
    missing_years = bundle.get("missing_years") or [y for y in YEARS if y not in set(available_years)]
    latest_year = bundle.get("latest_year")
    district_sel = str(district) if district not in (None, "", "all") else "all"
    section_sel = section if section in SECTION_LABELS else "all"
    setting_sel = setting if setting in ("urban", "rural") else "all"
    base_filters = {"district": district_sel, "section": section_sel, "setting": setting_sel}
    catalog = year_catalog(bundle)
    infra_layers, all_infra_mapped_total = _bundle_infra_layers(bundle)
    base_infra_data = _bundle_infra_for_year(bundle, None)
    year_imagery = year_imagery_catalog(bundle)
    infra_view_cache: dict[str, dict] = {}

    def infra_view(y):
        """Per-year OSM snapshot metadata/layers for F2 map year chips (cached)."""
        key = str(y)
        if key not in infra_view_cache:
            data_y = _bundle_infra_for_year(bundle, y)
            if data_y.get("status") == "ok":
                layers_y, total_y = _infra_layers_payload(data_y, _infra_mapped_counts(data_y))
            else:
                layers_y, total_y = [], 0
            infra_view_cache[key] = {
                "data": data_y, "layers": layers_y, "total": total_y,
                "meta": _infra_snapshot_payload(data_y, detail=False),
                "note": _infra_snapshot_note(data_y),
            }
        return infra_view_cache[key]

    crash_level = _crash_level_compare(events, district_sel, section_sel)

    if controls.get("status") != "ok" or not controls.get("sites"):
        reason = controls.get("reason") or "Matched control sites are unavailable."
        fallback_crashes = [{
            "lat": round(float(r["latitude"]), 6), "lon": round(float(r["longitude"]), 6),
            "in_hotspot": bool(r["in_hotspot"]), "category": r["category"],
            "year": int(r["year"]), "deaths": int(r["deaths"]),
        } for _, r in (events[events["spatial_ok"]].iterrows() if not events.empty else [])]
        fallback_year_counts = Counter(int(cr["year"]) for cr in fallback_crashes)
        fallback_views = {}
        avail_set = set(available_years)
        for y in YEARS:
            has = y in avail_set
            iv = infra_view(y)
            view = {
                "year": y, "available": has,
                "state": "built" if has else "no_built_dataset",
                "status_note": "Built dataset" if has else "No built dataset",
                "active_pair_ids": [], "active_pair_count": 0,
                "ranked_site_count": 0, "ranked_site_ids": [],
                "matched_site_ids": [], "unmatched_site_ids": [], "filtered_out_site_ids": [],
                "crash_count": int(fallback_year_counts.get(y, 0)) if has else 0,
                "hotspots": [], "controls": [], "links": [],
                "imagery": year_imagery[str(y)],
                "segmentation_note": _F2_SEGMENTATION_NOTE,
                "infra_layers": iv["layers"],
                "all_infra_mapped_total": iv["total"],
                "infra_snapshot": iv["meta"],
                "notes": ([reason, iv["note"]] if has else [
                    f"No built crash dataset exists for {y}. Hotspot, control, link and crash layers are empty and nothing is estimated.",
                    iv["note"],
                    f"Base map for {y}: current Esri imagery (no historical map is assigned because no built dataset exists).",
                ]),
            }
            fallback_views[str(y)] = view
        return {
            "module": "hotspot_controls", "available": False, "reason": reason,
            "meta": _crumb_meta(bundle, {"generated_at": bundle.get("generated_at")}),
            "filters": base_filters,
            "options": {"districts": [], "sections": SECTION_DEFS,
                        "settings": [{"value": "urban", "label": SETTING_LABELS["urban"]},
                                     {"value": "rural", "label": SETTING_LABELS["rural"]}],
                        "infra_types": INFRA_TYPES, "catchments_m": list(CATCHMENTS_M)},
            "headline": {
                "controls_status": "unavailable", "hotspot_sites_total": len(sites),
                "control_sites_total": 0, "matched_pairs_total": 0, "pairs_in_view": 0,
                "landcover_pairs_available": 0, "latest_year": latest_year,
                "available_years": available_years, "reason": reason,
            },
            "crash_level": crash_level,
            "pairs": [], "comparisons": [], "unavailable_metrics": UNAVAILABLE_COMPARISONS,
            "strata": {"by_district": [], "by_section": [], "by_setting": []},
            "map": {
                "hotspots": [], "controls": [], "links": [], "crashes": fallback_crashes,
                "infra_layers": infra_layers,
                "all_infra_mapped_total": all_infra_mapped_total,
                "infra_snapshot": _infra_snapshot_payload(base_infra_data, detail=False),
                "year_catalog": catalog,
                "year_views": fallback_views,
                "year_imagery": year_imagery,
                "default_imagery": year_imagery["all"],
                "available_years": available_years,
                "missing_years": missing_years,
                "segmentation_note": _F2_SEGMENTATION_NOTE,
            },
            "controls_meta": {"status": "unavailable", "reason": reason},
            "notes": [reason,
                      "Run research_build_controls.py to generate data/research/control_sites.json for the matched comparison.",
                      "The crash-level in/out hotspot contrast above still works from the existing build outputs."],
        }

    control_sites = [c for c in controls["sites"] if c.get("lat") is not None and c.get("lon") is not None]
    control_by_id = {c.get("site_id"): c for c in control_sites}
    control_by_match = {c.get("matched_site_id"): c for c in control_sites}
    site_by_id = {s["id"]: s for s in sites}

    # ---- crash history within 1 km of each control (trusted crashes, all built years)
    trusted = events[events["spatial_ok"]].reset_index(drop=True) if not events.empty else events
    control_area = {}
    if control_sites and len(trusted):
        d = haversine_matrix_km([c["lat"] for c in control_sites], [c["lon"] for c in control_sites],
                                trusted["latitude"].values, trusted["longitude"].values)
        tr_years = trusted["year"].to_numpy(dtype=int) if len(trusted) else np.zeros(0, dtype=int)
        tr_deaths = trusted["deaths"].to_numpy() if len(trusted) else np.zeros(0)
        tr_injuries = trusted["injuries"].to_numpy() if len(trusted) else np.zeros(0)
        years_control = sorted(set(int(y) for y in available_years) | set(int(y) for y in pd.unique(tr_years)))
        for i, c in enumerate(control_sites):
            m = d[i] <= SITE_AREA_RADIUS_KM
            sub = trusted[m]
            ly = sub[sub["year"] == latest_year] if latest_year is not None else sub.iloc[0:0]
            area_by_year = {}
            for y in years_control:
                ym = m & (tr_years == y)
                area_by_year[str(y)] = {
                    "crashes": int(ym.sum()),
                    "deaths": int(tr_deaths[ym].sum()),
                    "injuries": int(tr_injuries[ym].sum()),
                    "fatal_crashes": int((tr_deaths[ym] > 0).sum()),
                }
            control_area[c["site_id"]] = {
                "area_crashes_all": int(len(sub)),
                "area_deaths_all": int(sub["deaths"].sum()) if len(sub) else 0,
                "area_injuries_all": int(sub["injuries"].sum()) if len(sub) else 0,
                "area_crashes_latest": int(len(ly)),
                "area_by_year": area_by_year,
            }

    pairs = []
    for s in sites:
        c = control_by_match.get(s["id"])
        if c is None:
            continue
        p_district = s.get("district") or "Unspecified"
        p_section = s.get("section") or "unknown"
        p_setting = s.get("setting") or "unknown"
        if district_sel != "all" and p_district != district_sel:
            continue
        if section_sel != "all" and p_section != section_sel:
            continue
        if setting_sel != "all" and p_setting != setting_sel:
            continue
        # Hotspot area totals across available years
        agg = {"crashes": 0, "deaths": 0, "injuries": 0}
        for y in available_years:
            a = (s.get("area_by_year") or {}).get(str(y)) or {}
            agg["crashes"] += int(a.get("crashes", 0))
            agg["deaths"] += int(a.get("deaths", 0))
            agg["injuries"] += int(a.get("injuries", 0))
        sep = haversine_km(s["lat"], s["lon"], c["lat"], c["lon"])
        ca = control_area.get(c["site_id"], {"area_crashes_all": 0, "area_deaths_all": 0,
                                             "area_injuries_all": 0, "area_crashes_latest": 0,
                                             "area_by_year": {}})
        lc_h = s.get("landcover") or {"status": "unavailable", "reason": "No land-cover segmentation row for this site."}
        lc_c = c.get("landcover") or {"status": "unavailable", "reason": "No control-site land cover."}
        pairs.append({
            "pair_id": f"P{len(pairs) + 1:02d}",
            "district": p_district, "section": p_section, "setting": p_setting,
            "separation_km": round(float(sep), 2),
            "hotspot": {
                "site_id": s["id"], "name": s.get("name"), "lat": s["lat"], "lon": s["lon"],
                "latest_rank": s.get("latest_hotspot_rank"), "latest_crashes": s.get("latest_hotspot_crashes"),
                "peak_crashes": s.get("peak_hotspot_crashes"), "years_seen": s.get("years_seen"),
                "status": s.get("status"), "status_label": s.get("status_label"),
                "radius_m": (lc_h.get("radius_m") if isinstance(lc_h, dict) else None) or
                            (s.get("members", {}).get(str(s.get("last_year"))) or {}).get("radius_m"),
                "area_crashes_all": agg["crashes"], "area_deaths_all": agg["deaths"],
                "area_injuries_all": agg["injuries"], "area_crashes_latest": int(s.get("area_latest_crashes") or 0),
                "road_geometry": s.get("road_geometry") or {},
                "infra": s.get("infra"),
                "landcover": lc_h, "landcover_year": s.get("landcover_year"),
                "setting_detail": s.get("setting_detail"),
            },
            "control": {
                "site_id": c.get("site_id"), "name": c.get("name"),
                "lat": c["lat"], "lon": c["lon"], "district": c.get("district"),
                "district_source": c.get("district_source"), "section": c.get("section"),
                "setting": c.get("setting"), "separation_km": round(float(sep), 2),
                "hotspot_min_distance_km": c.get("hotspot_min_distance_km"),
                "nearest_hotspot_site_id": c.get("nearest_hotspot_site_id"),
                "area_crashes_all": ca["area_crashes_all"], "area_deaths_all": ca["area_deaths_all"],
                "area_injuries_all": ca["area_injuries_all"], "area_crashes_latest": ca["area_crashes_latest"],
                "area_by_year": ca.get("area_by_year", {}),
                "road_geometry": c.get("road_geometry") or {},
                "infra": c.get("infra"),
                "landcover": lc_c, "landcover_year": (lc_c.get("imagery_year") if isinstance(lc_c, dict) else None),
                "setting_detail": c.get("setting_detail"),
            },
        })

    n_pairs = len(pairs)
    # ---- paired comparisons: road geometry
    comparisons = []
    road_avail = [p for p in pairs if (p["hotspot"]["road_geometry"] or {}).get("status") == "ok"
                  and (p["control"]["road_geometry"] or {}).get("status") == "ok"]
    for spec in ROAD_COMPARISON_SPECS:
        key = spec["key"]
        comp = _paired_comparison(
            road_avail,
            lambda p, k=key: (p["hotspot"]["road_geometry"] or {}).get(k),
            lambda p, k=key: (p["control"]["road_geometry"] or {}).get(k),
        )
        comp.update({
            "key": key, "label": spec["label"], "group": "road_geometry", "unit": spec["unit"],
            "source": spec["source"], "help": spec["help"],
            "availability": "measured" if comp["n_available"] else "unavailable",
            "reason": None if comp["n_available"] else "Road geometry could not be computed for these pairs.",
            "n_pairs": n_pairs, "n_available_pairs": comp["n_available"],
        })
        if spec.get("context_only"):
            comp["context_only"] = True
            comp["descriptive_only"] = True
            comp["inferential"] = False
            comp["test"] = {
                "valid": False,
                "reason": "Not tested — context only: hotspot coordinates are crash centroids while controls lie on the N1 centreline, so this buffer-dependent metric reflects how the two site coordinates were constructed.",
            }
        comparisons.append(comp)

    # ---- paired comparisons: infrastructure counts by catchment
    for t in INFRA_TYPES:
        tkey = t["key"]
        for catch in CATCHMENTS_M:
            def _get(side, tk=tkey, ck=catch):
                inf = side.get("infra") or {}
                block = inf.get(str(ck))
                if not isinstance(block, dict):
                    return None
                return block.get(tk)
            comp = _paired_comparison(pairs, lambda p: _get(p["hotspot"]), lambda p: _get(p["control"]))
            proxy_overlap = tkey in POI_TYPES
            comp.update({
                "key": f"infra_{tkey}_{catch}m",
                "label": f"{t['short']} within {catch} m",
                "short_label": t["short"], "infra_key": tkey, "catchment_m": catch,
                "group": "infrastructure", "unit": "mapped features (count)",
                "source": "OpenStreetMap snapshot (data/research/infrastructure_osm.json)",
                "help": f"Mapped {t['short'].lower()} features within a {catch} m radius of the site point. {t['coverage']}",
                "coverage_note": t["coverage"], "low_coverage": tkey in LOW_COVERAGE_TYPES,
                "setting_proxy_overlap": proxy_overlap,
                "descriptive_only": proxy_overlap,
                "inferential": not proxy_overlap,
                "availability": "measured" if comp["n_available"] else "unavailable",
                "reason": None if comp["n_available"] else "Infrastructure snapshot unavailable for these pairs.",
                "n_pairs": n_pairs, "n_available_pairs": comp["n_available"],
            })
            if proxy_overlap:
                comp["test"] = {
                    "valid": False,
                    "reason": ("Not tested — circular with matching: urban/rural setting is defined by mapped "
                               f"{'/'.join(POI_TYPES)} features within 500 m, so this contrast is mechanically tied to the matched setting."),
                }
            comparisons.append(comp)

    # ---- paired comparisons: land cover
    lc_avail = [p for p in pairs if (p["hotspot"]["landcover"] or {}).get("status") == "ok"
                and (p["control"]["landcover"] or {}).get("status") == "ok"]
    lc_reason = None
    if not lc_avail and n_pairs:
        if any((p["control"]["landcover"] or {}).get("status") != "ok" for p in pairs):
            lc_reason = "Control-site land cover was not segmented (see controls metadata); hotspot land cover is available separately."
        else:
            lc_reason = "No paired land-cover data available."
    for spec in LANDCOVER_COMPARISON_SPECS:
        keys = spec["keys"]
        comp = _paired_comparison(lc_avail,
                                  lambda p, ks=keys: _lc_pct(p["hotspot"], *ks),
                                  lambda p, ks=keys: _lc_pct(p["control"], *ks))
        avail = "measured" if comp["n_available"] and comp["n_available"] == n_pairs else \
            ("partial" if comp["n_available"] else "unavailable")
        comp.update({
            "key": f"landcover_{spec['key']}", "lc_key": spec["key"], "label": spec["label"],
            "group": "landcover", "unit": spec["unit"], "derived": spec["derived"],
            "source": "Same satellite segmentation model applied to the hotspot circle (latest segmentation year) and the matched control circle",
            "help": "Satellite land-cover share inside the mapped circle (hotspots: their own hotspot circle; controls: the matched hotspot's radius and imagery year).",
            "availability": avail, "reason": None if comp["n_available"] else lc_reason,
            "n_pairs": n_pairs, "n_available_pairs": comp["n_available"],
        })
        comparisons.append(comp)

    # ---- paired comparisons: crash history around the two sites (descriptive only)
    for key, label, get_h, get_c in (
        ("area_crashes_all", "Crashes within 1 km (all built years)", lambda p: p["hotspot"]["area_crashes_all"], lambda p: p["control"]["area_crashes_all"]),
        ("area_deaths_all", "Deaths within 1 km (all built years)", lambda p: p["hotspot"]["area_deaths_all"], lambda p: p["control"]["area_deaths_all"]),
        ("area_injuries_all", "Injuries within 1 km (all built years)", lambda p: p["hotspot"]["area_injuries_all"], lambda p: p["control"]["area_injuries_all"]),
        ("area_crashes_latest", f"Crashes within 1 km in latest year ({latest_year})", lambda p: p["hotspot"]["area_crashes_latest"], lambda p: p["control"]["area_crashes_latest"]),
    ):
        comp = _paired_comparison(pairs, get_h, get_c)
        comp.update({
            "key": key, "label": label, "group": "crash_burden", "unit": "crashes / deaths / injuries",
            "source": f"Trusted geocoded crashes, {min(available_years) if available_years else ''}–{max(available_years) if available_years else ''}, 1 km radius",
            "help": "Crash history around site coordinates. Hotspot sites were selected for crash clustering, so this contrast is descriptive and selection-related — not an independent estimate of hotspot effect.",
            "selection_related": True, "descriptive_only": True, "inferential": False,
            "availability": "measured" if comp["n_available"] else "unavailable",
            "reason": None if comp["n_available"] else "No trusted crashes available near these pairs.",
            "n_pairs": n_pairs, "n_available_pairs": comp["n_available"],
        })
        comp["test"] = {
            "valid": False,
            "reason": "Not tested — descriptive only: hotspot sites were selected for crash clustering (and controls are matched non-hotspot locations), so the difference is selection-related.",
        }
        comparisons.append(comp)

    # ---- BH FDR across valid inferential paired tests only
    inferential = [c for c in comparisons
                   if (c.get("test") or {}).get("valid")
                   and not c.get("descriptive_only")
                   and not c.get("context_only")
                   and not c.get("selection_related")
                   and not c.get("setting_proxy_overlap")]
    for c in comparisons:
        t = c.get("test") or {}
        t.setdefault("q", None)
        t.setdefault("fdr_significant_05", False)
        t.setdefault("nominal_significant_05", bool(t.get("valid") and (t.get("p") or 1.0) < 0.05))
    qvals = _bh_fdr([(c["test"] or {}).get("p") for c in inferential])
    m_inf = len(inferential)
    for c, qv in zip(inferential, qvals):
        c["test"]["q"] = qv
        c["test"]["q_method"] = "Benjamini-Hochberg FDR"
        c["test"]["q_family_size"] = m_inf
        c["test"]["fdr_significant_05"] = bool(qv is not None and qv < 0.05)
        c["test"]["nominal_significant_05"] = bool((c["test"].get("p") or 1.0) < 0.05)

    # ---- strata summaries
    def _stratum_rows(attr):
        rows = []
        values = sorted({p[attr] for p in pairs})
        for val in values:
            sub = [p for p in pairs if p[attr] == val]
            if attr == "section":
                label = SECTION_LABELS.get(val, val)
            elif attr == "setting":
                label = SETTING_LABELS.get(val, val)
            else:
                label = val
            rows.append({
                "value": val, "label": label, "pairs": len(sub),
                "hotspot": {
                    "area_crashes_median": _median_metric(sub, "hotspot", lambda s, p: s.get("area_crashes_all")),
                    "curvature_median": _median_metric(sub, "hotspot", lambda s, p: (s.get("road_geometry") or {}).get("curvature_deg_per_km")),
                    "infra_500_median": _median_metric(sub, "hotspot", lambda s, p: _infra_total_500(s)),
                    "building_pct_median": _median_metric(sub, "hotspot", lambda s, p: _lc_pct(s, "building")),
                },
                "control": {
                    "area_crashes_median": _median_metric(sub, "control", lambda s, p: s.get("area_crashes_all")),
                    "curvature_median": _median_metric(sub, "control", lambda s, p: (s.get("road_geometry") or {}).get("curvature_deg_per_km")),
                    "infra_500_median": _median_metric(sub, "control", lambda s, p: _infra_total_500(s)),
                    "building_pct_median": _median_metric(sub, "control", lambda s, p: _lc_pct(s, "building")),
                },
            })
        return rows

    strata = {"by_district": _stratum_rows("district"), "by_section": _stratum_rows("section"),
              "by_setting": _stratum_rows("setting")}

    # ---- map
    map_hotspots = []
    map_controls = []
    map_links = []
    for p in pairs:
        h, c = p["hotspot"], p["control"]
        map_hotspots.append({
            "site_id": h["site_id"], "pair_id": p["pair_id"], "name": h["name"],
            "lat": h["lat"], "lon": h["lon"], "district": p["district"], "section": p["section"],
            "setting": p["setting"], "radius_m": h.get("radius_m"),
            "latest_rank": h.get("latest_rank"), "latest_crashes": h.get("latest_crashes"),
            "area_crashes_all": h.get("area_crashes_all"),
            "status": h.get("status"), "status_label": h.get("status_label"),
        })
        map_controls.append({
            "site_id": c["site_id"], "pair_id": p["pair_id"], "matched_site_id": h["site_id"],
            "name": c["name"], "lat": c["lat"], "lon": c["lon"], "district": p["district"],
            "section": p["section"], "setting": p["setting"],
            "district_source": c.get("district_source"), "separation_km": p["separation_km"],
            "area_crashes_all": c.get("area_crashes_all"),
            "landcover_status": (c.get("landcover") or {}).get("status"),
        })
        map_links.append({
            "pair_id": p["pair_id"], "hotspot_id": h["site_id"], "control_id": c["site_id"],
            "h_lat": h["lat"], "h_lon": h["lon"], "c_lat": c["lat"], "c_lon": c["lon"],
            "separation_km": p["separation_km"], "section": p["section"], "district": p["district"],
        })
    trusted_map = events[events["spatial_ok"]] if not events.empty else events
    if not trusted_map.empty:
        if district_sel != "all":
            trusted_map = trusted_map[trusted_map["district"] == district_sel]
        if section_sel != "all":
            trusted_map = trusted_map[events_section(trusted_map) == section_sel]
    map_crashes = [{
        "lat": round(float(r["latitude"]), 6), "lon": round(float(r["longitude"]), 6),
        "in_hotspot": bool(r["in_hotspot"]), "category": r["category"],
        "category_label": r["category_label"], "year": int(r["year"]),
        "deaths": int(r["deaths"]), "injuries": int(r["injuries"]),
        "district": r["district"], "place": r["village_area"] or r["police_station"] or "",
    } for _, r in trusted_map.iterrows()]

    controls_meta = {
        "status": "ok", "generated_at": controls.get("generated_at"),
        "method": controls.get("method"), "match_km": controls.get("match_km"),
        "corridor": controls.get("corridor"), "counts": controls.get("counts"),
        "unmatched": controls.get("unmatched") or [],
        "notes": controls.get("notes") or [],
        "district_source_counts": dict(Counter(c.get("district_source") or "unknown" for c in control_sites)),
        "landcover_status_counts": dict(Counter((c.get("landcover") or {}).get("status") or "unavailable"
                                                for c in control_sites)),
    }

    landcover_pairs = sum(1 for p in pairs if (p["hotspot"]["landcover"] or {}).get("status") == "ok"
                          and (p["control"]["landcover"] or {}).get("status") == "ok")
    grouped = defaultdict(list)
    for comp in comparisons:
        grouped[comp["group"]].append(comp)
    valid_tests = [c for c in inferential if (c.get("test") or {}).get("valid")]
    sig_tests = [c for c in valid_tests if (c["test"].get("p") or 1.0) < 0.05]
    sig_fdr = [c for c in valid_tests if c["test"].get("fdr_significant_05")]
    descriptive_comps = [c for c in comparisons if c.get("descriptive_only") or c.get("context_only")]
    circular_comps = [c for c in comparisons if c.get("setting_proxy_overlap")]

    matched_total = len(controls.get("sites") or [])
    unmatched_sites = controls.get("unmatched") or []
    notes = [
        "Each hotspot site (yearly hotspot rows clustered within 1 km) is paired 1:1 with a non-hotspot N1 control in the same district (Nominatim-verified), highway section and urban/rural OSM-proxy setting, at least 2 km from any tracked hotspot.",
        "Controls are matched road locations along N1, not 'safe' locations: they still have crashes nearby, as the 1 km crash-history rows show. Crash-burden rows are descriptive only and are not tested.",
        f"Paired tests are two-sided Wilcoxon signed-rank tests on hotspot minus control differences across valid inferential metrics; q-values are Benjamini-Hochberg FDR-adjusted within that family. With {matched_total} matched pairs the design is exploratory and only detects large differences.",
        "Circular with matching: the urban/rural proxy is defined by mapped school, market, bus stop, fuel station and commercial-area features within 500 m, so those five infrastructure types are shown descriptively and excluded from inferential tests.",
        "Road width and median width are unavailable in both groups; exposure (traffic volume) and speed limits are unavailable too, so no exposure-adjusted comparison is possible.",
        "Land-cover shares come from the same satellite segmentation model for hotspots (latest imagery year) and controls (matched hotspot's circle radius and imagery year).",
        "Infrastructure counts use deduplicated OSM features (one physical crossing/bridge/plaza/junction, duplicate POIs merged) with real mapped point/line/polygon geometry: catchments are exact great-circle distances to feature geometry, not centroids or raw OSM element counts. Name-based POI dedupe keeps the full name and the part before the first comma; comma-separated address fragments (road/locality/city) are not treated as alternative names, so distinct markets/schools/stops that share a locality token are not merged. Railway crossings are kept only where an N1 highway way and a mapped railway way share the level-crossing node (25 m node clustering; divided-carriageway N1 crossings within 100 m merged into one physical crossing). U-turns combine tagged turning_loop/turning_circle elements with N1 median U-turns mapped as paired one-way *_link crossovers between opposing one-way N1 carriageways (20-120 m links, directional pairs within 150 m merged per site; a lone unnamed crossover link is excluded as a junction slip). OSM coverage is still partial and lowest for U-turns, commercial areas, junctions and markets — read low-coverage rows with caution.",
    ]
    if unmatched_sites:
        details = "; ".join(
            f"{u.get('site_id')} ({u.get('reason') or 'no district-verified candidate'})"
            for u in unmatched_sites
        )
        notes.insert(1, f"Unmatched hotspot site(s) excluded from paired comparisons: {details}. "
                        "A candidate is never relabelled to the hotspot's district when Nominatim says otherwise.")
    if not pairs:
        notes.insert(0, "No matched pairs satisfy the current filters.")
    notes.append(
        "The map offers year-by-year views for 2015–2026. Built years show only trusted crashes "
        "and ranked hotspots from that year; unmatched ranked sites are listed but not paired. Years without a built "
        "dataset have empty hotspot, control, link and crash layers and nothing is estimated. Every year view "
        "(including years without a crash dataset) draws the 12 mapped OSM infrastructure layers from that year's "
        "own dated snapshot; if a year's snapshot file is absent the map falls back explicitly to the current 2026 snapshot."
    )
    notes.append(
        "Base-map imagery follows the map year: each built year uses that year's dated Esri World "
        "Imagery Wayback tile URL recorded in its own build.json, while the all-built-years view and years without a built "
        "dataset use current Esri imagery. OSM infrastructure follows every year's own snapshot "
        "(infrastructure_osm_<year>.json for 2015–2025, the base 2026 snapshot for 2026); the all-built-years/default view "
        "uses the current 2026 OSM snapshot, and a missing year file is an explicit fallback."
    )
    notes.append("Matched-pair statistics and controls stay on the fixed current 2026 OSM snapshot (used to build the controls); "
                 "the year chips change only the map layers and imagery. " + _infra_snapshot_note(base_infra_data))

    pair_by_site = {p["hotspot"]["site_id"]: p for p in pairs}
    avail_set = set(int(y) for y in available_years)

    def _site_in_filters(s):
        p_district = s.get("district") or "Unspecified"
        p_section = s.get("section") or "unknown"
        p_setting = s.get("setting") or "unknown"
        if district_sel != "all" and p_district != district_sel:
            return False
        if section_sel != "all" and p_section != section_sel:
            return False
        if setting_sel != "all" and p_setting != setting_sel:
            return False
        return True

    crash_year_counts = Counter(int(cr["year"]) for cr in map_crashes)
    year_views = {}
    for y in YEARS:
        if y not in avail_set:
            iv = infra_view(y)
            year_views[str(y)] = {
                "year": y, "available": False, "state": "no_built_dataset",
                "status_note": "No built dataset",
                "active_pair_ids": [], "active_pair_count": 0,
                "ranked_site_count": 0, "ranked_site_ids": [],
                "matched_site_ids": [], "unmatched_site_ids": [], "filtered_out_site_ids": [],
                "crash_count": 0, "hotspots": [], "controls": [], "links": [],
                "imagery": year_imagery[str(y)],
                "segmentation_note": _F2_SEGMENTATION_NOTE,
                "infra_layers": iv["layers"],
                "all_infra_mapped_total": iv["total"],
                "infra_snapshot": iv["meta"],
                "notes": [
                    f"No built crash dataset exists for {y}. Hotspot, control, link and crash layers are empty and nothing is estimated.",
                    iv["note"],
                    f"Base map for {y}: current Esri imagery (no historical map is assigned because no built dataset exists).",
                ],
            }
            continue
        ranked_all = [s for s in sites if str(y) in (s.get("members") or {})]
        filtered_out_ids = [s["id"] for s in ranked_all if not _site_in_filters(s)]
        ranked_sites = [s for s in ranked_all if _site_in_filters(s)]
        active_pairs = [p for p in pairs
                        if str(y) in ((site_by_id.get(p["hotspot"]["site_id"]) or {}).get("members") or {})]
        active_pair_ids = [p["pair_id"] for p in active_pairs]
        matched_ids = [p["hotspot"]["site_id"] for p in active_pairs]
        unmatched_ids = [s["id"] for s in ranked_sites if s["id"] not in pair_by_site]
        y_hotspots = []
        y_controls = []
        y_links = []
        for p in active_pairs:
            h = p["hotspot"]
            c = p["control"]
            s = site_by_id.get(h["site_id"]) or {}
            member = (s.get("members") or {}).get(str(y)) or {}
            lc_h = _f2_year_hotspot_landcover(member, s.get("id") or h["site_id"], y)
            area_h = (s.get("area_by_year") or {}).get(str(y)) or {}
            radius_raw = member.get("radius_m")
            y_hotspots.append({
                "year": y, "site_id": h["site_id"], "pair_id": p["pair_id"],
                "name": s.get("name") or h.get("name"),
                "lat": h["lat"], "lon": h["lon"],
                "district": p["district"], "section": p["section"], "setting": p["setting"],
                "rank": int(member["rank"]) if member.get("rank") is not None else None,
                "crashes": int(member.get("crashes") or 0),
                "deaths": int(member.get("deaths") or 0),
                "injuries": int(member.get("injuries") or 0),
                "severity": round(float(member.get("severity") or 0), 1),
                "radius_m": round(float(radius_raw)) if radius_raw else None,
                "main_place": member.get("main_place"),
                "imagery": member.get("imagery") or {},
                "area_crashes": int(area_h.get("crashes", 0)),
                "area_deaths": int(area_h.get("deaths", 0)),
                "area_injuries": int(area_h.get("injuries", 0)),
                "landcover": lc_h,
                "landcover_year": lc_h.get("imagery_year") if lc_h.get("status") == "ok" else None,
                "landcover_scope": "year_specific_hotspot_segmentation",
                "landcover_note": lc_h.get("note"),
                "status": s.get("status"), "status_label": s.get("status_label"),
            })
            area_c = (c.get("area_by_year") or {}).get(str(y)) or {}
            lc_c = _f2_control_landcover_payload(c.get("landcover"))
            y_controls.append({
                "year": y, "site_id": c.get("site_id"), "pair_id": p["pair_id"],
                "matched_site_id": h["site_id"], "name": c.get("name"),
                "lat": c["lat"], "lon": c["lon"],
                "district": p["district"], "section": p["section"], "setting": p["setting"],
                "district_source": c.get("district_source"),
                "separation_km": p["separation_km"],
                "area_crashes": int(area_c.get("crashes", 0)),
                "area_deaths": int(area_c.get("deaths", 0)),
                "area_injuries": int(area_c.get("injuries", 0)),
                "area_crashes_all": c.get("area_crashes_all"),
                "area_by_year": c.get("area_by_year") or {},
                "landcover": lc_c,
                "landcover_year": lc_c.get("imagery_year"),
                "landcover_scope": "latest_matched_not_year_specific",
                "landcover_note": lc_c.get("note"),
            })
            y_links.append({
                "pair_id": p["pair_id"], "hotspot_id": h["site_id"], "control_id": c.get("site_id"),
                "h_lat": h["lat"], "h_lon": h["lon"], "c_lat": c["lat"], "c_lon": c["lon"],
                "separation_km": p["separation_km"], "section": p["section"], "district": p["district"],
            })
        y_notes = [
            f"{y} built dataset: {len(ranked_sites)} ranked hotspot site(s); "
            f"{len(active_pairs)} matched pair(s) shown on the map.",
        ]
        if unmatched_ids:
            y_notes.append("Ranked but unmatched (no control): " + ", ".join(unmatched_ids) +
                           " — listed for this year, excluded from pairs.")
        if filtered_out_ids:
            y_notes.append("Ranked site(s) excluded by the current filters: " + ", ".join(filtered_out_ids) + ".")
        iv = infra_view(y)
        year_views[str(y)] = {
            "year": y, "available": True, "state": "built", "status_note": "Built dataset",
            "active_pair_ids": active_pair_ids, "active_pair_count": len(active_pairs),
            "ranked_site_count": len(ranked_sites),
            "ranked_site_ids": [s["id"] for s in ranked_sites],
            "matched_site_ids": matched_ids,
            "unmatched_site_ids": unmatched_ids,
            "filtered_out_site_ids": filtered_out_ids,
            "crash_count": int(crash_year_counts.get(y, 0)),
            "hotspots": y_hotspots, "controls": y_controls, "links": y_links,
            "imagery": year_imagery[str(y)],
            "segmentation_note": _F2_SEGMENTATION_NOTE,
            "infra_layers": iv["layers"],
            "all_infra_mapped_total": iv["total"],
            "infra_snapshot": iv["meta"],
            "notes": y_notes + [
                (f"Base map for {y}: {year_imagery[str(y)]['label']} "
                 f"(Esri Wayback release {year_imagery[str(y)].get('release') or '—'} from that year's build.json imagery metadata)."
                 if year_imagery[str(y)].get("kind") == "historical" else
                 f"Base map for {y}: current Esri imagery (no historical imagery metadata recorded for this build)."),
                iv["note"],
            ],
        }

    return {
        "module": "hotspot_controls", "available": True,
        "meta": _crumb_meta(bundle, {"generated_at": bundle.get("generated_at")}),
        "filters": base_filters,
        "options": {
            "districts": sorted({s.get("district") or "Unspecified" for s in sites}),
            "sections": SECTION_DEFS,
            "settings": [{"value": "urban", "label": SETTING_LABELS["urban"]},
                         {"value": "rural", "label": SETTING_LABELS["rural"]}],
            "infra_types": INFRA_TYPES, "catchments_m": list(CATCHMENTS_M),
        },
        "headline": {
            "controls_status": "ok",
            "hotspot_sites_total": len(sites), "control_sites_total": len(control_sites),
            "matched_pairs_total": sum(1 for s in sites if s["id"] in control_by_match),
            "pairs_in_view": n_pairs,
            "landcover_pairs_available": landcover_pairs,
            "latest_year": latest_year, "available_years": available_years,
            "mapped_features_total": infra_data.get("feature_count"),
            "raw_mapped_features_total": (
                sum(int(v) for v in (infra_data.get("raw_counts_by_type") or {}).values())
                if infra_data.get("raw_counts_by_type") else None),
            "valid_tests": len(valid_tests), "significant_tests_p05": len(sig_tests),
            "significant_tests_fdr05": len(sig_fdr),
            "inferential_tests": len(valid_tests),
            "descriptive_comparisons": len(descriptive_comps),
            "circular_comparisons": len(circular_comps),
            "fdr_family_size": m_inf,
            "crash_level_crashes": crash_level.get("crashes_used"),
            "controls_generated_at": controls.get("generated_at"),
            "match_km": controls.get("match_km"),
        },
        "crash_level": crash_level,
        "pairs": pairs,
        "comparisons": comparisons,
        "comparison_groups": [{"key": k, "count": len(v)} for k, v in grouped.items()],
        "unavailable_metrics": UNAVAILABLE_COMPARISONS,
        "strata": strata,
        "map": {
            "hotspots": map_hotspots, "controls": map_controls, "links": map_links,
            "crashes": map_crashes,
            "infra_layers": infra_layers,
            "all_infra_mapped_total": all_infra_mapped_total,
            "infra_snapshot": _infra_snapshot_payload(base_infra_data, detail=False),
            "year_catalog": catalog,
            "year_views": year_views,
            "year_imagery": year_imagery,
            "default_imagery": year_imagery["all"],
            "available_years": available_years,
            "missing_years": missing_years,
            "segmentation_note": _F2_SEGMENTATION_NOTE,
        },
        "controls_meta": controls_meta,
        "notes": notes,
    }


# --------------------------------------------------------------------------- hub
def payload_research_hub(bundle: dict) -> dict:
    """Compact summary of all four research modules for the hub page."""
    f1 = payload_accident_types(bundle)
    f2 = payload_hotspot_controls(bundle)
    f3 = payload_hotspot_trends(bundle)
    f4 = payload_infrastructure(bundle)
    available_years = bundle.get("available_years") or []
    missing_years = bundle.get("missing_years") or []
    catalog = year_catalog(bundle)

    modules = [
        {
            "key": "accident_types", "number": 1, "title": "Accident-type classification",
            "url": "/research/accident-types", "api": "/api/research/accident-types",
            "available": True,
            "subtitle": "Rule-based classification of raw accident_type with counts, shares, district, hotspot status and yearly trend.",
            "highlights": [
                {"label": "Crashes analysed", "value": f1["headline"]["total_crashes"]},
                {"label": "Rule-classified", "value": f"{f1['headline']['rule_classified']} ({f1['headline']['rule_classified_pct']}%)"},
                {"label": "Raw types", "value": f1["headline"]["raw_unique_values"]},
                {"label": "Top category", "value": (f1["headline"]["top_category"] or {}).get("label") or "—"},
            ],
        },
        {
            "key": "hotspot_controls", "number": 2, "title": "Hotspots vs matched controls",
            "url": "/research/hotspots-vs-controls", "api": "/api/research/hotspots-vs-controls",
            "available": bool(f2.get("available")),
            "subtitle": "1:1 matched non-hotspot N1 controls compared on road geometry, infrastructure, land cover and crash history.",
            "reason": f2.get("reason"),
            "highlights": [
                {"label": "Hotspot sites", "value": f2["headline"].get("hotspot_sites_total", 0)},
                {"label": "Matched controls", "value": f2["headline"].get("control_sites_total", 0)},
                {"label": "Pairs in view", "value": f2["headline"].get("pairs_in_view", 0)},
                {"label": "Tests q<0.05 (FDR)", "value": f"{f2['headline'].get('significant_tests_fdr05', 0)} of {f2['headline'].get('valid_tests', 0)}" if f2.get("available") else "—"},
            ],
        },
        {
            "key": "hotspot_trends", "number": 3, "title": "Year-by-year hotspot change",
            "url": "/research/hotspot-trends", "api": "/api/research/hotspot-trends",
            "available": True,
            "subtitle": "Sites tracked across years within 1 km, yearly rankings, and persistent / emerging / declining / disappeared status.",
            "highlights": [
                {"label": "Tracked sites", "value": f3["headline"]["sites_total"]},
                {"label": f"Hotspots in {f3['headline']['focus_year']}", "value": f3["headline"]["hotspots_in_focus_year"]},
                {"label": "Persistent", "value": f3["headline"]["status_counts_all"].get("persistent", 0)},
                {"label": "Declining / emerging", "value": f"{f3['headline']['status_counts_all'].get('declining', 0)} / {f3['headline']['status_counts_all'].get('emerging', 0)}"},
            ],
        },
        {
            "key": "infrastructure", "number": 4, "title": "Accident types & road infrastructure",
            "url": "/research/infrastructure", "api": "/api/research/infrastructure",
            "available": bool(f4.get("available")),
            "subtitle": "Straight-line crash-to-infrastructure distances at 100 m, 250 m, 500 m and 1 km; descriptive spatial association only.",
            "reason": f4.get("reason"),
            "highlights": [
                {"label": "Crashes mapped", "value": f4["headline"].get("spatial_crashes_used", 0)},
                {"label": "Physical OSM features (deduped)", "value": f4["headline"].get("infra_snapshot", {}).get("feature_count")},
                {"label": "Near " + (f4["headline"].get("selected_infra_label") or "features") + " ≤500 m", "value": f4["headline"].get("near_crashes", 0)} if f4.get("available") else {"label": "Near features", "value": "—"},
                {"label": "Excluded geocodes", "value": f4["headline"].get("excluded_untrusted", 0) + f4["headline"].get("excluded_invalid_coordinates", 0)},
            ],
        },
    ]

    return {
        "module": "research_hub",
        "meta": scope_meta(bundle),
        "generated_at": bundle.get("generated_at"),
        "period": {"start": PERIOD_START, "end": PERIOD_END},
        "available_years": available_years, "missing_years": missing_years,
        "latest_year": bundle.get("latest_year"),
        "year_catalog": catalog,
        "data_quality": {
            "counts": bundle.get("counts"),
            "duplicates_removed": bundle.get("duplicates_removed"),
            "read_errors": bundle.get("read_errors") or [],
            "store_error": bundle.get("store_error"),
            "infrastructure": f4["headline"].get("infra_snapshot"),
            "controls": f2.get("controls_meta"),
        },
        "modules": modules,
        "sources": scope_meta(bundle).get("sources"),
        "rules": scope_meta(bundle).get("rules"),
        "notes": [
            "All four modules read the existing built datasets and build.json outputs without changing them; original accident_type, district and coordinates are preserved.",
            "Coverage is limited to built crash datasets. Missing years (" +
            (", ".join(str(y) for y in missing_years) if missing_years else "none") +
            ") are reported as 'No data' and never filled with estimates.",
            "Infrastructure, urban/rural setting and road geometry come from a deduplicated OpenStreetMap snapshot and the N1 centreline cache; OSM coverage is partial, mapped counts are not field inventories, and spatial results describe association only.",
        ],
    }

