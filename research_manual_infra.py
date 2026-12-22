"""Manual infrastructure pins for Module 4 (F4) — user annotations only.

Missing infrastructure that is not in OpenStreetMap can be dropped on the F4
map as a point pin, or drawn as a line or polygon (for example a foot
overbridge drawn as a line).  Manual features are stored separately in
``data/research/manual_infrastructure.json`` and are deliberately *never*
mixed into the OSM snapshot, its counts, the distance indexes or any chart.
The OSM snapshot and crash datasets remain read-only.
"""
from __future__ import annotations

import json
import math
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import research_analysis as RA

SCHEMA = 2
STORE_REL = Path("research") / "manual_infrastructure.json"
MAX_NAME = 120
MAX_NOTES = 500
MAX_PINS = 2000
MAX_VERTICES = 500
GEOMETRY_TYPES = ("point", "line", "polygon")
MIN_POLYGON_AREA_M2 = 1.0
# Same N1 study corridor as research_osm_fetch.CORRIDOR (kept local so the
# request path does not import the snapshot builder).
CORRIDOR = {"lat_min": 22.25, "lat_max": 23.76, "lon_min": 90.36, "lon_max": 92.03}
STORE_NOTE = ("Manual pins are user-added map annotations stored separately from the OSM "
              "snapshot. They are not included in OSM counts, charts, distance indexes or any statistic.")


class ManualPinError(Exception):
    """Validation / store error that maps directly onto a JSON API response."""

    def __init__(self, message: str, fields: dict[str, str] | None = None, status: int = 400):
        super().__init__(message)
        self.message = message
        self.fields = fields or {}
        self.status = int(status)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _inside_corridor(lat: float, lon: float) -> bool:
    return (CORRIDOR["lat_min"] <= lat <= CORRIDOR["lat_max"]
            and CORRIDOR["lon_min"] <= lon <= CORRIDOR["lon_max"])


def _clean_text(value: Any, field: str, label: str, max_len: int, required: bool) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ManualPinError(f"{label} must be text.", {field: f"{label} must be text."})
    text = " ".join(value.replace("\x00", " ").split()).strip()
    if required and not text:
        raise ManualPinError(f"{label} is required.", {field: f"{label} is required."})
    if len(text) > max_len:
        raise ManualPinError(f"{label} must be {max_len} characters or fewer.",
                             {field: f"{label} must be {max_len} characters or fewer."})
    return text


