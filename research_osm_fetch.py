"""Build the real OpenStreetMap infrastructure snapshot used by the research modules.

The app never calls Overpass at request time.  This script reads the dated
Geofabrik OpenStreetMap extract for Bangladesh (``bangladesh-latest.osm.pbf``),
keeps mapped features within ~2.5 km of the N1 centreline in the study
corridor, and writes ``data/research/infrastructure_osm.json``.

    python -m pip install osmium
    python research_osm_fetch.py --pbf /path/to/bangladesh-latest.osm.pbf

If ``--pbf`` is not given the script downloads the extract to the system temp
directory first.  Data (c) OpenStreetMap contributors, ODbL 1.0.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROAD_CACHE = BASE / "road_cache_N1.json"
OUT_PATH = BASE / "data" / "research" / "infrastructure_osm.json"
PBF_URL = "https://download.geofabrik.de/asia/bangladesh/bangladesh-latest.osm.pbf"

# Dhaka-Chattogram study corridor (where the crash records lie), slightly padded.
CORRIDOR = {"lat_min": 22.25, "lat_max": 23.76, "lon_min": 90.36, "lon_max": 92.03}
NEAR_ROAD_KM = 2.5

MAJOR_HIGHWAYS = {
    "trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link",
    "tertiary", "tertiary_link", "motorway", "motorway_link",
}
FOOT_HIGHWAYS = {"footway", "pedestrian", "steps"}
KEEP_TAGS = (
    "name", "name:en", "name:bn", "highway", "bridge", "layer", "ref", "amenity",
    "landuse", "railway", "place", "barrier", "toll", "public_transport", "junction",
    "building", "shop", "surface", "lanes", "oneway",
)
FEATURE_TYPES = {
    "foot_overbridge": "Foot overbridge / footbridge",
    "flyover": "Flyover / overpass",
    "bridge": "Road bridge",
    "toll_plaza": "Toll plaza / gantry",
    "railway_crossing": "Railway level crossing",
    "intersection": "Junction / intersection (mapped)",
    "uturn": "Turning loop / circle (OSM)",
    "bus_stop": "Bus stop",
    "market": "Market",
    "school": "School / college / university",
    "fuel_station": "Fuel station",
    "commercial_area": "Commercial / retail area",
    "_residential": "Residential land use (urban proxy)",
    "_place_town": "City / town (urban proxy)",
}


def load_corridor_points() -> list[tuple[float, float]]:
    segs = json.loads(ROAD_CACHE.read_text(encoding="utf-8"))
    pts: list[tuple[float, float]] = []
    for seg in segs:
        for p in seg:
            lat, lon = float(p[0]), float(p[1])
            if (CORRIDOR["lat_min"] <= lat <= CORRIDOR["lat_max"]
                    and CORRIDOR["lon_min"] <= lon <= CORRIDOR["lon_max"]):
                pts.append((lat, lon))
    return pts


class Grid:
    def __init__(self, pts: list[tuple[float, float]], cell: float = 0.02):
        self.cell = cell
        self.buckets: dict[tuple[int, int], list[tuple[float, float]]] = {}
        for lat, lon in pts:
            self.buckets.setdefault(self._key(lat, lon), []).append((lat, lon))

    def _key(self, lat: float, lon: float) -> tuple[int, int]:
        return int(math.floor(lat / self.cell)), int(math.floor(lon / self.cell))

    def near(self, lat: float, lon: float, radius_km: float) -> bool:
        if not (CORRIDOR["lat_min"] - 0.05 <= lat <= CORRIDOR["lat_max"] + 0.05
                and CORRIDOR["lon_min"] - 0.05 <= lon <= CORRIDOR["lon_max"] + 0.05):
            return False
        kx, ky = self._key(lat, lon)
        span = int(math.ceil(radius_km / 111.0 / self.cell)) + 1
        for ix in range(kx - span, kx + span + 1):
            for iy in range(ky - span, ky + span + 1):
                for plat, plon in self.buckets.get((ix, iy), ()):
                    dlat = (plat - lat) * 111.32
                    dlon = (plon - lon) * 111.32 * math.cos(math.radians((plat + lat) / 2))
                    if math.hypot(dlat, dlon) <= radius_km:
                        return True
        return False


def candidate(tags: dict) -> bool:
    """Quick pre-filter on tags likely to be one of our feature types."""
    highway = tags.get("highway", "")
    if highway in ("traffic_signals", "mini_roundabout", "motorway_junction", "toll_gantry",
                   "bus_stop", "turning_loop", "turning_circle"):
        return True
    if "bridge" in tags and highway in MAJOR_HIGHWAYS | FOOT_HIGHWAYS:
        return True
    if tags.get("junction") in ("roundabout", "yes"):
        return True
    if tags.get("barrier") == "toll_booth" or tags.get("amenity") in (
            "toll_booth", "marketplace", "school", "college", "university", "kindergarten", "fuel"):
        return True
    if tags.get("railway") == "level_crossing":
        return True
    if tags.get("landuse") in ("commercial", "retail", "residential"):
        return True
    if tags.get("place") in ("city", "town"):
        return True
    return False


def feature_type(tags: dict) -> tuple[str, str] | None:
    bridge = "bridge" in tags and tags.get("bridge") not in ("no", "")
    highway = tags.get("highway", "")
    if bridge and highway in FOOT_HIGHWAYS:
        return "foot_overbridge", FEATURE_TYPES["foot_overbridge"]
    if bridge and highway in MAJOR_HIGHWAYS:
        name = (tags.get("name", "") + " " + tags.get("name:en", "")).lower()
        if "flyover" in name or "overpass" in name or "ফ্লাইওভার" in name or highway.endswith("_link"):
            return "flyover", FEATURE_TYPES["flyover"]
        return "bridge", FEATURE_TYPES["bridge"]
    if tags.get("barrier") == "toll_booth" or tags.get("amenity") == "toll_booth" or highway == "toll_gantry":
        return "toll_plaza", FEATURE_TYPES["toll_plaza"]
    if tags.get("railway") == "level_crossing":
        return "railway_crossing", FEATURE_TYPES["railway_crossing"]
    if highway in ("traffic_signals", "mini_roundabout") or tags.get("junction") in ("roundabout", "yes") \
            or highway == "motorway_junction":
        return "intersection", FEATURE_TYPES["intersection"]
    if highway in ("turning_loop", "turning_circle"):
        return "uturn", FEATURE_TYPES["uturn"]
    if highway == "bus_stop":
        return "bus_stop", FEATURE_TYPES["bus_stop"]
    if tags.get("amenity") == "marketplace":
        return "market", FEATURE_TYPES["market"]
    if tags.get("amenity") in ("school", "college", "university", "kindergarten"):
        return "school", FEATURE_TYPES["school"]
    if tags.get("amenity") == "fuel":
        return "fuel_station", FEATURE_TYPES["fuel_station"]
    if tags.get("landuse") in ("commercial", "retail"):
        return "commercial_area", FEATURE_TYPES["commercial_area"]
    if tags.get("landuse") == "residential":
        return "_residential", FEATURE_TYPES["_residential"]
    if tags.get("place") in ("city", "town"):
        return "_place_town", FEATURE_TYPES["_place_town"]
    return None


def download_pbf(dest: Path) -> None:
    print("downloading", PBF_URL)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    with urllib.request.urlopen(PBF_URL, timeout=120) as resp, open(tmp, "wb") as f:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    tmp.replace(dest)
    print("saved", dest, f"{dest.stat().st_size / 1e6:.0f} MB")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pbf", help="path to an OpenStreetMap PBF extract (Bangladesh)")
    parser.add_argument("--out", default=str(OUT_PATH))
    args = parser.parse_args()

    import osmium

    pbf = Path(args.pbf) if args.pbf else Path(tempfile.gettempdir()) / "bangladesh-latest.osm.pbf"
    if not pbf.exists():
        pbf = Path("/private/var/folders/wy/dgz9j9l525v7tx3c8npq895h0000gn/T/opencode/osm/bangladesh-latest.osm.pbf")
    if not pbf.exists():
        download_pbf(pbf)

    t0 = time.time()
    pts = load_corridor_points()
    grid = Grid(pts)
    features: dict[tuple[str, int, str], dict] = {}
    counters = {"nodes": 0, "ways": 0, "candidates": 0, "kept": 0}
    n1_lanes: dict[str, int] = {}
    n1_way_count = 0

    class Handler(osmium.SimpleHandler):
        def node(self, n):
            counters["nodes"] += 1
            tags = n.tags
            if not tags:
                return
            if not (CORRIDOR["lat_min"] <= n.location.lat <= CORRIDOR["lat_max"]
                    and CORRIDOR["lon_min"] <= n.location.lon <= CORRIDOR["lon_max"]):
                return
            d = {t.k: t.v for t in tags}
            if not candidate(d):
                return
            ft = feature_type(d)
            if not ft:
                return
            counters["candidates"] += 1
            lat, lon = float(n.location.lat), float(n.location.lon)
            if not grid.near(lat, lon, NEAR_ROAD_KM):
                return
            key = ("node", int(n.id), ft[0])
            if key in features:
                return
            features[key] = {
                "osm_type": "node", "osm_id": int(n.id), "type": ft[0], "subtype": ft[1],
                "lat": round(lat, 7), "lon": round(lon, 7),
                "name": d.get("name:en") or d.get("name") or "",
                "tags": {k: d[k] for k in KEEP_TAGS if k in d},
            }
            counters["kept"] += 1

        def way(self, w):
            nonlocal n1_way_count
            counters["ways"] += 1
            tags = w.tags
            if not tags:
                return
            d = {t.k: t.v for t in tags}
            ref = d.get("ref", "")
            if "N1" in ref.split(";") and d.get("highway"):
                n1_way_count += 1
                key = d.get("lanes") or "untagged"
                n1_lanes[key] = n1_lanes.get(key, 0) + 1
            if not candidate(d):
                return
            counters["candidates"] += 1
            ft = feature_type(d)
            if not ft:
                return
            try:
                coords = [(nd.location.lat, nd.location.lon) for nd in w.nodes if nd.location.valid()]
            except Exception:
                coords = []
            if not coords:
                return
            # approximate centroid (mean of vertices) - stored as feature location
            lat = sum(c[0] for c in coords) / len(coords)
            lon = sum(c[1] for c in coords) / len(coords)
            if not grid.near(lat, lon, NEAR_ROAD_KM):
                return
            # Skip multi-node ways whose every vertex is outside the corridor
            key = ("way", int(w.id), ft[0])
            if key in features:
                return
            features[key] = {
                "osm_type": "way", "osm_id": int(w.id), "type": ft[0], "subtype": ft[1],
                "lat": round(lat, 7), "lon": round(lon, 7),
                "name": d.get("name:en") or d.get("name") or "",
                "tags": {k: d[k] for k in KEEP_TAGS if k in d},
            }
            counters["kept"] += 1

    handler = Handler()
    print("reading", pbf, "(this can take a minute)…", flush=True)
    handler.apply_file(str(pbf), locations=True, idx="flex_mem")

    feats = sorted(features.values(), key=lambda f: (f["type"], f["osm_type"], f["osm_id"]))
    counts: dict[str, int] = {}
    for f in feats:
        counts[f["type"]] = counts.get(f["type"], 0) + 1
    result = {
        "source": "OpenStreetMap via Geofabrik Bangladesh extract",
        "source_file": pbf.name,
        "license": "ODbL 1.0",
        "attribution": "© OpenStreetMap contributors",
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "corridor": CORRIDOR,
        "near_road_km": NEAR_ROAD_KM,
        "feature_types": FEATURE_TYPES,
        "counts_by_type": counts,
        "n1_ways_seen": n1_way_count,
        "n1_lanes_tag_counts": n1_lanes,
        "features": feats,
        "parse_seconds": round(time.time() - t0, 1),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(out)
    print("counters", counters, "parse_seconds", result["parse_seconds"])
    print("wrote", out, f"{out.stat().st_size / 1024:.0f} KB", counts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
