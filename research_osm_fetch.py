"""Build the real OpenStreetMap infrastructure snapshot used by the research modules.

The app never calls Overpass at request time.  This script reads the dated
Geofabrik OpenStreetMap extract for Bangladesh (``bangladesh-latest.osm.pbf``),
keeps mapped features within ~2.5 km of the N1 centreline in the study
corridor, deduplicates features that OSM stores as many elements for one
physical item (dual carriageways, repeated POI nodes, rail-yard crossing
nodes, ...) and writes a schema-2 snapshot to
``data/research/infrastructure_osm.json``.  Railway level crossings are
restricted to ``railway=level_crossing`` nodes shared by both a highway way
tagged with ``ref`` containing ``N1`` (the N1 highway itself) and a mapped
railway way; crossings on side, service or yard roads are excluded.

Each snapshot feature is one *physical mapped item* and carries:

* its OpenStreetMap provenance (``osm_type`` node/way/cluster, ``osm_id``,
  ``members`` for clusters, ``n_members``);
* its real geometry (``geometry_type`` point/line/polygon, ``coords`` and,
  for multi-part clusters such as a bridge made of several carriageway ways,
  ``parts``);
* representative coordinates (``lat``/``lon``) for labels and maps.

Deduplication rules are deterministic and recorded in the snapshot's
``dedupe`` block.  Raw pre-dedupe counts are kept in ``raw_counts_by_type``
next to the physical ``counts_by_type``.  U-turns combine explicitly tagged
``highway=turning_loop/turning_circle`` elements with N1 median U-turns mapped
as paired one-way ``*_link`` crossovers between the two opposing N1
carriageways (20-120 m links, grouped per site).  OSM coverage is partial:
these are mapped features, not a field-verified inventory.

    python -m pip install osmium
    python research_osm_fetch.py --pbf /path/to/bangladesh-latest.osm.pbf

If ``--pbf`` is not given the script downloads the extract to the system temp
directory first.  Data (c) OpenStreetMap contributors, ODbL 1.0.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import os
import re
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

import research_analysis as ra

BASE = Path(__file__).resolve().parent
ROAD_CACHE = BASE / "road_cache_N1.json"
OUT_PATH = BASE / "data" / "research" / "infrastructure_osm.json"
PBF_URL = "https://download.geofabrik.de/asia/bangladesh/bangladesh-latest.osm.pbf"

SCHEMA_VERSION = 2
# Dhaka-Chattogram study corridor (where the crash records lie), slightly padded.
CORRIDOR = {"lat_min": 22.25, "lat_max": 23.76, "lon_min": 90.36, "lon_max": 92.03}
NEAR_ROAD_KM = 2.5

MAJOR_HIGHWAYS = {
    "trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link",
    "tertiary", "tertiary_link", "motorway", "motorway_link",
}
FOOT_HIGHWAYS = {"footway", "pedestrian", "steps"}
KEEP_TAGS = (
    "name", "name:en", "name:bn", "alt_name", "old_name", "official_name", "short_name",
    "highway", "bridge", "layer", "ref", "amenity", "landuse", "railway", "place",
    "barrier", "toll", "public_transport", "junction", "building", "shop", "surface",
    "lanes", "oneway", "operator", "brand", "crossing", "access", "foot", "bicycle",
    "maxspeed", "width",
)
FEATURE_TYPES = {
    "foot_overbridge": "Foot overbridge / footbridge",
    "flyover": "Flyover / overpass",
    "bridge": "Road bridge",
    "toll_plaza": "Toll plaza / gantry",
    "railway_crossing": "Railway level crossing",
    "intersection": "Junction / intersection (mapped)",
    "uturn": "U-turn / turning circle (OSM)",
    "bus_stop": "Bus stop",
    "market": "Market",
    "school": "School / college / university",
    "fuel_station": "Fuel station",
    "commercial_area": "Commercial / retail area",
    "_residential": "Residential land use (urban proxy)",
    "_place_town": "City / town (urban proxy)",
}
AREA_WAY_TYPES = {"school", "market", "fuel_station", "commercial_area", "intersection", "toll_plaza", "_residential"}

# Fixed deduplication thresholds (metres).  See _dedupe_* functions below.
RAIL_CLUSTER_M = 25.0
RAIL_N1_MERGE_M = 100.0   # dual carriageways of N1 at one physical crossing
WAY_CLUSTER_M = 25.0
TOLL_CLUSTER_M = 100.0
INTERSECTION_NODE_NODE_M = 40.0
INTERSECTION_NODE_WAY_M = 30.0
INTERSECTION_WAY_WAY_M = 10.0
BUS_STOP_SAME_NAME_M = 30.0
BUS_STOP_CLOSE_M = 8.0
POI_NODE_SAME_NAME_M = {"school": 50.0, "market": 100.0, "fuel_station": 50.0, "commercial_area": 50.0}
POI_NODE_WAY_NAME_M = 15.0
POI_NODE_WAY_SAME_NAME_M = 50.0
POI_WAY_WAY_SAME_NAME_M = 100.0
LC_NEAR_NODE_M = 30.0  # OSM topology search radius (only used to explain unshared LC nodes)
# N1 median U-turn crossovers mapped as one-way link roads between the two
# opposing one-way carriageways (length bounds in metres; paired directional
# links within UTURN_N1_CLUSTER_M of each other are one physical U-turn).
UTURN_N1_LINK_MIN_M = 20.0
UTURN_N1_LINK_MAX_M = 120.0
UTURN_N1_CLUSTER_M = 150.0

_ALT_NAME_SPLIT_RX = re.compile(r"[;|]")
_UTURN_NAME_RX = re.compile(r"(u[\s\-]?turn|ইউ[\s\-]?টার্ন)", re.IGNORECASE)
_NORM_RX = re.compile(r"[^a-z0-9\u0980-\u09FF]+")


# --------------------------------------------------------------------------- corridor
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

    def min_distance_km(self, lat: float, lon: float, radius_km: float) -> float:
        """Approximate min distance (km) to cached N1 corridor points (same grid loop as near)."""
        if not (CORRIDOR["lat_min"] - 0.05 <= lat <= CORRIDOR["lat_max"] + 0.05
                and CORRIDOR["lon_min"] - 0.05 <= lon <= CORRIDOR["lon_max"] + 0.05):
            return 9.9
        kx, ky = self._key(lat, lon)
        span = int(math.ceil(radius_km / 111.0 / self.cell)) + 1
        best = 9.9
        for ix in range(kx - span, kx + span + 1):
            for iy in range(ky - span, ky + span + 1):
                for plat, plon in self.buckets.get((ix, iy), ()):
                    d = math.hypot((plat - lat) * 111.32,
                                   (plon - lon) * 111.32 * math.cos(math.radians((plat + lat) / 2)))
                    if d < best:
                        best = d
        return best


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


# --------------------------------------------------------------------------- geometry helpers
def _round_coord(p) -> list[float]:
    return [round(float(p[0]), 7), round(float(p[1]), 7)]


def _round_coords(coords) -> list[list[float]]:
    return [_round_coord(p) for p in coords]


def display_name(tags: dict) -> str:
    return (tags.get("name:en") or tags.get("name") or tags.get("name:bn") or "").strip()


def name_variants(tags: dict) -> set[str]:
    """Normalised name variants used by the duplicate-name tests.

    Keeps the full mapped name plus the part before the first comma
    (``"Market Name, Road, City"`` -> ``"market name"``).  Comma-separated
    address fragments (road, locality, city) are deliberately NOT treated as
    alternative names: doing so merged distinct markets/schools/stops that
    merely shared a locality token such as "Dhaka" or "Chattogram".
    Semicolon/pipe-separated alternatives and alias tags are kept.
    """
    out: set[str] = set()
    for key in ("name", "name:en", "name:bn", "alt_name", "old_name", "official_name", "short_name"):
        val = tags.get(key)
        if not val:
            continue
        for part in _ALT_NAME_SPLIT_RX.split(str(val)):
            full = _NORM_RX.sub(" ", part.lower()).strip()
            if full:
                out.add(full)
            head = _NORM_RX.sub(" ", part.split(",")[0].lower()).strip()
            if head:
                out.add(head)
    return out


def same_name(a: dict, b: dict) -> bool:
    A, B = name_variants(a), name_variants(b)
    return bool(A and B and (A & B))


def name_compatible(a: dict, b: dict) -> bool:
    """Same/alias/similar names, or at least one side unnamed (accepted as duplicate)."""
    A, B = name_variants(a), name_variants(b)
    if not A or not B:
        return True
    if A & B:
        return True
    for x in A:
        for y in B:
            tx, ty = set(x.split()), set(y.split())
            if len(tx) >= 2 and len(ty) >= 2:
                inter = len(tx & ty)
                if inter / len(tx | ty) >= 0.5 or inter / min(len(tx), len(ty)) >= 0.8:
                    return True
            if (re.search(r"[a-z]", x) and re.search(r"[a-z]", y)
                    and len(x) >= 5 and len(y) >= 5 and (x in y or y in x)):
                return True
    return False


def _plain_name(tags: dict) -> str:
    return re.sub(r"[^a-z0-9]+", " ", display_name(tags).lower()).strip()


def _base_highway(hw: str) -> str:
    return (hw or "").replace("_link", "")


def bridge_identity_compatible(a: dict, b: dict) -> bool:
    """Same physical bridge test for two ways within 25 m (or sharing a node).

    Compatible when both carry the same non-empty ``ref``, or the same
    normalised name, or at least one is unnamed and the base highway class
    matches (e.g. unnamed trunk carriageway beside a named trunk bridge).
    Distinct named roads with different refs within 25 m stay separate.
    """
    ta, tb = a["tags"], b["tags"]
    ra_, rb = (ta.get("ref") or "").strip(), (tb.get("ref") or "").strip()
    if ra_ and rb and ra_ == rb:
        return True
    na, nb = _plain_name(ta), _plain_name(tb)
    if na and nb and na == nb:
        return True
    if (not na or not nb) and _base_highway(ta.get("highway", "")) == _base_highway(tb.get("highway", "")):
        return True
    return False


def way_geom_type(way: dict, area: bool = True) -> str:
    coords = way.get("coords") or []
    if len(coords) == 1:
        return "point"
    if area and way.get("closed") and len(coords) >= 4:
        return "polygon"
    return "line"


def node_part(node: dict) -> dict:
    return {"type": "point", "coords": [[float(node["lat"]), float(node["lon"])]]}


def way_part(way: dict, area: bool = True) -> dict:
    return {"type": way_geom_type(way, area=area), "coords": [[float(p[0]), float(p[1])] for p in way["coords"]]}


def point_pairs_within(nodes: list[dict], thr_km: float) -> list[tuple[int, int, float]]:
    n = len(nodes)
    if n < 2:
        return []
    lats = np.array([float(x["lat"]) for x in nodes])
    lons = np.array([float(x["lon"]) for x in nodes])
    dist = ra.haversine_matrix_km(lats, lons, lats, lons)
    ii, jj = np.where(np.triu(dist <= thr_km + 1e-12, 1))
    return [(int(i), int(j), float(dist[i, j])) for i, j in zip(ii, jj)]


def _parts_bbox(parts: list[dict]) -> tuple[float, float, float, float]:
    lats = [float(p[0]) for part in parts for p in part["coords"]]
    lons = [float(p[1]) for part in parts for p in part["coords"]]
    return min(lats), max(lats), min(lons), max(lons)


def _bbox_gap_km(a, b) -> float:
    """Conservative lower bound (km) on the distance between two bboxes."""
    dlat = max(0.0, max(a[0] - b[1], b[0] - a[1]))
    dlon = max(0.0, max(a[2] - b[3], b[2] - a[3]))
    max_abs_lat = min(89.0, max(abs(a[0]), abs(a[1]), abs(b[0]), abs(b[1])) + 0.01)
    return 0.99 * math.hypot(dlat * 110.57, dlon * 111.32 * math.cos(math.radians(max_abs_lat)))


def _parts_units(parts: list[dict]) -> np.ndarray:
    pts = [(float(p[0]), float(p[1])) for part in parts for p in part["coords"]]
    if not pts:
        return np.zeros((0, 3))
    lats = np.array([p[0] for p in pts])
    lons = np.array([p[1] for p in pts])
    return ra.unit_vectors(lats, lons).reshape(-1, 3)


def geometry_distance_km(parts_a: list[dict], parts_b: list[dict]) -> float:
    """Minimum great-circle distance between two (multi)part geometries.

    Computed as the minimum of exact point-to-geometry queries of every vertex
    of A against B's segments/polygons and vice versa.  Polygon containment
    returns zero because a containing polygon gives distance 0 for a point
    inside it.
    """
    ua, ub = _parts_units(parts_a), _parts_units(parts_b)
    best = float("inf")
    idx_a = ra._GeometryIndex([{"lat": 0.0, "lon": 0.0, "parts": parts_a}])
    if len(ub):
        d, _ = idx_a.nearest(ub)
        best = min(best, float(d.min()))
    idx_b = ra._GeometryIndex([{"lat": 0.0, "lon": 0.0, "parts": parts_b}])
    if len(ua):
        d, _ = idx_b.nearest(ua)
        best = min(best, float(d.min()))
    return best


# --------------------------------------------------------------------------- union-find
class _UnionFind:
    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, a: int) -> int:
        p = self.parent
        while p[a] != a:
            p[a] = p[p[a]]
            a = p[a]
        return a

    def union(self, a: int, b: int) -> bool:
        ra_, rb = self.find(a), self.find(b)
        if ra_ == rb:
            return False
        self.parent[ra_] = rb
        return True

    def components(self, n: int) -> list[list[int]]:
        comps: dict[int, list[int]] = collections.defaultdict(list)
        for i in range(n):
            comps[self.find(i)].append(i)
        return list(comps.values())


# --------------------------------------------------------------------------- feature assembly
def _pick_representative_tags(nodes: list[dict], ways: list[dict]) -> dict:
    members = list(ways) + list(nodes)
    named = [m for m in members if display_name(m["tags"])]
    if named:
        counts = collections.Counter(display_name(m["tags"]) for m in named)
        best = sorted(named, key=lambda m: (-counts[display_name(m["tags"])], int(m["osm_id"])))[0]
        return best["tags"]
    return sorted(members, key=lambda m: int(m["osm_id"]))[0]["tags"]


def _ring_ao(coords: list[list[float]]) -> tuple[list[tuple[float, float]], float, float, float, float]:
    """Ring without duplicate closing vertex, shifted to its first vertex.

    Absolute lat/lon are ~1e2 degrees while an OSM building/area spans ~1e-5
    degrees, so shoelace sums must use shifted coordinates: unshifted cross
    products cancel catastrophically and can move a centroid hundreds of
    metres (even outside the feature's own bounding box).
    """
    ring = [(float(p[0]), float(p[1])) for p in coords]
    if len(ring) >= 2 and ring[0] == ring[-1]:
        ring = ring[:-1]
    if len(ring) < 3:
        return ring, 0.0, 0.0, 0.0, 0.0
    oy, ox = ring[0]
    ring = [(y - oy, x - ox) for y, x in ring]
    a = cx = cy = 0.0
    for (y0, x0), (y1, x1) in zip(ring, ring[1:] + ring[:1]):
        cross = x0 * y1 - x1 * y0
        a += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    return ring, oy, ox, a, (cx, cy)


def _polygon_centroid(coords: list[list[float]]) -> tuple[float, float] | None:
    """Planar area centroid of a polygon ring (without double-counting the closing vertex)."""
    _, oy, ox, a, (cx, cy) = _ring_ao(coords)
    # Real smallest polygons in the corridor have |signed 2*area| ~4e-9 deg^2;
    # collinear/degenerate rings produce ~1e-18 float noise, rejected here.
    if abs(a) < 1e-15:
        return None
    return oy + cy / (3.0 * a), ox + cx / (3.0 * a)


def _polygon_area(coords: list[list[float]]) -> float:
    """Planar area (square degrees, for relative part weights only)."""
    _, _, _, a, _ = _ring_ao(coords)
    return abs(a) / 2.0


def _line_midpoint(coords: list[list[float]]) -> tuple[float, float]:
    """Half-length point along a polyline (great-circle segment lengths)."""
    pts = [tuple(p) for p in coords]
    if len(pts) < 2:
        return pts[0]
    seg = [ra.haversine_km(a[0], a[1], b[0], b[1]) for a, b in zip(pts, pts[1:])]
    total = sum(seg)
    if total <= 0:
        return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
    half = total / 2.0
    for (a, b), d in zip(zip(pts, pts[1:]), seg):
        if half <= d and d > 0:
            t = half / d
            return a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        half -= d
    return pts[-1]


def _representative_point(parts: list[dict]) -> tuple[float, float]:
    """Label/marker coordinate from real geometry: area centroid, half-length midpoint,
    or point; multipart features are weighted by polygon area / line length."""
    weights = []
    pts = []
    for part in parts:
        coords = part.get("coords") or []
        if not coords:
            continue
        if part.get("type") == "polygon":
            c = _polygon_centroid(coords)
            if c is None:
                c = (sum(p[0] for p in coords) / len(coords), sum(p[1] for p in coords) / len(coords))
            area = _polygon_area(coords)
            w = area if area > 1e-15 else 1e-12
        elif part.get("type") == "line":
            c = _line_midpoint(coords)
            w = sum(ra.haversine_km(a[0], a[1], b[0], b[1]) for a, b in zip(coords, coords[1:]))
        else:
            c = (float(coords[0][0]), float(coords[0][1]))
            w = 1.0
        pts.append(c)
        weights.append(max(float(w), 1e-12))
    if not pts:
        return 0.0, 0.0
    tw = sum(weights)
    return (sum(p[0] * w for p, w in zip(pts, weights)) / tw,
            sum(p[1] * w for p, w in zip(pts, weights)) / tw)


def _make_feature(ft: str, node_members: list[dict], way_members: list[dict],
                  area_ways: bool = True, rep_latlon: tuple[float, float] | None = None,
                  extra: dict | None = None) -> dict:
    """Assemble one deduplicated feature from its member nodes/ways."""
    node_members = sorted(node_members, key=lambda m: int(m["osm_id"]))
    way_members = sorted(way_members, key=lambda m: int(m["osm_id"]))
    all_members = node_members + way_members
    if not all_members:
        raise ValueError("feature without members")
    parts: list[dict] = []
    if way_members:
        parts = [way_part(w, area=area_ways) for w in way_members]
    else:
        # Node-only feature (single node or duplicate-node cluster): one point
        # at the coordinates of the mapped node, or the centroid of duplicates.
        lat = sum(float(n["lat"]) for n in node_members) / len(node_members)
        lon = sum(float(n["lon"]) for n in node_members) / len(node_members)
        parts = [{"type": "point", "coords": [[lat, lon]]}]
    # Round geometry once (7 decimals ~ 1 cm at this latitude).
    parts = [{"type": p["type"], "coords": _round_coords(p["coords"])} for p in parts]
    primary = parts[0]
    tags = _pick_representative_tags(node_members, way_members)
    if rep_latlon is None:
        lat, lon = _representative_point(parts)
    else:
        lat, lon = rep_latlon
    n_members = len(all_members)
    if n_members > 1:
        osm_type = "cluster"
        osm_id = min(int(m["osm_id"]) for m in all_members)
    else:
        osm_type = all_members[0]["osm_type"]
        osm_id = int(all_members[0]["osm_id"])
    feat = {
        "osm_type": osm_type,
        "osm_id": osm_id,
        "type": ft,
        "subtype": FEATURE_TYPES[ft],
        "lat": round(float(lat), 7),
        "lon": round(float(lon), 7),
        "name": display_name(tags),
        "tags": {k: tags[k] for k in KEEP_TAGS if k in tags},
        "geometry_type": primary["type"],
        "coords": primary["coords"],
        "n_members": n_members,
    }
    if len(parts) > 1:
        feat["parts"] = parts
    if n_members > 1:
        feat["members"] = [
            {"osm_type": m["osm_type"], "osm_id": int(m["osm_id"])}
            for m in sorted(all_members, key=lambda m: (m["osm_type"] != "node", int(m["osm_id"])))
        ]
    if extra:
        feat.update(extra)
    return feat


def _cluster_size_distribution(features: list[dict]) -> dict[str, int]:
    counts = collections.Counter(int(f.get("n_members") or 1) for f in features)
    return {str(k): int(v) for k, v in sorted(counts.items())}


def _layer_stats(ft: str, nodes: list[dict], ways: list[dict], features: list[dict],
                 reasons: collections.Counter, rules: list[str], extra: dict | None = None) -> dict:
    raw = len(nodes) + len(ways)
    stats = {
        "raw": raw, "raw_nodes": len(nodes), "raw_ways": len(ways),
        "physical": len(features), "removed": raw - len(features),
        "multi_member_clusters": sum(1 for f in features if int(f.get("n_members") or 1) > 1),
        "cluster_size_distribution": _cluster_size_distribution(features),
        "rules": rules,
        "merge_counts_by_rule": dict(sorted(reasons.items())),
    }
    if extra:
        stats.update(extra)
    return stats


# --------------------------------------------------------------------------- U-turn crossovers
def _line_length_m(coords) -> float:
    """Great-circle length in metres of a lat/lon polyline."""
    total = 0.0
    for a, b in zip(coords, coords[1:]):
        total += ra.haversine_km(float(a[0]), float(a[1]), float(b[0]), float(b[1]))
    return total * 1000.0


def _is_uturn_name(tags: dict) -> bool:
    for key in ("name", "name:en", "name:bn", "alt_name"):
        if tags.get(key) and _UTURN_NAME_RX.search(str(tags[key])):
            return True
    return False


def extract_n1_uturn_crossovers(n1_way_nodes: dict, n1_way_meta: dict,
                                candidate_ways: list[dict]) -> tuple[list[dict], dict]:
    """Select N1 median U-turn crossover links from short non-N1 highway ways.

    A qualifying link is a mapped one-way ``*_link`` way (not itself tagged
    N1) that is 20-120 m long and whose two end nodes each belong to a mapped
    N1 way with ``oneway=yes`` - specifically two distinct N1 ways, i.e. the
    opposing carriageways of the divided highway.  The link's base highway
    class must match the N1 class (``trunk`` -> ``trunk_link``).  Two-way
    connectors across the median (ordinary junction crossovers) and links
    that are merely junction slips (very short or near a roundabout) are
    rejected here or by the pairing step in
    :func:`dedupe_n1_uturn_crossovers`.
    """
    node_n1: dict[int, set[int]] = collections.defaultdict(set)
    for wid, ids in n1_way_nodes.items():
        for nid in ids:
            node_n1[int(nid)].add(int(wid))

    def _oneway_ok(wid: int) -> bool:
        return str(n1_way_meta.get(wid, {}).get("oneway", "no")).lower() in ("yes", "1", "true")

    def _base(hw: str) -> str:
        return (hw or "").replace("_link", "")

    def _class_ok(tags: dict, n1_ids) -> bool:
        hw = tags.get("highway", "")
        if not hw.endswith("_link"):
            return False
        base = hw[:-5]
        return any(_base(n1_way_meta.get(w, {}).get("highway", "")) == base for w in n1_ids)

    links: list[dict] = []
    reasons: collections.Counter = collections.Counter()
    for w in candidate_ways:
        ids = w.get("nodes") or []
        if len(ids) < 2 or ids[0] == ids[-1]:
            reasons["not_a_connector"] += 1
            continue
        sa = node_n1.get(int(ids[0]))
        sb = node_n1.get(int(ids[-1]))
        if not sa or not sb:
            reasons["endpoint_not_on_n1"] += 1
            continue
        pairs = [(a, b) for a in sa for b in sb if a != b and _oneway_ok(a) and _oneway_ok(b)]
        if not pairs:
            reasons["not_between_opposing_oneway_n1"] += 1
            continue
        n1_ids = {x for p in pairs for x in p}
        if not _class_ok(w["tags"], n1_ids):
            reasons["not_a_matching_link_class"] += 1
            continue
        if str(w["tags"].get("oneway", "no")).lower() not in ("yes", "1", "true"):
            reasons["connector_not_oneway"] += 1
            continue
        length_m = float(w.get("length_m") or _line_length_m(w["coords"]))
        if length_m < UTURN_N1_LINK_MIN_M:
            reasons["shorter_than_20m"] += 1
            continue
        if length_m > UTURN_N1_LINK_MAX_M:
            reasons["longer_than_120m"] += 1
            continue
        ww = dict(w)
        ww["type"] = "uturn"
        ww["_crossover"] = True
        ww["length_m"] = round(length_m, 2)
        ww["n1_way_ids"] = sorted(n1_ids)
        ww["mid"] = w["coords"][len(w["coords"]) // 2]
        links.append(ww)
    meta = {
        "crossover_candidate_ways_examined": len(candidate_ways),
        "crossover_link_ways_qualified": len(links),
        "crossover_candidates_excluded": dict(sorted(reasons.items())),
        "crossover_candidates_excluded_total": int(sum(reasons.values())),
    }
    return links, meta


def dedupe_n1_uturn_crossovers(links: list[dict]) -> tuple[list[dict], list[dict], dict]:
    """Group one-way crossover links into physical N1 median U-turn sites.

    Two links belong to the same physical U-turn when their midpoints are
    within ``UTURN_N1_CLUSTER_M`` and they share at least one N1 way (the two
    travel directions of one median opening).  A group is kept when it has at
    least two links (both directions mapped) or a member explicitly named as a
    U-turn; a lone unnamed link is treated as a junction slip and excluded.
    """
    n = len(links)
    uf = _UnionFind(n)
    for i in range(n):
        for j in range(i + 1, n):
            if not (set(links[i]["n1_way_ids"]) & set(links[j]["n1_way_ids"])):
                continue
            if ra.haversine_km(links[i]["mid"][0], links[i]["mid"][1],
                               links[j]["mid"][0], links[j]["mid"][1]) <= UTURN_N1_CLUSTER_M / 1000.0 + 1e-12:
                uf.union(i, j)
    comps = uf.components(n)
    feats: list[dict] = []
    kept_links: list[dict] = []
    unpaired = 0
    for comp in comps:
        members = [links[i] for i in comp]
        if len(members) < 2 and not any(_is_uturn_name(m["tags"]) for m in members):
            unpaired += len(members)
            continue
        kept_links.extend(members)
        feats.append(_make_feature("uturn", [], members, area_ways=False))
    meta = {
        "n1_median_uturn_sites": len(feats),
        "crossover_link_ways_kept": len(kept_links),
        "unpaired_crossover_links_excluded": unpaired,
    }
    return kept_links, feats, meta


# --------------------------------------------------------------------------- dedupe rules
def dedupe_railway_crossings(nodes: list[dict], lc_hw_ways: dict, lc_rw_ways: dict,
                             lc_n1_ways: dict | None = None) -> tuple[list[dict], dict]:
    """Keep level crossings where an N1 highway way meets a railway way.

    Level-crossing nodes are first clustered within 25 m.  A cluster is
    retained only when at least one member node is shared by both an N1-tagged
    highway way (``ref`` token ``N1``) and a mapped railway way; side-road,
    service and yard crossings are excluded.  Retained clusters within
    ``RAIL_N1_MERGE_M`` (100 m) of one another - typically the two carriageways
    of a divided N1 at the same railway crossing - are then merged into one
    physical crossing.

    When ``lc_n1_ways`` is omitted (legacy helper use), any shared highway +
    railway node is accepted and no N1 carriageway merge is applied.
    """
    n1_restricted = lc_n1_ways is not None
    lc_n1_ways = lc_n1_ways or {}
    uf = _UnionFind(len(nodes))
    for i, j, _d in point_pairs_within(nodes, RAIL_CLUSTER_M / 1000.0):
        uf.union(i, j)
    comps = uf.components(len(nodes))
    valid_cluster_members: list[list[dict]] = []
    valid_clusters = 0
    no_road_clusters = no_road_nodes = not_n1_clusters = not_n1_nodes = 0
    valid_nodes = 0
    reasons = collections.Counter()
    for comp in comps:
        members = [nodes[i] for i in comp]
        has_hw = any(bool(lc_hw_ways.get(int(m["osm_id"]))) for m in members)
        has_rail = any(bool(lc_rw_ways.get(int(m["osm_id"]))) for m in members)
        has_both_node = any(bool(lc_hw_ways.get(int(m["osm_id"])) and lc_rw_ways.get(int(m["osm_id"])))
                            for m in members)
        if not (has_both_node or (has_hw and has_rail)):
            no_road_clusters += 1
            no_road_nodes += len(members)
            continue
        has_n1_rail_node = any(bool(lc_n1_ways.get(int(m["osm_id"])))
                               and bool(lc_rw_ways.get(int(m["osm_id"]))) for m in members)
        if n1_restricted and not has_n1_rail_node:
            not_n1_clusters += 1
            not_n1_nodes += len(members)
            continue
        valid_clusters += 1
        valid_nodes += len(members)
        if len(members) > 1:
            reasons["level_crossing_nodes<=25m"] += len(members) - 1
        valid_cluster_members.append(members)

    # Merge N1-crossing clusters that are close enough to be one physical
    # crossing across dual carriageways of the same highway.
    merged_count = 0
    if n1_restricted and len(valid_cluster_members) > 1:
        cluster_pts = [{
            "osm_id": idx,
            "lat": sum(float(m["lat"]) for m in mem) / len(mem),
            "lon": sum(float(m["lon"]) for m in mem) / len(mem),
        } for idx, mem in enumerate(valid_cluster_members)]
        uf2 = _UnionFind(len(cluster_pts))
        for i, j, _d in point_pairs_within(cluster_pts, RAIL_N1_MERGE_M / 1000.0):
            uf2.union(i, j)
        merged_groups = uf2.components(len(cluster_pts))
        valid_feats = []
        for grp in merged_groups:
            members = [m for ci in grp for m in valid_cluster_members[ci]]
            if len(grp) > 1:
                merged_count += len(grp) - 1
                reasons["n1_crossing_clusters<=100m"] += len(grp) - 1
            valid_feats.append(_make_feature("railway_crossing", members, [], area_ways=False))
    else:
        valid_feats = [_make_feature("railway_crossing", members, [], area_ways=False)
                       for members in valid_cluster_members]

    extra = {
        "clusters_total": len(comps),
        "valid_nodes_in_clusters": valid_nodes,
        "excluded_clusters_no_road_way": no_road_clusters,
        "excluded_nodes_no_road_way": no_road_nodes,
        "excluded_clusters_not_on_n1": not_n1_clusters,
        "excluded_nodes_not_on_n1": not_n1_nodes,
        "clusters_with_n1_rail_shared_node": valid_clusters,
        "n1_crossing_clusters_merged_within_100m": merged_count,
        "n1_crossings_after_carriageway_merge": len(valid_feats),
        "total_removed_vs_raw": len(nodes) - len(valid_feats),
    }
    rules = [
        "single-linkage cluster of railway=level_crossing nodes within 25 m (node coordinates)",
        "retain a cluster only when at least one member node is shared by both a highway way whose ref contains N1 (the N1 highway) and a mapped railway way",
        "excluded clusters are side-road, service, yard or unconnected level_crossing nodes where no N1 highway way shares the node with a railway way",
        "retained N1 crossing clusters whose centroids are within 100 m of one another (e.g. the two carriageways of a divided N1 at the same crossing) are merged into one physical crossing",
        "representative geometry = one point at the cluster centroid (union of member node locations)",
        "pre-dedupe raw snapshot counted every level_crossing node separately (including dual-track/yard/side-road duplicates)",
    ]
    stats = _layer_stats("railway_crossing", nodes, [], valid_feats, reasons, rules, extra)
    stats["merge_counts_by_rule"] = {
        "level_crossing_nodes<=25m": max(0, valid_nodes - valid_clusters),
        "n1_crossing_clusters<=100m": merged_count,
        "excluded_no_road_way_nodes": no_road_nodes,
        "excluded_not_on_n1_nodes": not_n1_nodes,
    }
    return valid_feats, stats


def dedupe_way_cluster(ft: str, ways: list[dict], thr_m: float, rules: list[str],
                       identity_check=None) -> tuple[list[dict], dict]:
    """Union ways sharing a node or within ``thr_m`` geometry distance."""
    n = len(ways)
    uf = _UnionFind(n)
    parts = [ [way_part(w, area=False)] for w in ways ]
    bboxes = [_parts_bbox(p) for p in parts]
    thr_km = thr_m / 1000.0
    reasons = collections.Counter()
    rejected: list[dict] = []
    # Shared OSM nodes.
    node_to_ways: dict[int, list[int]] = collections.defaultdict(list)
    for i, w in enumerate(ways):
        for nid in (w.get("nodes") or []):
            node_to_ways[int(nid)].append(i)
    shared_pairs = 0
    for nid, wids in node_to_ways.items():
        uniq = sorted(set(wids))
        if len(uniq) < 2:
            continue
        for a_i in range(len(uniq)):
            for b_i in range(a_i + 1, len(uniq)):
                i, j = uniq[a_i], uniq[b_i]
                if identity_check is not None and not identity_check(ways[i], ways[j]):
                    continue
                shared_pairs += 1
                if uf.union(i, j):
                    reasons["shared_osm_node"] += 1
    # Geometry proximity.
    prox_pairs = 0
    for i in range(n):
        for j in range(i + 1, n):
            if _bbox_gap_km(bboxes[i], bboxes[j]) > thr_km + 1e-12:
                continue
            d = geometry_distance_km(parts[i], parts[j])
            if d <= thr_km + 1e-12:
                if identity_check is not None and not identity_check(ways[i], ways[j]):
                    rejected.append({
                        "way_a": int(ways[i]["osm_id"]), "name_a": display_name(ways[i]["tags"]),
                        "ref_a": ways[i]["tags"].get("ref", ""), "highway_a": ways[i]["tags"].get("highway", ""),
                        "way_b": int(ways[j]["osm_id"]), "name_b": display_name(ways[j]["tags"]),
                        "ref_b": ways[j]["tags"].get("ref", ""), "highway_b": ways[j]["tags"].get("highway", ""),
                        "distance_m": round(d * 1000.0, 1),
                    })
                    continue
                prox_pairs += 1
                if uf.union(i, j):
                    reasons[f"geometry<={int(thr_m)}m"] += 1
    comps = uf.components(n)
    feats: list[dict] = []
    for comp in comps:
        members = [ways[i] for i in comp]
        feats.append(_make_feature(ft, [], members, area_ways=False))
    extra = {
        "shared_node_unions": shared_pairs,
        "geometry_unions": prox_pairs,
    }
    if identity_check is not None:
        extra["rejected_identity_mismatch_pairs"] = len(rejected)
        extra["rejected_identity_examples"] = sorted(rejected, key=lambda r: r["distance_m"])[:12]
    stats = _layer_stats(ft, [], ways, feats, reasons, rules, extra)
    return feats, stats


def dedupe_cluster_layer(ft: str, nodes: list[dict], ways: list[dict],
                         node_node_m: float, node_way_m: float, way_way_m: float,
                         area_ways: bool, rules: list[str]) -> tuple[list[dict], dict]:
    """Generic node/way union: node-node, node-way and way-way thresholds."""
    N, W = len(nodes), len(ways)
    uf = _UnionFind(N + W)
    reasons = collections.Counter()
    # Node-node.
    for i, j, _d in point_pairs_within(nodes, node_node_m / 1000.0):
        if uf.union(i, j):
            reasons[f"node_node<={int(node_node_m)}m"] += 1
    # Node-way exact point-to-geometry distance (all ways, to catch multi-way junctions).
    if N and W:
        node_units = ra.unit_vectors([n["lat"] for n in nodes], [n["lon"] for n in nodes]).reshape(-1, 3)
        for w_i, w in enumerate(ways):
            idx = ra._GeometryIndex([{"lat": 0.0, "lon": 0.0, "parts": [way_part(w, area=area_ways)]}])
            dist, _ = idx.nearest(node_units)
            for n_i in np.flatnonzero(dist <= node_way_m / 1000.0 + 1e-12):
                if uf.union(int(n_i), N + w_i):
                    reasons[f"node_way<={int(node_way_m)}m"] += 1
    # Way-way geometry proximity.
    if W > 1:
        wparts = [[way_part(w, area=area_ways)] for w in ways]
        wbb = [_parts_bbox(p) for p in wparts]
        for i in range(W):
            for j in range(i + 1, W):
                if _bbox_gap_km(wbb[i], wbb[j]) > way_way_m / 1000.0 + 1e-12:
                    continue
                if geometry_distance_km(wparts[i], wparts[j]) <= way_way_m / 1000.0 + 1e-12:
                    if uf.union(N + i, N + j):
                        reasons[f"way_way<={int(way_way_m)}m"] += 1
    comps = uf.components(N + W)
    feats: list[dict] = []
    for comp in comps:
        nm = [nodes[k] for k in comp if k < N]
        wm = [ways[k - N] for k in comp if k >= N]
        feats.append(_make_feature(ft, nm, wm, area_ways=area_ways))
    stats = _layer_stats(ft, nodes, ways, feats, reasons, rules)
    return feats, stats


def dedupe_poi(ft: str, nodes: list[dict], ways: list[dict]) -> tuple[list[dict], dict]:
    """Deduplicate POI nodes/ways of one type (see thresholds above)."""
    N, W = len(nodes), len(ways)
    uf = _UnionFind(N + W)
    reasons = collections.Counter()
    rules: list[str] = []
    # Node-node.
    if N > 1:
        if ft == "bus_stop":
            rules.append(f"bus_stop nodes: same name within {int(BUS_STOP_SAME_NAME_M)} m, or any names within {int(BUS_STOP_CLOSE_M)} m")
            for i, j, d in point_pairs_within(nodes, BUS_STOP_SAME_NAME_M / 1000.0):
                if same_name(nodes[i]["tags"], nodes[j]["tags"]) and d <= BUS_STOP_SAME_NAME_M / 1000.0 + 1e-12:
                    if uf.union(i, j):
                        reasons[f"same_name<={int(BUS_STOP_SAME_NAME_M)}m"] += 1
                elif d <= BUS_STOP_CLOSE_M / 1000.0 + 1e-12:
                    if uf.union(i, j):
                        reasons[f"very_close<={int(BUS_STOP_CLOSE_M)}m"] += 1
        else:
            thr_m = POI_NODE_SAME_NAME_M[ft]
            rules.append(f"{ft} nodes: same normalised name within {int(thr_m)} m")
            for i, j, d in point_pairs_within(nodes, thr_m / 1000.0):
                if same_name(nodes[i]["tags"], nodes[j]["tags"]):
                    if uf.union(i, j):
                        reasons[f"same_name<={int(thr_m)}m"] += 1
    # Node-way (each node matched to its nearest same-type way).
    if N and W:
        wparts = [[way_part(w, area=True)] for w in ways]
        wfeats = [{"lat": w["lat"], "lon": w["lon"], "parts": wparts[i]} for i, w in enumerate(ways)]
        idx = ra._GeometryIndex(wfeats)
        units = ra.unit_vectors([n["lat"] for n in nodes], [n["lon"] for n in nodes]).reshape(-1, 3)
        dist, nearest = idx.nearest(units)
        rules.extend([
            "node inside/on a same-type way polygon or exactly on its geometry -> duplicate (absorbed)",
            f"node within {int(POI_NODE_WAY_NAME_M)} m of its nearest same-type way with compatible/similar or one-side-unnamed name -> duplicate",
        ])
        if ft != "bus_stop":
            rules.append(f"node within {int(POI_NODE_WAY_SAME_NAME_M)} m of its nearest same-type way with the same name -> duplicate")
        for k, (d, f) in enumerate(zip(dist, nearest)):
            if f < 0:
                continue
            f = int(f)
            if d == 0.0:
                if uf.union(k, N + f):
                    reasons["node_way_contained_or_zero"] += 1
            elif d <= POI_NODE_WAY_NAME_M / 1000.0 + 1e-12 and name_compatible(nodes[k]["tags"], ways[f]["tags"]):
                if uf.union(k, N + f):
                    reasons[f"node_way<={int(POI_NODE_WAY_NAME_M)}m_name_compatible"] += 1
            elif (ft != "bus_stop" and d <= POI_NODE_WAY_SAME_NAME_M / 1000.0 + 1e-12
                  and same_name(nodes[k]["tags"], ways[f]["tags"])):
                if uf.union(k, N + f):
                    reasons[f"node_way<={int(POI_NODE_WAY_SAME_NAME_M)}m_same_name"] += 1
    # Way-way.
    if W > 1 and ft != "bus_stop":
        rules.append(f"same-type ways with the same name and geometry distance within {int(POI_WAY_WAY_SAME_NAME_M)} m -> duplicate")
        wparts = [[way_part(w, area=True)] for w in ways]
        wbb = [_parts_bbox(p) for p in wparts]
        for i in range(W):
            for j in range(i + 1, W):
                if not same_name(ways[i]["tags"], ways[j]["tags"]):
                    continue
                if _bbox_gap_km(wbb[i], wbb[j]) > POI_WAY_WAY_SAME_NAME_M / 1000.0 + 1e-12:
                    continue
                if geometry_distance_km(wparts[i], wparts[j]) <= POI_WAY_WAY_SAME_NAME_M / 1000.0 + 1e-12:
                    if uf.union(N + i, N + j):
                        reasons[f"way_way_same_name<={int(POI_WAY_WAY_SAME_NAME_M)}m"] += 1
    if not rules:
        rules = ["no duplicate merge criteria triggered for this layer"]
    comps = uf.components(N + W)
    feats: list[dict] = []
    for comp in comps:
        nm = [nodes[k] for k in comp if k < N]
        wm = [ways[k - N] for k in comp if k >= N]
        feats.append(_make_feature(ft, nm, wm, area_ways=True))
    stats = _layer_stats(ft, nodes, ways, feats, reasons, rules)
    return feats, stats


def dedupe_none(nodes: list[dict], ways: list[dict], area_ways: bool) -> tuple[list[dict], dict]:
    """Context layers kept as mapped: one feature per OSM element (no dedupe)."""
    feats: list[dict] = []
    for n in sorted(nodes, key=lambda m: int(m["osm_id"])):
        feats.append(_make_feature(n["type"], [n], [], area_ways=area_ways))
    for w in sorted(ways, key=lambda m: int(m["osm_id"])):
        feats.append(_make_feature(w["type"], [], [w], area_ways=area_ways))
    stats = _layer_stats(ways[0]["type"] if ways else nodes[0]["type"], nodes, ways, feats,
                         collections.Counter(), ["no deduplication (context layer, one feature per mapped OSM element)"])
    return feats, stats


# --------------------------------------------------------------------------- network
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


def _pbf_provenance(pbf: Path) -> dict:
    prov: dict = {
        "file": pbf.name,
        "size_bytes": int(pbf.stat().st_size),
        "mtime_utc": datetime.fromtimestamp(pbf.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
    }
    h = hashlib.sha256()
    with open(pbf, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    prov["sha256"] = h.hexdigest()
    try:
        import osmium
        header = osmium.FileProcessor(str(pbf)).header

        def _hv(key):
            try:
                val = header.get(key)
            except Exception:
                return None
            return str(val) if val not in (None, "") else None

        prov.update({
            "header_timestamp": _hv("timestamp"),
            "osmosis_replication_timestamp": _hv("osmosis_replication_timestamp"),
            "osmosis_replication_sequence_number": _hv("osmosis_replication_sequence_number"),
            "generator": _hv("generator"),
            "osm_base": _hv("osm_base"),
        })
    except Exception as exc:
        prov["header_error"] = str(exc)
    return prov


# --------------------------------------------------------------------------- main scan/build
def build_snapshot(pbf: Path, out_path: Path, verbose: bool = True) -> dict:
    import osmium

    t0 = time.time()
    log = print if verbose else (lambda *a, **k: None)
    pts = load_corridor_points()
    grid = Grid(pts)
    provenance = _pbf_provenance(pbf)
    log("reading", pbf, f"({provenance['size_bytes'] / 1e6:.0f} MB)…", flush=True)

    nodes_raw: list[dict] = []
    ways_raw: list[dict] = []
    counters = collections.Counter()
    n1_lanes: collections.Counter = collections.Counter()
    lc_nodes: dict[int, tuple[float, float]] = {}
    lc_hw_ways: dict[int, set] = collections.defaultdict(set)
    lc_rw_ways: dict[int, set] = collections.defaultdict(set)
    lc_n1_ways: dict[int, set] = collections.defaultdict(set)
    n1_way_count = 0
    # N1 topology and short non-N1 highway ways used to find N1 median U-turn
    # crossovers (paired one-way link roads between the opposing carriageways).
    n1_way_nodes: dict[int, list[int]] = {}
    n1_way_meta: dict[int, dict] = {}
    uturn_candidates: list[dict] = []

    class Handler(osmium.SimpleHandler):
        """Single-pass extractor mirroring the deep scan: nodes then ways with locations."""

        def node(self, n):
            nonlocal n1_way_count
            if not n.tags:
                return
            lat, lon = float(n.location.lat), float(n.location.lon)
            if not (CORRIDOR["lat_min"] <= lat <= CORRIDOR["lat_max"]
                    and CORRIDOR["lon_min"] <= lon <= CORRIDOR["lon_max"]):
                return
            d = {t.k: t.v for t in n.tags}
            nid = int(n.id)
            if d.get("railway") == "level_crossing":
                lc_nodes[nid] = (lat, lon)
            if not candidate(d):
                return
            ft = feature_type(d)
            if not ft:
                return
            counters["node_candidates"] += 1
            if not grid.near(lat, lon, NEAR_ROAD_KM):
                return
            counters["nodes_kept"] += 1
            nodes_raw.append({
                "osm_type": "node", "osm_id": nid, "type": ft[0],
                "lat": lat, "lon": lon, "tags": d,
            })

        def way(self, w):
            nonlocal n1_way_count
            if not w.tags:
                return
            d = {t.k: t.v for t in w.tags}
            ref = d.get("ref", "")
            if "N1" in ref.split(";") and d.get("highway"):
                n1_way_count += 1
                key = d.get("lanes") or "untagged"
                n1_lanes[key] += 1
            try:
                ids = [int(nd.ref) for nd in w.nodes]
                coords = [(float(nd.location.lat), float(nd.location.lon)) for nd in w.nodes
                          if nd.location.valid()]
            except Exception:
                return
            if not coords:
                return
            lats = [c[0] for c in coords]
            lons = [c[1] for c in coords]
            if (max(lats) < CORRIDOR["lat_min"] - 0.06 or min(lats) > CORRIDOR["lat_max"] + 0.06
                    or max(lons) < CORRIDOR["lon_min"] - 0.06 or min(lons) > CORRIDOR["lon_max"] + 0.06):
                return
            # Level-crossing topology: which ways share each level_crossing node.
            wid = int(w.id)
            hw_tag = d.get("highway")
            is_n1 = bool(hw_tag) and "N1" in ref.split(";")
            if is_n1:
                n1_way_nodes[wid] = ids
                n1_way_meta[wid] = {"oneway": d.get("oneway", "no"), "highway": hw_tag}
            shared = sorted({i for i in ids if i in lc_nodes})
            if shared:
                if hw_tag:
                    for i in shared:
                        lc_hw_ways[i].add(wid)
                        if is_n1:
                            lc_n1_ways[i].add(wid)
                elif d.get("railway"):
                    for i in shared:
                        lc_rw_ways[i].add(wid)
            ft = feature_type(d) if candidate(d) else None
            if ft is None and hw_tag and not is_n1:
                # Short non-N1 highway way: may be an N1 median U-turn crossover.
                length_m = _line_length_m(coords)
                if length_m <= UTURN_N1_LINK_MAX_M:
                    uturn_candidates.append({
                        "osm_type": "way", "osm_id": wid, "type": "uturn",
                        "lat": sum(lats) / len(lats), "lon": sum(lons) / len(lons),
                        "tags": d, "nodes": ids, "coords": coords,
                        "closed": bool(ids and ids[0] == ids[-1]),
                        "length_m": round(length_m, 2),
                    })
            if not ft:
                return
            counters["way_candidates"] += 1
            near_km = min(grid.min_distance_km(lat, lon, NEAR_ROAD_KM) for lat, lon in coords)
            if near_km > NEAR_ROAD_KM:
                return
            counters["ways_kept"] += 1
            ways_raw.append({
                "osm_type": "way", "osm_id": int(w.id), "type": ft[0],
                "lat": sum(lats) / len(lats), "lon": sum(lons) / len(lons),
                "tags": d, "nodes": ids, "coords": coords,
                "closed": bool(ids and ids[0] == ids[-1]),
                "min_corridor_km": round(float(near_km), 3),
            })
            if counters["ways_kept"] % 250 == 0:
                log("  ways kept", counters["ways_kept"], flush=True)

    handler = Handler()
    log("scanning…", flush=True)
    handler.apply_file(str(pbf), locations=True, idx="flex_mem")
    log("scan done", round(time.time() - t0, 1), dict(counters),
        "raw nodes", len(nodes_raw), "raw ways", len(ways_raw), flush=True)

    # N1 median U-turn crossovers: qualify short one-way link ways between
    # opposing one-way N1 carriageways and group paired links per site.  Kept
    # link ways join ways_raw so raw/physical counts and dedupe accounting
    # include them alongside tagged turning_loop/turning_circle elements.
    uturn_link_ways, uturn_x_meta = extract_n1_uturn_crossovers(
        n1_way_nodes, n1_way_meta, uturn_candidates)
    uturn_kept_links, uturn_x_feats, uturn_x_meta2 = dedupe_n1_uturn_crossovers(uturn_link_ways)
    ways_raw.extend(uturn_kept_links)
    log("N1 U-turn crossovers", {**uturn_x_meta, **uturn_x_meta2}, flush=True)

    # Group raw elements by feature type.
    raw_nodes_by_type: dict[str, list[dict]] = collections.defaultdict(list)
    raw_ways_by_type: dict[str, list[dict]] = collections.defaultdict(list)
    for n in nodes_raw:
        raw_nodes_by_type[n["type"]].append(n)
    for w in ways_raw:
        raw_ways_by_type[w["type"]].append(w)
    raw_counts_by_type = {
        t: len(raw_nodes_by_type.get(t, [])) + len(raw_ways_by_type.get(t, []))
        for t in FEATURE_TYPES
    }
    raw_counts_by_type = {k: v for k, v in raw_counts_by_type.items() if v}

    # Run dedupe per type.
    features_by_type: dict[str, list[dict]] = {}
    dedupe_by_type: dict[str, dict] = {}

    feats, stats = dedupe_railway_crossings(
        raw_nodes_by_type.get("railway_crossing", []), lc_hw_ways, lc_rw_ways, lc_n1_ways)
    features_by_type["railway_crossing"] = feats
    dedupe_by_type["railway_crossing"] = stats

    for ft in ("bridge", "flyover", "foot_overbridge"):
        ways = raw_ways_by_type.get(ft, [])
        if ft == "bridge":
            rules = [
                "union bridge ways that share an OSM node ID, or whose geometries are within 25 m AND identity-compatible",
                "identity-compatible = same non-empty ref, or same normalised name, or at least one unnamed with the same base highway class (trunk/primary/secondary/tertiary/motorway)",
                "ways within 25 m with different names/refs (e.g. parallel distinct roads) are NOT merged",
                "geometry = union of all member way linestrings (parts); catchments use exact distance to any part",
            ]
            feats, stats = dedupe_way_cluster(ft, ways, WAY_CLUSTER_M, rules,
                                              identity_check=bridge_identity_compatible)
        elif ft == "flyover":
            rules = [
                "union flyover/overpass ways sharing an OSM node ID or within 25 m geometry distance (single-linkage)",
                "geometry = union of all member way linestrings (parts)",
            ]
            feats, stats = dedupe_way_cluster(ft, ways, WAY_CLUSTER_M, rules)
        else:
            rules = [
                "union foot overbridge/footbridge ways sharing an OSM node ID or within 25 m geometry distance (single-linkage)",
                "geometry = union of all member way linestrings (parts)",
            ]
            feats, stats = dedupe_way_cluster(ft, ways, WAY_CLUSTER_M, rules)
        features_by_type[ft] = feats
        dedupe_by_type[ft] = stats

    feats, stats = dedupe_cluster_layer(
        "toll_plaza", raw_nodes_by_type.get("toll_plaza", []), raw_ways_by_type.get("toll_plaza", []),
        TOLL_CLUSTER_M, TOLL_CLUSTER_M, TOLL_CLUSTER_M, True,
        ["single-linkage cluster of toll_plaza nodes/ways within 100 m (node-node, node-way geometry, way-way geometry)",
         "one physical toll plaza/gantry may be mapped as several booth nodes and building polygons",
         "geometry = union of member way polygons, or point centroid when only nodes exist"])
    features_by_type["toll_plaza"] = feats
    dedupe_by_type["toll_plaza"] = stats

    feats, stats = dedupe_cluster_layer(
        "intersection", raw_nodes_by_type.get("intersection", []), raw_ways_by_type.get("intersection", []),
        INTERSECTION_NODE_NODE_M, INTERSECTION_NODE_WAY_M, INTERSECTION_WAY_WAY_M, True,
        [f"union intersection nodes within {int(INTERSECTION_NODE_NODE_M)} m, nodes within {int(INTERSECTION_NODE_WAY_M)} m of an intersection way, and intersection ways within {int(INTERSECTION_WAY_WAY_M)} m geometry distance",
         "merges traffic-signal/junction node duplicates and duplicate roundabout ways for one junction",
         "geometry = union of member way polygons/lines, or point centroid when only nodes exist"])
    features_by_type["intersection"] = feats
    dedupe_by_type["intersection"] = stats

    # U-turn: explicitly tagged turning_loop/turning_circle elements (one
    # feature per mapped element) plus N1 median U-turn crossovers (paired
    # one-way link ways between opposing N1 carriageways, merged per site).
    uturn_tagged_nodes = raw_nodes_by_type.get("uturn", [])
    uturn_all_ways = raw_ways_by_type.get("uturn", [])
    uturn_tagged_ways = [w for w in uturn_all_ways if not w.get("_crossover")]
    uturn_feats: list[dict] = []
    for n in sorted(uturn_tagged_nodes, key=lambda m: int(m["osm_id"])):
        uturn_feats.append(_make_feature("uturn", [n], [], area_ways=False))
    for w in sorted(uturn_tagged_ways, key=lambda m: int(m["osm_id"])):
        uturn_feats.append(_make_feature("uturn", [], [w], area_ways=False))
    uturn_feats.extend(uturn_x_feats)
    uturn_reasons: collections.Counter = collections.Counter()
    if uturn_kept_links:
        uturn_reasons[f"n1_median_crossover_links<={int(UTURN_N1_CLUSTER_M)}m"] = (
            len(uturn_kept_links) - len(uturn_x_feats))
    uturn_rules = [
        "tagged highway=turning_loop/turning_circle nodes and ways are kept as mapped (one feature per OSM element; a close pair may be opposite carriageways)",
        "N1 median U-turn crossovers are one-way *_link ways (base class matching N1) whose two end nodes belong to two distinct one-way N1 highway ways (the opposing carriageways), 20-120 m long",
        "paired directional crossover links whose midpoints are within 150 m and share an N1 way are merged into one physical U-turn; a lone link is kept only when its name explicitly says U-turn, otherwise it is treated as a junction slip and excluded",
        "links shorter than 20 m or longer than 120 m (junction slips and interchange ramps), two-way links, and links not joining two opposing one-way N1 carriageways are excluded",
        "geometry = union of member link linestrings (parts); tagged turning circles are point features",
    ]
    uturn_extra = {
        "tagged_turning_elements": len(uturn_tagged_nodes) + len(uturn_tagged_ways),
        **uturn_x_meta,
        **uturn_x_meta2,
    }
    uturn_stats = _layer_stats("uturn", uturn_tagged_nodes, uturn_all_ways, uturn_feats,
                               uturn_reasons, uturn_rules, extra=uturn_extra)
    features_by_type["uturn"] = uturn_feats
    dedupe_by_type["uturn"] = uturn_stats

    for ft in ("bus_stop", "school", "market", "fuel_station", "commercial_area"):
        feats, stats = dedupe_poi(ft, raw_nodes_by_type.get(ft, []), raw_ways_by_type.get(ft, []))
        features_by_type[ft] = feats
        dedupe_by_type[ft] = stats

    for ft in ("_residential", "_place_town"):
        feats, stats = dedupe_none(raw_nodes_by_type.get(ft, []), raw_ways_by_type.get(ft, []),
                                   area_ways=(ft == "_residential"))
        features_by_type[ft] = feats
        dedupe_by_type[ft] = stats

    # Flatten and sort features deterministically.
    type_order = list(FEATURE_TYPES)
    features: list[dict] = []
    for ft in type_order:
        feats = sorted(features_by_type.get(ft, []),
                       key=lambda f: (str(f.get("osm_type")), int(f.get("osm_id") or 0)))
        features.extend(feats)
    counts_by_type = {ft: len(features_by_type.get(ft, [])) for ft in type_order
                      if features_by_type.get(ft)}
    # Keep counts in a stable feature-type order.
    counts_by_type = {k: counts_by_type[k] for k in type_order if k in counts_by_type}
    raw_counts_by_type = {
        **{k: len(raw_nodes_by_type.get(k, [])) + len(raw_ways_by_type.get(k, []))
           for k in ("foot_overbridge", "flyover", "bridge", "toll_plaza", "railway_crossing",
                     "intersection", "uturn", "bus_stop", "market", "school", "fuel_station",
                     "commercial_area", "_residential", "_place_town")},
    }
    raw_counts_by_type = {k: v for k, v in raw_counts_by_type.items() if v}

    geometry_summary: dict[str, dict[str, int]] = {}
    for f in features:
        block = geometry_summary.setdefault(f["type"], {"point": 0, "line": 0, "polygon": 0, "multipart": 0})
        block[f["geometry_type"]] = block.get(f["geometry_type"], 0) + 1
        if f.get("parts"):
            block["multipart"] = block.get("multipart", 0) + 1

    dedupe_meta = {
        "schema": "n1-osm-dedupe/1",
        "applied": True,
        "raw_total": sum(raw_counts_by_type.values()),
        "physical_total": sum(counts_by_type.values()),
        "removed_total": sum(raw_counts_by_type.values()) - sum(counts_by_type.values()),
        "thresholds_m": {
            "railway_crossing_node_cluster": RAIL_CLUSTER_M,
            "railway_n1_carriageway_merge": RAIL_N1_MERGE_M,
            "way_cluster_shared_node_or_geometry": WAY_CLUSTER_M,
            "toll_plaza_cluster": TOLL_CLUSTER_M,
            "intersection_node_node": INTERSECTION_NODE_NODE_M,
            "intersection_node_way": INTERSECTION_NODE_WAY_M,
            "intersection_way_way": INTERSECTION_WAY_WAY_M,
            "bus_stop_node_same_name": BUS_STOP_SAME_NAME_M,
            "bus_stop_node_any_name": BUS_STOP_CLOSE_M,
            "poi_node_same_name": POI_NODE_SAME_NAME_M,
            "poi_node_way_compatible_name": POI_NODE_WAY_NAME_M,
            "poi_node_way_same_name": POI_NODE_WAY_SAME_NAME_M,
            "poi_way_way_same_name": POI_WAY_WAY_SAME_NAME_M,
            "uturn_n1_link_min": UTURN_N1_LINK_MIN_M,
            "uturn_n1_link_max": UTURN_N1_LINK_MAX_M,
            "uturn_n1_crossover_cluster": UTURN_N1_CLUSTER_M,
        },
        "by_type": dedupe_by_type,
        "notes": [
            "Each snapshot feature is one physical mapped item assembled from one or more OSM elements; raw pre-dedupe counts are preserved in raw_counts_by_type.",
            "Way-to-point and way-to-way distances use exact great-circle point-to-segment geometry with polygon containment (not centroids); thresholds are in metres on WGS84 geography.",
            "Name matching uses OSM name tags (English/Bengali names, alt/old/official/short names): the full name plus the part before the first comma (name without trailing address); comma-separated address fragments (road/locality/city) are not alternative names. Token similarity is only used for very close node-way matches as recorded per type.",
            "Dedupe reduces double counting of the same physical item in OSM data; it cannot verify field ground truth or fix missing unmapped features.",
            "Railway level crossings are restricted to clusters containing a level_crossing node shared by both a highway way whose ref contains N1 and a mapped railway way; side-road, service and yard crossings are excluded, and retained N1 clusters within 100 m (divided-carriageway crossings) are merged into one physical crossing.",
            "U-turns combine explicitly tagged highway=turning_loop/turning_circle elements with N1 median U-turns mapped as paired one-way *_link crossovers between opposing one-way N1 carriageways (20-120 m links; directional pairs within 150 m merged per site). Unmapped or lone unnamed crossover links cannot be counted.",
            "OSM covers mapped features only; coverage is partial and lowest for commercial areas, junctions, markets and U-turns.",
        ],
    }

    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    osm_base_timestamps = []
    for key in ("osmosis_replication_timestamp", "header_timestamp"):
        val = provenance.get(key)
        if val and val not in osm_base_timestamps:
            osm_base_timestamps.append(val)

    result = {
        "schema": SCHEMA_VERSION,
        "source": "OpenStreetMap via Geofabrik Bangladesh extract",
        "source_file": pbf.name,
        "license": "ODbL 1.0",
        "attribution": "© OpenStreetMap contributors",
        "fetched_at": fetched_at,
        "pbf": provenance,
        "osm_base_timestamps": osm_base_timestamps,
        "corridor": CORRIDOR,
        "near_road_km": NEAR_ROAD_KM,
        "feature_types": FEATURE_TYPES,
        "counts_by_type": counts_by_type,
        "raw_counts_by_type": raw_counts_by_type,
        "counts_total": sum(counts_by_type.values()),
        "raw_counts_total": sum(raw_counts_by_type.values()),
        "dedupe": dedupe_meta,
        "geometry_summary": geometry_summary,
        "n1_ways_seen": n1_way_count,
        "n1_lanes_tag_counts": dict(n1_lanes),
        "features": features,
        "parse_seconds": round(time.time() - t0, 1),
    }
    # Consistency checks before writing.
    assert sum(counts_by_type.values()) == len(features), "feature count mismatch"
    assert sum(raw_counts_by_type.values()) == len(nodes_raw) + len(ways_raw), "raw count mismatch"
    for f in features:
        assert f["geometry_type"] in ("point", "line", "polygon")
        assert f.get("coords"), "feature without coords"
        assert f["type"] in FEATURE_TYPES

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(out_path)
    log("wrote", out_path, f"{out_path.stat().st_size / 1024:.0f} KB")
    log("counts_by_type", counts_by_type)
    log("raw_counts_by_type", raw_counts_by_type)
    log("dedupe removed", dedupe_meta["removed_total"])
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pbf", help="path to an OpenStreetMap PBF extract (Bangladesh)")
    parser.add_argument("--out", default=str(OUT_PATH))
    args = parser.parse_args()

    pbf = Path(args.pbf) if args.pbf else Path(tempfile.gettempdir()) / "bangladesh-latest.osm.pbf"
    if not pbf.exists():
        pbf = Path("/private/var/folders/wy/dgz9j9l525v7tx3c8npq895h0000gn/T/opencode/osm/bangladesh-latest.osm.pbf")
    if not pbf.exists():
        download_pbf(pbf)
    build_snapshot(pbf, Path(args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