def _clean_coord(value: Any, field: str, label: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        if isinstance(value, str):
            try:
                value = float(value.strip())
            except ValueError:
                raise ManualPinError(f"{label} must be a number.", {field: f"{label} must be a number."})
        else:
            raise ManualPinError(f"{label} must be a number.", {field: f"{label} must be a number."})
    val = float(value)
    if not math.isfinite(val) or val < lo or val > hi:
        raise ManualPinError(f"{label} must be between {lo:g} and {hi:g}.",
                             {field: f"{label} must be between {lo:g} and {hi:g}."})
    return round(val, 6)


def _clean_type(value: Any) -> str:
    if not isinstance(value, str) or value.strip() not in RA.INFRA_BY_KEY:
        raise ManualPinError("Choose a valid infrastructure type.", {"type": "Unknown infrastructure type."})
    return value.strip()


def _clean_geometry_type(value: Any) -> str:
    if not isinstance(value, str) or value.strip().lower() not in GEOMETRY_TYPES:
        raise ManualPinError("Geometry must be a point, line or polygon.",
                             {"geometry_type": "Choose point, line or polygon."})
    return value.strip().lower()


def _fail_coords(message: str) -> ManualPinError:
    return ManualPinError(message, {"coords": message})


def _clean_coords(value: Any, geometry_type: str) -> list[list[float]]:
    """Validate a vertex list for the geometry type and normalise duplicates."""
    if value is None:
        raise _fail_coords("Coordinates are required.")
    if not isinstance(value, list):
        raise _fail_coords("Coordinates must be a list of [latitude, longitude] pairs.")
    if len(value) > MAX_VERTICES:
        raise _fail_coords(f"Geometry can have at most {MAX_VERTICES} vertices.")
    if not value:
        raise _fail_coords("Coordinates are required.")
    pts: list[list[float]] = []
    for item in value:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise _fail_coords("Each coordinate must be a [latitude, longitude] pair.")
        lat = _clean_coord(item[0], "coords", "Latitude", -90.0, 90.0)
        lon = _clean_coord(item[1], "coords", "Longitude", -180.0, 180.0)
        if not pts or pts[-1] != [lat, lon]:
            pts.append([lat, lon])
    if geometry_type == "polygon" and len(pts) > 1 and pts[0] == pts[-1]:
        pts.pop()  # ignore an explicit closing vertex
    if geometry_type == "point":
        if len(value) != 1 or len(pts) != 1:
            raise _fail_coords("A point needs exactly one coordinate.")
    elif geometry_type == "line":
        if len(pts) < 2 or all(p == pts[0] for p in pts):
            raise _fail_coords("A line needs at least 2 distinct points.")
    else:
        if len(pts) < 3 or len({tuple(p) for p in pts}) < 3:
            raise _fail_coords("A polygon needs at least 3 distinct points.")
        if _polygon_area_m2(pts) < MIN_POLYGON_AREA_M2:
            raise _fail_coords("A polygon must enclose an area (its points are in a straight line).")
    return pts


def _metres_per_deg() -> tuple[float, float]:
    return 110540.0, 111320.0


def _polygon_area_m2(coords: list[list[float]]) -> float:
    lat0 = sum(c[0] for c in coords) / len(coords)
    lon0 = sum(c[1] for c in coords) / len(coords)
    kx = math.cos(math.radians(lat0))
    my, mx = _metres_per_deg()
    pts = [((c[1] - lon0) * kx * mx, (c[0] - lat0) * my) for c in coords]
    a2 = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        a2 += x1 * y2 - x2 * y1
    return abs(a2) / 2.0


def _geometry_anchor(geometry_type: str, coords: list[list[float]]) -> tuple[float, float]:
    """Representative lat/lon of a manual geometry (used for focus and corridor checks)."""
    if geometry_type == "point":
        return round(coords[0][0], 6), round(coords[0][1], 6)
    lat0 = sum(c[0] for c in coords) / len(coords)
    lon0 = sum(c[1] for c in coords) / len(coords)
    kx = math.cos(math.radians(lat0))
    if geometry_type == "line":
        segs = []
        total = 0.0
        for a, b in zip(coords, coords[1:]):
            d = math.hypot((b[1] - a[1]) * kx, b[0] - a[0])
            segs.append(d)
            total += d
        half = total / 2.0
        acc = 0.0
        for (a, b), d in zip(zip(coords, coords[1:]), segs):
            if d > 0 and acc + d >= half:
                t = (half - acc) / d
                lat = a[0] + (b[0] - a[0]) * t
                lon = a[1] + (b[1] - a[1]) * t
                return round(lat, 6), round(lon, 6)
            acc += d
        return round(coords[0][0], 6), round(coords[0][1], 6)
    pts = [((c[1] - lon0) * kx, c[0] - lat0) for c in coords]
    a2 = 0.0
    cx = 0.0
    cy = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        cross = x1 * y2 - x2 * y1
        a2 += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    if abs(a2) < 1e-18:
        return round(lat0, 6), round(lon0, 6)
    cx /= 3.0 * a2
    cy /= 3.0 * a2
    return round(lat0 + cy, 6), round(lon0 + cx / kx, 6)


def _public_pin(raw: dict) -> dict:
    """API view of a stored pin: adds type labels/colour, geometry and corridor status."""
    key = raw["type"]
    meta = RA.INFRA_BY_KEY[key]
    geometry_type = raw.get("geometry_type") or "point"
    coords = raw.get("coords") or [[raw["lat"], raw["lon"]]]
    lat, lon = float(raw["lat"]), float(raw["lon"])
    return {
        "id": raw["id"], "type": key,
        "type_label": meta["label"], "type_short": meta["short"],
        "type_color": RA.INFRA_COLORS[key],
        "name": raw["name"], "notes": raw.get("notes") or "",
        "geometry_type": geometry_type,
        "coords": [[float(c[0]), float(c[1])] for c in coords],
        "vertex_count": len(coords),
        "lat": lat, "lon": lon,
        "inside_corridor": _inside_corridor(lat, lon),
        "created_at": raw["created_at"], "updated_at": raw["updated_at"],
        "source": "manual", "included_in_statistics": False,
    }


class ManualPinStore:
    """Small JSON-file store with validation, atomic writes and a process lock."""

    def __init__(self, path: str | os.PathLike[str]):
        self.path = Path(path)
        self._lock = threading.RLock()

    # ------------------------------------------------------------ persistence
    def _validate_record(self, item: Any) -> dict:
        if not isinstance(item, dict):
            raise ManualPinError("record is not an object.")
        pid = item.get("id")
        if not isinstance(pid, str) or not pid.strip():
            raise ManualPinError("record has no id.")
        ptype = _clean_type(item.get("type"))
        name = _clean_text(item.get("name"), "name", "Name", MAX_NAME, required=True)
        notes = _clean_text(item.get("notes", ""), "notes", "Notes", MAX_NOTES, required=False)
        legacy = "geometry_type" not in item and "coords" not in item
        if legacy:
            geometry_type = "point"
            lat = _clean_coord(item.get("lat"), "lat", "Latitude", -90.0, 90.0)
            lon = _clean_coord(item.get("lon"), "lon", "Longitude", -180.0, 180.0)
            coords = [[lat, lon]]
        else:
            geometry_type = _clean_geometry_type(item.get("geometry_type"))
            coords = _clean_coords(item.get("coords"), geometry_type)
            lat = _clean_coord(item.get("lat"), "lat", "Latitude", -90.0, 90.0)
            lon = _clean_coord(item.get("lon"), "lon", "Longitude", -180.0, 180.0)
        created = item.get("created_at")
        updated = item.get("updated_at") or created
        if not isinstance(created, str) or not created or not isinstance(updated, str) or not updated:
            raise ManualPinError("record has no timestamps.")
        return {"id": pid.strip(), "type": ptype, "name": name, "notes": notes,
                "geometry_type": geometry_type, "coords": coords,
                "lat": lat, "lon": lon, "created_at": created, "updated_at": updated}

    def _load_raw(self) -> list[dict]:
        if not self.path.exists():
            return []
        try:
            text = self.path.read_text(encoding="utf-8")
            data = json.loads(text) if text.strip() else None
        except (OSError, ValueError) as exc:
            raise ManualPinError(f"Manual pin store is unreadable ({self.path.name}): {exc}", status=500)
        if not isinstance(data, dict) or not isinstance(data.get("pins"), list):
            raise ManualPinError(f"Manual pin store has an unexpected format ({self.path.name}).", status=500)
        pins = []
        seen: set[str] = set()
        for item in data["pins"]:
            try:
                rec = self._validate_record(item)
            except ManualPinError as exc:
                raise ManualPinError(f"Manual pin store contains an invalid pin: {exc.message}", status=500)
            if rec["id"] in seen:
                raise ManualPinError("Manual pin store contains duplicate pin ids.", status=500)
            seen.add(rec["id"])
            pins.append(rec)
        return pins

    def _save_raw(self, pins: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": SCHEMA,
            "updated_at": _now(),
            "note": ("User-added manual infrastructure pins. Never merged into the OSM snapshot "
                     "or any count, chart or distance statistic."),
            "pins": pins,
        }
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    # -------------------------------------------------------------------- API
    def list_payload(self) -> dict:
        with self._lock:
            pins = self._load_raw()
        return {
            "schema": SCHEMA, "available": True, "count": len(pins),
            "pins": [_public_pin(p) for p in pins],
            "geometry_types": list(GEOMETRY_TYPES),
            "included_in_statistics": False,
            "corridor": dict(CORRIDOR),
            "store": "server-side JSON (data/research/manual_infrastructure.json)",
            "note": STORE_NOTE,
        }

    def create(self, payload: Any) -> dict:
        if not isinstance(payload, dict):
            raise ManualPinError("JSON body must be an object.")
        ptype = _clean_type(payload.get("type"))
        name = _clean_text(payload.get("name"), "name", "Name", MAX_NAME, required=True)
        notes = _clean_text(payload.get("notes", ""), "notes", "Notes", MAX_NOTES, required=False)
        has_geom = "geometry_type" in payload or "coords" in payload
        if has_geom:
            if "geometry_type" in payload:
                geometry_type = _clean_geometry_type(payload.get("geometry_type"))
            else:
                geometry_type = "point" if "lat" in payload or "lon" in payload else "line"
            if geometry_type == "point":
                if payload.get("coords") is not None:
                    coords = _clean_coords(payload.get("coords"), "point")
                    lat, lon = coords[0]
                else:
                    lat = _clean_coord(payload.get("lat"), "lat", "Latitude", -90.0, 90.0)
                    lon = _clean_coord(payload.get("lon"), "lon", "Longitude", -180.0, 180.0)
                    coords = [[lat, lon]]
            else:
                coords = _clean_coords(payload.get("coords"), geometry_type)
                lat, lon = _geometry_anchor(geometry_type, coords)
        else:
            # Legacy point payload: lat/lon only.
            geometry_type = "point"
            lat = _clean_coord(payload.get("lat"), "lat", "Latitude", -90.0, 90.0)
            lon = _clean_coord(payload.get("lon"), "lon", "Longitude", -180.0, 180.0)
            coords = [[lat, lon]]
        with self._lock:
            pins = self._load_raw()
            if len(pins) >= MAX_PINS:
                raise ManualPinError(f"Manual pin limit reached ({MAX_PINS}). Delete a pin before adding another.")
            existing = {p["id"] for p in pins}
            pid = uuid.uuid4().hex[:12]
            while pid in existing:
                pid = uuid.uuid4().hex[:12]
            now = _now()
            raw = {"id": pid, "type": ptype, "name": name, "notes": notes,
                   "geometry_type": geometry_type, "coords": coords,
                   "lat": lat, "lon": lon, "created_at": now, "updated_at": now}
            pins.append(raw)
            self._save_raw(pins)
        return {"pin": _public_pin(raw), "count": len(pins),
                "included_in_statistics": False, "note": STORE_NOTE}

    def update(self, pin_id: str, payload: Any) -> dict:
        if not isinstance(payload, dict):
            raise ManualPinError("JSON body must be an object.")
        allowed = ("type", "name", "notes", "lat", "lon", "geometry_type", "coords")
        if not any(k in payload for k in allowed):
            raise ManualPinError("Provide at least one of type, name, notes, geometry_type, coords, lat or lon.")
        with self._lock:
            pins = self._load_raw()
            idx = next((i for i, p in enumerate(pins) if p["id"] == pin_id), None)
            if idx is None:
                raise ManualPinError("Manual pin not found.", status=404)
            raw = dict(pins[idx])
            old_geom = raw.get("geometry_type") or "point"
            old_coords = [list(c) for c in (raw.get("coords") or [[raw["lat"], raw["lon"]]])]
            old_lat, old_lon = float(raw["lat"]), float(raw["lon"])
            if "type" in payload:
                raw["type"] = _clean_type(payload.get("type"))
            if "name" in payload:
                raw["name"] = _clean_text(payload.get("name"), "name", "Name", MAX_NAME, required=True)
            if "notes" in payload:
                raw["notes"] = _clean_text(payload.get("notes"), "notes", "Notes", MAX_NOTES, required=False)
            has_geom = "geometry_type" in payload or "coords" in payload
            if has_geom:
                new_geom = _clean_geometry_type(payload.get("geometry_type")) if "geometry_type" in payload else old_geom
                if "coords" in payload or new_geom != old_geom:
                    if "coords" in payload:
                        src = payload.get("coords")
                        if new_geom == "point" and src is None and ("lat" in payload or "lon" in payload):
                            lat = _clean_coord(payload.get("lat", old_lat), "lat", "Latitude", -90.0, 90.0)
                            lon = _clean_coord(payload.get("lon", old_lon), "lon", "Longitude", -180.0, 180.0)
                            coords = [[lat, lon]]
                        else:
                            coords = _clean_coords(src, new_geom)
                            lat, lon = (coords[0][0], coords[0][1]) if new_geom == "point" else _geometry_anchor(new_geom, coords)
                    else:
                        # Geometry type changed without new coordinates.
                        if new_geom == "point":
                            lat = _clean_coord(payload.get("lat", old_lat), "lat", "Latitude", -90.0, 90.0)
                            lon = _clean_coord(payload.get("lon", old_lon), "lon", "Longitude", -180.0, 180.0)
                            coords = [[lat, lon]]
                        else:
                            coords = _clean_coords(old_coords, new_geom)
                            lat, lon = _geometry_anchor(new_geom, coords)
                else:
                    # Same geometry type, no new coords: lat/lon means move (translate)
                    # for lines and polygons, or reposition for a point.
                    if "lat" in payload or "lon" in payload:
                        nlat = _clean_coord(payload.get("lat", old_lat), "lat", "Latitude", -90.0, 90.0)
                        nlon = _clean_coord(payload.get("lon", old_lon), "lon", "Longitude", -180.0, 180.0)
                        if new_geom == "point":
                            lat, lon, coords = nlat, nlon, [[nlat, nlon]]
                        else:
                            dlat = round(nlat - old_lat, 6)
                            dlon = round(nlon - old_lon, 6)
                            moved = []
                            for c in old_coords:
                                mlat = _clean_coord(round(c[0] + dlat, 6), "lat", "Latitude", -90.0, 90.0)
                                mlon = _clean_coord(round(c[1] + dlon, 6), "lon", "Longitude", -180.0, 180.0)
                                moved.append([mlat, mlon])
                            coords = moved
                            lat, lon = _geometry_anchor(new_geom, coords)
                    else:
                        lat, lon, coords = old_lat, old_lon, old_coords
                raw["geometry_type"] = new_geom
                raw["coords"] = coords
                raw["lat"] = lat
                raw["lon"] = lon
            elif "lat" in payload or "lon" in payload:
                nlat = _clean_coord(payload.get("lat", old_lat), "lat", "Latitude", -90.0, 90.0)
                nlon = _clean_coord(payload.get("lon", old_lon), "lon", "Longitude", -180.0, 180.0)
                if old_geom == "point":
                    raw["lat"], raw["lon"] = nlat, nlon
                    raw["coords"] = [[nlat, nlon]]
                else:
                    dlat = round(nlat - old_lat, 6)
                    dlon = round(nlon - old_lon, 6)
                    moved = []
                    for c in old_coords:
                        mlat = _clean_coord(round(c[0] + dlat, 6), "lat", "Latitude", -90.0, 90.0)
                        mlon = _clean_coord(round(c[1] + dlon, 6), "lon", "Longitude", -180.0, 180.0)
                        moved.append([mlat, mlon])
                    raw["coords"] = moved
                    raw["lat"], raw["lon"] = _geometry_anchor(old_geom, moved)
            raw["updated_at"] = _now()
            pins[idx] = raw
            self._save_raw(pins)
        return {"pin": _public_pin(raw), "count": len(pins),
                "included_in_statistics": False, "note": STORE_NOTE}

    def delete(self, pin_id: str) -> dict:
        with self._lock:
            pins = self._load_raw()
            keep = [p for p in pins if p["id"] != pin_id]
            if len(keep) == len(pins):
                raise ManualPinError("Manual pin not found.", status=404)
            self._save_raw(keep)
        return {"deleted": pin_id, "count": len(keep),
                "included_in_statistics": False, "note": STORE_NOTE}
