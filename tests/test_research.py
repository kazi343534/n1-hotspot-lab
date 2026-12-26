"""Tests for the four N1 research modules and their read-only APIs.

Run from the project root with the existing virtualenv:

    ../n1env/bin/python3 -m unittest tests.test_research -v

Production-data tests build their bundle from ``data/`` / ``data/research/``
and are skipped (not faked) when those runtime files are absent — ``data/``
is gitignored.  Pure rule tests (classifier, clustering, section bands,
control matching) always run.
"""
from __future__ import annotations

import copy
import inspect
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import research_analysis as RA  # noqa: E402
import research_build_controls as RBC  # noqa: E402
import research_manual_infra as RMI  # noqa: E402
import research_osm_fetch as ROF  # noqa: E402

PROD_BUNDLE = None
PROD_SKIP_REASON = ""


def setUpModule():
    global PROD_BUNDLE, PROD_SKIP_REASON
    try:
        bundle = RA.get_bundle()
    except Exception as exc:  # pragma: no cover - only when runtime data is broken
        PROD_SKIP_REASON = f"Could not build bundle: {exc}"
        return
    if not bundle.get("available_years"):
        PROD_SKIP_REASON = "No built crash datasets in data/."
        return
    PROD_BUNDLE = bundle


def _snapshot_path(year):
    """Runtime OSM snapshot file for a year (2026 = base snapshot)."""
    name = "infrastructure_osm.json" if year == 2026 else f"infrastructure_osm_{year}.json"
    return ROOT / "data" / "research" / name


def _snapshot_mapped_total(year):
    """Mapped (deduplicated) 12-type total read straight from the year's snapshot file."""
    raw = json.loads(_snapshot_path(year).read_text(encoding="utf-8"))
    counts = raw.get("counts_by_type") or {}
    return sum(int(counts.get(k) or 0) for k in RA.INFRA_KEYS)


def _snapshot_type_count(year, key):
    """Mapped count for one infrastructure type in a year's snapshot file."""
    raw = json.loads(_snapshot_path(year).read_text(encoding="utf-8"))
    return int((raw.get("counts_by_type") or {}).get(key) or 0)


def _hotspot_row(year, lat, lon, crashes=2, deaths=1, injuries=1, rank=1,
                 district="Dhaka", main_place="Test place"):
    return {
        "dataset_id": f"{year}-test", "dataset_label": str(year), "year": year,
        "rank": rank, "lat": lat, "lon": lon, "radius_m": 500.0,
        "crashes": crashes, "deaths": deaths, "injuries": injuries, "severity": 2.0,
        "district_raw": district, "district": RA.normalize_district(district),
        "police_station": "Test PS", "main_place": main_place, "night_share": 0.5,
        "top_vehicle": "bus", "imagery": {}, "seg": None,
    }


class ClassifierRuleTests(unittest.TestCase):
    """Feature 1: deterministic rules; ambiguous wording is never guessed."""

    def test_single_cue_categories(self):
        cases = {
            "Pedestrian hit by bus": "pedestrian",
            "Hit pedestrian on road": "pedestrian",
            "Man run over by truck": "pedestrian",
            "Head-on collision between bus and truck": "head_on",
            "Rear-end collision": "rear_end",
            "Vehicle hit from behind": "rear_end",
            "Motorcycle collision": "motorcycle",
            "Motorbike skidded": "motorcycle",
            "Overtaking collision": "sideswipe",
            "Vehicle overturned": "loss_of_control",
            "Bus lost control": "loss_of_control",
            "Truck hit the median": "loss_of_control",
            "Bus plunged into ditch": "run_off_road",
            "Car hit a roadside tree": "run_off_road",
        }
        for raw, key in cases.items():
            with self.subTest(raw=raw):
                out = RA.classify_accident_type(raw)
                self.assertEqual(out["key"], key)
                self.assertEqual(out["basis"], "rule", out)
                self.assertIn(key, out["cues"])

    def test_conflicting_mechanisms_go_to_other_mixed(self):
        for raw in ("Pedestrian hit in head-on collision",
                    "Motorcycle head-on collision",
                    "Head-on and rear-end collision",
                    "Truck overturned after head-on collision"):
            with self.subTest(raw=raw):
                out = RA.classify_accident_type(raw)
                self.assertEqual(out["key"], "other")
                self.assertEqual(out["basis"], "mixed")
                self.assertIn("Conflicting", out["reason"])

    def test_motorcycle_with_secondary_non_geometric_cue_stays_motorcycle(self):
        out = RA.classify_accident_type("Motorcycle lost control")
        self.assertEqual(out["key"], "motorcycle")
        self.assertEqual(out["basis"], "rule")
        self.assertIn("loss_of_control", out["cues"])

    def test_precedence_loss_of_control_over_run_off_road(self):
        out = RA.classify_accident_type("Vehicle lost control and plunged into ditch")
        self.assertEqual(out["key"], "loss_of_control")
        self.assertEqual(out["basis"], "rule")
        self.assertEqual(set(out["cues"]), {"loss_of_control", "run_off_road"})

    def test_generic_and_unknown_are_unspecified(self):
        for raw in ("Road accident", "Bus collision", "Truck crash", "Something unusual"):
            with self.subTest(raw=raw):
                out = RA.classify_accident_type(raw)
                self.assertEqual(out["key"], "other")
                self.assertEqual(out["basis"], "unspecified")
                self.assertEqual(out["cues"], [])

    def test_empty_values(self):
        for raw in ("", "   ", None, float("nan")):
            with self.subTest(raw=raw):
                out = RA.classify_accident_type(raw)
                self.assertEqual(out["key"], "other")
                self.assertEqual(out["basis"], "empty")
        self.assertEqual(RA.classify_accident_type("nan")["basis"], "empty")

    def test_result_is_cached_but_returned_as_copy(self):
        first = RA.classify_accident_type("Pedestrian hit by bus")
        first["key"] = "tampered"
        first["cues"].append("tampered")
        second = RA.classify_accident_type("Pedestrian hit by bus")
        self.assertEqual(second["key"], "pedestrian")
        self.assertNotIn("tampered", second["cues"])

    def test_case_and_whitespace_insensitive(self):
        self.assertEqual(RA.classify_accident_type("  HEAD-ON   collision ")["key"], "head_on")


class SpatialRuleTests(unittest.TestCase):
    def test_haversine_known_distance(self):
        self.assertEqual(RA.haversine_km(23.5, 90.5, 23.5, 90.5), 0.0)
        d = RA.haversine_km(23.0, 90.5, 24.0, 90.5)
        self.assertAlmostEqual(d, 111.19, delta=0.2)

    def test_section_bands(self):
        self.assertEqual(RA.section_for_lat(23.25), "north")       # boundary included in north
        self.assertEqual(RA.section_for_lat(23.2499), "central")
        self.assertEqual(RA.section_for_lat(22.90), "central")     # boundary included in central
        self.assertEqual(RA.section_for_lat(22.8999), "south")
        self.assertEqual(RA.section_for_lat(23.70), "north")
        self.assertEqual(RA.section_for_lat(22.30), "south")

    def test_site_clustering_year_rule_and_threshold(self):
        rows = [
            _hotspot_row(2015, 23.5000, 90.5000, crashes=4, rank=1, main_place="Old place"),
            _hotspot_row(2015, 23.5000, 90.5200, crashes=1, rank=2),   # same year, ~2 km east
            _hotspot_row(2016, 23.5040, 90.5000, crashes=2, rank=1),   # ~0.44 km from first row
            _hotspot_row(2017, 23.5300, 90.5000, crashes=3, rank=1),   # ~2.9 km north
        ]
        sites = RA._cluster_hotspots(rows, match_km=1.0)
        self.assertEqual(len(sites), 3)
        self.assertEqual([s["id"] for s in sites], ["S01", "S02", "S03"])
        # Sorted north -> south
        self.assertAlmostEqual(sites[0]["lat"], 23.53, places=3)
        self.assertEqual(sites[0]["years_seen"], [2017])
        # The 2015 + 2016 nearby pair is one site, with a crash-weighted centroid.
        merged = sites[1]
        self.assertEqual(merged["years_seen"], [2015, 2016])
        self.assertAlmostEqual(merged["lat"], (23.5 * 4 + 23.504 * 2) / 6, places=5)
        self.assertEqual(merged["peak_hotspot_crashes"], 4)
        self.assertEqual(merged["peak_hotspot_year"], 2015)
        # Same-year row cannot join an existing cluster for that year.
        self.assertEqual(sites[2]["years_seen"], [2015])
        self.assertEqual(sites[2]["all_hotspot_crashes"], 1)

    def test_site_clustering_never_has_two_rows_for_one_year(self):
        rows = [
            _hotspot_row(2018, 23.20, 90.60, rank=1),
            _hotspot_row(2018, 23.2002, 90.60, rank=2),   # ~22 m away, same year
            _hotspot_row(2019, 23.2001, 90.60, rank=1),
        ]
        sites = RA._cluster_hotspots(rows, match_km=1.0)
        for s in sites:
            years = [m["year"] for m in s["members"].values()]
            self.assertEqual(len(years), len(set(years)), "duplicate year inside a site")

    def test_compute_site_status_rules(self):
        def site(members, seen, peak):
            return {"members": members, "years_seen": seen, "peak_hotspot_crashes": peak}

        latest = 2019
        avail = [2015, 2016, 2017, 2018, 2019]
        self.assertEqual(RA.compute_site_status(site({}, [], 0), None, avail), "no_data")
        self.assertEqual(RA.compute_site_status(site({"2018": {}}, [2018], 5), latest, avail), "disappeared")
        # 8 is 80% of peak 10 -> not below cutoff -> persistent
        self.assertEqual(RA.compute_site_status(
            site({"2018": {}, "2019": {"crashes": 8}}, [2018, 2019], 10), latest, avail), "persistent")
        self.assertEqual(RA.compute_site_status(
            site({"2018": {}, "2019": {"crashes": 7}}, [2018, 2019], 10), latest, avail), "declining")
        # Present in 2019 but absent in previous available year 2018 -> emerging
        self.assertEqual(RA.compute_site_status(
            site({"2017": {}, "2019": {"crashes": 7}}, [2017, 2019], 7), latest, avail), "emerging")
        # First available year only -> emerging
        self.assertEqual(RA.compute_site_status(
            site({"2015": {"crashes": 3}}, [2015], 3), 2015, avail), "emerging")


class ControlMatchingTests(unittest.TestCase):
    """Synthetic checks of the greedy 1:1 matching constraints."""

    def _sites(self):
        return [
            {"id": "S01", "lat": 23.60, "lon": 90.40, "district": "Alpha", "section": "north", "setting": "urban"},
            {"id": "S02", "lat": 23.40, "lon": 90.50, "district": "Beta", "section": "north", "setting": "rural"},
            {"id": "S03", "lat": 22.60, "lon": 91.20, "district": "Gamma", "section": "south", "setting": "urban"},
        ]

    def _cands(self):
        return [
            # S01 pool (north/urban): two close candidates, second one should not be used after first.
            {"lat": 23.63, "lon": 90.40, "section": "north", "setting": "urban", "rough_district": "Alpha"},
            {"lat": 23.635, "lon": 90.40, "section": "north", "setting": "urban", "rough_district": "Alpha"},
            # S02 pool (north/rural): candidate whose Nominatim geocode will fail -> flagged estimate.
            {"lat": 23.43, "lon": 90.50, "section": "north", "setting": "rural", "rough_district": "Beta"},
            # Wrong section for S03 (south/urban) -> cannot be matched.
            {"lat": 22.63, "lon": 91.20, "section": "north", "setting": "urban", "rough_district": "Gamma"},
        ]

    def test_matching_constraints_and_fallback_flag(self):
        geocode_calls = []

        def geocode(c):
            geocode_calls.append((c["lat"], c["lon"]))
            if c["rough_district"] == "Beta":
                return {"error": "no result"}
            return {"district": c["rough_district"], "district_raw": c["rough_district"] + " District"}

        selected, unmatched = RBC.select_controls(self._sites(), self._cands(), geocode)
        self.assertEqual([m["site"]["id"] for m in selected], ["S01", "S02"])
        self.assertEqual([u["site_id"] for u in unmatched], ["S03"])
        by_site = {m["site"]["id"]: m for m in selected}
        self.assertEqual(by_site["S01"]["district_source"], "nominatim")
        self.assertEqual(by_site["S02"]["district_source"], "nearest_crash_estimate")
        self.assertEqual(by_site["S02"]["district"], "Beta")
        # Control must sit in the same section and setting as its site.
        for m in selected:
            self.assertEqual(m["candidate"]["section"], m["site"]["section"])
            self.assertEqual(m["candidate"]["setting"], m["site"]["setting"])
        # Only one candidate per site, and the close pair is not both selected.
        chosen = [(m["candidate"]["lat"], m["candidate"]["lon"]) for m in selected]
        self.assertEqual(len(chosen), len(set(chosen)))
        # Unmatched site has a reason.
        self.assertIn("reason", unmatched[0])

    def test_geocoded_wrong_district_is_not_accepted(self):
        def wrong_geocode(c):
            return {"district": "SomewhereElse", "district_raw": "Somewhere Else"}

        # Remove rough-district fallback by giving all candidates a different rough district.
        sites = [{"id": "S01", "lat": 23.6, "lon": 90.4, "district": "Alpha", "section": "north", "setting": "urban"}]
        cands = [{"lat": 23.7, "lon": 90.4, "section": "north", "setting": "urban", "rough_district": "Other"}]
        selected, unmatched = RBC.select_controls(sites, cands, wrong_geocode)
        self.assertEqual(selected, [])
        self.assertEqual(unmatched[0]["site_id"], "S01")

    def test_select_controls_respects_min_control_separation(self):
        def ok_geocode(c):
            return {"district": c["rough_district"], "district_raw": c["rough_district"]}

        site = [{"id": "S01", "lat": 23.6, "lon": 90.4, "district": "A", "section": "north", "setting": "urban"}]
        # Second candidate is ~0.55 km from the first, below the 2 km separation rule.
        cands = [
            {"lat": 23.63, "lon": 90.40, "section": "north", "setting": "urban", "rough_district": "A"},
            {"lat": 23.632, "lon": 90.40, "section": "north", "setting": "urban", "rough_district": "A"},
        ]
        selected, _ = RBC.select_controls(site, cands, ok_geocode)
        self.assertEqual(len(selected), 1)
        self.assertAlmostEqual(selected[0]["candidate"]["lat"], 23.63)

    def test_conflicting_geocode_is_never_a_fallback(self):
        """A candidate explicitly geocoded to another district is rejected even if its rough district matches."""
        sites = [{"id": "S01", "lat": 23.6, "lon": 90.4, "district": "A", "section": "north", "setting": "urban"}]
        # Candidate 1 has a conflicting explicit geocode; candidate 2 fails geocoding (no district).
        cands = [
            {"lat": 23.63, "lon": 90.40, "section": "north", "setting": "urban", "rough_district": "A"},
            {"lat": 23.64, "lon": 90.40, "section": "north", "setting": "urban", "rough_district": "A"},
        ]
        tried = []

        def geocode(c):
            tried.append(c["lat"])
            if c["lat"] == 23.63:
                return {"district": "B", "district_raw": "B District"}
            return {"error": "Nominatim unavailable"}

        selected, unmatched = RBC.select_controls(sites, cands, geocode)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]["candidate"]["lat"], 23.64)
        self.assertEqual(selected[0]["district"], "A")
        self.assertEqual(selected[0]["district_source"], "nearest_crash_estimate")
        self.assertEqual(unmatched, [])

        # With only the conflicting candidate available, the site stays unmatched (never rough-matches).
        selected2, unmatched2 = RBC.select_controls(sites, [cands[0]], geocode)
        self.assertEqual(selected2, [])
        self.assertEqual(unmatched2[0]["site_id"], "S01")

    def test_missing_district_result_uses_labelled_estimate(self):
        sites = [{"id": "S01", "lat": 23.6, "lon": 90.4, "district": "A", "section": "north", "setting": "urban"}]
        cands = [{"lat": 23.63, "lon": 90.40, "section": "north", "setting": "urban", "rough_district": "A"}]

        def geocode_no_district(c):
            return {"district": None, "district_raw": None}

        selected, unmatched = RBC.select_controls(sites, cands, geocode_no_district)
        self.assertEqual(unmatched, [])
        self.assertEqual(selected[0]["district_source"], "nearest_crash_estimate")
        self.assertEqual(selected[0]["district"], "A")


class GeometryIndexTests(unittest.TestCase):
    """Exact point-to-point/line/polygon distance queries on the sphere."""

    @staticmethod
    def _u(lat, lon):
        return RA.unit_vectors([lat], [lon]).reshape(-1, 3)

    def test_point_distance_matches_haversine(self):
        idx = RA._GeometryIndex([{"lat": 23.5, "lon": 90.5, "geometry_type": "point",
                                  "coords": [[23.5, 90.5]]}])
        d, f = idx.nearest(self._u(23.51, 90.5))
        self.assertEqual(int(f[0]), 0)
        self.assertAlmostEqual(float(d[0]), RA.haversine_km(23.51, 90.5, 23.5, 90.5), places=9)
        self.assertEqual(int(idx.count_within(self._u(23.51, 90.5), 1.2)[0]), 1)
        self.assertEqual(int(idx.count_within(self._u(23.51, 90.5), 1.0)[0]), 0)

    def test_line_distance_uses_segment_not_vertex(self):
        # Horizontal 2 km segment; query sits ~1.11 km north of its interior.
        line = {"lat": 23.5, "lon": 90.51, "geometry_type": "line",
                "coords": [[23.5, 90.50], [23.5, 90.52]]}
        idx = RA._GeometryIndex([line])
        d, f = idx.nearest(self._u(23.51, 90.51))
        self.assertEqual(int(f[0]), 0)
        expected = RA.haversine_km(23.51, 90.51, 23.5, 90.51)
        self.assertAlmostEqual(float(d[0]), expected, delta=0.002)
        # Vertex-only distance would be > 2 km; segment distance is ~1.11 km.
        self.assertLess(float(d[0]), 1.2)
        self.assertEqual(int(idx.count_within(self._u(23.51, 90.51), 1.2)[0]), 1)
        self.assertEqual(int(idx.count_within(self._u(23.51, 90.51), 1.0)[0]), 0)
        # Query beyond the end of the segment falls back to the endpoint.
        d2, _ = idx.nearest(self._u(23.5, 90.54))
        self.assertAlmostEqual(float(d2[0]), RA.haversine_km(23.5, 90.54, 23.5, 90.52), places=3)

    def test_polygon_containment_is_zero_distance(self):
        ring = [[23.495, 90.495], [23.495, 90.505], [23.505, 90.505],
                [23.505, 90.495], [23.495, 90.495]]
        poly = {"lat": 23.5, "lon": 90.5, "geometry_type": "polygon", "coords": ring}
        idx = RA._GeometryIndex([poly])
        d, f = idx.nearest(self._u(23.5, 90.5))
        self.assertEqual(int(f[0]), 0)
        self.assertEqual(float(d[0]), 0.0)
        self.assertEqual(int(idx.count_within(self._u(23.5, 90.5), 0.0)[0]), 1)
        # ~0.556 km north of the top edge.
        d2, _ = idx.nearest(self._u(23.51, 90.5))
        self.assertAlmostEqual(float(d2[0]), 0.556, delta=0.01)
        self.assertEqual(int(idx.count_within(self._u(23.51, 90.5), 0.6)[0]), 1)
        self.assertEqual(int(idx.count_within(self._u(23.51, 90.5), 0.5)[0]), 0)

    def test_multipart_feature_uses_every_part(self):
        mp = {"lat": 23.5, "lon": 90.5, "geometry_type": "point", "coords": [[23.5, 90.5]],
              "parts": [
                  {"type": "point", "coords": [[23.5, 90.5]]},
                  {"type": "line", "coords": [[23.7, 90.59], [23.7, 90.61]]},
              ]}
        idx = RA._GeometryIndex([mp])
        d, f = idx.nearest(self._u(23.701, 90.6))
        self.assertEqual(int(f[0]), 0)
        self.assertAlmostEqual(float(d[0]), RA.haversine_km(23.701, 90.6, 23.7, 90.6), delta=0.002)
        self.assertEqual(int(idx.count_within(self._u(23.701, 90.6), 0.2)[0]), 1)
        self.assertEqual(int(idx.count_within(self._u(23.5, 90.5), 0.2)[0]), 1)

    def test_empty_index_and_segment_aware_union(self):
        empty = RA._GeometryIndex([])
        d, f = empty.nearest(self._u(23.5, 90.5))
        self.assertTrue(math.isinf(float(d[0])))
        self.assertEqual(int(f[0]), -1)
        self.assertEqual(int(empty.count_within(self._u(23.5, 90.5), 1.0)[0]), 0)

    def test_bh_fdr_adjustment(self):
        q = RA._bh_fdr([0.01, 0.04, 0.03, 0.20, None])
        # sorted p: .01 (rank1) .03 (rank2) .04 (rank3) .20 (rank4), m=4
        # q: .04, .06, .05333.., .20, None
        self.assertAlmostEqual(q[0], 0.04, places=6)
        self.assertAlmostEqual(q[1], 0.053333, places=5)
        self.assertAlmostEqual(q[2], 0.053333, places=5)
        self.assertAlmostEqual(q[3], 0.20, places=6)
        self.assertIsNone(q[4])
        self.assertEqual(RA._bh_fdr([]), [])


class DedupeRuleTests(unittest.TestCase):
    """Deterministic snapshot deduplication rules (pure functions)."""

    def _node(self, nid, lat, lon, **tags):
        return {"osm_type": "node", "osm_id": nid, "lat": lat, "lon": lon, "tags": tags}

    def _way(self, wid, coords, **tags):
        lats = [c[0] for c in coords]
        lons = [c[1] for c in coords]
        return {"osm_type": "way", "osm_id": wid, "lat": sum(lats) / len(lats),
                "lon": sum(lons) / len(lons), "coords": coords, "nodes": [],
                "closed": coords[0] == coords[-1], "tags": tags}

    def test_railway_clusters_need_mapped_road_and_rail(self):
        nodes = [
            # Valid cluster: two nodes ~11 m apart, one on a highway way, one on a rail way.
            self._node(1, 23.5, 90.5, railway="level_crossing", name="Crossing A"),
            self._node(2, 23.5001, 90.5, railway="level_crossing", name="Crossing A"),
            # Valid single node shared by both a highway and railway way.
            self._node(3, 23.6, 90.6, railway="level_crossing", name="Crossing B"),
            # Excluded: yard / no mapped road way (only rail ways).
            self._node(4, 23.7, 90.7, railway="level_crossing"),
            self._node(5, 23.7001, 90.7, railway="level_crossing"),
        ]
        feats, stats = ROF.dedupe_railway_crossings(
            nodes, lc_hw_ways={1: {101}, 3: {102}}, lc_rw_ways={2: {201}, 3: {202}, 4: {203}, 5: {204}})
        self.assertEqual(stats["raw"], 5)
        self.assertEqual(stats["physical"], 2)
        self.assertEqual(stats["removed"], 3)
        self.assertEqual(stats["clusters_total"], 3)
        self.assertEqual(stats["excluded_clusters_no_road_way"], 1)
        self.assertEqual(stats["excluded_nodes_no_road_way"], 2)
        self.assertEqual(stats["valid_nodes_in_clusters"], 3)
        by_id = {f["osm_id"]: f for f in feats}
        merged = by_id[1]
        self.assertEqual(merged["osm_type"], "cluster")
        self.assertEqual(merged["n_members"], 2)
        self.assertAlmostEqual(merged["lat"], 23.50005, places=6)
        self.assertEqual(merged["geometry_type"], "point")
        self.assertEqual(merged["coords"], [[merged["lat"], merged["lon"]]])

    def test_railway_clusters_restricted_to_n1_shared_nodes(self):
        nodes = [
            # Side-road crossing shared by a highway + railway way but not N1.
            self._node(1, 23.5, 90.5, railway="level_crossing"),
            # Single node shared by an N1 highway way + railway way -> valid.
            self._node(2, 23.6, 90.6, railway="level_crossing"),
            # N1 crossing plus a nearby side-road crossing node ~11 m away -> one valid cluster.
            self._node(3, 23.7, 90.7, railway="level_crossing"),
            self._node(4, 23.7001, 90.7, railway="level_crossing"),
            # N1 highway way without a railway way -> excluded (no road-rail crossing topology).
            self._node(5, 23.8, 90.8, railway="level_crossing"),
            # Highway/N1 node and railway node are close but no single shared N1+rail node -> excluded.
            self._node(6, 23.9, 90.9, railway="level_crossing"),
            self._node(7, 23.9001, 90.9, railway="level_crossing"),
        ]
        feats, stats = ROF.dedupe_railway_crossings(
            nodes,
            lc_hw_ways={1: {10}, 2: {11}, 3: {12}, 4: {13}, 5: {14}, 6: {15}},
            lc_rw_ways={1: {20}, 2: {21}, 3: {22}, 4: {23}, 7: {24}},
            lc_n1_ways={2: {11}, 3: {12}, 5: {14}, 6: {15}},
        )
        self.assertEqual(stats["raw"], 7)
        self.assertEqual(stats["physical"], 2)
        self.assertEqual(stats["removed"], 5)
        self.assertEqual(stats["clusters_total"], 5)
        self.assertEqual(stats["excluded_clusters_no_road_way"], 1)
        self.assertEqual(stats["excluded_nodes_no_road_way"], 1)
        self.assertEqual(stats["excluded_clusters_not_on_n1"], 2)
        self.assertEqual(stats["excluded_nodes_not_on_n1"], 3)
        self.assertEqual(stats["valid_nodes_in_clusters"], 3)
        self.assertEqual(stats["clusters_with_n1_rail_shared_node"], 2)
        self.assertEqual(stats["n1_crossing_clusters_merged_within_100m"], 0)
        self.assertEqual(stats["n1_crossings_after_carriageway_merge"], 2)
        self.assertEqual(sum(stats["merge_counts_by_rule"].values()), stats["removed"])
        self.assertTrue(any("N1" in r for r in stats["rules"]))
        by_id = {f["osm_id"]: f for f in feats}
        self.assertEqual(sorted(by_id), [2, 3])
        self.assertEqual(by_id[3]["osm_type"], "cluster")
        self.assertEqual(by_id[3]["n_members"], 2)
        self.assertAlmostEqual(by_id[3]["lat"], 23.70005, places=6)

    def test_n1_dual_carriageway_crossings_merge_within_100m(self):
        nodes = [
            # Carriageway A: two nodes ~11 m apart at the same rail crossing.
            self._node(1, 23.4, 90.4, railway="level_crossing"),
            self._node(2, 23.4001, 90.4, railway="level_crossing"),
            # Carriageway B ~56 m north: same physical crossing across the divided N1.
            self._node(3, 23.4006, 90.4, railway="level_crossing"),
            # A separate N1 crossing ~1 km north must stay separate.
            self._node(4, 23.41, 90.4, railway="level_crossing"),
            # A side-road crossing ~41 m east of carriageway B must not join the N1 crossing.
            self._node(5, 23.4006, 90.4004, railway="level_crossing"),
        ]
        feats, stats = ROF.dedupe_railway_crossings(
            nodes,
            lc_hw_ways={1: {10}, 2: {10}, 3: {11}, 4: {12}, 5: {13}},
            lc_rw_ways={1: {20}, 2: {20}, 3: {21}, 4: {22}, 5: {23}},
            lc_n1_ways={1: {10}, 2: {10}, 3: {11}, 4: {12}},
        )
        self.assertEqual(stats["clusters_total"], 4)
        self.assertEqual(stats["clusters_with_n1_rail_shared_node"], 3)
        self.assertEqual(stats["n1_crossing_clusters_merged_within_100m"], 1)
        self.assertEqual(stats["n1_crossings_after_carriageway_merge"], 2)
        self.assertEqual(stats["physical"], 2)
        self.assertEqual(stats["removed"], 3)
        self.assertEqual(stats["excluded_clusters_not_on_n1"], 1)
        self.assertEqual(stats["excluded_nodes_not_on_n1"], 1)
        self.assertEqual(stats["valid_nodes_in_clusters"], 4)
        self.assertEqual(stats["merge_counts_by_rule"], {
            "level_crossing_nodes<=25m": 1,
            "n1_crossing_clusters<=100m": 1,
            "excluded_no_road_way_nodes": 0,
            "excluded_not_on_n1_nodes": 1,
        })
        self.assertEqual(sum(stats["merge_counts_by_rule"].values()), stats["removed"])
        self.assertEqual(stats["cluster_size_distribution"], {"1": 1, "3": 1})
        by_id = {f["osm_id"]: f for f in feats}
        self.assertEqual(sorted(by_id), [1, 4])
        merged = by_id[1]
        self.assertEqual(merged["osm_type"], "cluster")
        self.assertEqual(merged["n_members"], 3)
        self.assertEqual([m["osm_id"] for m in merged["members"]], [1, 2, 3])
        self.assertAlmostEqual(merged["lat"], (23.4 + 23.4001 + 23.4006) / 3.0, places=6)
        self.assertEqual(merged["coords"], [[merged["lat"], merged["lon"]]])
        self.assertIn("within 100 m", " ".join(stats["rules"]))

    def test_bridge_identity_compatibility(self):
        # Same ref within 25 m -> one physical bridge.
        a = self._way(1, [[23.5, 90.5], [23.5001, 90.5]], highway="trunk", bridge="yes", ref="N1", name="Road A")
        b = self._way(2, [[23.5, 90.50002], [23.5001, 90.50002]], highway="trunk", bridge="yes", ref="N1", name="Road A")
        # Same ref but geometry ~111 m apart -> separate bridges.
        c = self._way(3, [[23.5, 90.501], [23.5001, 90.501]], highway="trunk", bridge="yes", ref="N1", name="Road A")
        # Different named roads ~11 m apart with different refs -> NOT merged (rejected).
        d = self._way(4, [[23.6, 90.6], [23.6001, 90.6]], highway="primary", bridge="yes", ref="N2", name="Road D")
        e = self._way(5, [[23.6, 90.6001], [23.6001, 90.6001]], highway="primary", bridge="yes", ref="N3", name="Road E")
        # Unnamed trunk way ~11 m from named trunk bridge -> compatible via unnamed + base class.
        f = self._way(6, [[23.7, 90.7], [23.7001, 90.7]], highway="trunk", bridge="yes", ref="N1", name="Road F")
        g = self._way(7, [[23.7, 90.7001], [23.7001, 90.7001]], highway="trunk", bridge="yes")
        feats, stats = ROF.dedupe_way_cluster(
            "bridge", [a, b, c, d, e, f, g], ROF.WAY_CLUSTER_M, ["rule"],
            identity_check=ROF.bridge_identity_compatible)
        self.assertEqual(stats["raw"], 7)
        self.assertEqual(stats["physical"], 5)  # (a+b), c, d, e, (f+g)
        self.assertGreaterEqual(stats["rejected_identity_mismatch_pairs"], 1)
        merged_ids = {tuple(sorted(m["osm_id"] for m in feat.get("members", []))) for feat in feats}
        self.assertIn((1, 2), merged_ids)
        self.assertIn((6, 7), merged_ids)
        self.assertNotIn((4, 5), merged_ids)

    def test_way_cluster_shared_node_and_multipart_geometry(self):
        a = self._way(1, [[23.5, 90.5], [23.5, 90.501]], highway="primary", bridge="yes", ref="R1", name="X")
        b = self._way(2, [[23.5, 90.501], [23.51, 90.501]], highway="primary", bridge="yes", ref="R1", name="X")
        a["nodes"] = [1, 2]
        b["nodes"] = [2, 3]
        # Far away duplicate pair merged by geometry proximity (no shared node).
        c = self._way(3, [[23.7, 90.7], [23.7, 90.701]], highway="secondary", bridge="yes")
        d = self._way(4, [[23.7, 90.70002], [23.7, 90.70102]], highway="secondary", bridge="yes")
        feats, stats = ROF.dedupe_way_cluster("flyover", [a, b, c, d], ROF.WAY_CLUSTER_M, ["rule"])
        self.assertEqual(stats["physical"], 2)
        self.assertEqual(stats["shared_node_unions"], 1)
        self.assertGreaterEqual(stats["geometry_unions"], 1)
        two = [f for f in feats if f["n_members"] == 2][0]
        self.assertEqual(two["geometry_type"], "line")
        self.assertIn("parts", two)
        self.assertEqual(len(two["parts"]), 2)

    def test_toll_cluster_nodes_and_ways_within_100m(self):
        nodes = [self._node(1, 23.5, 90.5, barrier="toll_booth"),
                 self._node(2, 23.5005, 90.5, barrier="toll_booth"),   # ~55 m
                 self._node(3, 23.6, 90.6, barrier="toll_booth")]
        ways = [self._way(10, [[23.602, 90.6], [23.602, 90.602], [23.604, 90.602],
                               [23.604, 90.6], [23.602, 90.6]], barrier="toll_booth")]
        feats, stats = ROF.dedupe_cluster_layer(
            "toll_plaza", nodes, ways, ROF.TOLL_CLUSTER_M, ROF.TOLL_CLUSTER_M,
            ROF.TOLL_CLUSTER_M, True, ["rule"])
        # node 1+2 merge; node 3 is ~280 m from the way -> separate; way separate.
        self.assertEqual(stats["raw"], 4)
        self.assertEqual(stats["physical"], 3)
        merged = [f for f in feats if f["n_members"] == 2][0]
        self.assertEqual(merged["geometry_type"], "point")
        self.assertAlmostEqual(merged["lat"], 23.50025, places=6)
        way_feat = [f for f in feats if f["geometry_type"] == "polygon"][0]
        self.assertEqual(len(way_feat["coords"]), 5)

    def test_poi_school_rules_and_node_inside_way(self):
        sn = [
            self._node(11, 23.5, 90.5, amenity="school", name="Green High School"),
            self._node(12, 23.5002, 90.5, amenity="school", name="Green High School"),  # ~22 m same name
            self._node(13, 23.5002, 90.5, amenity="school", name="Other School"),        # different name
            self._node(14, 23.6, 90.6, amenity="school", name="Unrelated Name"),         # inside way polygon
            self._node(15, 23.5, 90.5, amenity="school", name="Green High School"),
            self._node(16, 23.530, 90.5, amenity="school", name="Green High School"),    # ~3.3 km away
        ]
        sw = [
            self._way(21, [[23.595, 90.595], [23.595, 90.605], [23.605, 90.605],
                           [23.605, 90.595], [23.595, 90.595]],
                      amenity="school", name="Big College"),
        ]
        feats, stats = ROF.dedupe_poi("school", sn, sw)
        self.assertEqual(stats["raw"], 7)
        # 11+12+15 cluster, 13 alone, 14 inside way 21, 16 alone.
        self.assertEqual(stats["physical"], 4)
        self.assertEqual(stats["merge_counts_by_rule"].get("node_way_contained_or_zero"), 1)
        poly_feat = [f for f in feats if f["geometry_type"] == "polygon"][0]
        self.assertEqual(poly_feat["n_members"], 2)
        # True polygon area centroid (not the closed-ring vertex mean, which the
        # duplicated closing vertex would bias by ~100 m).
        self.assertAlmostEqual(poly_feat["lat"], 23.6, places=6)
        self.assertAlmostEqual(poly_feat["lon"], 90.6, places=6)
        self.assertEqual(poly_feat["osm_type"], "cluster")

    def test_polygon_centroid_precision_near_n1_coordinates(self):
        # A ~40 m market polygon at N1 coordinates (23.73, 90.395).  Absolute
        # lat/lon shoelace sums cancel catastrophically (centroid moves ~360 m
        # outside the ring); shifted sums must keep it at the ring centre.
        clat, clon = 23.7329966, 90.3946212
        dlat = 20.0 / 111195.0
        dlon = 20.0 / (111195.0 * math.cos(math.radians(clat)))
        ring = []
        for k in range(12):
            ang = 2 * math.pi * k / 12
            ring.append([round(clat + dlat * math.sin(ang), 7),
                         round(clon + dlon * math.cos(ang), 7)])
        ring.append(ring[0])
        c = ROF._polygon_centroid(ring)
        self.assertIsNotNone(c)
        # Within 1 m of the true centre and inside the ring's own bbox.
        center_m = math.hypot((c[0] - clat) * 111195.0,
                              (c[1] - clon) * 111195.0 * math.cos(math.radians(clat)))
        self.assertLess(center_m, 1.0)
        self.assertTrue(min(p[0] for p in ring) <= c[0] <= max(p[0] for p in ring))
        self.assertTrue(min(p[1] for p in ring) <= c[1] <= max(p[1] for p in ring))
        rep = ROF._representative_point([{"type": "polygon", "coords": ring}])
        self.assertLess(math.hypot((rep[0] - clat) * 111195.0,
                                   (rep[1] - clon) * 111195.0 * math.cos(math.radians(clat))), 1.0)
        # Degenerate ring returns None (caller falls back to vertex mean).
        self.assertIsNone(ROF._polygon_centroid([[23.7, 90.4], [23.7001, 90.4001], [23.7002, 90.4002]]))

    def test_poi_market_threshold_and_bus_stop_rules(self):
        # Market nodes: same name merges within 100 m (not 50 m).
        mn = [self._node(1, 23.5, 90.5, amenity="marketplace", name="Bazar"),
              self._node(2, 23.5007, 90.5, amenity="marketplace", name="Bazar"),  # ~78 m from 1
              self._node(3, 23.5022, 90.5, amenity="marketplace", name="Bazar")]  # ~167 m from 2
        feats, stats = ROF.dedupe_poi("market", mn, [])
        self.assertEqual(stats["physical"], 2)
        # Bus stop nodes: any names within 8 m, same name within 30 m.
        bn = [self._node(1, 23.5, 90.5, highway="bus_stop", name="Stop A"),
              self._node(2, 23.50005, 90.5, highway="bus_stop", name="Stop B"),  # ~5.5 m any name
              self._node(3, 23.5, 90.5002, highway="bus_stop", name="Stop A"),   # ~20 m same name
              self._node(4, 23.6, 90.6, highway="bus_stop", name="Stop C")]
        feats, stats = ROF.dedupe_poi("bus_stop", bn, [])
        self.assertEqual(stats["physical"], 2)
        self.assertIn("very_close<=8m", stats["merge_counts_by_rule"])

    def test_name_variants_ignore_comma_address_fragments(self):
        # Full name plus the part before the first comma are names; trailing
        # comma-separated address tokens (road, locality, city) are not.
        a = {"amenity": "marketplace", "name": "Alpha Market, Dhaka - Chittagong Hwy, Dhaka"}
        b = {"amenity": "marketplace", "name": "Beta Market, Dhaka - Chittagong Hwy, Dhaka"}
        self.assertFalse(ROF.same_name(a, b))
        self.assertEqual(ROF.name_variants(a), {
            "alpha market dhaka chittagong hwy dhaka", "alpha market"})
        self.assertTrue(ROF.same_name(a, {"name": "Alpha Market, Mirpur Rd, Dhaka"}))
        self.assertTrue(ROF.name_compatible({"name": "Alpha Market"}, {"name": "Alpha Market, Dhaka"}))
        # Semicolon/pipe-separated alternatives and alias tags are still kept.
        self.assertTrue(ROF.same_name({"name": "Hat A; Hat B"}, {"name": "Hat B"}))
        self.assertTrue(ROF.same_name({"name": "Hat A"}, {"alt_name": "Hat A"}))
        # Two distinct markets ~33 m apart that only share "Dhaka" are not merged.
        mn = [self._node(1, 23.5, 90.5, amenity="marketplace", name="Alpha Market, Dhaka"),
              self._node(2, 23.5003, 90.5, amenity="marketplace", name="Beta Market, Dhaka")]
        feats, stats = ROF.dedupe_poi("market", mn, [])
        self.assertEqual(stats["physical"], 2)
        self.assertEqual(stats["removed"], 0)
        # Same market name with different trailing addresses ~33 m apart merges.
        mn2 = [self._node(1, 23.5, 90.5, amenity="marketplace", name="Alpha Market, Dhaka"),
               self._node(2, 23.5003, 90.5, amenity="marketplace", name="Alpha Market, Chattogram")]
        feats2, stats2 = ROF.dedupe_poi("market", mn2, [])
        self.assertEqual(stats2["physical"], 1)

    def test_n1_uturn_crossover_extraction_and_pairing(self):
        # Two opposing one-way N1 carriageways: nodes 1-2-3 (way 101) and 4-5-6 (way 102).
        n1_nodes = {101: [1, 2, 3], 102: [4, 5, 6]}
        n1_meta = {101: {"oneway": "yes", "highway": "trunk"},
                   102: {"oneway": "yes", "highway": "trunk"}}
        def link(wid, coords, nodes, **tags):
            t = {"highway": "trunk_link", "oneway": "yes"}
            t.update(tags)
            return self._way(wid, coords, **t) | {"nodes": nodes}
        # Paired directional links ~40 m long between the two carriageways.
        a = link(201, [[23.5, 90.5], [23.50036, 90.5]], [2, 5])
        b = link(202, [[23.50002, 90.50005], [23.50038, 90.50005]], [5, 2])
        # Lone unnamed link (junction slip) 500 m further south on another N1 pair.
        n1_nodes.update({103: [7, 8, 9], 104: [10, 11, 12]})
        n1_meta.update({103: {"oneway": "yes", "highway": "trunk"},
                        104: {"oneway": "yes", "highway": "trunk"}})
        lone = link(203, [[23.495, 90.5], [23.49536, 90.5]], [8, 11])
        # Named lone link is kept as a mapped U-turn.
        named = link(204, [[23.49, 90.5], [23.49036, 90.5]], [8, 11], name="Test U-turn")
        # Excluded: two-way connector, short slip, long ramp, wrong link class,
        # endpoint not on N1, and a link between one-way and two-way N1.
        twoway = link(205, [[23.48, 90.5], [23.48036, 90.5]], [8, 11], oneway="no")
        short = link(206, [[23.47, 90.5], [23.47009, 90.5]], [8, 11])       # ~10 m
        long = link(207, [[23.46, 90.5], [23.4614, 90.5]], [8, 11])         # ~156 m
        wrong_class = link(208, [[23.45, 90.5], [23.45036, 90.5]], [8, 11], highway="primary_link")
        not_on_n1 = link(209, [[23.44, 90.5], [23.44036, 90.5]], [8, 99])
        n1_nodes[105] = [13, 14, 15]
        n1_meta[105] = {"oneway": "no", "highway": "trunk"}
        mixed = link(210, [[23.43, 90.5], [23.43036, 90.5]], [8, 14])

        cands = [a, b, lone, named, twoway, short, long, wrong_class, not_on_n1, mixed]
        links, meta = ROF.extract_n1_uturn_crossovers(n1_nodes, n1_meta, cands)
        self.assertEqual(meta["crossover_candidate_ways_examined"], 10)
        self.assertEqual(meta["crossover_link_ways_qualified"], 4)
        self.assertEqual(sorted(w["osm_id"] for w in links), [201, 202, 203, 204])
        ex = meta["crossover_candidates_excluded"]
        self.assertEqual(ex["connector_not_oneway"], 1)
        self.assertEqual(ex["shorter_than_20m"], 1)
        self.assertEqual(ex["longer_than_120m"], 1)
        self.assertEqual(ex["not_a_matching_link_class"], 1)
        self.assertEqual(ex["endpoint_not_on_n1"], 1)
        self.assertEqual(ex["not_between_opposing_oneway_n1"], 1)

        kept, feats, meta2 = ROF.dedupe_n1_uturn_crossovers(links)
        self.assertEqual(sorted(w["osm_id"] for w in kept), [201, 202, 204])
        self.assertEqual(meta2["n1_median_uturn_sites"], 2)
        self.assertEqual(meta2["crossover_link_ways_kept"], 3)
        self.assertEqual(meta2["unpaired_crossover_links_excluded"], 1)
        pair = [f for f in feats if f["n_members"] == 2]
        self.assertEqual(len(pair), 1)
        self.assertEqual(pair[0]["osm_type"], "cluster")
        self.assertEqual(pair[0]["osm_id"], 201)
        self.assertEqual(pair[0]["geometry_type"], "line")
        self.assertEqual(len(pair[0]["parts"]), 2)
        self.assertEqual(sorted(m["osm_id"] for m in pair[0]["members"]), [201, 202])
        self.assertAlmostEqual(pair[0]["lat"], 23.5002, places=3)
        named_feat = [f for f in feats if f["osm_id"] == 204][0]
        self.assertEqual(named_feat["name"], "Test U-turn")
        self.assertEqual(named_feat["n_members"], 1)


class ManualPinStoreTests(unittest.TestCase):
    """F4 manual pins: a separate, validated user-annotation store (never OSM data)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "research" / "manual_infrastructure.json"
        self.store = RMI.ManualPinStore(self.path)

    def test_empty_store_payload(self):
        out = self.store.list_payload()
        self.assertEqual(out["count"], 0)
        self.assertEqual(out["pins"], [])
        self.assertFalse(out["included_in_statistics"])
        self.assertIn("not included in OSM counts", out["note"])
        self.assertEqual(out["corridor"], RMI.CORRIDOR)
        self.assertFalse(self.path.exists())  # listing never creates the file

    def test_create_public_view_persistence_and_file_layout(self):
        res = self.store.create({"type": "bus_stop", "name": "  Bypass   bus\tstand ",
                                 "notes": "  missing from OSM  ", "lat": 23.1234567, "lon": 90.5})
        pin = res["pin"]
        self.assertEqual(pin["type"], "bus_stop")
        self.assertEqual(pin["type_label"], RA.INFRA_BY_KEY["bus_stop"]["label"])
        self.assertEqual(pin["type_short"], RA.INFRA_BY_KEY["bus_stop"]["short"])
        self.assertEqual(pin["type_color"], RA.INFRA_COLORS["bus_stop"])
        self.assertEqual(pin["name"], "Bypass bus stand")
        self.assertEqual(pin["notes"], "missing from OSM")
        self.assertEqual(pin["lat"], 23.123457)  # rounded to 6 dp
        self.assertEqual(pin["lon"], 90.5)
        self.assertTrue(pin["inside_corridor"])
        self.assertEqual(pin["source"], "manual")
        self.assertFalse(pin["included_in_statistics"])
        self.assertTrue(pin["created_at"] and pin["updated_at"])
        self.assertEqual(res["count"], 1)
        self.assertFalse(res["included_in_statistics"])
        # persisted to its own JSON file with explicit separation metadata
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(raw["schema"], RMI.SCHEMA)
        self.assertEqual(len(raw["pins"]), 1)
        self.assertIn("Never merged into the OSM snapshot", raw["note"])
        self.assertEqual(raw["pins"][0]["id"], pin["id"])
        self.assertFalse(any(p.name.endswith(".tmp") for p in self.path.parent.iterdir()))
        # a fresh store instance reads the same data (persistence across restarts)
        fresh = RMI.ManualPinStore(self.path).list_payload()
        self.assertEqual(fresh["count"], 1)
        self.assertEqual(fresh["pins"][0]["name"], "Bypass bus stand")
        self.assertFalse(fresh["included_in_statistics"])

    def test_outside_corridor_flag_and_numeric_strings(self):
        res = self.store.create({"type": "school", "name": "Far school", "lat": "21.5", "lon": "89.0"})
        self.assertEqual(res["pin"]["lat"], 21.5)
        self.assertFalse(res["pin"]["inside_corridor"])
        self.assertEqual(res["pin"]["notes"], "")

    def test_update_and_delete(self):
        pin = self.store.create({"type": "market", "name": "Old market", "notes": "n1",
                                 "lat": 23.1, "lon": 90.5})["pin"]
        upd = self.store.update(pin["id"], {"name": "New market", "type": "commercial_area",
                                            "notes": "", "lat": 23.2, "lon": 90.6})
        p2 = upd["pin"]
        self.assertEqual(p2["id"], pin["id"])
        self.assertEqual(p2["name"], "New market")
        self.assertEqual(p2["type"], "commercial_area")
        self.assertEqual(p2["type_color"], RA.INFRA_COLORS["commercial_area"])
        self.assertEqual(p2["notes"], "")
        self.assertEqual((p2["lat"], p2["lon"]), (23.2, 90.6))
        self.assertEqual(p2["created_at"], pin["created_at"])
        self.assertTrue(p2["updated_at"] >= pin["created_at"])
        self.assertEqual(self.store.list_payload()["count"], 1)
        # partial update leaves other fields untouched
        p3 = self.store.update(pin["id"], {"notes": "only notes"})["pin"]
        self.assertEqual((p3["name"], p3["type"], p3["lat"]), ("New market", "commercial_area", 23.2))
        self.assertEqual(p3["notes"], "only notes")
        deleted = self.store.delete(pin["id"])
        self.assertEqual(deleted["deleted"], pin["id"])
        self.assertEqual(deleted["count"], 0)
        self.assertFalse(deleted["included_in_statistics"])
        self.assertEqual(self.store.list_payload()["pins"], [])
        for call in (lambda: self.store.update(pin["id"], {"name": "x"}),
                     lambda: self.store.delete(pin["id"])):
            with self.assertRaises(RMI.ManualPinError) as ctx:
                call()
            self.assertEqual(ctx.exception.status, 404)

    def test_geometry_line_and_polygon_create_anchor_and_translate(self):
        # Point created with explicit geometry fields behaves like a point pin.
        pt = self.store.create({"type": "bus_stop", "name": "Point geometry",
                                "geometry_type": "point", "coords": [[23.1, 90.5]]})["pin"]
        self.assertEqual((pt["geometry_type"], pt["coords"], pt["vertex_count"]), ("point", [[23.1, 90.5]], 1))
        self.assertEqual((pt["lat"], pt["lon"]), (23.1, 90.5))
        self.assertEqual(self.store.delete(pt["id"])["count"], 0)

        # A drawn line gets a midpoint-along-length anchor and real coords.
        line = self.store.create({"type": "foot_overbridge", "name": "Drawn foot overbridge",
                                  "geometry_type": "line",
                                  "coords": [[23.2, 90.5], [23.3, 90.7]]})["pin"]
        self.assertEqual(line["geometry_type"], "line")
        self.assertEqual(line["coords"], [[23.2, 90.5], [23.3, 90.7]])
        self.assertEqual(line["vertex_count"], 2)
        self.assertEqual((line["lat"], line["lon"]), (23.25, 90.6))
        self.assertEqual(line["type_color"], RA.INFRA_COLORS["foot_overbridge"])
        self.assertFalse(line["included_in_statistics"])

        # PATCH lat/lon on a line translates every vertex server-side.
        moved = self.store.update(line["id"], {"lat": 23.35, "lon": 90.8})["pin"]
        self.assertEqual(moved["coords"], [[23.3, 90.7], [23.4, 90.9]])
        self.assertEqual((moved["lat"], moved["lon"]), (23.35, 90.8))
        self.assertEqual(moved["vertex_count"], 2)

        # PATCH coords redraws the geometry and recomputes its anchor.
        redrawn = self.store.update(line["id"], {"coords": [[23.0, 90.0], [23.02, 90.02]]})["pin"]
        self.assertEqual(redrawn["coords"], [[23.0, 90.0], [23.02, 90.02]])
        self.assertEqual((redrawn["lat"], redrawn["lon"]), (23.01, 90.01))

        # A polygon gets an area-weighted centroid; explicit closing vertex is stripped.
        square = [[23.0, 90.0], [23.0, 90.02], [23.02, 90.02], [23.02, 90.0], [23.0, 90.0]]
        poly = self.store.create({"type": "market", "name": "Drawn market area",
                                  "geometry_type": "polygon", "coords": square})["pin"]
        self.assertEqual(poly["geometry_type"], "polygon")
        self.assertEqual(poly["coords"], square[:-1])
        self.assertEqual(poly["vertex_count"], 4)
        self.assertEqual((poly["lat"], poly["lon"]), (23.01, 90.01))
        # Consecutive duplicate vertices are normalised away.
        dup = self.store.update(poly["id"], {"coords": [
            [23.0, 90.0], [23.0, 90.0], [23.0, 90.02], [23.02, 90.02], [23.02, 90.0]]})["pin"]
        self.assertEqual(dup["coords"], square[:-1])
        self.assertEqual(dup["vertex_count"], 4)
        # Moving a polygon translates all vertices and updates the anchor.
        pm = self.store.update(poly["id"], {"lat": 23.11, "lon": 90.11})["pin"]
        self.assertEqual(pm["coords"], [[23.1, 90.1], [23.1, 90.12], [23.12, 90.12], [23.12, 90.1]])
        self.assertEqual((pm["lat"], pm["lon"]), (23.11, 90.11))
        # Renaming alone keeps geometry untouched.
        renamed = self.store.update(poly["id"], {"name": "Renamed market area"})["pin"]
        self.assertEqual(renamed["coords"], pm["coords"])
        self.assertEqual((renamed["lat"], renamed["lon"]), (23.11, 90.11))
        listed = self.store.list_payload()
        self.assertEqual(listed["geometry_types"], ["point", "line", "polygon"])
        self.assertEqual(listed["count"], 2)
        # Stored file carries schema 2, explicit geometry, and no statistics flags on records.
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(raw["schema"], 2)
        self.assertEqual([p["geometry_type"] for p in raw["pins"]], ["line", "polygon"])
        self.assertTrue(all(p["coords"] for p in raw["pins"]))

    def test_geometry_validation_and_legacy_point_records(self):
        bad = [
            ({"type": "bus_stop", "name": "x", "geometry_type": "circle", "coords": [[23, 90]]},
             "point, line or polygon"),
            ({"type": "bus_stop", "name": "x", "geometry_type": "line"}, "Coordinates are required"),
            ({"type": "bus_stop", "name": "x", "geometry_type": "line", "coords": "nope"}, "list of [latitude, longitude]"),
            ({"type": "bus_stop", "name": "x", "geometry_type": "line", "coords": [[23, 90]]}, "at least 2 distinct"),
            ({"type": "bus_stop", "name": "x", "geometry_type": "line",
              "coords": [[23, 90], [23, 90]]}, "at least 2 distinct"),
            ({"type": "bus_stop", "name": "x", "geometry_type": "line", "coords": [[23, 90], [23]]},
             "pair"),
            ({"type": "bus_stop", "name": "x", "geometry_type": "line", "coords": [[23, 90], ["a", 91]]},
             "number"),
            ({"type": "bus_stop", "name": "x", "geometry_type": "line", "coords": [[23, 90], [95, 91]]},
             "between -90 and 90"),
            ({"type": "bus_stop", "name": "x", "geometry_type": "polygon",
              "coords": [[23, 90], [23, 91]]}, "at least 3 distinct"),
            ({"type": "bus_stop", "name": "x", "geometry_type": "polygon",
              "coords": [[23, 90], [23, 91], [23, 91]]}, "at least 3 distinct"),
            ({"type": "bus_stop", "name": "x", "geometry_type": "polygon",
              "coords": [[23, 90], [23, 91], [23, 92]]}, "straight line"),
            ({"type": "bus_stop", "name": "x", "geometry_type": "point",
              "coords": [[23, 90], [23.1, 91]]}, "exactly one coordinate"),
            ({"type": "bus_stop", "name": "x", "geometry_type": "line",
              "coords": [[23 + i * 1e-4, 90 + i * 1e-4] for i in range(RMI.MAX_VERTICES + 1)]}, "at most 500"),
        ]
        for payload, fragment in bad:
            with self.subTest(payload=str(payload)[:70]):
                with self.assertRaises(RMI.ManualPinError) as ctx:
                    self.store.create(payload)
                self.assertEqual(ctx.exception.status, 400)
                self.assertIn(fragment.lower(), ctx.exception.message.lower())
        self.assertEqual(self.store.list_payload()["count"], 0)
        self.assertFalse(self.path.exists())

        # Legacy schema-1 point records (no geometry keys) still load as point geometry.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        legacy_file = {"schema": 1, "pins": [{
            "id": "legacy000001", "type": "foot_overbridge", "name": "Legacy point",
            "notes": "old record", "lat": 23.694885, "lon": 90.489943,
            "created_at": "2026-12-21T10:17:24+00:00", "updated_at": "2026-12-21T10:17:40+00:00"}]}
        legacy_text = json.dumps(legacy_file)
        self.path.write_text(legacy_text, encoding="utf-8")
        listed = self.store.list_payload()
        self.assertEqual(listed["count"], 1)
        lp = listed["pins"][0]
        self.assertEqual((lp["geometry_type"], lp["coords"], lp["vertex_count"]),
                         ("point", [[23.694885, 90.489943]], 1))
        self.assertEqual((lp["lat"], lp["lon"]), (23.694885, 90.489943))
        self.assertEqual(self.path.read_text(encoding="utf-8"), legacy_text)  # listing never rewrites
        # Updating a legacy pin migrates it to explicit geometry on save.
        upd = self.store.update("legacy000001", {"name": "Legacy point renamed"})["pin"]
        self.assertEqual((upd["geometry_type"], upd["coords"]), ("point", [[23.694885, 90.489943]]))
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(raw["schema"], 2)
        self.assertEqual(raw["pins"][0]["geometry_type"], "point")
        self.assertEqual(raw["pins"][0]["coords"], [[23.694885, 90.489943]])

    def test_geometry_bad_updates_leave_shape_untouched(self):
        line = self.store.create({"type": "flyover", "name": "Keep line", "geometry_type": "line",
                                  "coords": [[23.2, 90.5], [23.3, 90.7]]})["pin"]
        for payload in ({"coords": [[23, 90]]},
                        {"coords": [[23, 90], [23, 90]]},
                        {"geometry_type": "polygon", "coords": [[23, 90], [23, 91]]},
                        {"geometry_type": "bogus"},
                        {"lat": 95, "lon": 90.7},
                        {"lat": 89.98, "lon": 90.7}):  # translation would push a vertex above 90° latitude
            with self.subTest(payload=payload):
                with self.assertRaises(RMI.ManualPinError) as ctx:
                    self.store.update(line["id"], payload)
                self.assertEqual(ctx.exception.status, 400)
        after = self.store.list_payload()["pins"][0]
        self.assertEqual(after["coords"], [[23.2, 90.5], [23.3, 90.7]])
        self.assertEqual((after["lat"], after["lon"]), (23.25, 90.6))

    def test_validation_rejections_leave_store_untouched(self):
        bad_payloads = [
            ("not a dict", "object"),
            ({"name": "x", "lat": 23, "lon": 90}, "valid infrastructure type"),
            ({"type": "nonsense", "name": "x", "lat": 23, "lon": 90}, "valid infrastructure type"),
            ({"type": "bus_stop", "lat": 23, "lon": 90}, "Name is required"),
            ({"type": "bus_stop", "name": "   ", "lat": 23, "lon": 90}, "Name is required"),
            ({"type": "bus_stop", "name": "x" * 121, "lat": 23, "lon": 90}, "120 characters"),
            ({"type": "bus_stop", "name": "x", "notes": "y" * 501, "lat": 23, "lon": 90}, "500 characters"),
            ({"type": "bus_stop", "name": 5, "lat": 23, "lon": 90}, "Name must be text"),
            ({"type": "bus_stop", "name": "x", "notes": 5, "lat": 23, "lon": 90}, "Notes must be text"),
            ({"type": "bus_stop", "name": "x", "lat": 23, "lon": 90, "notes": ["a"]}, "Notes must be text"),
            ({"type": "bus_stop", "name": "x", "lon": 90}, "Latitude must be a number"),
            ({"type": "bus_stop", "name": "x", "lat": "abc", "lon": 90}, "Latitude must be a number"),
            ({"type": "bus_stop", "name": "x", "lat": True, "lon": 90}, "Latitude must be a number"),
            ({"type": "bus_stop", "name": "x", "lat": 23, "lon": False}, "Longitude must be a number"),
            ({"type": "bus_stop", "name": "x", "lat": 90.5, "lon": 90}, "between -90 and 90"),
            ({"type": "bus_stop", "name": "x", "lat": 23, "lon": 181}, "between -180 and 180"),
            ({"type": "bus_stop", "name": "x", "lat": float("nan"), "lon": 90}, "between -90 and 90"),
            ({"type": "bus_stop", "name": "x", "lat": float("inf"), "lon": 90}, "between -90 and 90"),
        ]
        for payload, fragment in bad_payloads:
            with self.subTest(payload=str(payload)[:70]):
                with self.assertRaises(RMI.ManualPinError) as ctx:
                    self.store.create(payload)
                self.assertEqual(ctx.exception.status, 400)
                self.assertIn(fragment.lower(), ctx.exception.message.lower())
        self.assertEqual(self.store.list_payload()["count"], 0)
        self.assertFalse(self.path.exists())
        # boundary values are accepted
        ok = self.store.create({"type": "bus_stop", "name": "x" * 120, "notes": "y" * 500,
                                "lat": -90, "lon": 180})["pin"]
        self.assertEqual(len(ok["name"]), 120)
        self.assertEqual(len(ok["notes"]), 500)
        self.assertEqual((ok["lat"], ok["lon"]), (-90.0, 180.0))
        # update validation: no fields, bad values, unknown field only
        for payload in ({}, {"unknown": 1}, {"name": "  "}, {"type": "nope"}, {"lat": 95}, {"lon": "x"},
                        {"notes": "z" * 501}, "not a dict"):
            with self.subTest(update=str(payload)[:50]):
                with self.assertRaises(RMI.ManualPinError) as ctx:
                    self.store.update(ok["id"], payload)
                self.assertEqual(ctx.exception.status, 400)
        after = self.store.list_payload()["pins"][0]
        self.assertEqual((after["name"], after["lat"], after["lon"]), ("x" * 120, -90.0, 180.0))

    def test_corrupt_store_raises_500_errors(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        cases = [
            "{not json",
            "",
            "[]",
            '{"pins": {}}',
            '{"pins": [{"id": "a"}]}',
            '{"pins": [{"id": "a", "type": "bus_stop", "name": "x", "lat": 23, "lon": 90}]}',
            '{"pins": [{"id": "a", "type": "nope", "name": "x", "lat": 23, "lon": 90, "created_at": "t"}]}',
            json.dumps({"pins": [
                {"id": "a", "type": "bus_stop", "name": "x", "lat": 23, "lon": 90, "created_at": "t"},
                {"id": "a", "type": "bus_stop", "name": "y", "lat": 23, "lon": 90, "created_at": "t"},
            ]}),
        ]
        for text in cases:
            with self.subTest(text=text[:40]):
                self.path.write_text(text, encoding="utf-8")
                for call in (self.store.list_payload,
                             lambda: self.store.create({"type": "bus_stop", "name": "n", "lat": 23, "lon": 90})):
                    with self.assertRaises(RMI.ManualPinError) as ctx:
                        call()
                    self.assertEqual(ctx.exception.status, 500)
                self.assertEqual(self.path.read_text(encoding="utf-8"), text)  # never overwritten

    def test_pin_limit_and_concurrent_creates(self):
        old_limit = RMI.MAX_PINS
        RMI.MAX_PINS = 2
        try:
            self.store.create({"type": "bus_stop", "name": "one", "lat": 23, "lon": 90})
            self.store.create({"type": "bus_stop", "name": "two", "lat": 23, "lon": 90})
            with self.assertRaises(RMI.ManualPinError) as ctx:
                self.store.create({"type": "bus_stop", "name": "three", "lat": 23, "lon": 90})
            self.assertIn("limit reached", ctx.exception.message)
            self.assertEqual(self.store.list_payload()["count"], 2)
        finally:
            RMI.MAX_PINS = old_limit
        # concurrent creates are serialized by the store lock: no lost updates
        store2 = RMI.ManualPinStore(Path(self._tmp.name) / "research" / "concurrent.json")
        errors = []

        def worker(i):
            try:
                store2.create({"type": "school", "name": f"School {i}", "lat": 23.0 + i / 1000, "lon": 90.5})
            except Exception as exc:  # pragma: no cover - only on a real race bug
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        listed = store2.list_payload()
        self.assertEqual(listed["count"], 10)
        self.assertEqual(len({p["id"] for p in listed["pins"]}), 10)
        self.assertEqual(sorted(p["name"] for p in listed["pins"]),
                         sorted(f"School {i}" for i in range(10)))


class GapScenarioTests(unittest.TestCase):
    """Synthetic gap scenario: 2020–2025 missing crash datasets, own OSM snapshots.

    The production store now has all years 2015–2026 built, so missing-year and
    fallback behaviour is exercised against a temporary store that keeps the
    production ready datasets for 2015–2019 and 2026 only.  OSM snapshot files
    for 2020–2025 are still linked in, so those missing crash years must show
    their own year-specific infrastructure layers without estimating crashes.
    """

    @classmethod
    def setUpClass(cls):
        if PROD_BUNDLE is None:
            raise unittest.SkipTest(PROD_SKIP_REASON or "Production data/research files not present.")
        store = json.loads((ROOT / "data" / "datasets.json").read_text(encoding="utf-8"))
        keep, seen = [], set()
        gap_years = {2020, 2021, 2022, 2023, 2024, 2025}
        for ds in store.get("datasets") or []:
            if ds.get("status") != "ready" or not ds.get("build"):
                continue
            year = ds.get("year_start")
            if year in gap_years or year in seen:
                continue
            seen.add(year)
            keep.append(ds)
        if not {2015, 2016, 2017, 2018, 2019, 2026} <= seen:
            raise unittest.SkipTest("Gap scenario needs ready 2015–2019 and 2026 datasets.")
        data = Path(tempfile.mkdtemp(prefix="n1_gap_")).resolve()
        (data / "datasets").mkdir()
        for ds in keep:
            os.symlink(ROOT / "data" / "datasets" / ds["id"], data / "datasets" / ds["id"])
        research = data / "research"
        research.mkdir()
        for src in (ROOT / "data" / "research").iterdir():
            if src.is_file():
                os.symlink(src, research / src.name)
        (data / "datasets.json").write_text(json.dumps({"datasets": keep}, indent=1),
                                            encoding="utf-8")
        try:
            cls.bundle = RA.get_bundle(data)
        except Exception:
            shutil.rmtree(data, ignore_errors=True)
            raise
        cls.events = cls.bundle["events"]
        cls.addClassCleanup(shutil.rmtree, data, ignore_errors=True)

    def test_gap_bundle_catalog_and_hub(self):
        b = self.bundle
        self.assertEqual(b["available_years"], [2015, 2016, 2017, 2018, 2019, 2026])
        self.assertEqual(b["missing_years"], [2020, 2021, 2022, 2023, 2024, 2025])
        hub = RA.payload_research_hub(b)
        self.assertEqual(hub["available_years"], [2015, 2016, 2017, 2018, 2019, 2026])
        self.assertEqual(hub["missing_years"], [2020, 2021, 2022, 2023, 2024, 2025])
        self.assertEqual([c["available"] for c in hub["year_catalog"]],
                         [True] * 5 + [False] * 6 + [True])
        self.assertEqual(hub["meta"]["missing_years"], [2020, 2021, 2022, 2023, 2024, 2025])

    def test_gap_f1_missing_year_is_empty_and_trend_keeps_gap(self):
        p = RA.payload_accident_types(self.bundle)
        pm = RA.payload_accident_types(self.bundle, year=2023)
        self.assertTrue(pm["headline"]["selected_year_missing"])
        self.assertEqual(pm["headline"]["total_crashes"], 0)
        self.assertEqual(pm["category_table"][0]["crashes"], 0)
        self.assertEqual(pm["raw_table"], [])
        tr = p["trend"]
        self.assertEqual(tr["labels"], [str(y) for y in range(2015, 2027)])
        self.assertEqual(tr["available"], [True] * 5 + [False] * 6 + [True])
        self.assertEqual(tr["totals"][5:11], [None] * 6)
        self.assertEqual(tr["totals"][:5], [25, 104, 95, 100, 99])
        for s in tr["series"]:
            self.assertEqual(s["counts"][5:11], [None] * 6)

    def test_gap_f2_year_views_keep_own_osm_snapshot_layers(self):
        p = RA.payload_hotspot_controls(self.bundle)
        m = p["map"]
        self.assertEqual(m["available_years"], [2015, 2016, 2017, 2018, 2019, 2026])
        self.assertEqual(m["missing_years"], [2020, 2021, 2022, 2023, 2024, 2025])
        self.assertEqual([c["available"] for c in m["year_catalog"]],
                         [True] * 5 + [False] * 6 + [True])
        cat = RA.year_imagery_catalog(self.bundle)
        self.assertEqual(cat["all"]["kind"], "current")
        for y in range(2020, 2026):
            v = m["year_views"][str(y)]
            self.assertFalse(v["available"])
            self.assertEqual(v["state"], "no_built_dataset")
            self.assertEqual(v["status_note"], "No built dataset")
            self.assertEqual(v["active_pair_count"], 0)
            self.assertEqual(v["ranked_site_count"], 0)
            self.assertEqual(v["crash_count"], 0)
            self.assertEqual((v["hotspots"], v["controls"], v["links"]), ([], [], []))
            self.assertTrue(any("No built crash dataset" in n for n in v["notes"]))
            snap = v["infra_snapshot"]
            self.assertEqual(snap["snapshot_kind"], "year_specific")
            self.assertEqual(snap["snapshot_year"], y)
            self.assertEqual(snap["snapshot_file"], f"infrastructure_osm_{y}.json")
            self.assertTrue(snap["is_year_specific"])
            self.assertIsNone(snap["snapshot_fallback_reason"])
            self.assertIn(f"OSM {y} snapshot", snap["snapshot_label"])
            self.assertEqual(len(v["infra_layers"]), 12)
            self.assertEqual(v["all_infra_mapped_total"], _snapshot_mapped_total(y))
            self.assertEqual(sum(l["mapped_count"] for l in v["infra_layers"]),
                             v["all_infra_mapped_total"])
            self.assertEqual(sum(len(l["features"]) for l in v["infra_layers"]),
                             v["all_infra_mapped_total"])
            self.assertTrue(any("year-specific" in n.lower() for n in v["notes"]))
            self.assertFalse(any("explicit fallback" in n.lower() for n in v["notes"]))
            im = v["imagery"]
            self.assertEqual(im["kind"], "current")
            self.assertEqual(im["status"], "no_built_dataset")
            self.assertFalse(im["is_year_specific"])
            self.assertIsNone(im["release"])
            self.assertEqual(im["tile_url"], RA.CURRENT_IMAGERY_TILE_URL)
            self.assertTrue(any("current Esri imagery" in n for n in v["notes"]))
            self.assertEqual(cat[str(y)]["kind"], "current")
            self.assertEqual(cat[str(y)]["status"], "no_built_dataset")
            self.assertIn(f"no built dataset for {y}", cat[str(y)]["label"].lower())
            self.assertIn("no historical map", cat[str(y)]["note"].lower())
        # Controls-unavailable fallback keeps the same ordered year views.
        b = dict(self.bundle)
        b["controls"] = {"status": "unavailable", "reason": "No control-site file found."}
        pu = RA.payload_hotspot_controls(b)
        for y in range(2015, 2027):
            v = pu["map"]["year_views"][str(y)]
            self.assertEqual(v["state"],
                             "no_built_dataset" if 2020 <= y <= 2025 else "built")
            self.assertEqual(len(v["infra_layers"]), 12)
            self.assertEqual(v["infra_snapshot"]["snapshot_kind"], "year_specific")
            self.assertEqual(v["infra_snapshot"]["snapshot_year"], y)
            self.assertEqual(v["all_infra_mapped_total"], _snapshot_mapped_total(y))
        self.assertEqual(pu["map"]["year_views"]["2023"]["crash_count"], 0)

    def test_gap_f3_missing_year_and_current_imagery(self):
        p = RA.payload_hotspot_trends(self.bundle)
        yr = p["yearly_rankings"]
        self.assertEqual([r["available"] for r in yr], [True] * 5 + [False] * 6 + [True])
        missing_rows = yr[5:11]
        for r in missing_rows:
            self.assertEqual(r["hotspots"], [])
            self.assertIsNone(r["n1_crashes"])
            self.assertIsNone(r["tracked"])
        pm = RA.payload_hotspot_trends(self.bundle, year=2023)
        self.assertEqual(pm["filters"]["year"], 2023)
        self.assertFalse(pm["filters"]["focus_year_available"])
        self.assertFalse(pm["focus_year"]["available"])
        self.assertEqual(pm["focus_year"]["count"], 0)
        self.assertEqual(pm["focus_year"]["hotspots"], [])
        self.assertEqual(pm["focus_year"]["year"], 2023)
        self.assertIsNone(pm["focus_year"]["tracked_in_view"])
        self.assertIsNone(pm["focus_year"]["tracked"])
        self.assertIsNone(pm["headline"]["tracked_in_view_focus"])
        self.assertEqual(pm["headline"]["area_share_of_n1_focus_pct"], 0.0)
        self.assertIsNone(pm["headline"]["focus_year_geocoded_crashes"])
        self.assertEqual(pm["map"]["infra_snapshot"]["snapshot_kind"], "year_specific")
        self.assertEqual(pm["map"]["infra_snapshot"]["snapshot_year"], 2023)
        self.assertEqual(pm["map"]["all_infra_mapped_total"], _snapshot_mapped_total(2023))
        self.assertEqual(len(pm["map"]["infra_layers"]), 12)
        self.assertEqual(pm["map"]["imagery"]["kind"], "current")
        self.assertEqual(pm["map"]["imagery"]["status"], "no_built_dataset")
        self.assertEqual(pm["map"]["imagery"]["tile_url"], RA.CURRENT_IMAGERY_TILE_URL)
        for s in p["sites"]:
            missing = [y for y in s["yearly"] if 2020 <= y["year"] <= 2025]
            self.assertEqual(len(missing), 6)
            self.assertTrue(all((not y["available"]) and y["area_crashes"] is None for y in missing))

    def test_gap_f4_missing_year_distances_and_trend(self):
        p = RA.payload_infrastructure(self.bundle, year=2023)
        self.assertEqual(p["filters"]["year"], 2023)
        self.assertTrue(p["filters"]["selected_year_missing"])
        self.assertTrue(p["headline"]["selected_year_missing"])
        self.assertEqual(p["headline"]["crashes_in_view"], 0)
        self.assertEqual(p["headline"]["spatial_crashes_used"], 0)
        self.assertEqual(p["headline"]["near_crashes"], 0)
        self.assertEqual(p["map"]["crashes"], [])
        self.assertEqual(len(p["map"]["infra_features"]), _snapshot_type_count(2023, "market"))
        self.assertEqual(p["map"]["infra_snapshot"]["snapshot_year"], 2023)
        self.assertEqual(p["map"]["infra_snapshot"]["snapshot_kind"], "year_specific")
        self.assertEqual([l["key"] for l in p["map"]["infra_layers"]], RA.INFRA_KEYS)
        self.assertEqual(sum(len(l["features"]) for l in p["map"]["infra_layers"]),
                         p["map"]["all_infra_mapped_total"])
        self.assertEqual(p["map"]["all_infra_mapped_total"], _snapshot_mapped_total(2023))
        self.assertEqual(p["map"]["imagery"]["kind"], "current")
        self.assertEqual(p["map"]["imagery"]["status"], "no_built_dataset")
        self.assertEqual(p["selected"]["mix_test"]["valid"], False)
        self.assertIn("No crashes", p["selected"]["mix_test"]["reason"])
        tr = p["trend"]
        self.assertEqual(tr["available"], [True] * 5 + [False] * 6 + [True])
        self.assertEqual(tr["thresholds"]["500"]["near"][5:11], [None] * 6)
        self.assertEqual(tr["thresholds"]["500"]["total"][5:11], [None] * 6)
        self.assertEqual(tr["thresholds"]["500"]["total"][:5], [25, 104, 95, 97, 98])
        all_cat = [r for r in p["by_category"] if r["key"] == "all"][0]
        self.assertEqual(all_cat["all_crashes"], 0)
        self.assertEqual(p["by_district"], [])
        # A missing snapshot file still falls back explicitly to the base 2026 snapshot.
        with tempfile.TemporaryDirectory() as tmp:
            research = Path(tmp) / "research"
            research.mkdir(parents=True)
            shutil.copy2(ROOT / "data" / "research" / "infrastructure_osm.json",
                         research / "infrastructure_osm.json")
            loaded = RA.load_infrastructure(tmp, year=2023)
            b = dict(self.bundle)
            by_year = dict(b.get("infra_by_year") or {})
            by_year["2023"] = loaded
            b["infra_by_year"] = by_year
            fb = RA.payload_infrastructure(b, year=2023)
            self.assertEqual(fb["map"]["infra_snapshot"]["snapshot_kind"], "fallback")
            self.assertEqual(fb["map"]["all_infra_mapped_total"], _snapshot_mapped_total(2026))
            self.assertTrue(any("explicit fallback" in x.lower() for x in fb["limitations"]))


class ProductionDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if PROD_BUNDLE is None:
            raise unittest.SkipTest(PROD_SKIP_REASON or "Production data/research files not present.")
        cls.bundle = PROD_BUNDLE
        cls.events = cls.bundle["events"]
        cls.infra = cls.bundle["infra"]
        cls.controls = cls.bundle["controls"]

    # ------------------------------------------------------------- bundle integrity
    def test_bundle_counts_and_trusted_flags(self):
        c = self.bundle["counts"]
        # 13 ready store entries cover the 12 calendar years 2015–2026 plus a
        # duplicate upload of 2020 (2020-3-f57b26, identical CSV to 2020-f50352).
        # Events and hotspot rows are deduplicated across the overlapping year:
        # the duplicate's 57 records are all removed and its 7 hotspot rows are
        # not counted twice, so research figures use one canonical row/site-year.
        self.assertEqual(len(self.bundle["datasets"]), 13)
        self.assertEqual(c["raw_events_in_files"], 1734)
        self.assertEqual(c["events_after_dedupe"], 1677)
        self.assertEqual(c["duplicates_removed"], 57)
        self.assertEqual(c["untrusted_events"], 50)
        self.assertEqual(c["spatial_events_used"], 1627)
        self.assertEqual(c["excluded_from_spatial"], 50)
        self.assertEqual(c["hotspot_rows"], 82)
        self.assertEqual(c["hotspot_sites"], 34)
        self.assertEqual(self.bundle["available_years"], list(range(2015, 2027)))
        self.assertEqual(self.bundle["missing_years"], [])
        self.assertEqual(self.bundle["latest_year"], 2026)
        # Trusted spatial flags are internally consistent.
        e = self.events
        self.assertEqual(int(e["spatial_ok"].sum()), int((e["trusted"] & e["spatial_ok"]).sum()))
        self.assertEqual(len(e), 1677)
        # Duplicate 2020 upload contributes zero events to the canonical set.
        ds_meta = {d["id"]: d for d in self.bundle["datasets"]}
        self.assertEqual(ds_meta["2020-f50352"]["events_used"], 57)
        self.assertEqual(ds_meta["2020-3-f57b26"]["events_in_csv"], 57)
        self.assertEqual(ds_meta["2020-3-f57b26"]["events_used"], 0)
        # Canonical hotspot rows come only from the primary 2020 dataset.
        rows_2020 = [h for h in self.bundle["hotspots"] if h["year"] == 2020]
        self.assertEqual(len(rows_2020), 7)
        self.assertEqual({h["dataset_id"] for h in rows_2020}, {"2020-f50352"})
        # Raw accident_type column is preserved verbatim.
        self.assertIn("accident_type", e.columns)
        self.assertIn("category", e.columns)
        self.assertTrue(e["accident_type"].notna().all())

    def test_production_hotspot_sites(self):
        sites = self.bundle["sites"]
        self.assertEqual(len(sites), 34)
        self.assertEqual([s["id"] for s in sites], [f"S{n:02d}" for n in range(1, 35)])
        self.assertEqual(sum(len(s["members"]) for s in sites), 82)
        # Historical sites S01–S22 keep their fixed-snapshot north -> south
        # numbering (anchored on 2015–2019), so control_sites.json pairs stay
        # aligned. Sites first seen after 2019 are appended afterwards as
        # S23–S34 (north -> south within that newer-only group).
        legacy = sites[:22]
        self.assertEqual([s["lat"] for s in legacy], sorted((s["lat"] for s in legacy), reverse=True))
        self.assertTrue(all(s["first_year"] <= 2019 for s in legacy))
        newer = sites[22:]
        self.assertEqual([s["id"] for s in newer], [f"S{n:02d}" for n in range(23, 35)])
        self.assertTrue(all(s["first_year"] >= 2020 for s in newer), [s["first_year"] for s in newer])
        self.assertEqual([s["lat"] for s in newer], sorted((s["lat"] for s in newer), reverse=True))
        for s in sites:
            self.assertEqual(sorted(s["years_seen"]), sorted(int(y) for y in s["members"]))
            self.assertEqual(len(set(s["years_seen"])), len(s["years_seen"]))
        # Every hotspot row belongs to exactly one site, with at most one row
        # per site and calendar year (duplicate-year uploads are deduplicated).
        year_counts = {}
        for h in self.bundle["hotspots"]:
            year_counts[h["year"]] = year_counts.get(h["year"], 0) + 1
        self.assertEqual(year_counts, {y: (5 if y == 2015 else 7) for y in range(2015, 2027)})
        for year in range(2015, 2027):
            rows = [h for h in self.bundle["hotspots"] if h["year"] == year]
            assigned = [s for s in sites if year in s["years_seen"]]
            self.assertEqual(len(rows), year_counts[year])
            self.assertEqual(len(assigned), year_counts[year])
            self.assertEqual(sum(len(s["members"]) for s in sites), len(self.bundle["hotspots"]))

    # ------------------------------------------------------------- infrastructure snapshot
    def test_infrastructure_snapshot_loaded_and_counts_match(self):
        infra = self.infra
        self.assertEqual(infra["status"], "ok")
        self.assertEqual(infra["schema"], 2)
        self.assertEqual(infra["feature_count"], 2980)
        self.assertEqual(sum(infra["counts_by_type"].values()), 2980)
        self.assertEqual(infra["counts_by_type"]["market"], 360)
        self.assertEqual(infra["counts_by_type"]["school"], 876)
        self.assertEqual(infra["counts_by_type"]["bus_stop"], 409)
        self.assertEqual(infra["counts_by_type"]["fuel_station"], 346)
        self.assertEqual(infra["counts_by_type"]["uturn"], 14)
        self.assertEqual(infra["counts_by_type"]["foot_overbridge"], 99)
        self.assertEqual(infra["counts_by_type"]["railway_crossing"], 3)
        self.assertEqual(infra["counts_by_type"]["bridge"], 209)
        self.assertEqual(len(infra["features_by_type"]["market"]), 360)
        self.assertEqual(set(RA.INFRA_KEYS) - set(infra["indexes"].keys()), set())
        # Raw OSM element counts are preserved next to physical deduplicated counts.
        self.assertEqual(sum(infra["raw_counts_by_type"].values()), 4187)
        self.assertEqual(infra["raw_counts_by_type"]["railway_crossing"], 756)
        self.assertEqual(infra["raw_counts_by_type"]["bridge"], 321)
        self.assertEqual(infra["raw_counts_by_type"]["market"], 385)
        self.assertEqual(infra["raw_counts_by_type"]["uturn"], 24)
        self.assertEqual(infra["dedupe"]["raw_total"], 4187)
        self.assertEqual(infra["dedupe"]["physical_total"], 2980)
        self.assertEqual(infra["dedupe"]["removed_total"], 1207)
        self.assertTrue(infra["dedupe"]["applied"])
        # U-turns: 4 tagged turning circles + 10 paired one-way N1 median crossovers.
        ut = infra["dedupe"]["by_type"]["uturn"]
        self.assertEqual(ut["raw"], 24)
        self.assertEqual(ut["physical"], 14)
        self.assertEqual(ut["removed"], 10)
        self.assertEqual(ut["cluster_size_distribution"], {"1": 4, "2": 10})
        self.assertEqual(ut["tagged_turning_elements"], 4)
        self.assertEqual(ut["crossover_link_ways_qualified"], 21)
        self.assertEqual(ut["n1_median_uturn_sites"], 10)
        self.assertEqual(ut["crossover_link_ways_kept"], 20)
        self.assertEqual(ut["unpaired_crossover_links_excluded"], 1)
        self.assertEqual(ut["merge_counts_by_rule"], {"n1_median_crossover_links<=150m": 10})
        self.assertEqual(infra["dedupe"]["thresholds_m"]["uturn_n1_link_min"], 20.0)
        self.assertEqual(infra["dedupe"]["thresholds_m"]["uturn_n1_link_max"], 120.0)
        self.assertEqual(infra["dedupe"]["thresholds_m"]["uturn_n1_crossover_cluster"], 150.0)
        uturn_feats = infra["features_by_type"]["uturn"]
        uturn_pts = [f for f in uturn_feats if f["geometry_type"] == "point"]
        uturn_lines = [f for f in uturn_feats if f["geometry_type"] == "line"]
        self.assertEqual(len(uturn_pts), 4)
        self.assertEqual(len(uturn_lines), 10)
        for f in uturn_lines:
            self.assertEqual(f["osm_type"], "cluster")
            self.assertEqual(f["n_members"], 2)
            self.assertEqual(len(f["parts"]), 2)
        sanarpar = [f for f in uturn_lines if f["osm_id"] == 1178546475][0]
        self.assertEqual(sanarpar["name"], "Sanarpar Uturn")
        # Railway crossings: N1-only shared-node rule + 100 m dual-carriageway merge.
        rl = infra["dedupe"]["by_type"]["railway_crossing"]
        self.assertEqual(rl["raw"], 756)
        self.assertEqual(rl["physical"], 3)
        self.assertEqual(rl["removed"], 753)
        self.assertEqual(rl["clusters_total"], 346)
        self.assertEqual(rl["clusters_with_n1_rail_shared_node"], 4)
        self.assertEqual(rl["n1_crossing_clusters_merged_within_100m"], 1)
        self.assertEqual(rl["n1_crossings_after_carriageway_merge"], 3)
        self.assertEqual(rl["excluded_clusters_no_road_way"], 69)
        self.assertEqual(rl["excluded_nodes_no_road_way"], 143)
        self.assertEqual(rl["excluded_clusters_not_on_n1"], 273)
        self.assertEqual(rl["excluded_nodes_not_on_n1"], 599)
        self.assertEqual(rl["valid_nodes_in_clusters"], 14)
        self.assertEqual(rl["cluster_size_distribution"], {"4": 2, "6": 1})
        self.assertEqual(rl["merge_counts_by_rule"], {
            "excluded_no_road_way_nodes": 143,
            "excluded_not_on_n1_nodes": 599,
            "level_crossing_nodes<=25m": 10,
            "n1_crossing_clusters<=100m": 1,
        })
        self.assertEqual(sum(rl["merge_counts_by_rule"].values()), rl["removed"])
        self.assertEqual(infra["dedupe"]["thresholds_m"]["railway_crossing_node_cluster"], 25.0)
        self.assertEqual(infra["dedupe"]["thresholds_m"]["railway_n1_carriageway_merge"], 100.0)
        self.assertTrue(any("N1" in r and "railway" in r for r in rl["rules"]))
        self.assertTrue(any("100 m" in r for r in rl["rules"]))
        rail_feats = infra["features_by_type"]["railway_crossing"]
        self.assertEqual(sorted((f["osm_id"], f["n_members"]) for f in rail_feats),
                         [(339126792, 4), (6127981983, 4), (7557116452, 6)])
        for f in rail_feats:
            self.assertEqual(f["geometry_type"], "point")
            self.assertEqual(len(f["coords"]), 1)
            # Each retained crossing is on the N1 centreline, not on a side road.
            nearest_m = RA.road_geometry(f["lat"], f["lon"])["n1_nearest_m"]
            self.assertIsNotNone(nearest_m)
            self.assertLessEqual(nearest_m, 150.0, f["osm_id"])
        self.assertIn("sha256", infra["pbf"])
        self.assertEqual(len(infra["pbf"]["sha256"]), 64)
        # Snapshot file itself + representative coordinates are grounded in the
        # stored geometry: every feature's lat/lon is inside its geometry bbox
        # and equals the recomputed centroid / midpoint / point representative.
        raw_snap = json.loads((ROOT / "data" / "research" / "infrastructure_osm.json").read_text(encoding="utf-8"))
        self.assertEqual(raw_snap["schema"], 2)
        self.assertEqual(raw_snap["counts_total"], 2980)
        self.assertEqual(raw_snap["raw_counts_total"], 4187)
        self.assertEqual(len(raw_snap["features"]), 2980)
        self.assertEqual(infra["geometry_summary"], raw_snap["geometry_summary"])
        raw_uturn = {f["osm_id"]: f for f in raw_snap["features"] if f["type"] == "uturn"}
        self.assertEqual(len(raw_uturn), 14)
        raw_sanarpar = raw_uturn[1178546475]
        self.assertEqual(raw_sanarpar["members"],
                         [{"osm_type": "way", "osm_id": 1178546475},
                          {"osm_type": "way", "osm_id": 1178546728}])
        self.assertTrue(all(m["osm_type"] == "way"
                            for f in raw_uturn.values() if f["geometry_type"] == "line"
                            for m in f["members"]))
        raw_rail = {f["osm_id"]: f for f in raw_snap["features"] if f["type"] == "railway_crossing"}
        self.assertEqual(raw_rail[7557116452]["members"],
                         [{"osm_type": "node", "osm_id": n} for n in
                          (7557116452, 7557117830, 7557118270, 7999498193, 12564784011, 12564784031)])
        for f in raw_snap["features"]:
            parts = f.get("parts") or [{"type": f["geometry_type"], "coords": f["coords"]}]
            lats = [p[0] for part in parts for p in part["coords"]]
            lons = [p[1] for part in parts for p in part["coords"]]
            self.assertTrue(min(lats) - 1e-9 <= f["lat"] <= max(lats) + 1e-9,
                            f"{f['type']} {f['osm_type']} {f['osm_id']} rep lat outside bbox")
            self.assertTrue(min(lons) - 1e-9 <= f["lon"] <= max(lons) + 1e-9,
                            f"{f['type']} {f['osm_type']} {f['osm_id']} rep lon outside bbox")
            rep = ROF._representative_point(parts)
            self.assertLessEqual(abs(rep[0] - f["lat"]), 2.5e-7)
            self.assertLessEqual(abs(rep[1] - f["lon"]), 2.5e-7)
        # Real geometry is retained and every coordinate is finite / in the corridor.
        for f in infra["features_by_type"]["market"][:20]:
            self.assertIn(f["geometry_type"], ("point", "line", "polygon"))
            self.assertTrue(f["coords"])
            for lat, lon in f["coords"]:
                self.assertTrue(math.isfinite(lat) and math.isfinite(lon))
                self.assertGreaterEqual(lat, 22.0)
                self.assertLessEqual(lat, 24.0)
            if f.get("parts"):
                self.assertGreaterEqual(len(f["parts"]), 2)
        # Road width/median and traffic/exposure are not available: never fabricated.
        counts = RA.infra_counts_at(23.70, 90.45, infra)
        self.assertEqual(set(counts.keys()), {"250", "500", "1000"})
        self.assertTrue(all(set(v.keys()) == set(RA.INFRA_KEYS) for v in counts.values()))
        proxy = RA.urban_proxy(23.70, 90.45, infra)
        self.assertIn(proxy["setting"], ("urban", "rural"))
        self.assertEqual(proxy["poi_500"], sum(proxy["poi_breakdown"].values()))
        self.assertEqual(proxy["setting"] == "urban", proxy["poi_500"] >= RA.URBAN_POI_500_THRESHOLD)

    # ------------------------------------------------------------- controls
    def test_control_sites_file_constraints(self):
        raw = json.loads((ROOT / "data" / "research" / "control_sites.json").read_text(encoding="utf-8"))
        self.assertEqual(raw["schema"], 1)
        sites = raw["sites"]
        self.assertEqual(len(sites), 21)
        self.assertEqual([c["site_id"] for c in sites], [f"C{n:02d}" for n in range(1, 22)])
        hotspot_ids = [s["id"] for s in self.bundle["sites"]]
        matched = sorted(c["matched_site_id"] for c in sites)
        # S06 has no verified control; the newer-only sites S23–S34 were added
        # after the fixed 21-pair control snapshot and are outside it.
        self.assertEqual(matched, [sid for sid in sorted(hotspot_ids)
                                   if sid != "S06" and int(sid[1:]) <= 22])
        self.assertEqual(sorted(sid for sid in hotspot_ids if sid != "S06" and int(sid[1:]) > 22),
                         [f"S{n:02d}" for n in range(23, 35)])
        self.assertEqual(raw["counts"]["unmatched_sites"], 1)
        self.assertEqual(raw["counts"]["controls"], 21)
        self.assertEqual(raw["counts"]["landcover_status"], {"ok": 21})
        self.assertEqual(raw["unmatched"][0]["site_id"], "S06")
        self.assertIn("Nominatim", raw["unmatched"][0]["reason"])
        self.assertIn("contradicted", raw["unmatched"][0]["reason"].lower())
        # S06 has no district-verified north/urban Munshiganj candidate: the old
        # rough-district fallback (Narayanganj per Nominatim) is not accepted.
        self.assertNotIn("S06", matched)
        hs_by_id = {s["id"]: s for s in self.bundle["sites"]}
        for c in sites:
            h = hs_by_id[c["matched_site_id"]]
            # 1:1 matching on district + section + setting
            self.assertEqual(c["district"], h["district"], c["site_id"])
            self.assertEqual(c["section"], h["section"], c["site_id"])
            self.assertEqual(c["setting"], h["setting"], c["site_id"])
            self.assertEqual(c["district_source"], "nominatim", c["site_id"])
            # The control file is a fixed research snapshot matched to the
            # 2015–2019 site set. Later members nudged two historical site
            # centroids slightly (C02-S02 1.95 km, C06-S07 1.84 km, C10-S11
            # 2.04 km), and newer-only sites can happen to fall near a control,
            # so the invariant checked here is the matched pair's separation
            # plus control-to-control spacing (>= 2 km).
            self.assertGreaterEqual(
                RA.haversine_km(c["lat"], c["lon"], h["lat"], h["lon"]), 1.8, c["site_id"])
            self.assertGreaterEqual(RA.haversine_km(c["lat"], c["lon"], h["lat"], h["lon"]), 1.8,
                                    f"{c['site_id']}-{h['id']}")
            for other in sites:
                if other is c:
                    continue
                self.assertGreaterEqual(
                    RA.haversine_km(c["lat"], c["lon"], other["lat"], other["lon"]), 2.0 - 1e-6, c["site_id"])
            self.assertTrue(math.isfinite(c["lat"]) and math.isfinite(c["lon"]))
            # Land cover available on both sides and identical model family
            self.assertEqual(c["landcover"].get("status"), "ok", c["site_id"])
            self.assertEqual(h["landcover"].get("status"), "ok", c["site_id"])
            self.assertEqual(c["landcover"].get("model"), h["landcover"].get("model"))
            self.assertIsNotNone(c.get("infra"))
            self.assertEqual(set(c["infra"].keys()), {"250", "500", "1000"})

    # ------------------------------------------------------------- Feature 1
    def test_feature1_classification_counts_and_raw_table(self):
        p = RA.payload_accident_types(self.bundle)
        h = p["headline"]
        self.assertEqual(h["total_crashes"], 1677)
        self.assertEqual(h["rule_classified"], 850)
        self.assertEqual(h["other_crashes"], 827)
        self.assertEqual(h["mixed"], 37)
        self.assertEqual(h["unspecified"], 790)
        self.assertEqual(h["empty"], 0)
        self.assertEqual(h["raw_unique_values"], 431)
        self.assertEqual(sum(h["basis"].values()), 1677)
        self.assertEqual([r["key"] for r in p["category_table"]], RA.CATEGORY_ORDER)
        self.assertEqual(sum(r["crashes"] for r in p["category_table"]), 1677)
        by_key = {r["key"]: r for r in p["category_table"]}
        self.assertEqual(by_key["pedestrian"]["crashes"], 401)
        self.assertEqual(by_key["loss_of_control"]["crashes"], 185)
        self.assertEqual(by_key["head_on"]["crashes"], 39)
        self.assertEqual(by_key["rear_end"]["crashes"], 116)
        self.assertEqual(by_key["run_off_road"]["crashes"], 27)
        self.assertEqual(by_key["motorcycle"]["crashes"], 81)
        self.assertEqual(by_key["sideswipe"]["crashes"], 1)
        self.assertEqual(by_key["other"]["crashes"], 827)
        self.assertEqual(sum(by_key[k]["crashes"] for k in RA.CATEGORY_ORDER), 1677)
        self.assertEqual(by_key["other"]["basis_rule"], 0)
        # Raw table: every distinct raw wording preserved, counts sum to total crashes
        raw = p["raw_table"]
        self.assertEqual(len(raw), 431)
        self.assertEqual(sum(r["crashes"] for r in raw), 1677)
        self.assertEqual(len(set(r["raw"] for r in raw)), 431)
        self.assertTrue(all(r["raw"] == r["raw"].strip() or r["raw"] == "(empty)" for r in raw))
        # The raw column itself is untouched in the bundle (spot-check a mixed wording)
        mixed_rows = [r for r in raw if r["basis"] == "mixed"]
        self.assertEqual(len(mixed_rows), 35)  # distinct mixed wordings
        self.assertEqual(sum(r["crashes"] for r in mixed_rows), 37)
        for r in mixed_rows:
            self.assertEqual(r["category"], "other")
            self.assertTrue(r["reason"])
        # Trend covers the full 2015–2026 window with all 12 years built
        tr = p["trend"]
        self.assertEqual(tr["labels"], [str(y) for y in range(2015, 2027)])
        self.assertEqual(tr["totals"], [25, 104, 95, 100, 99, 57, 92, 122, 150, 194, 286, 353])
        self.assertEqual(tr["available"], [True] * 12)
        for s in tr["series"]:
            self.assertEqual(len(s["counts"]), 12)
            self.assertTrue(all(c is not None for c in s["counts"]))
            self.assertEqual(sum(c for c in s["counts"] if c is not None),
                             by_key[s["key"]]["crashes"])
        self.assertEqual(tr["series"][0]["counts"][11], 84)
        self.assertEqual(sum(c for c in tr["totals"] if c is not None), 1677)
        # District comparison sums to total crashes
        self.assertEqual(sum(d["crashes"] for d in p["by_district"]), 1677)
        # A built year slices cleanly (2023: 150 crashes, 223 deaths, 340 injuries)
        pm = RA.payload_accident_types(self.bundle, year=2023)
        self.assertFalse(pm["headline"]["selected_year_missing"])
        self.assertEqual(pm["headline"]["total_crashes"], 150)
        self.assertEqual(pm["headline"]["deaths"], 223)
        self.assertEqual(pm["headline"]["injuries"], 340)
        self.assertEqual(sum(r["crashes"] for r in pm["category_table"]), 150)
        self.assertEqual(len(pm["raw_table"]), len({r["raw"] for r in pm["raw_table"]}))
        self.assertEqual(pm["trend"], tr)

    def test_feature1_filters(self):
        p = RA.payload_accident_types(self.bundle, year=2019, district="Dhaka",
                                      category="pedestrian", hotspot="in")
        self.assertEqual(p["filters"], {"year": 2019, "district": "Dhaka", "category": "pedestrian",
                                        "hotspot": "in", "selected_year_missing": False})
        self.assertEqual(p["headline"]["total_crashes"], 0)  # real data: no such crash in 2019
        p_all = RA.payload_accident_types(self.bundle, year=2019, district="Dhaka")
        self.assertEqual(p_all["headline"]["total_crashes"], 9)
        p_in = RA.payload_accident_types(self.bundle, year=2019, hotspot="in")
        self.assertEqual(p_in["headline"]["total_crashes"], 30)  # 2019 crashes inside exported hotspots
        # district table ignores the district filter but respects year/category/hotspot
        p_dh = RA.payload_accident_types(self.bundle, year=2019, district="Cumilla",
                                         category="pedestrian", hotspot="out")
        self.assertEqual(p_dh["headline"]["total_crashes"], len(self._filter(2019, "Cumilla", "pedestrian", "out")))
        self.assertEqual(sum(d["crashes"] for d in p_dh["by_district"]),
                         len(self._filter(2019, "", "pedestrian", "out")))
        # Invalid params safely fall back (unknown category/hotspot; unknown year -> all)
        p_bad = RA.payload_accident_types(self.bundle, year="bogus", district="Nowhere",
                                          category="bogus", hotspot="weird")
        self.assertEqual(p_bad["filters"], {"year": "all", "district": "Nowhere", "category": "all",
                                            "hotspot": "all", "selected_year_missing": False})
        self.assertEqual(p_bad["headline"]["total_crashes"], 0)

    def _filter(self, year=None, district=None, category=None, hotspot=None):
        e = self.events
        df = e
        if year is not None:
            df = df[df["year"] == year]
        if district:
            df = df[df["district"] == district]
        if category:
            df = df[df["category"] == category]
        if hotspot:
            df = df[df["in_hotspot"] == (hotspot == "in")]
        return df

    # ------------------------------------------------------------- Feature 2
    def test_feature2_pairs_comparisons_and_context_flag(self):
        p = RA.payload_hotspot_controls(self.bundle)
        self.assertTrue(p["available"])
        h = p["headline"]
        self.assertEqual(h["controls_status"], "ok")
        self.assertEqual(h["hotspot_sites_total"], 34)
        self.assertEqual(h["control_sites_total"], 21)
        self.assertEqual(h["matched_pairs_total"], 21)
        self.assertEqual(h["pairs_in_view"], 21)
        self.assertEqual(h["landcover_pairs_available"], 21)
        self.assertEqual(h["mapped_features_total"], 2980)
        self.assertEqual(h["raw_mapped_features_total"], 4187)
        self.assertEqual(h["crash_level_crashes"], 1627)
        self.assertEqual(len(p["pairs"]), 21)
        self.assertEqual([pr["pair_id"] for pr in p["pairs"]], [f"P{n:02d}" for n in range(1, 22)])
        for pr in p["pairs"]:
            hs, ct = pr["hotspot"], pr["control"]
            self.assertEqual(pr["district"], ct["district"])
            # Fixed control snapshot: later members nudge pair centroids
            # slightly inside the original 2 km exclusion (P06 1.84, P01 1.95).
            self.assertGreaterEqual(pr["separation_km"], 1.8, pr["pair_id"])
            self.assertEqual(set(hs["infra"].keys()), {"250", "500", "1000"})
            self.assertEqual(set(ct["infra"].keys()), {"250", "500", "1000"})
            self.assertEqual(len(hs["infra"]["500"]), len(RA.INFRA_KEYS))
            self.assertEqual(len(ct["infra"]["500"]), len(RA.INFRA_KEYS))
            self.assertTrue(pr["pair_id"])
        # 21 matched historical hotspot sites are 1:1 with the 21 controls; S06
        # and newer-only sites S23–S34 have no control in the fixed snapshot.
        hs_ids = [pr["hotspot"]["site_id"] for pr in p["pairs"]]
        ct_ids = [pr["control"]["site_id"] for pr in p["pairs"]]
        self.assertEqual(sorted(hs_ids), [f"S{n:02d}" for n in range(1, 23) if n != 6])
        self.assertEqual(sorted(ct_ids), [f"C{n:02d}" for n in range(1, 22)])
        self.assertEqual(len(set(hs_ids)), 21)
        self.assertEqual(len(set(ct_ids)), 21)
        self.assertEqual([u["site_id"] for u in p["controls_meta"]["unmatched"]], ["S06"])
        self.assertIn("Nominatim", p["controls_meta"]["unmatched"][0]["reason"])
        # Comparison groups: 4 road geometry (1 context-only), 36 infra, 9 landcover, 4 crash burden
        groups = {g["key"]: g["count"] for g in p["comparison_groups"]}
        self.assertEqual(groups, {"road_geometry": 4, "infrastructure": 36,
                                  "landcover": 9, "crash_burden": 4})
        comps = p["comparisons"]
        self.assertEqual(len(comps), 53)
        self.assertEqual(sum(1 for c in comps if c["group"] == "landcover"), 9)
        for c in comps:
            if c["group"] == "landcover":
                self.assertEqual(c["n_available"], 21)
            self.assertEqual(c["n_pairs"], 21)
            self.assertIn("valid", c["test"])
            if c["test"]["valid"]:
                self.assertIsNotNone(c["test"]["p"])
                self.assertGreaterEqual(c["test"]["p"], 0.0)
                self.assertLessEqual(c["test"]["p"], 1.0)
            else:
                self.assertTrue(c["test"].get("reason"))
        # n1_nearest_m and n1_length_km are context-only and NOT counted as valid tests.
        n1 = [c for c in comps if c["key"] == "n1_nearest_m"][0]
        self.assertTrue(n1.get("context_only"))
        self.assertFalse(n1["test"]["valid"])
        self.assertIn("context only", n1["test"]["reason"].lower())
        n1len = [c for c in comps if c["key"] == "n1_length_km"][0]
        self.assertTrue(n1len.get("context_only"))
        self.assertFalse(n1len["test"]["valid"])
        # Counts are derived from the tests themselves (only inferential metrics count).
        valid = [c for c in comps if c["test"]["valid"]]
        sig = [c for c in valid if c["test"]["p"] < 0.05]
        fdr = [c for c in valid if c["test"].get("fdr_significant_05")]
        self.assertEqual(h["valid_tests"], len(valid))
        self.assertEqual(h["significant_tests_p05"], len(sig))
        self.assertEqual(h["significant_tests_fdr05"], len(fdr))
        self.assertEqual(h["valid_tests"], 16)
        self.assertEqual(h["significant_tests_p05"], 9)
        self.assertEqual(h["significant_tests_fdr05"], 5)
        self.assertEqual(h["fdr_family_size"], 16)
        # Every valid test is inferential, has a BH q-value, and q >= p.
        for c in valid:
            self.assertFalse(c.get("descriptive_only"))
            self.assertFalse(c.get("context_only"))
            self.assertFalse(c.get("selection_related"))
            self.assertFalse(c.get("setting_proxy_overlap"))
            self.assertEqual(c["test"].get("q_method"), "Benjamini-Hochberg FDR")
            self.assertEqual(c["test"].get("q_family_size"), 16)
            self.assertIsNotNone(c["test"].get("q"))
            self.assertGreaterEqual(c["test"]["q"] + 1e-9, c["test"]["p"])
        # Descriptive/circular rows are never reported as valid inferential tests.
        for c in comps:
            if c.get("descriptive_only") or c.get("context_only") or c.get("selection_related") or c.get("setting_proxy_overlap"):
                self.assertFalse(c["test"]["valid"], c["key"])
        # Key production results (two-sided paired Wilcoxon + BH FDR)
        by_key = {c["key"]: c for c in comps}
        bld = by_key["landcover_building"]
        self.assertAlmostEqual(bld["hotspot"]["median"], 8.91, places=2)
        self.assertAlmostEqual(bld["control"]["median"], 3.22, places=2)
        self.assertAlmostEqual(bld["test"]["p"], 0.001374, places=5)
        self.assertAlmostEqual(bld["test"]["q"], 0.007328, places=5)
        self.assertTrue(bld["test"]["fdr_significant_05"])
        built = by_key["landcover_built_up_proxy"]
        self.assertAlmostEqual(built["hotspot"]["median"], 14.26, places=2)
        self.assertAlmostEqual(built["control"]["median"], 5.56, places=2)
        self.assertAlmostEqual(built["test"]["p"], 0.001154, places=5)
        self.assertAlmostEqual(built["test"]["q"], 0.007328, places=5)
        self.assertTrue(built["test"]["fdr_significant_05"])
        crop = by_key["landcover_cropland"]
        self.assertAlmostEqual(crop["hotspot"]["median"], 11.80, places=2)
        self.assertAlmostEqual(crop["control"]["median"], 40.88, places=2)
        self.assertAlmostEqual(crop["test"]["p"], 0.000007, places=5)
        self.assertAlmostEqual(crop["test"]["q"], 0.000112, places=5)
        self.assertTrue(crop["test"]["fdr_significant_05"])
        # Bridges within 1 km are FDR-significant across 16 valid tests.
        bridge1000 = by_key["infra_bridge_1000m"]
        self.assertTrue(bridge1000["test"]["fdr_significant_05"])
        self.assertTrue(bridge1000["test"]["nominal_significant_05"])
        self.assertAlmostEqual(bridge1000["test"]["p"], 0.014961, places=5)
        self.assertAlmostEqual(bridge1000["test"]["q"], 0.047875, places=5)
        # Foot overbridges within 500 m: 6 hotspots higher, 0 lower, 15 ties.
        fob500 = by_key["infra_foot_overbridge_500m"]
        self.assertTrue(fob500["test"]["nominal_significant_05"])
        self.assertFalse(fob500["test"]["fdr_significant_05"])
        self.assertAlmostEqual(fob500["test"]["p"], 0.03125, places=6)
        self.assertAlmostEqual(fob500["test"]["q"], 0.070112, places=5)
        self.assertEqual((fob500["hotspot_higher"], fob500["hotspot_lower"], fob500["ties"]), (6, 0, 15))
        self.assertAlmostEqual(fob500["hotspot"]["sum"], 8.0, places=3)
        self.assertAlmostEqual(fob500["control"]["sum"], 1.0, places=3)
        # U-turns now yield one valid test at 1 km (few non-zero pairs below it).
        ut1000 = by_key["infra_uturn_1000m"]
        self.assertTrue(ut1000["test"]["valid"])
        self.assertAlmostEqual(ut1000["test"]["p"], 1.0, places=6)
        self.assertFalse(by_key["infra_uturn_500m"]["test"]["valid"])
        self.assertFalse(by_key["infra_uturn_250m"]["test"]["valid"])
        # The five POI types are circular with the setting proxy: descriptive only.
        for t in RA.POI_TYPES:
            c = by_key[f"infra_{t}_500m"]
            self.assertTrue(c["setting_proxy_overlap"])
            self.assertTrue(c["descriptive_only"])
            self.assertFalse(c["test"]["valid"])
            self.assertIn("circular", c["test"]["reason"].lower())
        # Crash-burden rows are selection-related and not tested.
        area = by_key["area_crashes_all"]
        self.assertTrue(area["selection_related"])
        self.assertTrue(area["descriptive_only"])
        self.assertFalse(area["test"]["valid"])
        self.assertAlmostEqual(area["hotspot"]["median"], 26.0, places=2)
        self.assertAlmostEqual(area["control"]["median"], 10.0, places=2)
        # Unavailable metrics explicitly declared, never zero-filled
        unavailable_keys = {u["key"] for u in p["unavailable_metrics"]}
        self.assertTrue({"road_width_m", "median_width_m", "traffic_volume", "speed_limit"} <= unavailable_keys)
        for u in p["unavailable_metrics"]:
            self.assertTrue(u["reason"].lower().startswith("not available"))
        # Crash-level in/out contrast (descriptive, unchanged by control matching)
        cl = p["crash_level"]
        self.assertEqual(cl["crashes_used"], 1627)
        self.assertEqual(cl["excluded_untrusted"], 50)
        self.assertTrue(cl["descriptive_only"])
        self.assertFalse(cl["inferential"])
        g = {x["key"]: x for x in cl["groups"]}
        self.assertEqual(g["in"]["crashes"], 513)
        self.assertEqual(g["out"]["crashes"], 1114)
        self.assertEqual(g["in"]["crashes"] + g["out"]["crashes"], cl["crashes_used"])
        self.assertAlmostEqual(g["in"]["deaths_per_100_crashes"], 192.2, places=1)
        self.assertAlmostEqual(g["out"]["deaths_per_100_crashes"], 148.7, places=1)
        for t in cl["tests"].values():
            self.assertTrue(t.get("descriptive_only"))
            self.assertFalse(t.get("inferential"))
        self.assertTrue(cl["tests"]["category_mix"]["valid"])
        self.assertTrue(cl["tests"]["deaths_per_crash"]["valid"])
        self.assertLess(cl["tests"]["deaths_per_crash"]["p"], 0.001)
        self.assertLess(cl["tests"]["severity"]["p"], 0.001)
        # Strata summaries (21 matched pairs, fixed snapshot matching variables)
        self.assertEqual({r["value"]: r["pairs"] for r in p["strata"]["by_district"]},
                         {"Chattogram": 4, "Cumilla": 10, "Dhaka": 1, "Feni": 2,
                          "Munshiganj": 2, "Narayanganj": 2})
        self.assertEqual({r["value"]: r["pairs"] for r in p["strata"]["by_section"]},
                         {"central": 3, "north": 14, "south": 4})
        self.assertEqual({r["value"]: r["pairs"] for r in p["strata"]["by_setting"]},
                         {"rural": 9, "urban": 12})
        # Map payload keeps hotspot, controls and trusted crash points separate
        self.assertEqual(len(p["map"]["hotspots"]), 21)
        self.assertEqual(len(p["map"]["controls"]), 21)
        self.assertEqual(len(p["map"]["links"]), 21)
        self.assertEqual(len(p["map"]["crashes"]), 1627)

    def test_feature2_filters_and_missing_controls_fallback(self):
        p = RA.payload_hotspot_controls(self.bundle, district="Dhaka")
        self.assertEqual(p["filters"], {"district": "Dhaka", "section": "all", "setting": "all"})
        self.assertEqual(p["headline"]["pairs_in_view"], 1)
        self.assertEqual(len(p["pairs"]), 1)
        self.assertEqual(p["pairs"][0]["district"], "Dhaka")
        p2 = RA.payload_hotspot_controls(self.bundle, section="south")
        self.assertEqual(p2["headline"]["pairs_in_view"], 4)
        self.assertTrue(all(pr["section"] == "south" for pr in p2["pairs"]))
        p3 = RA.payload_hotspot_controls(self.bundle, setting="rural")
        self.assertEqual(p3["headline"]["pairs_in_view"], 9)
        self.assertTrue(all(pr["setting"] == "rural" for pr in p3["pairs"]))
        p4 = RA.payload_hotspot_controls(self.bundle, setting="bogus", section="bogus", district="")
        self.assertEqual(p4["filters"], {"district": "all", "section": "all", "setting": "all"})
        self.assertEqual(p4["headline"]["pairs_in_view"], 21)
        # Filtering to Munshiganj leaves only its two matched pairs (S06 is unmatched).
        pm = RA.payload_hotspot_controls(self.bundle, district="Munshiganj")
        self.assertEqual(pm["headline"]["pairs_in_view"], 2)
        self.assertNotIn("S06", [pr["hotspot"]["site_id"] for pr in pm["pairs"]])
        # When control_sites.json is missing the crash-level contrast still works
        b = dict(self.bundle)
        b["controls"] = {"status": "unavailable", "reason": "No control-site file found."}
        pu = RA.payload_hotspot_controls(b)
        self.assertFalse(pu["available"])
        self.assertIn("No control-site file", pu["reason"])
        self.assertEqual(pu["pairs"], [])
        self.assertEqual(pu["comparisons"], [])
        self.assertEqual(pu["headline"]["pairs_in_view"], 0)
        self.assertEqual([g["crashes"] for g in pu["crash_level"]["groups"]], [513, 1114])
        self.assertEqual(len(pu["map"]["crashes"]), 1627)

    def test_shared_infra_map_layers_across_f2_f3_f4(self):
        f2 = RA.payload_hotspot_controls(self.bundle)
        f3 = RA.payload_hotspot_trends(self.bundle)
        f4 = RA.payload_infrastructure(self.bundle)
        for p in (f2, f3, f4):
            m = p["map"]
            layers = m["infra_layers"]
            self.assertEqual([l["key"] for l in layers], RA.INFRA_KEYS)
            self.assertEqual(len(layers), 12)
            self.assertEqual(m["all_infra_mapped_total"], 2531)
            self.assertEqual(sum(l["mapped_count"] for l in layers), 2531)
            self.assertEqual(len({l["color"] for l in layers}), 12)
            self.assertEqual(sum(len(l["features"]) for l in layers), 2531)
            for l in layers:
                self.assertEqual(l["mapped_count"], self.infra["counts_by_type"][l["key"]])
                self.assertEqual(l["mapped_count"], len(l["features"]))
                self.assertEqual(l["color"], RA.INFRA_COLORS[l["key"]])
                for f in l["features"]:
                    self.assertIn(f["geometry_type"], ("point", "line", "polygon"))
                    self.assertTrue(f["coords"])
                    self.assertIsInstance(f["name"], str)
                    self.assertIsInstance(f["name_variants"], list)
                    self.assertIsInstance(f["tags"], dict)
                    self.assertEqual(f["subtype"], self.infra["feature_types"][l["key"]])
                    self.assertIn("osm_type", f)
                    self.assertIn("osm_id", f)
                    if f.get("parts"):
                        self.assertGreaterEqual(len(f["parts"]), 2)
        # Every research map uses exactly the same 12 real-geometry layers.
        self.assertEqual(f2["map"]["infra_layers"], f3["map"]["infra_layers"])
        self.assertEqual(f3["map"]["infra_layers"], f4["map"]["infra_layers"])
        self.assertEqual(f2["map"]["all_infra_mapped_total"], f4["map"]["all_infra_mapped_total"])
        self.assertEqual(f3["map"]["all_infra_mapped_total"], f4["map"]["all_infra_mapped_total"])
        kinds = {f["geometry_type"] for l in f2["map"]["infra_layers"] for f in l["features"]}
        self.assertEqual(kinds, {"point", "line", "polygon"})
        # Year views on F3 and F4 keep all 12 clickable infra layers, drawn from
        # that year's own OSM snapshot (2023, not the 2026 base).
        f3_m = RA.payload_hotspot_trends(self.bundle, year=2023)
        f4_m = RA.payload_infrastructure(self.bundle, year=2023)
        for p in (f3_m, f4_m):
            self.assertEqual(len(p["map"]["infra_layers"]), 12)
            self.assertEqual(p["map"]["infra_snapshot"]["snapshot_kind"], "year_specific")
            self.assertEqual(p["map"]["infra_snapshot"]["snapshot_year"], 2023)
            self.assertEqual(sum(l["mapped_count"] for l in p["map"]["infra_layers"]),
                             _snapshot_mapped_total(2023))
            self.assertEqual(sum(len(l["features"]) for l in p["map"]["infra_layers"]),
                             _snapshot_mapped_total(2023))
        # F2 controls-unavailable fallback keeps the same 12 infra layers and ordered year views.
        b = dict(self.bundle)
        b["controls"] = {"status": "unavailable", "reason": "No control-site file found."}
        pu = RA.payload_hotspot_controls(b)
        self.assertEqual(len(pu["map"]["infra_layers"]), 12)
        self.assertEqual(sum(l["mapped_count"] for l in pu["map"]["infra_layers"]), 2531)
        self.assertEqual(sorted(pu["map"]["year_views"]), [str(y) for y in range(2015, 2027)])
        for y in range(2015, 2027):
            v = pu["map"]["year_views"][str(y)]
            self.assertEqual(v["hotspots"], [])
            self.assertEqual(v["controls"], [])
            self.assertEqual(v["links"], [])
            self.assertEqual(v["active_pair_count"], 0)
            self.assertEqual(v["state"], "built")
            self.assertIn("segmentation_note", v)
            # Every year view carries its own snapshot layers even without controls.
            self.assertEqual(len(v["infra_layers"]), 12)
            self.assertEqual(v["infra_snapshot"]["snapshot_kind"], "year_specific")
            self.assertEqual(v["infra_snapshot"]["snapshot_year"], y)
            self.assertEqual(v["all_infra_mapped_total"], _snapshot_mapped_total(y))
            self.assertEqual(sum(l["mapped_count"] for l in v["infra_layers"]), _snapshot_mapped_total(y))
        self.assertEqual(pu["map"]["year_views"]["2023"]["crash_count"], 144)

    def test_feature2_map_year_views_and_segmentation_scope(self):
        p = RA.payload_hotspot_controls(self.bundle)
        m = p["map"]
        self.assertEqual(p["filters"], {"district": "all", "section": "all", "setting": "all"})
        self.assertEqual([c["year"] for c in m["year_catalog"]], list(range(2015, 2027)))
        self.assertEqual([c["available"] for c in m["year_catalog"]], [True] * 12)
        self.assertEqual(m["available_years"], list(range(2015, 2027)))
        self.assertEqual(m["missing_years"], [])
        self.assertEqual(sorted(m["year_views"]), [str(y) for y in range(2015, 2027)])
        self.assertIn("not year-specific", m["segmentation_note"].lower())
        # Default all-built-years view stays 21/21/21/1627.
        self.assertEqual((len(m["hotspots"]), len(m["controls"]), len(m["links"]), len(m["crashes"])),
                         (21, 21, 21, 1627))
        expected = {
            2015: (4, 5, ["S04", "S06", "S11", "S12", "S22"],
                   ["S04", "S11", "S12", "S22"], ["S06"], 25),
            2016: (6, 7, ["S06", "S07", "S08", "S13", "S16", "S20", "S21"],
                   ["S07", "S08", "S13", "S16", "S20", "S21"], ["S06"], 104),
            2017: (7, 7, ["S01", "S02", "S03", "S05", "S07", "S11", "S19"],
                   ["S01", "S02", "S03", "S05", "S07", "S11", "S19"], [], 95),
            2018: (7, 7, ["S02", "S03", "S09", "S11", "S16", "S17", "S19"],
                   ["S02", "S03", "S09", "S11", "S16", "S17", "S19"], [], 97),
            2019: (7, 7, ["S10", "S11", "S14", "S15", "S16", "S17", "S18"],
                   ["S10", "S11", "S14", "S15", "S16", "S17", "S18"], [], 98),
            2020: (5, 7, ["S01", "S05", "S07", "S16", "S17", "S24", "S26"],
                   ["S01", "S05", "S07", "S16", "S17"], ["S24", "S26"], 57),
            2021: (7, 7, ["S01", "S02", "S03", "S07", "S17", "S19", "S21"],
                   ["S01", "S02", "S03", "S07", "S17", "S19", "S21"], [], 72),
            2022: (6, 7, ["S01", "S02", "S07", "S08", "S11", "S17", "S32"],
                   ["S01", "S02", "S07", "S08", "S11", "S17"], ["S32"], 110),
            2023: (4, 7, ["S01", "S02", "S03", "S19", "S23", "S25", "S30"],
                   ["S01", "S02", "S03", "S19"], ["S23", "S25", "S30"], 144),
            2024: (4, 7, ["S03", "S11", "S16", "S20", "S28", "S30", "S31"],
                   ["S03", "S11", "S16", "S20"], ["S28", "S30", "S31"], 193),
            2025: (4, 7, ["S02", "S06", "S11", "S17", "S19", "S33", "S34"],
                   ["S02", "S11", "S17", "S19"], ["S06", "S33", "S34"], 286),
            2026: (5, 7, ["S07", "S10", "S16", "S17", "S21", "S27", "S29"],
                   ["S07", "S10", "S16", "S17", "S21"], ["S27", "S29"], 346),
        }
        sites = {s["id"]: s for s in self.bundle["sites"]}
        pairs_by_id = {pr["pair_id"]: pr for pr in p["pairs"]}
        controls_by_id = {c["site_id"]: c for c in self.controls["sites"]}
        trusted_by_year = self.events[self.events["spatial_ok"]].groupby("year").size().to_dict()
        for y, (n_active, n_ranked, ranked_ids, matched_ids, unmatched_ids, crash_n) in expected.items():
            v = m["year_views"][str(y)]
            self.assertTrue(v["available"])
            self.assertEqual(v["state"], "built")
            self.assertEqual(v["status_note"], "Built dataset")
            self.assertEqual(v["active_pair_count"], n_active)
            self.assertEqual(len(v["active_pair_ids"]), n_active)
            self.assertEqual([pairs_by_id[pid]["hotspot"]["site_id"] for pid in v["active_pair_ids"]],
                             matched_ids)
            self.assertEqual(v["ranked_site_count"], n_ranked)
            self.assertEqual(v["ranked_site_ids"], ranked_ids)
            self.assertEqual(v["matched_site_ids"], matched_ids)
            self.assertEqual(v["unmatched_site_ids"], unmatched_ids)
            self.assertEqual(v["crash_count"], crash_n)
            self.assertEqual(v["crash_count"], int(trusted_by_year.get(y, 0)))
            self.assertEqual((len(v["hotspots"]), len(v["controls"]), len(v["links"])), (n_active,) * 3)
            self.assertIn("year-specific", v["segmentation_note"].lower())
            for h in v["hotspots"]:
                self.assertEqual(h["year"], y)
                member = sites[h["site_id"]]["members"][str(y)]
                self.assertEqual(pairs_by_id[h["pair_id"]]["hotspot"]["site_id"], h["site_id"])
                self.assertEqual(h["rank"], member["rank"])
                self.assertEqual(h["crashes"], member["crashes"])
                self.assertEqual(h["deaths"], member["deaths"])
                self.assertEqual(h["injuries"], member["injuries"])
                self.assertEqual(h["radius_m"], round(member["radius_m"]))
                self.assertEqual(h["landcover_scope"], "year_specific_hotspot_segmentation")
                lc = h["landcover"]
                self.assertEqual(lc["status"], "ok")
                self.assertTrue(lc["year_specific"])
                self.assertEqual(lc["year"], y)
                self.assertEqual(lc["hotspot_rank"], member["rank"])
                self.assertEqual(lc["segmentation_source"], "hotspot_member_year_seg")
                self.assertEqual(lc["imagery_year"], member["seg"]["imagery_year"])
                self.assertEqual(lc["shares"]["building"], round(member["seg"]["share_building_pct"], 2))
                self.assertEqual(lc["shares"]["cropland"], round(member["seg"]["share_cropland_pct"], 2))
                self.assertAlmostEqual(lc["radius_m"], round(member["radius_m"]))
                self.assertIn("year-specific", lc["note"].lower())
                ctl = next(c for c in v["controls"] if c["pair_id"] == h["pair_id"])
                self.assertEqual(ctl["year"], y)
                self.assertEqual(ctl["matched_site_id"], h["site_id"])
                raw_ctl = controls_by_id[ctl["site_id"]]
                pair_ctl = pairs_by_id[ctl["pair_id"]]["control"]
                self.assertEqual(ctl["landcover_scope"], "latest_matched_not_year_specific")
                clc = ctl["landcover"]
                self.assertFalse(clc["year_specific"])
                self.assertTrue(clc["control_segmentation"])
                self.assertEqual(clc["segmentation_source"], "control_singleton_latest_matched")
                self.assertEqual(clc["imagery_year"], raw_ctl["landcover"]["imagery_year"])
                self.assertEqual(clc["shares"], raw_ctl["landcover"]["shares"])
                self.assertEqual(clc["shares"], pair_ctl["landcover"]["shares"])
                self.assertIn("not year-specific", clc["note"].lower())
                self.assertEqual(ctl["area_crashes"], pair_ctl["area_by_year"][str(y)]["crashes"])
                self.assertEqual(ctl["area_deaths"], pair_ctl["area_by_year"][str(y)]["deaths"])
                self.assertEqual(ctl["area_by_year"], pair_ctl["area_by_year"])
                self.assertEqual(ctl["landcover_year"], raw_ctl["landcover"]["imagery_year"])
        # Every year view 2015–2026 carries its own year-specific OSM snapshot
        # layers (2015–2025 use infrastructure_osm_<year>.json, 2026 uses the
        # base infrastructure_osm.json); none falls back to another year.
        for y in range(2015, 2027):
            v = m["year_views"][str(y)]
            snap = v["infra_snapshot"]
            self.assertEqual(snap["snapshot_kind"], "year_specific")
            self.assertEqual(snap["snapshot_year"], y)
            self.assertEqual(snap["snapshot_file"],
                             "infrastructure_osm.json" if y == 2026 else f"infrastructure_osm_{y}.json")
            self.assertTrue(snap["is_year_specific"])
            self.assertIsNone(snap["snapshot_fallback_reason"])
            self.assertIn(f"OSM {y} snapshot", snap["snapshot_label"])
            self.assertEqual(len(v["infra_layers"]), 12)
            self.assertEqual(v["all_infra_mapped_total"], _snapshot_mapped_total(y))
            self.assertEqual(sum(l["mapped_count"] for l in v["infra_layers"]), v["all_infra_mapped_total"])
            self.assertEqual(sum(len(l["features"]) for l in v["infra_layers"]), v["all_infra_mapped_total"])
            self.assertTrue(any("year-specific" in n.lower() for n in v["notes"]))
            self.assertFalse(any("explicit fallback" in n.lower() for n in v["notes"]))
        self.assertEqual(len(m["infra_layers"]), 12)
        # S11 in 2015 carries the 2015 segmentation, not its latest (2019) circle.
        s11_2015 = next(h for h in m["year_views"]["2015"]["hotspots"] if h["site_id"] == "S11")
        self.assertEqual(s11_2015["rank"], 2)
        self.assertEqual(s11_2015["crashes"], 3)
        self.assertEqual(s11_2015["landcover"]["imagery_year"], 2015)
        self.assertEqual(s11_2015["landcover"]["shares"]["bare_land"], 91.14)
        s11_2019 = next(h for h in m["year_views"]["2019"]["hotspots"] if h["site_id"] == "S11")
        self.assertEqual(s11_2019["landcover"]["imagery_year"], 2019)
        self.assertEqual(s11_2019["landcover"]["shares"]["tree"], 42.44)
        # C10 (S11's control) appears in every S11 year but keeps latest-matched 2019 imagery.
        c10_years = [y for y in range(2015, 2027)
                     if any(c["site_id"] == "C10" for c in m["year_views"][str(y)]["controls"])]
        self.assertEqual(c10_years, [2015, 2017, 2018, 2019, 2022, 2024, 2025])
        c10_2015 = next(c for c in m["year_views"]["2015"]["controls"] if c["site_id"] == "C10")
        self.assertEqual(c10_2015["matched_site_id"], "S11")
        self.assertEqual(c10_2015["landcover"]["imagery_year"], 2019)
        self.assertFalse(c10_2015["landcover"]["year_specific"])
        self.assertEqual(c10_2015["landcover"]["segmentation_source"], "control_singleton_latest_matched")
        self.assertIn("NOT segmented for this specific year", c10_2015["landcover_note"])
        # S06 is unmatched: ranked in 2015/2016/2025, listed but never paired.
        for y in (2015, 2016, 2025):
            v = m["year_views"][str(y)]
            self.assertIn("S06", v["unmatched_site_ids"])
            self.assertNotIn("S06", v["matched_site_ids"])
            self.assertNotIn("S06", [h["site_id"] for h in v["hotspots"]])
            self.assertTrue(any("S06" in n for n in v["notes"]))
        # Map-only year filtering: district Dhaka leaves S01 (2017) as an active pair.
        pd = RA.payload_hotspot_controls(self.bundle, district="Dhaka")
        vd = pd["map"]["year_views"]
        self.assertEqual(vd["2017"]["active_pair_ids"], ["P01"])
        self.assertEqual(vd["2017"]["ranked_site_ids"], ["S01"])
        self.assertEqual(vd["2017"]["unmatched_site_ids"], [])
        self.assertEqual(len(vd["2017"]["filtered_out_site_ids"]), 6)
        self.assertEqual(vd["2015"]["active_pair_count"], 0)
        self.assertEqual(vd["2015"]["ranked_site_ids"], [])
        self.assertEqual(len(vd["2015"]["filtered_out_site_ids"]), 5)
        for y in range(2015, 2027):
            self.assertEqual(vd[str(y)]["state"], "built")

    # ------------------------------------------------------------- Feature 3
    def test_year_imagery_catalog_uses_each_builds_wayback_tiles(self):
        expected = {
            2015: ("28163", "2015-12-16"), 2016: ("18966", "2016-12-20"),
            2017: ("25521", "2017-11-16"), 2018: ("23448", "2018-12-14"),
            2019: ("4756", "2019-12-12"), 2020: ("29260", "2020-12-16"),
            2021: ("26120", "2021-12-21"), 2022: ("45134", "2022-12-14"),
            2023: ("56102", "2023-12-07"), 2024: ("16453", "2024-12-12"),
            2025: ("13192", "2025-12-18"), 2026: ("12718", "2026-12-17"),
        }
        cat = RA.year_imagery_catalog(self.bundle)
        self.assertEqual(sorted(cat), sorted(["all"] + [str(y) for y in range(2015, 2027)]))
        self.assertEqual(cat["all"]["kind"], "current")
        self.assertEqual(cat["all"]["status"], "all_built_years")
        self.assertEqual(cat["all"]["tile_url"], RA.CURRENT_IMAGERY_TILE_URL)
        self.assertFalse(cat["all"]["is_year_specific"])
        self.assertIn("current esri imagery", cat["all"]["label"].lower())
        for y, (release, date) in expected.items():
            im = cat[str(y)]
            self.assertEqual(im["kind"], "historical")
            self.assertEqual(im["status"], "ok")
            self.assertEqual(im["release"], release)
            self.assertEqual(im["date"], date)
            self.assertEqual(im["year"], y)
            self.assertTrue(im["available"])
            self.assertTrue(im["is_year_specific"])
            self.assertEqual(
                im["tile_url"],
                "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/"
                + release + "/{z}/{y}/{x}",
            )
            self.assertEqual(im["max_zoom"], 17)
            self.assertIn(str(y) + " imagery", im["label"])
            self.assertIn(date, im["label"])
        # Every built dataset exposes compact imagery metadata copied from its build.json.
        ds_meta = {d["id"].split("-")[0]: d.get("imagery") or {} for d in self.bundle["datasets"]}
        for y, (release, date) in expected.items():
            self.assertEqual(ds_meta[str(y)].get("release"), release)
            self.assertEqual(ds_meta[str(y)].get("date"), date)
            self.assertEqual(ds_meta[str(y)].get("kind"), "historical")
        # A built year with no recorded imagery metadata falls back to current imagery explicitly.
        b = dict(self.bundle)
        b["datasets"] = [dict(d, imagery={}) if d["id"].startswith("2016-") else d
                         for d in self.bundle["datasets"]]
        fb = RA.year_imagery_catalog(b)["2016"]
        self.assertEqual((fb["kind"], fb["status"], fb["tile_url"]),
                         ("current", "current_fallback", RA.CURRENT_IMAGERY_TILE_URL))

    def test_research_map_payloads_carry_year_specific_imagery(self):
        cat = RA.year_imagery_catalog(self.bundle)
        f2 = RA.payload_hotspot_controls(self.bundle)
        f2m = f2["map"]
        self.assertEqual(f2m["year_imagery"], cat)
        self.assertEqual(f2m["default_imagery"], cat["all"])
        for y in range(2015, 2027):
            self.assertEqual(f2m["year_views"][str(y)]["imagery"], cat[str(y)])
        for y in range(2015, 2027):
            self.assertEqual(f2m["year_views"][str(y)]["imagery"]["kind"], "historical")
            self.assertEqual(f2m["year_views"][str(y)]["imagery"]["status"], "ok")
            notes = " ".join(f2m["year_views"][str(y)]["notes"])
            self.assertIn("Base map for " + str(y), notes)
            self.assertIn(cat[str(y)]["release"], notes)
        self.assertTrue(any("Base-map imagery follows the map year" in n for n in f2["notes"]))
        # F2 controls-unavailable fallback still exposes the imagery catalog and per-year views.
        b = dict(self.bundle)
        b["controls"] = {"status": "unavailable", "reason": "No control-site file found."}
        pf = RA.payload_hotspot_controls(b)
        self.assertEqual(pf["map"]["year_imagery"], cat)
        self.assertEqual(pf["map"]["default_imagery"], cat["all"])
        self.assertEqual(pf["map"]["year_views"]["2015"]["imagery"]["release"], "28163")
        self.assertEqual(pf["map"]["year_views"]["2023"]["imagery"]["release"], "56102")
        self.assertEqual(pf["map"]["year_views"]["2023"]["imagery"]["status"], "ok")
        # F3: default focus year 2026 -> 2026 Wayback; changing focus year changes descriptor.
        f3 = RA.payload_hotspot_trends(self.bundle)
        self.assertEqual(f3["map"]["imagery"], cat["2026"])
        self.assertEqual(f3["map"]["imagery"]["release"], "12718")
        self.assertEqual(f3["map"]["default_imagery"], cat["all"])
        self.assertEqual(f3["map"]["year_imagery"], cat)
        f3_2015 = RA.payload_hotspot_trends(self.bundle, year=2015)
        self.assertEqual(f3_2015["map"]["imagery"]["release"], "28163")
        self.assertEqual(f3_2015["map"]["imagery"]["year"], 2015)
        f3_2023 = RA.payload_hotspot_trends(self.bundle, year=2023)
        self.assertEqual(f3_2023["map"]["imagery"]["release"], "56102")
        self.assertEqual(f3_2023["map"]["imagery"]["date"], "2023-12-07")
        self.assertEqual(f3_2023["map"]["imagery"]["kind"], "historical")
        self.assertEqual(f3_2023["map"]["imagery"]["year"], 2023)
        self.assertTrue(any("Base-map imagery follows the selected focus year" in n for n in f3["notes"]))
        # F4: all years -> current; 2018 -> 2018 Wayback; 2023 -> 2023 Wayback.
        f4 = RA.payload_infrastructure(self.bundle)
        self.assertEqual(f4["map"]["imagery"], cat["all"])
        self.assertEqual(f4["map"]["default_imagery"], cat["all"])
        self.assertEqual(f4["map"]["year_imagery"], cat)
        f4_2018 = RA.payload_infrastructure(self.bundle, year=2018)
        self.assertEqual(f4_2018["map"]["imagery"], cat["2018"])
        self.assertEqual(f4_2018["map"]["imagery"]["release"], "23448")
        f4_2023 = RA.payload_infrastructure(self.bundle, year=2023)
        self.assertEqual(f4_2023["map"]["imagery"]["release"], "56102")
        self.assertEqual(f4_2023["map"]["imagery"]["kind"], "historical")
        self.assertTrue(any("Base-map imagery follows the selected map year" in x for x in f4["limitations"]))
        # The 12 OSM infrastructure layer keys are identical across all years;
        # every year 2015–2026 uses its own snapshot (2026 = base), so totals
        # follow that year's snapshot file rather than a shared 2026 fallback.
        for other in (f3_2015, f3_2023, f4_2018, f4_2023):
            self.assertEqual([l["key"] for l in other["map"]["infra_layers"]],
                             [l["key"] for l in f2m["infra_layers"]])
        self.assertEqual(f3_2015["map"]["all_infra_mapped_total"], 537)   # 2015 snapshot
        self.assertEqual(f3_2023["map"]["all_infra_mapped_total"], _snapshot_mapped_total(2023))
        self.assertEqual(f4_2018["map"]["all_infra_mapped_total"], 1294)   # 2018 snapshot
        self.assertEqual(f4_2023["map"]["all_infra_mapped_total"], _snapshot_mapped_total(2023))
        for payload, y in ((f3_2015, 2015), (f3_2023, 2023), (f4_2018, 2018), (f4_2023, 2023)):
            snap = payload["map"]["infra_snapshot"]
            self.assertEqual(snap["snapshot_kind"], "year_specific")
            self.assertEqual(snap["snapshot_year"], y)
            self.assertEqual(snap["snapshot_file"], f"infrastructure_osm_{y}.json")
            self.assertTrue(snap["is_year_specific"])
            self.assertIsNone(snap["snapshot_fallback_reason"])
            self.assertIn(f"OSM {y} snapshot", snap["snapshot_label"])
            self.assertEqual(sum(len(l["features"]) for l in payload["map"]["infra_layers"]),
                             payload["map"]["all_infra_mapped_total"])
        # Infrastructure-unavailable fallback still carries imagery descriptors.
        bu = dict(self.bundle)
        bu["infra"] = {"status": "unavailable", "reason": "Infrastructure snapshot unavailable."}
        f4u = RA.payload_infrastructure(bu, year=2016)
        self.assertEqual(f4u["map"]["imagery"], cat["2016"])
        self.assertEqual(f4u["map"]["default_imagery"], cat["all"])
        self.assertEqual(f4u["map"]["year_imagery"], cat)

    def test_infrastructure_snapshot_loader_year_specific_and_fallback(self):
        # Every year 2015–2025 has its own snapshot file; 2026 is the base snapshot.
        for y in range(2015, 2026):
            d = RA.load_infrastructure(None, year=y)
            self.assertEqual(d["status"], "ok")
            self.assertEqual(d["snapshot_kind"], "year_specific")
            self.assertEqual(d["snapshot_year"], y)
            self.assertEqual(d["snapshot_file"], f"infrastructure_osm_{y}.json")
            self.assertTrue(d["is_year_specific"])
            self.assertIsNone(d["snapshot_fallback_reason"])
            if y < 2020:
                self.assertEqual(d["snapshot_label"], f"OSM {y} snapshot · Geofabrik extract {y + 1}-01-01")
            else:
                self.assertEqual(d["snapshot_label"], f"OSM {y} snapshot · OSM data {y + 1}-01-01")
            raw = json.loads(_snapshot_path(y).read_text(encoding="utf-8"))
            self.assertEqual(d["feature_count"], raw["counts_total"])
            self.assertEqual(d["feature_count"], len(raw["features"]))
            self.assertEqual(sum(int((d.get("counts_by_type") or {}).get(k) or 0) for k in RA.INFRA_KEYS),
                             _snapshot_mapped_total(y))
        d26 = RA.load_infrastructure(None, year=2026)
        self.assertEqual((d26["snapshot_kind"], d26["snapshot_year"], d26["snapshot_file"]),
                         ("year_specific", 2026, "infrastructure_osm.json"))
        self.assertEqual(d26["snapshot_label"], "OSM 2026 snapshot · OSM data 2026-12-16")
        # No year / all -> current base snapshot.
        for req in (None, "", "all"):
            dc = RA.load_infrastructure(None, year=req)
            self.assertEqual((dc["snapshot_kind"], dc["snapshot_year"], dc["snapshot_file"]),
                             ("current", 2026, "infrastructure_osm.json"))
            self.assertFalse(dc["is_year_specific"])
            self.assertEqual(dc["snapshot_label"], "Current OSM snapshot (2026) · OSM data 2026-12-16")
        # A year without its own file falls back explicitly to the base 2026 snapshot.
        with tempfile.TemporaryDirectory() as tmp:
            research = Path(tmp) / "research"
            research.mkdir(parents=True)
            shutil.copy2(ROOT / "data" / "research" / "infrastructure_osm.json",
                         research / "infrastructure_osm.json")
            fb = RA.load_infrastructure(tmp, year=2023)
            self.assertEqual(fb["snapshot_kind"], "fallback")
            self.assertEqual(fb["snapshot_year"], 2026)
            self.assertEqual(fb["requested_year"], 2023)
            self.assertEqual(fb["snapshot_file"], "infrastructure_osm.json")
            self.assertFalse(fb["is_year_specific"])
            self.assertIn("No dated OSM snapshot file was found for 2023", fb["snapshot_fallback_reason"])
            self.assertEqual(fb["snapshot_label"], "Current OSM snapshot (2026) · OSM data 2026-12-16")
            note = RA._infra_snapshot_note(fb)
            self.assertIn("explicit fallback", note.lower())
            self.assertIn("2023", note)
            # Payloads built from a bundle whose 2023 entry is that fallback
            # label the fallback explicitly and reuse the base layers.
            b = dict(self.bundle)
            by_year = dict(b.get("infra_by_year") or {})
            by_year["2023"] = fb
            b["infra_by_year"] = by_year
            f4fb = RA.payload_infrastructure(b, year=2023)
            self.assertEqual(f4fb["map"]["infra_snapshot"]["snapshot_kind"], "fallback")
            self.assertEqual(f4fb["map"]["infra_snapshot"]["snapshot_fallback_reason"],
                             fb["snapshot_fallback_reason"])
            self.assertEqual(f4fb["map"]["all_infra_mapped_total"], 2531)
            self.assertTrue(any("explicit fallback" in x.lower() for x in f4fb["limitations"]))
            f3fb = RA.payload_hotspot_trends(b, year=2023)
            self.assertEqual(f3fb["map"]["infra_snapshot"]["snapshot_kind"], "fallback")
            self.assertEqual(f3fb["map"]["all_infra_mapped_total"], 2531)
            f2fb = RA.payload_hotspot_controls(b)
            v23 = f2fb["map"]["year_views"]["2023"]
            self.assertEqual(v23["infra_snapshot"]["snapshot_kind"], "fallback")
            self.assertEqual(v23["all_infra_mapped_total"], 2531)
            self.assertEqual(len(v23["infra_layers"]), 12)
            self.assertTrue(any("explicit fallback" in n.lower() for n in v23["notes"]))

    def test_dataset_imagery_descriptor_matches_each_build_and_falls_back(self):
        expected = {
            2015: ("28163", "2015-12-16"), 2016: ("18966", "2016-12-20"),
            2017: ("25521", "2017-11-16"), 2018: ("23448", "2018-12-14"),
            2019: ("4756", "2019-12-12"), 2020: ("29260", "2020-12-16"),
            2021: ("26120", "2021-12-21"), 2022: ("45134", "2022-12-14"),
            2023: ("56102", "2023-12-07"), 2024: ("16453", "2024-12-12"),
            2025: ("13192", "2025-12-18"), 2026: ("12718", "2026-12-17"),
        }
        for y, (release, date) in expected.items():
            ds = next(d for d in self.bundle["datasets"] if d["id"].startswith(f"{y}-"))
            im = RA.dataset_imagery_descriptor(ds)
            self.assertEqual(im["kind"], "historical")
            self.assertEqual(im["status"], "ok")
            self.assertEqual(im["year"], y)
            self.assertEqual(im["release"], release)
            self.assertEqual(im["date"], date)
            self.assertTrue(im["is_year_specific"])
            self.assertEqual(
                im["tile_url"],
                "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/"
                + release + "/{z}/{y}/{x}",
            )
        ds = next(d for d in self.bundle["datasets"] if d["id"].startswith("2016-"))
        # Uses build.json imagery when the top-level copy is absent.
        from_build = {
            "id": ds["id"], "label": ds["label"],
            "year_start": ds.get("year_start"), "year_end": ds.get("year_end"),
            "imagery": {}, "build": {"imagery": ds["imagery"]},
        }
        self.assertEqual(RA.dataset_imagery_descriptor(from_build)["release"], "18966")
        # Build with no recorded imagery metadata falls back to current explicitly.
        no_meta = {
            "id": ds["id"], "label": ds["label"],
            "year_start": ds.get("year_start"), "year_end": ds.get("year_end"),
            "imagery": {}, "build": {},
        }
        fb = RA.dataset_imagery_descriptor(no_meta)
        self.assertEqual(fb["kind"], "current")
        self.assertEqual(fb["status"], "current_fallback")
        self.assertFalse(fb["is_year_specific"])
        self.assertIsNone(fb["release"])
        self.assertEqual(fb["tile_url"], RA.CURRENT_IMAGERY_TILE_URL)

    def test_feature3_sites_status_and_rankings(self):
        p = RA.payload_hotspot_trends(self.bundle)
        h = p["headline"]
        self.assertEqual(h["sites_total"], 34)
        self.assertEqual(h["sites_in_view"], 34)
        self.assertEqual(h["focus_year"], 2026)
        self.assertTrue(h["focus_year_available"])
        self.assertEqual(h["hotspots_in_focus_year"], 7)
        self.assertEqual(h["status_counts_all"],
                         {"persistent": 1, "declining": 0, "emerging": 6, "disappeared": 27, "no_data": 0})
        self.assertEqual(h["status_counts_filtered"], h["status_counts_all"])
        self.assertEqual(h["new_site_ids"], ["S07", "S10", "S16", "S21", "S27", "S29"])
        self.assertEqual(h["dropped_site_ids"], ["S02", "S06", "S11", "S19", "S33", "S34"])
        self.assertEqual(h["prev_year"], 2025)
        self.assertEqual(h["latest_year"], 2026)
        # 206 tracked-area crashes of 346 trusted geocoded N1 crashes in 2026
        self.assertAlmostEqual(h["area_share_of_n1_focus_pct"], 59.5, places=1)
        self.assertIn("trusted geocoded", h["area_share_basis"].lower())
        self.assertEqual(h["focus_year_geocoded_crashes"], 346)
        self.assertEqual(h["tracked_in_view_focus"], {"year": 2026, "crashes": 206, "deaths": 304, "injuries": 542})
        self.assertEqual(h["area_radius_km"], 1.0)
        self.assertEqual(h["match_km"], 1.0)
        # 12 yearly rankings, all built (2015 has 5 hotspots, every other year 7)
        yr = p["yearly_rankings"]
        self.assertEqual([r["year"] for r in yr], list(range(2015, 2027)))
        self.assertEqual([r["available"] for r in yr], [True] * 12)
        self.assertEqual([r["count"] for r in yr], [5] + [7] * 11)
        self.assertEqual([r["n1_crashes"] for r in yr],
                         [25, 104, 95, 100, 99, 57, 92, 122, 150, 194, 286, 353])
        self.assertEqual([r["tracked"]["crashes"] for r in yr],
                         [17, 56, 60, 64, 66, 43, 41, 72, 83, 104, 146, 206])
        for r in yr:
            self.assertEqual(len(r["hotspots"]), r["count"])
            self.assertEqual([x["rank"] for x in r["hotspots"]], list(range(1, r["count"] + 1)))
            for x in r["hotspots"]:
                self.assertIn("area_crashes", x)
                self.assertIn("site_id", x)
        # Focus year
        fy = p["focus_year"]
        self.assertEqual(fy["year"], 2026)
        self.assertEqual(fy["count"], 7)
        self.assertEqual(len(fy["hotspots"]), 7)
        self.assertEqual(fy["n1_crashes"], 353)
        self.assertEqual(fy["n1_spatial_crashes"], 346)
        self.assertEqual(fy["n1_untrusted"], 7)
        self.assertEqual(fy["n1_deaths"], 477)
        self.assertEqual(fy["n1_injuries"], 821)
        self.assertEqual(fy["tracked"]["crashes"], 206)
        self.assertEqual(fy["tracked"]["deaths"], 304)
        self.assertEqual(fy["tracked"]["injuries"], 542)
        self.assertEqual(fy["tracked"]["n1_crashes"], fy["n1_spatial_crashes"])
        self.assertEqual(fy["tracked_in_view"], {"year": 2026, "crashes": 206, "deaths": 304, "injuries": 542})
        self.assertEqual(fy["area_share_of_n1_pct"], h["area_share_of_n1_focus_pct"])
        # Share equals filtered tracked / geocoded crashes (not tracked / all crashes)
        self.assertAlmostEqual(h["area_share_of_n1_focus_pct"],
                               round(100.0 * fy["tracked_in_view"]["crashes"] / fy["n1_spatial_crashes"], 1), places=1)
        # Sites and yearly matrix: every site has a row for every built year
        sites = p["sites"]
        self.assertEqual(len(sites), 34)
        for s in sites:
            self.assertEqual(len(s["yearly"]), 12)
            self.assertEqual([y["year"] for y in s["yearly"]], list(range(2015, 2027)))
            self.assertEqual(sorted(s["yearly"][i]["year"] for i in range(12)), list(range(2015, 2027)))
            self.assertTrue(all(y["available"] for y in s["yearly"]), s["id"])
            self.assertTrue(all(y["area_crashes"] is not None for y in s["yearly"]), s["id"])
            avail_2026 = [y for y in s["yearly"] if y["year"] == 2026][0]
            self.assertTrue(avail_2026["available"])
            self.assertIsNotNone(avail_2026["area_crashes"])
            self.assertEqual(set(s["profile"]["infra"].keys()), {"250", "500", "1000"})
            self.assertEqual(s["status"], RA.compute_site_status(s, 2026, self.bundle["available_years"]))
            self.assertIn("status_note", s)
            if s["status"] == "disappeared":
                self.assertIn("not proof of safety", s["status_note"].lower())
                # Area counts for the latest available year are still reported.
                self.assertIsNotNone(s["area_latest_crashes"])
                self.assertEqual(s["area_latest_year"], 2026)
        # n1_by_year covers all 12 years
        n1 = p["n1_by_year"]
        self.assertEqual(len(n1), 12)
        self.assertEqual([r["year"] for r in n1], list(range(2015, 2027)))
        self.assertEqual([r["crashes"] for r in n1],
                         [25, 104, 95, 100, 99, 57, 92, 122, 150, 194, 286, 353])
        self.assertTrue(all(r["available"] for r in n1))
        self.assertEqual(n1[11]["crashes"], 353)
        # Tracked trend
        tt = p["tracked_trend"]
        self.assertEqual(tt["labels"], [str(y) for y in range(2015, 2027)])
        self.assertEqual([b["crashes"] for b in tt["by_year"]],
                         [17, 56, 60, 64, 66, 43, 41, 72, 83, 104, 146, 206])
        self.assertTrue(all(b["crashes"] is not None for b in tt["by_year"]))
        # Status definitions exposed for the UI
        self.assertEqual([d["key"] for d in p["status_definitions"]],
                         ["persistent", "declining", "emerging", "disappeared", "no_data"])
        # UI helper options (category definitions, infra types) are present in payload
        self.assertEqual(len(p["options"]["categories"]), 8)
        self.assertEqual(len(p["options"]["infra_types"]), 12)

    def test_feature3_filters_and_built_year_select(self):
        p = RA.payload_hotspot_trends(self.bundle, year=2019, only="hotspots")
        self.assertEqual(p["headline"]["sites_in_view"], 7)
        self.assertEqual(sorted(s["id"] for s in p["sites"]),
                         ["S10", "S11", "S14", "S15", "S16", "S17", "S18"])
        pe = RA.payload_hotspot_trends(self.bundle, status="emerging")
        self.assertEqual(pe["headline"]["sites_in_view"], 6)
        self.assertEqual(sorted(s["id"] for s in pe["sites"]),
                         ["S07", "S10", "S16", "S21", "S27", "S29"])
        self.assertTrue(all(s["status"] == "emerging" for s in pe["sites"]))
        self.assertEqual(pe["headline"]["status_counts_filtered"]["emerging"], 6)
        self.assertEqual(pe["headline"]["status_counts_filtered"]["disappeared"], 0)
        pd = RA.payload_hotspot_trends(self.bundle, district="Dhaka")
        self.assertTrue(all(s["district"] == "Dhaka" for s in pd["sites"]))
        self.assertEqual(pd["headline"]["sites_in_view"], 2)
        self.assertEqual(sorted(s["id"] for s in pd["sites"]), ["S01", "S23"])
        # Filtered tracked-area counts and share use only the sites in view; the
        # exported focus ranking and its all-sites tracked block stay unfiltered.
        self.assertEqual(pd["focus_year"]["tracked"]["crashes"], 206)
        self.assertEqual(pd["focus_year"]["tracked_in_view"], {"year": 2026, "crashes": 24, "deaths": 30, "injuries": 4})
        self.assertEqual(pd["headline"]["tracked_in_view_focus"]["crashes"], 24)
        self.assertAlmostEqual(pd["headline"]["area_share_of_n1_focus_pct"], 6.9, places=1)
        self.assertEqual(pd["tracked_trend"]["by_year"][4]["crashes"], 7)
        po = RA.payload_hotspot_trends(self.bundle, only="hotspots")
        self.assertEqual(po["focus_year"]["tracked_in_view"]["crashes"], 72)
        self.assertAlmostEqual(po["headline"]["area_share_of_n1_focus_pct"], 20.8, places=1)
        # A 2023 focus year is built and selects that year's ranking, crashes and trend.
        pm = RA.payload_hotspot_trends(self.bundle, year=2023)
        self.assertEqual(pm["filters"]["year"], 2023)
        self.assertTrue(pm["filters"]["focus_year_available"])
        self.assertTrue(pm["focus_year"]["available"])
        self.assertEqual(pm["focus_year"]["count"], 7)
        self.assertEqual(len(pm["focus_year"]["hotspots"]), 7)
        self.assertEqual(pm["focus_year"]["year"], 2023)
        self.assertEqual(pm["focus_year"]["n1_crashes"], 150)
        self.assertEqual(pm["focus_year"]["n1_spatial_crashes"], 144)
        self.assertEqual(pm["focus_year"]["n1_untrusted"], 6)
        self.assertEqual(pm["focus_year"]["tracked_in_view"], {"year": 2023, "crashes": 83, "deaths": 113, "injuries": 183})
        self.assertEqual(pm["focus_year"]["tracked"],
                         {"crashes": 83, "deaths": 113, "injuries": 183, "n1_crashes": 144})
        self.assertEqual(pm["headline"]["tracked_in_view_focus"], {"year": 2023, "crashes": 83, "deaths": 113, "injuries": 183})
        self.assertAlmostEqual(pm["headline"]["area_share_of_n1_focus_pct"], 57.6, places=1)
        self.assertEqual(pm["headline"]["focus_year_geocoded_crashes"], 144)
        self.assertEqual(pm["headline"]["status_counts_filtered"],
                         {"persistent": 1, "declining": 0, "emerging": 6, "disappeared": 27, "no_data": 0})
        self.assertEqual(pm["headline"]["new_site_ids"], ["S03", "S19", "S23", "S25", "S30"])
        self.assertEqual(pm["headline"]["dropped_site_ids"], ["S07", "S08", "S11", "S17", "S32"])
        self.assertEqual(pm["headline"]["prev_year"], 2022)
        self.assertEqual(len(pm["tracked_trend"]["labels"]), 12)
        self.assertEqual([b["crashes"] for b in pm["tracked_trend"]["by_year"]],
                         [17, 56, 60, 64, 66, 43, 41, 72, 83, 104, 146, 206])
        row_2023 = [r for r in pm["yearly_rankings"] if r["year"] == 2023][0]
        self.assertTrue(row_2023["available"])
        self.assertEqual(len(row_2023["hotspots"]), 7)
        self.assertEqual(row_2023["n1_crashes"], 150)
        self.assertEqual(row_2023["tracked"]["crashes"], 83)
        # All-year (ok) selection and invalid fallbacks
        pa = RA.payload_hotspot_trends(self.bundle, year="all", status="bogus", only="bogus",
                                       district="", section="bogus")
        self.assertEqual(pa["filters"]["year"], 2026)
        self.assertEqual(pa["filters"]["status"], "all")
        self.assertEqual(pa["filters"]["only"], "all")
        self.assertEqual(pa["filters"]["district"], "all")
        self.assertEqual(pa["filters"]["section"], "all")

    # ------------------------------------------------------------- Feature 4
    def test_feature4_infrastructure_spatial_association(self):
        p = RA.payload_infrastructure(self.bundle)
        self.assertTrue(p["available"])
        h = p["headline"]
        self.assertEqual(h["crashes_in_view"], 1677)
        self.assertEqual(h["spatial_crashes_used"], 1627)
        self.assertEqual(h["excluded_untrusted"], 50)
        self.assertEqual(h["excluded_invalid_coordinates"], 0)
        self.assertEqual(h["selected_infra"], "market")
        self.assertEqual(h["selected_threshold_m"], 500)
        self.assertEqual(h["near_crashes"], 932)
        self.assertAlmostEqual(h["near_share_pct"], 57.3, places=1)
        self.assertEqual(h["near_deaths"], 1512)
        self.assertEqual(h["near_injuries"], 2233)
        self.assertEqual(h["selected_infra_mapped_count"], 360)
        self.assertTrue(h["selected_infra_low_coverage"])
        self.assertFalse(h["selected_year_missing"])
        # 12 infrastructure types, all four thresholds on each row
        tbl = p["infra_table"]
        self.assertEqual([r["key"] for r in tbl], RA.INFRA_KEYS)
        self.assertEqual(len(tbl), 12)
        for r in tbl:
            self.assertEqual(set(r["near"].keys()), {"100", "250", "500", "1000"})
            self.assertEqual(r["mapped_count"], sum(1 for f in self.infra["features_by_type"].get(r["key"], [])))
            for t in ("100", "250", "500", "1000"):
                nb = r["near"][t]
                self.assertGreaterEqual(nb["crashes"], 0)
                self.assertLessEqual(nb["crashes"], 1627)
                self.assertEqual(sum(nb["categories"].values()), nb["crashes"])
                self.assertGreaterEqual(nb["fatal_crashes"], 0)
                self.assertLessEqual(nb["fatal_crashes"], nb["crashes"])
            # Monotone in distance threshold
            counts = [r["near"][t]["crashes"] for t in ("100", "250", "500", "1000")]
            self.assertEqual(counts, sorted(counts))
            self.assertTrue(r["coverage_note"])
            self.assertEqual(r["low_coverage"], r["key"] in RA.LOW_COVERAGE_TYPES)
        by_key = {r["key"]: r for r in tbl}
        self.assertEqual(by_key["market"]["near"]["500"]["crashes"], 932)
        self.assertEqual(by_key["bus_stop"]["near"]["500"]["crashes"], 832)
        self.assertEqual(by_key["school"]["near"]["500"]["crashes"], 891)
        self.assertEqual(by_key["foot_overbridge"]["near"]["500"]["crashes"], 447)
        self.assertEqual(by_key["uturn"]["mapped_count"], 14)
        self.assertEqual(by_key["uturn"]["raw_mapped_count"], 24)
        self.assertEqual(by_key["uturn"]["near"]["500"]["crashes"], 135)
        self.assertEqual(by_key["uturn"]["near"]["1000"]["crashes"], 199)
        # Medians (km) for key infrastructure types
        self.assertAlmostEqual(by_key["bus_stop"]["nearest_km"]["median"], 0.477, places=3)
        self.assertAlmostEqual(by_key["market"]["nearest_km"]["median"], 0.415, places=3)
        self.assertAlmostEqual(by_key["school"]["nearest_km"]["median"], 0.414, places=3)
        self.assertAlmostEqual(by_key["fuel_station"]["nearest_km"]["median"], 0.396, places=3)
        self.assertAlmostEqual(by_key["bridge"]["nearest_km"]["median"], 0.713, places=3)
        self.assertAlmostEqual(by_key["foot_overbridge"]["nearest_km"]["median"], 1.533, places=3)
        self.assertAlmostEqual(by_key["uturn"]["nearest_km"]["median"], 10.337, places=3)
        self.assertAlmostEqual(by_key["railway_crossing"]["nearest_km"]["median"], 47.623, places=3)
        self.assertAlmostEqual(by_key["railway_crossing"]["nearest_km"]["mean"], 42.444, places=3)
        self.assertEqual(by_key["railway_crossing"]["near"]["100"]["crashes"], 0)
        self.assertEqual(by_key["railway_crossing"]["near"]["250"]["crashes"], 0)
        self.assertEqual(by_key["railway_crossing"]["near"]["500"]["crashes"], 5)
        self.assertEqual(by_key["railway_crossing"]["near"]["500"]["deaths"], 13)
        self.assertEqual(by_key["railway_crossing"]["near"]["500"]["injuries"], 10)
        self.assertEqual(by_key["railway_crossing"]["near"]["500"]["fatal_crashes"], 5)
        self.assertEqual(by_key["railway_crossing"]["near"]["500"]["in_hotspot"], 1)
        self.assertEqual(by_key["railway_crossing"]["near"]["1000"]["crashes"], 20)
        self.assertEqual(by_key["railway_crossing"]["near"]["1000"]["deaths"], 62)
        self.assertEqual(by_key["railway_crossing"]["near"]["1000"]["injuries"], 51)
        # Physical (deduplicated) counts are used; raw OSM element counts are preserved.
        self.assertEqual(by_key["market"]["mapped_count"], 360)
        self.assertEqual(by_key["market"]["raw_mapped_count"], 385)
        self.assertEqual(by_key["market"]["dedupe_removed"], 25)
        self.assertEqual(by_key["school"]["mapped_count"], 876)
        self.assertEqual(by_key["school"]["raw_mapped_count"], 968)
        self.assertEqual(by_key["bus_stop"]["mapped_count"], 409)
        self.assertEqual(by_key["fuel_station"]["mapped_count"], 346)
        self.assertEqual(by_key["railway_crossing"]["mapped_count"], 3)
        self.assertEqual(by_key["railway_crossing"]["raw_mapped_count"], 756)
        # Selected comparison for the default view
        sel = p["selected"]
        self.assertEqual(sel["infra"], "market")
        self.assertEqual(sel["threshold_m"], 500)
        self.assertEqual(sel["near_crashes"], 932)
        self.assertTrue(sel["low_coverage"])
        self.assertIn("spatial association", sel["mix_test_note"].lower())
        mt = sel["mix_test"]
        self.assertTrue(mt["valid"])
        self.assertAlmostEqual(mt["chi2"], 14.96, places=2)
        self.assertAlmostEqual(mt["p"], 0.03649, places=4)
        self.assertEqual(mt["dof"], 7)
        # Crash-level summary tables agree with the trusted spatial total
        all_cat = [r for r in p["by_category"] if r["key"] == "all"][0]
        self.assertEqual(all_cat["all_crashes"], 1627)
        self.assertEqual(sum(r["all_crashes"] for r in p["by_category"] if r["key"] != "all"), 1627)
        self.assertEqual(sum(r["crashes"] for r in p["by_district"]), 1627)
        self.assertEqual(sum(r["crashes"] for r in p["by_hotspot"]), 1627)
        self.assertAlmostEqual(all_cat["near_share_pct"], 57.3, places=1)
        # Trend across 2015–2026 ignores the year filter; all 12 years are built
        tr = p["trend"]
        self.assertEqual(tr["years"], list(range(2015, 2027)))
        self.assertEqual(tr["labels"], [str(y) for y in range(2015, 2027)])
        self.assertEqual(tr["available"], [True] * 12)
        self.assertEqual(len(tr["thresholds"]), 4)
        for t in ("100", "250", "500", "1000"):
            block = tr["thresholds"][t]
            self.assertEqual(len(block["near"]), 12)
            self.assertEqual(len(block["total"]), 12)
            self.assertEqual(len(block["near_deaths"]), 12)
            self.assertEqual(len(block["near_injuries"]), 12)
            self.assertTrue(all(v is not None for v in block["near"]))
            self.assertTrue(all(v is not None for v in block["total"]))
            self.assertEqual(block["total"], [25, 104, 95, 97, 98, 57, 72, 110, 144, 193, 286, 346])
            self.assertTrue(all(a <= b for a, b in zip(block["near"], block["total"])))
            self.assertLessEqual(block["near"][11], block["total"][11])
        self.assertEqual(tr["thresholds"]["100"]["near"], [9, 22, 9, 18, 20, 9, 12, 16, 29, 42, 54, 84])
        self.assertEqual(tr["thresholds"]["250"]["near"], [15, 43, 36, 32, 49, 20, 19, 31, 50, 72, 102, 140])
        self.assertEqual(tr["thresholds"]["500"]["near"], [16, 57, 59, 54, 67, 29, 38, 59, 77, 110, 160, 206])
        self.assertEqual(tr["thresholds"]["1000"]["near"], [18, 67, 72, 70, 76, 42, 48, 73, 110, 133, 199, 261])
        self.assertEqual(tr["thresholds"]["500"]["near"][11], 206)
        self.assertEqual(tr["thresholds"]["500"]["near_deaths"], [41, 105, 105, 105, 160, 41, 70, 103, 105, 162, 230, 285])
        self.assertEqual(tr["thresholds"]["500"]["near_injuries"], [48, 105, 214, 191, 210, 38, 79, 159, 180, 232, 340, 437])
        pr = RA.payload_infrastructure(self.bundle, infra="railway_crossing", threshold=500)
        self.assertEqual(pr["trend"]["thresholds"]["500"]["near"],
                         [0, 2, 1, 0, 0, 0, 1, 0, 0, 0, 0, 1])
        self.assertEqual(pr["trend"]["thresholds"]["500"]["near_deaths"],
                         [0, 7, 3, 0, 0, 0, 2, 0, 0, 0, 0, 1])
        self.assertEqual(pr["trend"]["thresholds"]["500"]["near_injuries"],
                         [0, 0, 0, 0, 0, 0, 10, 0, 0, 0, 0, 0])
        self.assertEqual(pr["trend"]["thresholds"]["100"]["near"], [0] * 12)
        self.assertEqual([(d["district"], d["crashes"], d["near_crashes"]) for d in pr["by_district"]],
                         [("Cumilla", 542, 3), ("Chattogram", 455, 2),
                          ("Narayanganj", 191, 0), ("Feni", 159, 0),
                          ("Dhaka", 143, 0), ("Munshiganj", 137, 0)])
        # Map keeps crashes and mapped features separate, and carries every infrastructure type.
        m = p["map"]
        self.assertEqual(len(m["crashes"]), 1627)
        self.assertEqual(len(m["infra_features"]), 360)
        self.assertEqual(m["selected_infra"], "market")
        self.assertEqual(m["threshold_m"], 500)
        self.assertEqual(m["infra_mapped_total"], 360)  # selected type (market) physical features on map
        self.assertEqual(m["selected_infra_color"], RA.INFRA_COLORS["market"])
        layers = m["infra_layers"]
        self.assertEqual([l["key"] for l in layers], RA.INFRA_KEYS)
        self.assertEqual(len(layers), 12)
        colors = [l["color"] for l in layers]
        self.assertEqual(len(set(colors)), 12)
        self.assertEqual([t["color"] for t in p["options"]["infra_types"]], colors)
        for l in layers:
            self.assertEqual(l["color"], RA.INFRA_COLORS[l["key"]])
            self.assertEqual(l["mapped_count"], len(l["features"]))
            self.assertEqual(l["mapped_count"], self.infra["counts_by_type"][l["key"]])
            self.assertEqual(l["low_coverage"], l["key"] in RA.LOW_COVERAGE_TYPES)
            for f in l["features"]:
                self.assertIn(f["geometry_type"], ("point", "line", "polygon"))
                self.assertTrue(f["coords"])
                self.assertEqual(f["subtype"], self.infra["feature_types"][l["key"]])
                if f["geometry_type"] == "point":
                    self.assertEqual(len(f["coords"]), 1)
                if f.get("parts"):
                    self.assertGreaterEqual(len(f["parts"]), 2)
        sel_layer = next(l for l in layers if l["key"] == "market")
        self.assertEqual(sel_layer["features"], m["infra_features"])
        self.assertEqual(m["all_infra_mapped_total"], sum(l["mapped_count"] for l in layers))
        self.assertEqual(m["all_infra_mapped_total"], self.infra["counts_by_type"]["market"] +
                         sum(self.infra["counts_by_type"].get(k, 0) for k in RA.INFRA_KEYS if k != "market"))
        snap = h["infra_snapshot"]
        self.assertEqual(snap["feature_count"], 2980)
        self.assertEqual(snap["raw_feature_count"], 4187)
        self.assertEqual(snap["counts_by_type"]["market"], 360)
        self.assertEqual(snap["raw_counts_by_type"]["market"], 385)
        self.assertEqual(snap["counts_by_type"]["uturn"], 14)
        self.assertEqual(snap["raw_counts_by_type"]["uturn"], 24)
        self.assertEqual(snap["schema"], 2)
        self.assertEqual(len(snap["pbf"]["sha256"]), 64)
        # Limitations shown with the results
        lim = " ".join(p["limitations"]).lower()
        self.assertIn("spatial association only", lim)
        self.assertIn("no traffic-volume", lim)
        self.assertIn("railway level crossings are restricted", lim)
        self.assertIn("shared by both an n1 highway way and a railway way", lim)
        self.assertIn("u-turns combine tagged turning_loop/turning_circle", lim)
        self.assertIn("lone unnamed crossover link", lim)
        self.assertEqual(len(p["options"]["categories"]), 8)
        self.assertEqual(len(p["options"]["infra_types"]), 12)
        self.assertEqual([t["value"] for t in p["options"]["thresholds"]], [100, 250, 500, 1000])

    def test_feature4_filters_thresholds_and_built_year(self):
        p = RA.payload_infrastructure(self.bundle, infra="bridge")
        self.assertEqual(p["filters"]["infra"], "bridge")
        self.assertEqual(p["headline"]["selected_infra"], "bridge")
        self.assertEqual(p["headline"]["near_crashes"], 658)
        self.assertEqual(p["filters"]["threshold"], 500)
        pb = RA.payload_infrastructure(self.bundle, infra="bus_stop", threshold=250, year=2019)
        self.assertEqual(pb["filters"]["threshold"], 250)
        self.assertEqual(pb["headline"]["selected_threshold_m"], 250)
        self.assertEqual(pb["headline"]["selected_infra"], "bus_stop")
        self.assertEqual(pb["headline"]["crashes_in_view"], 99)
        self.assertEqual(pb["headline"]["spatial_crashes_used"], 98)
        self.assertEqual(pb["headline"]["near_crashes"], 51)
        self.assertEqual(len(pb["map"]["crashes"]), int(self.events[(self.events["year"] == 2019) & self.events["spatial_ok"]].shape[0]))
        # Table cells for another threshold are still computed over all crashes
        bs = [r for r in pb["infra_table"] if r["key"] == "bus_stop"][0]
        self.assertEqual(bs["near"]["250"]["crashes"], pb["headline"]["near_crashes"])
        # Threshold values outside the fixed set fall back; invalid infra -> market
        pbad = RA.payload_infrastructure(self.bundle, infra="nonsense", threshold="abc")
        self.assertEqual(pbad["filters"]["infra"], "market")
        self.assertEqual(pbad["filters"]["threshold"], 500)
        p1000 = RA.payload_infrastructure(self.bundle, threshold=1000)
        self.assertEqual(p1000["filters"]["threshold"], 1000)
        self.assertGreaterEqual(p1000["headline"]["near_crashes"], 932)
        pnan = RA.payload_infrastructure(self.bundle, threshold=333)
        self.assertEqual(pnan["filters"]["threshold"], 500)
        # Views with no crashes still return a complete, zeroed contract
        pd = RA.payload_infrastructure(self.bundle, year=2019, district="Dhaka", hotspot="in",
                                       infra="bus_stop", threshold=250)
        self.assertEqual(pd["filters"]["district"], "Dhaka")
        self.assertEqual(pd["headline"]["crashes_in_view"], 0)
        self.assertEqual(pd["headline"]["spatial_crashes_used"], 0)
        self.assertEqual(pd["headline"]["near_crashes"], 0)
        self.assertEqual(pd["map"]["crashes"], [])
        self.assertEqual(len(pd["map"]["infra_layers"]), 12)
        self.assertEqual(sum(len(l["features"]) for l in pd["map"]["infra_layers"]),
                         pd["map"]["all_infra_mapped_total"])
        self.assertEqual(len(pd["infra_table"]), 12)
        # 2023 is a built dataset: crash table scoped to 150 crashes / 144
        # trusted geocoded crashes, while trend keeps all 12 built years.
        pm = RA.payload_infrastructure(self.bundle, year=2023)
        self.assertEqual(pm["filters"]["year"], 2023)
        self.assertFalse(pm["filters"]["selected_year_missing"])
        self.assertFalse(pm["headline"]["selected_year_missing"])
        self.assertEqual(pm["headline"]["crashes_in_view"], 150)
        self.assertEqual(pm["headline"]["spatial_crashes_used"], 144)
        self.assertEqual(pm["headline"]["near_crashes"], 77)
        self.assertEqual(len(pm["map"]["crashes"]), 144)
        # The 2023 view uses the 2023 OSM snapshot for its selected features,
        # layers and trend distances (not the 2026 base snapshot).
        self.assertEqual(len(pm["map"]["infra_features"]), _snapshot_type_count(2023, "market"))
        self.assertEqual(len(pm["map"]["infra_features"]), 296)
        self.assertEqual(pm["map"]["infra_snapshot"]["snapshot_year"], 2023)
        self.assertEqual(pm["map"]["infra_snapshot"]["snapshot_kind"], "year_specific")
        self.assertEqual([l["key"] for l in pm["map"]["infra_layers"]], RA.INFRA_KEYS)
        self.assertEqual(sum(len(l["features"]) for l in pm["map"]["infra_layers"]),
                         pm["map"]["all_infra_mapped_total"])
        self.assertEqual(pm["map"]["all_infra_mapped_total"], _snapshot_mapped_total(2023))
        self.assertEqual(pm["selected"]["mix_test"]["valid"], True)
        self.assertAlmostEqual(pm["selected"]["mix_test"]["chi2"], 2.45, places=2)
        self.assertEqual(pm["selected"]["mix_test"]["dof"], 6)
        self.assertAlmostEqual(pm["selected"]["mix_test"]["p"], 0.87441, places=4)
        self.assertEqual(pm["trend"]["years"], list(range(2015, 2027)))
        near23 = pm["trend"]["thresholds"]["500"]["near"]
        self.assertEqual(near23, [16, 57, 58, 50, 67, 28, 35, 55, 77, 109, 154, 200])
        self.assertTrue(all(isinstance(v, int) for v in near23))
        self.assertEqual(pm["trend"]["thresholds"]["500"]["total"],
                         [25, 104, 95, 97, 98, 57, 72, 110, 144, 193, 286, 346])
        all_cat = [r for r in pm["by_category"] if r["key"] == "all"][0]
        self.assertEqual(all_cat["all_crashes"], 144)
        self.assertEqual(sum(r["crashes"] for r in pm["by_district"]), 144)
        # Unavailable infrastructure snapshot degrades explicitly
        b = dict(self.bundle)
        b["infra"] = {"status": "unavailable", "reason": "No OSM infrastructure snapshot found."}
        pu = RA.payload_infrastructure(b)
        self.assertFalse(pu["available"])
        self.assertIn("No OSM infrastructure", pu["reason"])
        self.assertEqual(pu["infra_table"], [])
        self.assertIsNone(pu["selected"])
        self.assertEqual(pu["headline"]["infra_available"], False)

    def test_feature4_map_year_catalog_and_year_layers(self):
        p = RA.payload_infrastructure(self.bundle)
        self.assertEqual([c["year"] for c in p["options"]["years"]], list(range(2015, 2027)))
        self.assertEqual([c["available"] for c in p["options"]["years"]], [True] * 12)
        self.assertEqual(p["filters"]["year"], "all")
        self.assertEqual(len(p["map"]["infra_layers"]), 12)
        self.assertEqual(p["map"]["all_infra_mapped_total"], 2531)
        # 2018 built dataset: 100 built rows, 97 trusted geocoded crashes.
        p18 = RA.payload_infrastructure(self.bundle, year=2018)
        self.assertEqual(p18["filters"]["year"], 2018)
        self.assertFalse(p18["headline"]["selected_year_missing"])
        self.assertEqual(p18["headline"]["crashes_in_view"], 100)
        self.assertEqual(p18["headline"]["spatial_crashes_used"], 97)
        self.assertEqual(len(p18["map"]["crashes"]), 97)
        self.assertEqual(len(p18["map"]["infra_layers"]), 12)
        self.assertEqual(p18["map"]["all_infra_mapped_total"], 1294)
        self.assertTrue(all(l["features"] for l in p18["map"]["infra_layers"]))
        # 2023 built dataset: 150 rows / 144 trusted geocoded crashes, and its
        # own 2023 OSM snapshot (12 layers) drives the map, tables and distances.
        p23 = RA.payload_infrastructure(self.bundle, year=2023)
        self.assertFalse(p23["headline"]["selected_year_missing"])
        self.assertEqual(p23["filters"]["year"], 2023)
        self.assertEqual(p23["headline"]["crashes_in_view"], 150)
        self.assertEqual(p23["headline"]["spatial_crashes_used"], 144)
        self.assertEqual(len(p23["map"]["crashes"]), 144)
        self.assertEqual(len(p23["map"]["infra_layers"]), 12)
        self.assertEqual(sum(len(l["features"]) for l in p23["map"]["infra_layers"]),
                         _snapshot_mapped_total(2023))
        self.assertEqual(p23["map"]["all_infra_mapped_total"], _snapshot_mapped_total(2023))
        self.assertEqual(p23["map"]["infra_snapshot"]["snapshot_kind"], "year_specific")
        self.assertEqual(p23["map"]["infra_snapshot"]["snapshot_year"], 2023)
        self.assertEqual(p23["map"]["infra_snapshot"]["snapshot_file"], "infrastructure_osm_2023.json")
        self.assertEqual(p23["headline"]["infra_snapshot"]["snapshot_year"], 2023)
        self.assertEqual(p23["headline"]["infra_snapshot"]["snapshot_kind"], "year_specific")
        self.assertEqual(p23["map"]["selected_infra"], "market")
        self.assertEqual(p23["map"]["imagery"]["release"], "56102")
        self.assertEqual(p23["map"]["imagery"]["date"], "2023-12-07")
        # 2026 built dataset: 353 rows, 346 trusted geocoded crashes.
        p26 = RA.payload_infrastructure(self.bundle, year=2026)
        self.assertEqual(p26["filters"]["year"], 2026)
        self.assertFalse(p26["headline"]["selected_year_missing"])
        self.assertEqual(p26["headline"]["crashes_in_view"], 353)
        self.assertEqual(p26["headline"]["spatial_crashes_used"], 346)
        self.assertEqual(len(p26["map"]["crashes"]), 346)
        self.assertEqual(p26["map"]["infra_snapshot"]["snapshot_kind"], "year_specific")
        self.assertEqual(p26["map"]["infra_snapshot"]["snapshot_year"], 2026)
        self.assertEqual(p26["map"]["imagery"]["release"], "12718")
        self.assertEqual(p26["map"]["imagery"]["date"], "2026-12-17")

    def test_feature4_map_features_carry_click_popup_details(self):
        """Every mapped OSM feature carries name + provenance for its click popup."""
        p = RA.payload_infrastructure(self.bundle)
        layers = {l["key"]: l for l in p["map"]["infra_layers"]}
        raw = json.loads((ROOT / "data" / "research" / "infrastructure_osm.json").read_text(encoding="utf-8"))
        raw_by_id = {(f["osm_type"], f["osm_id"]): f for f in raw["features"]}
        variant_keys = ("name", "name:en", "name:bn", "alt_name", "old_name", "official_name", "short_name")
        total = named = unnamed = with_variants = with_tags = 0
        for key, layer in layers.items():
            for f in layer["features"]:
                total += 1
                self.assertIsInstance(f["name"], str)
                self.assertIsInstance(f["name_variants"], list)
                self.assertIsInstance(f["tags"], dict)
                self.assertNotIn(f["name"], f["name_variants"])
                self.assertEqual(len(f["name_variants"]), len(set(f["name_variants"])))
                for v in f["name_variants"]:
                    self.assertIsInstance(v, str)
                    self.assertTrue(v.strip())
                for tk, tv in f["tags"].items():
                    self.assertIsInstance(tv, str)
                    self.assertTrue(tk and 0 < len(tv) <= 80)
                if f["name"]:
                    named += 1
                else:
                    unnamed += 1
                    self.assertEqual(f["name_variants"], [])  # no name is never guessed
                with_variants += 1 if f["name_variants"] else 0
                with_tags += 1 if f["tags"] else 0
                # every popup field is traceable to the read-only OSM snapshot
                src = raw_by_id[(f["osm_type"], f["osm_id"])]
                self.assertEqual(f["name"], (src.get("name") or "").strip())
                raw_tags = src.get("tags") or {}
                raw_variants = [str(raw_tags.get(k) or "").strip() for k in variant_keys]
                for v in f["name_variants"]:
                    self.assertIn(v, raw_variants)
                for tk, tv in f["tags"].items():
                    self.assertIn(tk, RA._INFRA_MAP_TAG_KEYS)
                    self.assertNotIn(tk, variant_keys)
                    self.assertEqual(tv, str(raw_tags[tk]).strip()[:80])
        self.assertEqual(total, 2531)
        self.assertEqual(total, p["map"]["all_infra_mapped_total"])
        self.assertEqual(named, 2136)
        self.assertEqual(unnamed, 395)
        self.assertEqual(with_variants, 291)
        self.assertEqual(with_tags, 2531)
        # bus stops: names when OSM has them, explicit empty name otherwise
        bs = layers["bus_stop"]["features"]
        self.assertEqual(sum(1 for f in bs if f["name"]), 400)
        self.assertEqual(sum(1 for f in bs if not f["name"]), 9)
        rah = next(f for f in bs if f["name"] == "Rahattarpul")
        self.assertEqual(rah["tags"].get("highway"), "bus_stop")
        self.assertEqual(rah["tags"].get("public_transport"), "platform")
        khil = next(f for f in layers["flyover"]["features"] if f["name"] == "Khilgaon Flyover")
        self.assertIn("খিলগাও ফ্লাইওভার", khil["name_variants"])
        nilkhet = next(f for f in layers["market"]["features"] if f["name"] == "Nilkhet Book Market")
        self.assertIn("নীলক্ষেত বই মার্কেট", nilkhet["name_variants"])
        self.assertEqual(nilkhet["tags"], {"amenity": "marketplace"})
        # popup fields do not change any count or statistic
        self.assertEqual(p["headline"]["selected_infra_mapped_count"], 360)
        self.assertEqual(p["headline"]["near_crashes"], 932)
        self.assertEqual(p["headline"]["spatial_crashes_used"], 1627)
        self.assertEqual(p["headline"]["infra_snapshot"]["feature_count"], 2980)
        self.assertEqual(p["headline"]["infra_snapshot"]["raw_feature_count"], 4187)
        lim = " ".join(p["limitations"]).lower()
        self.assertIn("manual pins", lim)
        self.assertIn("never included in osm counts", lim)
        # the OSM snapshot stays read-only and carries no manual-pin data
        self.assertNotIn("manual", raw)
        self.assertNotIn("manual_pins", p["map"])

    # ------------------------------------------------------------- Hub
    def test_research_hub_payload(self):
        p = RA.payload_research_hub(self.bundle)
        self.assertEqual(p["period"], {"start": 2015, "end": 2026})
        self.assertEqual(p["available_years"], list(range(2015, 2027)))
        self.assertEqual(p["missing_years"], [])
        self.assertEqual(p["latest_year"], 2026)
        self.assertEqual(len(p["year_catalog"]), 12)
        self.assertEqual([c["year"] for c in p["year_catalog"]], list(range(2015, 2027)))
        self.assertEqual([c["available"] for c in p["year_catalog"]], [True] * 12)
        self.assertEqual([m["number"] for m in p["modules"]], [1, 2, 3, 4])
        self.assertEqual([m["key"] for m in p["modules"]],
                         ["accident_types", "hotspot_controls", "hotspot_trends", "infrastructure"])
        urls = {m["url"] for m in p["modules"]}
        self.assertEqual(urls, {"/research/accident-types", "/research/hotspots-vs-controls",
                                "/research/hotspot-trends", "/research/infrastructure"})
        self.assertTrue(all(m["available"] for m in p["modules"]))
        for m in p["modules"]:
            self.assertTrue(m["highlights"])
            self.assertTrue(m["api"].startswith("/api/research/"))
        dq = p["data_quality"]
        self.assertEqual(dq["counts"]["events_after_dedupe"], 1677)
        self.assertEqual(dq["counts"]["hotspot_sites"], 34)
        self.assertEqual(dq["infrastructure"]["feature_count"], 2980)
        self.assertEqual(dq["infrastructure"]["raw_feature_count"], 4187)
        self.assertEqual(dq["controls"]["status"], "ok")
        self.assertEqual(dq["controls"]["counts"]["controls"], 21)
        self.assertEqual(dq["controls"]["counts"]["unmatched_sites"], 1)
        self.assertEqual(dq["controls"]["unmatched"][0]["site_id"], "S06")
        self.assertEqual(dq["controls"]["district_source_counts"],
                         {"nominatim": 21})
        self.assertEqual(dq["duplicates_removed"], 57)
        self.assertEqual(dq["read_errors"], [])
        self.assertEqual(p["sources"]["infrastructure"]["status"], "ok")
        self.assertEqual(p["sources"]["controls"]["status"], "ok")
        self.assertEqual(p["rules"]["site_match_km"], 1.0)
        self.assertEqual(p["rules"]["thresholds_m"], [100, 250, 500, 1000])
        self.assertEqual(p["rules"]["trusted_only_for_spatial"], True)
        self.assertEqual(p["meta"]["missing_years"], [])

    def test_all_payloads_are_strict_json(self):
        payloads = {
            "f1": RA.payload_accident_types(self.bundle),
            "f1_missing": RA.payload_accident_types(self.bundle, year=2023),
            "f1_filtered": RA.payload_accident_types(self.bundle, year=2019, district="Dhaka",
                                                     category="pedestrian", hotspot="in"),
            "f2": RA.payload_hotspot_controls(self.bundle),
            "f2_filtered": RA.payload_hotspot_controls(self.bundle, district="Chattogram", section="south"),
            "f3": RA.payload_hotspot_trends(self.bundle),
            "f3_missing": RA.payload_hotspot_trends(self.bundle, year=2023),
            "f4": RA.payload_infrastructure(self.bundle),
            "f4_missing": RA.payload_infrastructure(self.bundle, year=2023),
            "hub": RA.payload_research_hub(self.bundle),
        }
        for name, p in payloads.items():
            with self.subTest(payload=name):
                # allow_nan=False rejects NaN/Infinity, which are invalid JSON for browsers
                text = json.dumps(p, allow_nan=False)
                self.assertGreater(len(text), 100)
                self.assertIsInstance(json.loads(text), dict)


class FlaskResearchApiTests(unittest.TestCase):
    """Routes, JSON contracts and existing pages through Flask's test client."""

    @classmethod
    def setUpClass(cls):
        import app as appmod
        cls.flask_app = appmod.app
        cls.flask_app.testing = True
        cls.client = cls.flask_app.test_client()

    def test_research_pages_render(self):
        pages = {
            "/research": ["research_hub.js", "research_common.js", "Research hub", "research-tabs"],
            "/research/accident-types": ["research_types.js", "Accident-type classification",
                                          "chartTypeMix", "rawTableWrap", "research-tabs"],
            "/research/hotspots-vs-controls": ["research_compare.js", "Hotspots vs matched controls",
                                               "chartCompareInfra", "crashLevelSection", "research-tabs"],
            "/research/hotspot-trends": ["research_trends.js", "Year-by-year hotspot change",
                                         "matrixWrap", "yearlyRankingsWrap", "research-tabs"],
            "/research/infrastructure": ["research_infra.js", "road infrastructure",
                                         "chartProxProfile", "infraTableWrap", "research-tabs",
                                         "manualPinPanel", "manualPinAdd", "manualPinForm",
                                         "manualPinGeom", "manualPinGeomInfo", "manualPinRedraw",
                                         "manualPinFinishDraw", "manualPinUndoPoint",
                                         "manualPinList", "Click any mapped feature"],
        }
        for url, markers in pages.items():
            with self.subTest(url=url):
                r = self.client.get(url)
                self.assertEqual(r.status_code, 200)
                html = r.get_data(as_text=True)
                for marker in markers:
                    self.assertIn(marker, html)
                self.assertIn('href="/research"', html)  # nav link present on every page

    def test_research_apis_json_and_filters(self):
        r = self.client.get("/api/research/overview")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.is_json)
        ov = r.get_json()
        self.assertEqual(len(ov["modules"]), 4)
        self.assertEqual(ov["latest_year"], 2026)

        r = self.client.get("/api/research/accident-types")
        self.assertEqual(r.status_code, 200)
        f1 = r.get_json()
        self.assertEqual(f1["headline"]["total_crashes"], 1677)
        self.assertEqual(len(f1["raw_table"]), 431)

        r = self.client.get("/api/research/accident-types?year=2019&district=Dhaka&category=pedestrian&hotspot=in")
        self.assertEqual(r.status_code, 200)
        f1f = r.get_json()
        self.assertEqual(f1f["filters"], {"year": 2019, "district": "Dhaka", "category": "pedestrian",
                                          "hotspot": "in", "selected_year_missing": False})

        r = self.client.get("/api/research/accident-types?year=2023")
        self.assertEqual(r.status_code, 200)
        f1m = r.get_json()
        self.assertFalse(f1m["headline"]["selected_year_missing"])
        self.assertEqual(f1m["headline"]["total_crashes"], 150)

        r = self.client.get("/api/research/hotspots-vs-controls")
        self.assertEqual(r.status_code, 200)
        f2 = r.get_json()
        self.assertTrue(f2["available"])
        self.assertEqual(f2["headline"]["pairs_in_view"], 21)
        self.assertEqual(f2["headline"]["valid_tests"], 16)
        self.assertEqual(f2["headline"]["significant_tests_p05"], 9)
        self.assertEqual(f2["headline"]["significant_tests_fdr05"], 5)
        self.assertEqual(f2["headline"]["fdr_family_size"], 16)
        n1 = [c for c in f2["comparisons"] if c["key"] == "n1_nearest_m"][0]
        self.assertTrue(n1["context_only"])
        self.assertFalse(n1["test"]["valid"])

        r = self.client.get("/api/research/hotspots-vs-controls?district=Chattogram&section=south")
        self.assertEqual(r.status_code, 200)
        f2f = r.get_json()
        self.assertEqual(f2f["filters"], {"district": "Chattogram", "section": "south", "setting": "all"})
        self.assertEqual(f2f["headline"]["pairs_in_view"], len(f2f["pairs"]))
        self.assertTrue(all(p["district"] == "Chattogram" and p["section"] == "south" for p in f2f["pairs"]))

        r = self.client.get("/api/research/hotspot-trends")
        self.assertEqual(r.status_code, 200)
        f3 = r.get_json()
        self.assertEqual(len(f3["sites"]), 34)
        self.assertEqual(f3["focus_year"]["count"], 7)
        self.assertIn("categories", f3["options"])
        self.assertIn("infra_types", f3["options"])

        r = self.client.get("/api/research/hotspot-trends?year=2023")
        self.assertEqual(r.status_code, 200)
        f3m = r.get_json()
        self.assertTrue(f3m["focus_year"]["available"])
        self.assertEqual(f3m["focus_year"]["count"], 7)
        self.assertEqual(f3m["focus_year"]["n1_crashes"], 150)

        r = self.client.get("/api/research/infrastructure")
        self.assertEqual(r.status_code, 200)
        f4 = r.get_json()
        self.assertTrue(f4["available"])
        self.assertEqual(f4["headline"]["spatial_crashes_used"], 1627)
        self.assertEqual(f4["headline"]["near_crashes"], 932)

        r = self.client.get("/api/research/infrastructure?infra=bus_stop&threshold=250&year=2019&district=Cumilla")
        self.assertEqual(r.status_code, 200)
        f4f = r.get_json()
        self.assertEqual(f4f["filters"]["infra"], "bus_stop")
        self.assertEqual(f4f["filters"]["threshold"], 250)
        self.assertEqual(f4f["filters"]["district"], "Cumilla")
        self.assertGreater(f4f["headline"]["crashes_in_view"], 0)

        r = self.client.get("/api/research/infrastructure?year=2023")
        self.assertEqual(r.status_code, 200)
        f4m = r.get_json()
        self.assertFalse(f4m["filters"]["selected_year_missing"])
        self.assertEqual(f4m["headline"]["crashes_in_view"], 150)
        self.assertEqual(len(f4m["map"]["crashes"]), 144)
        self.assertEqual(f4m["map"]["all_infra_mapped_total"], _snapshot_mapped_total(2023))
        self.assertEqual(len(f4m["trend"]["thresholds"]["500"]["near"]), 12)

    def test_feature4_page_has_click_popups_and_manual_pin_hooks(self):
        with self.client.get("/research/infrastructure") as page_resp:
            html = page_resp.get_data(as_text=True)
        for marker in ("manualPinPanel", "manualPinShow", "manualPinMode", "manualPinCancelPlace",
                       "manualPinType", "manualPinName", "manualPinNotes", "manualPinCoords",
                       "manualPinSave", "manualPinFormCancel", "manualPinStatus",
                       "manualPinGeom", "manualPinGeomInfo", "manualPinRedraw",
                       "manualPinFinishDraw", "manualPinUndoPoint",
                       "Point (pin)", "Draw as", "draw a <strong>line</strong>", "foot overbridge",
                       "never counted in OSM totals", "Drop a pin on map", "separate server-side file"):
            self.assertIn(marker, html)
        with self.client.get("/static/js/research_infra.js") as js_resp:
            js = js_resp.get_data(as_text=True)
        for marker in (
            "function featurePopupHtml",
            "shape.bindPopup(function () { return featurePopupHtml(f, meta, isSelected); }",
            "No name is recorded in OpenStreetMap for this ",
            "return 'Unnamed ' + typeLower(typeName);",
            "function manualPinIcon",
            "function loadManualPins",
            "/api/research/manual-infrastructure",
            "bind(); load(); loadManualPins();",
            "excluded from OSM counts, charts and distance statistics",
            "data-manual-action",
            # shared-canvas click fix: one renderer + draw-order restacking
            "function vectorRenderer",
            "tolerance: 5",
            "L.canvas({ pane: 'infraVectorPane'",
            "function restackVectorOrder",
            "infraVectorPane",
            # geometry drawing / editing support
            "function manualFeatureLayers",
            "function renderPlacingOverlay",
            "function renderDraftOverlay",
            "function beginRedraw",
            "function onMapDblClick",
            "data-manual-geometry",
            "geometry_type",
            "manualPinGeom",
            "manualPinFinishDraw",
            "manualPinUndoPoint",
            "manualPinGeomInfo",
            "manualPinRedraw",
            "doubleClickZoom",
            "One shared canvas renderer",
        ):
            self.assertIn(marker, js)
        with self.client.get("/static/css/style.css") as css_resp:
            css = css_resp.get_data(as_text=True)
        for marker in (".manual-pin-panel", ".manual-pin-icon", ".infra-popup-title",
                       ".manual-pin-popup-warn", ".manual-pin-mode", "#infraMap.is-placing-pin",
                       "#infraMap.is-placing-pin .leaflet-infraVector-pane",
                       "pointer-events: none !important",
                       ".manual-pin-geom-wrap", ".manual-pin-geom-bar", ".manual-pin-geom-swatch",
                       ".manual-vertex-div-icon", ".manual-shape-handle",
                       ".manual-pin-dot.is-line", ".manual-pin-dot.is-polygon"):
            self.assertIn(marker, css)

    def test_manual_infrastructure_get_is_read_only_on_real_app(self):
        path = RA.DATA_DIR / "research" / "manual_infrastructure.json"
        before = path.stat().st_mtime_ns if path.exists() else None
        r = self.client.get("/api/research/manual-infrastructure")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.is_json)
        out = r.get_json()
        self.assertFalse(out["included_in_statistics"])
        self.assertEqual(out["count"], len(out["pins"]))
        self.assertIn("not included in osm counts", out["note"].lower())
        self.assertEqual(path.stat().st_mtime_ns if path.exists() else None, before)

    def test_payloads_parse_strictly_in_browser_json(self):
        # Response bytes must be valid strict JSON (no bare NaN/Infinity tokens).
        for url in ("/api/research/overview", "/api/research/accident-types",
                    "/api/research/hotspots-vs-controls", "/api/research/hotspot-trends",
                    "/api/research/infrastructure", "/api/research/infrastructure?year=2023"):
            with self.subTest(url=url):
                r = self.client.get(url)
                self.assertEqual(r.status_code, 200)
                r.get_json()  # Flask strict parser
                self.assertNotIn(b"NaN", r.data)
                self.assertNotIn(b"Infinity", r.data)

    def test_research_maps_share_infra_layers_year_views_and_legend(self):
        c2 = self.client.get("/research/hotspots-vs-controls").get_data(as_text=True)
        for marker in ("compareMapYearBar", "compareMapYearNote", "compareYearSummary",
                       "compareMapLegend", "compareMap",
                       "All 12 mapped OSM infrastructure types are drawn with real geometry",
                       "dated Esri Wayback", "current Esri World Imagery"):
            self.assertIn(marker, c2)
        c4 = self.client.get("/research/infrastructure").get_data(as_text=True)
        for marker in ("infraMapYearBar", "infraMapYearNote", "infraMap", "infraMapLegend",
                       "dated Esri Wayback", "current Esri World Imagery"):
            self.assertIn(marker, c4)
        c3 = self.client.get("/research/hotspot-trends").get_data(as_text=True)
        for marker in ("trendsMapLegend", "trendsMap", "trendsMapImageryNote",
                       "dated Esri Wayback", "current Esri World Imagery"):
            self.assertIn(marker, c3)
        common = self.client.get("/static/js/research_common.js").get_data(as_text=True)
        for marker in ("function ensureInfraPane", "function infraRenderer",
                       "function featurePopupHtml", "function addMappedFeature",
                       "function buildInfraOverlay", "function renderInfraLegend",
                       "function restackVectorLayers", "function mapYearBar",
                       'data-osm-feature="1"',
                       "All 12 mapped infrastructure types are drawn with real point/line/polygon geometry",
                       "tolerance: 5", "L.canvas({ pane: 'infraVectorPane'",
                       "CURRENT_TILE_URL", "function normalizeImagery", "function imageryNote",
                       "function applyMapImagery", "map-imagery-badge", "data-tile-url"):
            self.assertIn(marker, common)
        js2 = self.client.get("/static/js/research_compare.js").get_data(as_text=True)
        for marker in ("function mapViewFor", "function openPair", "compareMapYearBar",
                       "compareMapLegend", "compareYearSummary", "compareInfraLayer_",
                       "buildInfraOverlay", "renderInfraLegend",
                       "Land cover (year-specific hotspot circle",
                       "latest-matched control — NOT year-specific",
                       "is-control-latest", "not year-specific",
                       "applyMapImagery", "imageryNote", "view.imagery", "Base map: "):
            self.assertIn(marker, js2)
        js3 = self.client.get("/static/js/research_trends.js").get_data(as_text=True)
        for marker in ("trendsMapLegend", "trendsInfraLayer_", "buildInfraOverlay",
                       "renderInfraLegend", "restackVectorLayers", "infra_layers",
                       "trendsMapImageryNote", "applyMapImagery", "Base imagery: "):
            self.assertIn(marker, js3)
        js4 = self.client.get("/static/js/research_infra.js").get_data(as_text=True)
        for marker in ("function renderMapYearBar", "infraMapYearBar", "infraMapYearNote",
                       "R.mapYearBar", "no built dataset", "all built years",
                       "applyMapImagery", "Base map: ", "dated Esri Wayback release"):
            self.assertIn(marker, js4)
        c4 = self.client.get("/research/infrastructure").get_data(as_text=True)
        for marker in ("infraMapYearBar", "infraMapYearNote", "infraMap", "infraMapLegend",
                       "dated Esri Wayback", "current Esri World Imagery"):
            self.assertIn(marker, c4)
        c3 = self.client.get("/research/hotspot-trends").get_data(as_text=True)
        for marker in ("trendsMapLegend", "trendsMap", "trendsMapImageryNote",
                       "dated Esri Wayback", "current Esri World Imagery"):
            self.assertIn(marker, c3)
        common = self.client.get("/static/js/research_common.js").get_data(as_text=True)
        for marker in ("function ensureInfraPane", "function infraRenderer",
                       "function featurePopupHtml", "function addMappedFeature",
                       "function buildInfraOverlay", "function renderInfraLegend",
                       "function restackVectorLayers", "function mapYearBar",
                       'data-osm-feature=\"1\"',
                       "All 12 mapped infrastructure types are drawn with real point/line/polygon geometry",
                       "tolerance: 5", "L.canvas({ pane: 'infraVectorPane'",
                       "CURRENT_TILE_URL", "function normalizeImagery", "function imageryNote",
                       "function applyMapImagery", "map-imagery-badge", "data-tile-url",
                       "function normalizeInfraSnapshot", "function infraSnapshotTag", "function infraSnapshotNote"):
            self.assertIn(marker, common)
        js2 = self.client.get("/static/js/research_compare.js").get_data(as_text=True)
        for marker in ("function mapViewFor", "function openPair", "compareMapYearBar",
                       "compareMapLegend", "compareYearSummary", "compareInfraLayer_",
                       "buildInfraOverlay", "renderInfraLegend",
                       "Land cover (year-specific hotspot circle",
                       "latest-matched control — NOT year-specific",
                       "is-control-latest", "not year-specific",
                       "applyMapImagery", "imageryNote", "view.imagery", "Base map: "):
            self.assertIn(marker, js2)
        js3 = self.client.get("/static/js/research_trends.js").get_data(as_text=True)
        for marker in ("trendsMapLegend", "trendsInfraLayer_", "buildInfraOverlay",
                       "renderInfraLegend", "restackVectorLayers", "infra_layers",
                       "trendsMapImageryNote", "applyMapImagery", "Base imagery: "):
            self.assertIn(marker, js3)
        js4 = self.client.get("/static/js/research_infra.js").get_data(as_text=True)
        for marker in ("function renderMapYearBar", "infraMapYearBar", "infraMapYearNote",
                       "R.mapYearBar", "no built dataset", "all built years",
                       "applyMapImagery", "Base map: ", "dated Esri Wayback release"):
            self.assertIn(marker, js4)
        css = self.client.get("/static/css/style.css").get_data(as_text=True)
        for marker in (".map-year-head", ".map-year-bar", ".map-year-chip",
                       ".map-year-chip.is-built", ".map-year-chip.is-missing",
                       ".map-year-chip.is-active", ".map-year-summary-body.is-missing",
                       ".map-year-note", ".map-year-stats", ".drawer-side.is-control-latest",
                       ".map-imagery-badge", ".map-imagery-badge.is-historical",
                       ".map-imagery-badge.is-missing", ".map-year-imagery-caveat",
                       "pointer-events: none"):
            self.assertIn(marker, css)

    def test_compare_payload_and_page_use_dated_wayback_base_imagery(self):
        expected = {
            "2015": ("28163", "2015-12-16"), "2016": ("18966", "2016-12-20"),
            "2017": ("25521", "2017-11-16"), "2018": ("23448", "2018-12-14"),
            "2019": ("4756", "2019-12-12"), "2020": ("29260", "2020-12-16"),
            "2021": ("26120", "2021-12-21"), "2022": ("45134", "2022-12-14"),
            "2023": ("56102", "2023-12-07"), "2024": ("16453", "2024-12-12"),
            "2025": ("13192", "2025-12-18"), "2026": ("12718", "2026-12-17"),
        }
        listing = self.client.get("/api/datasets").get_json().get("datasets", [])
        self.assertEqual(len(listing), 13)  # 12 calendar years + duplicate 2020 upload
        by_year = {}
        for d in listing:
            y = str(d.get("id", "")).split("-")[0]
            if y in expected and y not in by_year:
                by_year[y] = d["id"]
        self.assertEqual(sorted(by_year), sorted(expected))
        ids = ",".join(by_year[y] for y in sorted(by_year))
        r = self.client.get("/api/compare?ids=" + ids)
        self.assertEqual(r.status_code, 200)
        payload = r.get_json()
        self.assertEqual([d.get("year_start") for d in payload["datasets"]],
                         list(range(2015, 2027)))
        for d in payload["datasets"]:
            y = str(d.get("year_start"))
            release, date = expected[y]
            im = d["imagery"]
            self.assertEqual(im["kind"], "historical")
            self.assertEqual(im["status"], "ok")
            self.assertEqual(im["year"], int(y))
            self.assertEqual(im["release"], release)
            self.assertEqual(im["date"], date)
            self.assertTrue(im["is_year_specific"])
            self.assertEqual(
                im["tile_url"],
                "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/"
                + release + "/{z}/{y}/{x}",
            )
        # A single selected year gets that year's dated release by default.
        one = self.client.get("/api/compare?ids=" + by_year["2015"]).get_json()
        self.assertEqual(one["datasets"][0]["imagery"]["release"], "28163")
        # Default compare (all ready datasets) carries every year's dated imagery
        # and still shows the duplicate 2020 upload as its own dataset;
        # the client picks the latest selected dataset's release as its base map.
        full = self.client.get("/api/compare").get_json()
        self.assertEqual([d.get("year_start") for d in full["datasets"]],
                         [2015, 2016, 2017, 2018, 2019, 2020, 2020, 2021, 2022, 2023, 2024, 2025, 2026])
        latest = max(full["datasets"], key=lambda d: d.get("year_start"))
        self.assertEqual(latest["imagery"]["release"], "12718")
        self.assertEqual(latest["imagery"]["date"], "2026-12-17")
        self.assertTrue(all(d["imagery"]["kind"] == "historical" for d in full["datasets"]))

        html = self.client.get("/compare").get_data(as_text=True)
        for marker in ("compareImageryBar", "compareImageryNote", "compareFitView",
                       "compareLegendImagery", "compareMap", "research_common.js",
                       "Base imagery · dated Esri Wayback", "compare.js?v="):
            self.assertIn(marker, html)
        js = self.client.get("/static/js/compare.js").get_data(as_text=True)
        for marker in ("function initMap", "R.getMap('compareMap')", "datasetById",
                       "latestDatasetId", "renderImageryBar", "data-dataset-id",
                       "data-imagery-year", "data-imagery-release", "selectImagery",
                       "R.applyMapImagery", "function fitView", "compareFitView",
                       "state.lastBounds", "state.viewInitialized", "R.ZOOM_VIEW_HINT",
                       "compareLegendImagery", "compareImageryNote"):
            self.assertIn(marker, js)
        # Compare no longer builds its own current-imagery saturation layer.
        self.assertNotIn("server.arcgisonline.com/ArcGIS/rest/services/World_Imagery", js)
        css = self.client.get("/static/css/style.css").get_data(as_text=True)
        for marker in (".compare-map-head", ".compare-map-wrap", ".compare-map-legend",
                       ".map-legend-foot", ".live-map-col", ".live-map-imagery"):
            self.assertIn(marker, css)

    def test_year_live_maps_embed_dated_wayback_imagery(self):
        expected = {
            "2015": ("28163", "2015-12-16"), "2016": ("18966", "2016-12-20"),
            "2017": ("25521", "2017-11-16"), "2018": ("23448", "2018-12-14"),
            "2019": ("4756", "2019-12-12"), "2020": ("29260", "2020-12-16"),
            "2021": ("26120", "2021-12-21"), "2022": ("45134", "2022-12-14"),
            "2023": ("56102", "2023-12-07"), "2024": ("16453", "2024-12-12"),
            "2025": ("13192", "2025-12-18"), "2026": ("12718", "2026-12-17"),
        }
        listing = self.client.get("/api/datasets").get_json().get("datasets", [])
        ids = {}
        for d in listing:
            for y in expected:
                if str(d.get("id", "")).startswith(y + "-"):
                    ids[y] = d["id"]
        self.assertEqual(sorted(ids), sorted(expected))
        for y, did in ids.items():
            release, date = expected[y]
            with self.subTest(year=y):
                page = self.client.get(f"/year/{did}").get_data(as_text=True)
                self.assertIn('id="liveMapImageryNote"', page)
                self.assertIn(f'data-imagery-release="{release}"', page)
                self.assertIn(f'data-imagery-year="{y}"', page)
                self.assertIn('data-imagery-kind="historical"', page)
                self.assertIn(
                    "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/"
                    + release + "/{z}/{y}/{x}", page)
                self.assertIn("n1_hotspot_streetmap.html?v=", page)
                self.assertIn(f"dated Esri Wayback tiles (release {release}, {date})", page)
                html = self.client.get(f"/files/{did}/n1_hotspot_streetmap.html").get_data(as_text=True)
                self.assertIn('id="imgBadge"', html)
                self.assertIn('data-imagery-status="ok"', html)
                self.assertIn('data-imagery-kind="historical"', html)
                self.assertIn(f'data-imagery-year="{y}"', html)
                self.assertIn(f'data-imagery-release="{release}"', html)
                self.assertIn(
                    "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/"
                    + release + "/{z}/{y}/{x}", html)
                self.assertIn("var sat=L.tileLayer(IM.tile_url", html)
                self.assertIn("maxNativeZoom:IM.max_zoom", html)
                self.assertIn("Satellite · ", html)
                self.assertIn("IM.year+' imagery'", html)
                # Object keys computed from a concatenated literal are a JS syntax
                # error; the base-layer map must be built via bracket assignment.
                self.assertIn("var baseName='Satellite · '+(IM.kind", html)
                self.assertIn("var baseLayers={};baseLayers[baseName]=sat;baseLayers['Streets']=streets;", html)
                self.assertIn("L.control.layers(baseLayers,{'Place names':names", html)
                self.assertIn(date, html)
                self.assertNotIn(
                    "var sat=L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery",
                    html)

    def test_streetmap_helper_and_cache_busting_view_hooks(self):
        import hotspot_engine as HE
        im = HE.streetmap_imagery({
            "kind": "historical", "status": "ok", "year": 2018, "release": "23448",
            "date": "2018-12-14", "label": "2018 imagery · Wayback 2018-12-14",
            "tile_url": "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/23448/{z}/{y}/{x}",
            "max_zoom": 17,
        })
        self.assertEqual(im["kind"], "historical")
        self.assertEqual(im["release"], "23448")
        self.assertIn("23448", im["tile_url"])
        self.assertIn("Wayback 2018-12-14", im["attribution"])
        fallback = HE.streetmap_imagery({})
        self.assertEqual(fallback["kind"], "current")
        self.assertEqual(fallback["tile_url"], HE.STREETMAP_CURRENT_TILE_URL)
        self.assertIsNone(fallback["release"])
        html = HE.build_streetmap_html(
            [{"rank": 1, "lat": 23.5, "lon": 90.5, "r": 500, "title": "T", "info": "i"}],
            [{"lat": 23.5, "lon": 90.5, "ok": True, "info": "p"}],
            {"kind": "historical", "status": "ok", "year": 2018, "release": "23448",
             "date": "2018-12-14", "label": "2018 imagery", "tile_url":
             "https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/23448/{z}/{y}/{x}"},
        )
        self.assertIn('data-imagery-release="23448"', html)
        self.assertIn("IM.tile_url", html)
        self.assertIn("Satellite · ", html)
        self.assertIn("IM.year+' imagery'", html)
        self.assertIn("var baseLayers={};baseLayers[baseName]=sat;baseLayers['Streets']=streets;", html)
        # Cache-busting query on static assets and live-map iframes.
        for url in ("/", "/compare", "/research", "/research/hotspots-vs-controls",
                    "/research/hotspot-trends", "/research/infrastructure"):
            page = self.client.get(url).get_data(as_text=True)
            self.assertIn("css/style.css?v=", page, url)
            self.assertIn("js/app.js?v=", page, url)
        common = self.client.get("/static/js/research_common.js").get_data(as_text=True)
        for marker in ("ZOOM_VIEW_HINT", "function fitBoundsOnce", "function resetView"):
            self.assertIn(marker, common)
        for path in ("static/js/research_compare.js", "static/js/research_trends.js",
                     "static/js/research_infra.js"):
            js = self.client.get("/" + path).get_data(as_text=True)
            for marker in ("pendingRefit", "ZOOM_VIEW_HINT"):
                self.assertIn(marker, js, path)

    def test_year_qualified_hotspot_label_source_markers(self):
        common = self.client.get("/static/js/research_common.js").get_data(as_text=True)
        for marker in ("function hotspotLabel", "function latestSeenYear",
                       "function hotspotLatestLabel", "hotspotLabel: hotspotLabel",
                       "latestSeenYear: latestSeenYear",
                       "hotspotLatestLabel: hotspotLatestLabel"):
            self.assertIn(marker, common)
        compare = self.client.get("/static/js/compare.js").get_data(as_text=True)
        for marker in (
            "R.hotspotLabel(topRepeat.name, compactYearLabels(labels))",
            "function compactYearLabels",
            "title: R.hotspotLabel(h.main_place, ds.label) + ' · #' + h.rank",
            "N.escapeHtml(R.hotspotLabel(h.main_place, ds.label))",
            "var cellName = R.hotspotLabel(m.main_place || g.name, ds.label);",
            'class="yc-name"',
            "var label = R.hotspotLabel(h.main_place, ds.label);",
        ):
            self.assertIn(marker, compare)
        f2 = self.client.get("/static/js/research_compare.js").get_data(as_text=True)
        for marker in (
            "R.latestSeenYear(s)",
            "R.hotspotLabel(ySide.main_place || ySide.name || s.name, key || ySide.year)",
            "R.hotspotLatestLabel(s.name, s)",
            "R.hotspotLabel((yHot && (yHot.main_place || yHot.name)) || h.name || h.site_id, key)",
            "R.hotspotLatestLabel(h.name || h.site_id, h)",
            "R.hotspotLabel(hy.main_place || hy.name || hs.name, view.year)",
            "R.hotspotLatestLabel(hs.name, hs)",
            "R.hotspotLabel(h.main_place || h.name || '', pairYearKey)",
            "R.hotspotLatestLabel(h.name || '', pairById[h.pair_id] && pairById[h.pair_id].hotspot)",
            "R.hotspotLatestLabel(h.name, h)",
            "'Latest hotspot' + (latestYear ? ' (' + latestYear + ')' : '')",
        ):
            self.assertIn(marker, f2)
        f3 = self.client.get("/static/js/research_trends.js").get_data(as_text=True)
        for marker in (
            "function siteLabel(s) { return R.hotspotLatestLabel(s && s.name, s); }",
            "R.hotspotLabel(baseName, fy)",
            "R.hotspotLabel(h.main_place || h.name || '—', r.year)",
            "R.esc(s.id + ' · ' + siteLabel(s))",
            "R.esc(siteLabel(s))",
            "title: s.id + ' · ' + siteLabel(s)",
            "'Latest hotspot' + (latestYear ? ' (' + latestYear + ')' : '')",
            "R.latestSeenYear(s)",
        ):
            self.assertIn(marker, f3)
        css = self.client.get("/static/css/style.css").get_data(as_text=True)
        self.assertIn(".year-cell .yc-name", css)
        self.assertIn("min-width: 128px", css)
        self.assertIn(".hotspot-copy strong { font-size: 12.5px; font-weight: 600; line-height: 1.3; "
                      "white-space: normal; overflow-wrap: anywhere; }", css)
        compare_html = self.client.get("/compare").get_data(as_text=True)
        for marker in ("Chandina Bus Stand (2018)",
                       "every year-specific hotspot name on the map, table and leaderboards"):
            self.assertIn(marker, compare_html)

    @unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
    def test_year_qualified_hotspot_label_helpers_in_node(self):
        script = r"""
global.window = {};
window.N1 = {
  escapeHtml: function (s) { return String(s == null ? '' : s); },
  request: function () {}, fmtDate: function () {}, colors: {},
  chartAvailable: function () { return false; }
};
require(process.env.RC_PATH);
var R = window.N1Research;
console.log(JSON.stringify({
  plain: R.hotspotLabel('Chandina Bus Stand', 2018),
  dup: R.hotspotLabel('Fatehpur, Mohipal', '2020 (3)'),
  already: R.hotspotLabel('Chandina Bus Stand (2018)', 2018),
  alreadyLatest: R.hotspotLabel('A (latest 2018)', 2018, {latest: true}),
  latest: R.hotspotLatestLabel('Rayerbagh', {years_seen: [2017, 2020, 2021, 2022, 2023]}),
  latestFromLast: R.hotspotLatestLabel('X', {last_year: 2024}),
  latestFromLatestYear: R.hotspotLatestLabel('Y', {latest_year: 2025}),
  noYear: R.hotspotLabel('Solo', null),
  emptyName: R.hotspotLabel('', 2018),
  seen: R.latestSeenYear({years_seen: [2015, 2026, '2020']}),
  none: R.latestSeenYear({}),
  compact: R.builtYearsLabel([2016, 2018, 2019, 2020, 2024, 2026])
}));
"""
        env = dict(os.environ, RC_PATH=str(ROOT / "static/js/research_common.js"))
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True,
                              timeout=30, env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(out, {
            "plain": "Chandina Bus Stand (2018)",
            "dup": "Fatehpur, Mohipal (2020 (3))",
            "already": "Chandina Bus Stand (2018)",
            "alreadyLatest": "A (latest 2018)",
            "latest": "Rayerbagh (latest 2023)",
            "latestFromLast": "X (latest 2024)",
            "latestFromLatestYear": "Y (latest 2025)",
            "noYear": "Solo",
            "emptyName": "",
            "seen": 2026,
            "none": None,
            "compact": "2016, 2018–2020, 2024, 2026",
        })

    def test_streetmap_year_label_helpers_and_idempotence(self):
        import hotspot_engine as HE
        self.assertIn("year_label", inspect.signature(HE.build_hotspots).parameters)
        self.assertEqual(HE.hotspot_year_qualified_name("Chandina Bus Stand", "2018"),
                         "Chandina Bus Stand (2018)")
        self.assertEqual(HE.hotspot_year_qualified_name("Chandina Bus Stand (2018)", "2018"),
                         "Chandina Bus Stand (2018)")
        self.assertEqual(HE.hotspot_year_qualified_name("Fatehpur, Mohipal", "2020 (3)"),
                         "Fatehpur, Mohipal (2020 (3))")
        self.assertEqual(HE.hotspot_year_qualified_name("A (2020 (3))", "2020 (3)"),
                         "A (2020 (3))")
        self.assertEqual(HE.hotspot_year_qualified_name("", "2018"), "")
        self.assertEqual(HE.hotspot_year_qualified_name("Name", ""), "Name")
        hs = [{"rank": 2, "title": "Chandina Bus Stand",
               "info": "<b>#2 Chandina Bus Stand</b><br>Cumilla"}]
        qualified = HE.qualify_streetmap_hotspots(hs, "2018")
        self.assertEqual(qualified[0]["title"], "Chandina Bus Stand (2018)")
        self.assertEqual(qualified[0]["info"], "<b>#2 Chandina Bus Stand (2018)</b><br>Cumilla")
        self.assertEqual(hs[0]["title"], "Chandina Bus Stand")  # input left untouched
        text = "var H=" + json.dumps(hs) + ", P=[], IM={};"
        out = HE.qualify_streetmap_html(text, "2018")
        self.assertIn("Chandina Bus Stand (2018)", out)
        self.assertEqual(HE.qualify_streetmap_html(out, "2018"), out)  # idempotent
        self.assertEqual(HE.qualify_streetmap_html("no hotspot payload", "2018"),
                         "no hotspot payload")
        built = HE.build_streetmap_html(
            hs, [{"lat": 23.5, "lon": 90.5, "ok": True, "info": "p"}], None,
            year_label="2018")
        payload = built[built.index("var H=") + len("var H="):]
        entries, _ = json.JSONDecoder().raw_decode(payload)
        self.assertEqual(entries[0]["title"], "Chandina Bus Stand (2018)")
        self.assertIn("Chandina Bus Stand (2018)</b>", entries[0]["info"])
        self.assertNotIn("(2018) (2018)", built)
        again = HE.build_streetmap_html(entries, [], None, year_label="2018")
        self.assertNotIn("(2018) (2018)", again)

    def test_served_year_pages_and_streetmaps_qualify_hotspot_names(self):
        listing = self.client.get("/api/datasets").get_json().get("datasets", [])
        ready = [d for d in listing if d.get("status") == "ready"]
        if not ready:
            self.skipTest("No built datasets in data/.")
        seen_duplicate = False
        for d in ready:
            did, label = d["id"], str(d["label"])
            with self.subTest(dataset=did, label=label):
                detail = self.client.get(f"/api/datasets/{did}").get_json()
                hs = (detail.get("build") or {}).get("hotspots") or []
                self.assertTrue(hs)
                page_resp = self.client.get(f"/year/{did}")
                self.assertEqual(page_resp.status_code, 200)
                page = page_resp.get_data(as_text=True)
                for h in hs:
                    qualified = f"{h['main_place']} ({label})"
                    self.assertIn("<strong>" + qualified + "</strong>", page)
                    self.assertIn("<h3>" + qualified + "</h3>", page)
                    self.assertIn(f'alt="Close-up satellite map of hotspot {h["rank"]}, {qualified}"', page)
                    self.assertRegex(
                        page,
                        rf'<option value="{h["rank"]}">Hotspot #{h["rank"]} — [^<]*{re.escape("(" + label + ")")}</option>')
                self.assertIn(f"({label})</strong><span>", page)  # download list heading
                self.assertIn(f"({label})", self.client.get(f"/year/{did}").get_data(as_text=True))
                sm = self.client.get(f"/files/{did}/n1_hotspot_streetmap.html")
                self.assertEqual(sm.status_code, 200)
                self.assertEqual(sm.headers.get("Cache-Control"), "no-cache")
                html = sm.get_data(as_text=True)
                self.assertIn('id="imgBadge"', html)
                self.assertIn("var sat=L.tileLayer(IM.tile_url", html)
                payload = html[html.index("var H=") + len("var H="):]
                entries, _ = json.JSONDecoder().raw_decode(payload)
                self.assertEqual(len(entries), len(hs))
                for entry in entries:
                    self.assertTrue(entry["title"].endswith(f" ({label})"), entry["title"])
                    self.assertNotIn(f" ({label}) ({label})", entry["title"])
                    self.assertIn(f"({label})</b>", entry["info"], entry["info"][:80])
                    self.assertNotIn(f" ({label}) ({label})", entry["info"])
                if did == "2020-3-f57b26":
                    seen_duplicate = True
                    self.assertEqual(label, "2020 (3)")
                    self.assertIn("Fatehpur, Mohipal (2020 (3))", html)
                    self.assertIn("Fatehpur, Mohipal (2020 (3))", page)
        if any(x["id"] == "2020-3-f57b26" for x in ready):
            self.assertTrue(seen_duplicate)

    def test_existing_pages_and_routes_still_work(self):
        for url in ("/", "/compare", "/upload", "/health", "/api/datasets", "/api/compare",
                    "/api/store", "/static/css/style.css", "/static/js/app.js",
                    "/static/js/compare.js", "/static/js/research_common.js",
                    "/static/js/research_hub.js", "/static/js/research_types.js",
                    "/static/js/research_compare.js", "/static/js/research_trends.js",
                    "/static/js/research_infra.js"):
            with self.subTest(url=url):
                r = self.client.get(url)
                self.assertEqual(r.status_code, 200, url)
                r.close()
        ds = self.client.get("/api/datasets").get_json()
        datasets = ds.get("datasets", [])
        self.assertGreater(len(datasets), 0)
        did = datasets[0]["id"]
        for url in (f"/year/{did}", f"/api/datasets/{did}", f"/api/datasets/{did}/events",
                    f"/source/{did}.csv", f"/files/{did}/n1_hotspots_ranked.csv"):
            with self.subTest(url=url):
                r = self.client.get(url)
                self.assertEqual(r.status_code, 200, url)
                r.close()
        # Existing overview and compare markup did not lose their core hooks.
        home = self.client.get("/").get_data(as_text=True)
        self.assertIn("/compare", home)
        self.assertIn('href="/research"', home)
        compare = self.client.get("/compare").get_data(as_text=True)
        self.assertIn("Compare", compare)


class ManualPinApiTests(unittest.TestCase):
    """Manual-pin CRUD API on an isolated temporary store (never touches data/)."""

    def setUp(self):
        from flask import Flask
        import research_routes as RR
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmpdir = Path(self._tmp.name)
        app = Flask(__name__, template_folder=str(ROOT / "templates"), static_folder=str(ROOT / "static"))
        RR.init_research(app, self.tmpdir)
        app.testing = True
        self.client = app.test_client()
        self.store_path = self.tmpdir / "research" / "manual_infrastructure.json"
        self.assertNotEqual(self.store_path.resolve(), (RA.DATA_DIR / "research" / "manual_infrastructure.json").resolve())

    def test_list_empty_store(self):
        r = self.client.get("/api/research/manual-infrastructure")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.is_json)
        out = r.get_json()
        self.assertEqual(out["count"], 0)
        self.assertEqual(out["pins"], [])
        self.assertIs(out["included_in_statistics"], False)
        self.assertIn("not included in osm counts", out["note"].lower())
        self.assertEqual(out["corridor"], RMI.CORRIDOR)
        self.assertIn("manual_infrastructure.json", out["store"])
        self.assertFalse(self.store_path.exists())

    def test_create_update_delete_roundtrip(self):
        r = self.client.post("/api/research/manual-infrastructure", json={
            "type": "bus_stop", "name": "  API test stop ", "notes": "lane side",
            "lat": 23.4567891, "lon": 90.5123456})
        self.assertEqual(r.status_code, 201)
        self.assertTrue(r.is_json)
        created = r.get_json()
        pin = created["pin"]
        pid = pin["id"]
        self.assertEqual(pin["name"], "API test stop")
        self.assertEqual(pin["type"], "bus_stop")
        self.assertEqual((pin["lat"], pin["lon"]), (23.456789, 90.512346))
        self.assertTrue(pin["inside_corridor"])
        self.assertEqual(pin["source"], "manual")
        self.assertIs(pin["included_in_statistics"], False)
        self.assertIs(created["included_in_statistics"], False)
        self.assertEqual(created["count"], 1)
        self.assertTrue(self.store_path.exists())
        self.assertEqual(self.store_path.resolve().parent.parent, self.tmpdir.resolve())
        # list reflects the new pin
        listed = self.client.get("/api/research/manual-infrastructure").get_json()
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["pins"][0]["id"], pid)
        self.assertIs(listed["included_in_statistics"], False)
        # patch name/type/notes/coords
        r = self.client.patch(f"/api/research/manual-infrastructure/{pid}", json={
            "name": "Renamed stop", "type": "market", "notes": "moved", "lat": 23.5, "lon": 90.6})
        self.assertEqual(r.status_code, 200)
        upd = r.get_json()["pin"]
        self.assertEqual((upd["name"], upd["type"], upd["notes"]), ("Renamed stop", "market", "moved"))
        self.assertEqual((upd["lat"], upd["lon"]), (23.5, 90.6))
        self.assertEqual(upd["type_color"], RA.INFRA_COLORS["market"])
        self.assertEqual(upd["created_at"], pin["created_at"])
        self.assertIs(upd["included_in_statistics"], False)
        # delete, then 404 on repeat
        r = self.client.delete(f"/api/research/manual-infrastructure/{pid}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["deleted"], pid)
        self.assertEqual(r.get_json()["count"], 0)
        self.assertIs(r.get_json()["included_in_statistics"], False)
        r = self.client.delete(f"/api/research/manual-infrastructure/{pid}")
        self.assertEqual(r.status_code, 404)
        self.assertIn("not found", r.get_json()["error"].lower())
        self.assertEqual(self.client.get("/api/research/manual-infrastructure").get_json()["count"], 0)
        self.assertEqual(json.loads(self.store_path.read_text(encoding="utf-8"))["pins"], [])

    def test_validation_and_error_json_contract(self):
        bad = [
            ({"data": "{not json", "content_type": "application/json"}, 400),
            ({"json": {}}, 400),
            ({"json": {"type": "nope", "name": "x", "lat": 23, "lon": 90}}, 400),
            ({"json": {"type": "bus_stop", "name": "  ", "lat": 23, "lon": 90}}, 400),
            ({"json": {"type": "bus_stop", "name": "x" * 121, "lat": 23, "lon": 90}}, 400),
            ({"json": {"type": "bus_stop", "name": "x", "lat": 99, "lon": 90}}, 400),
            ({"json": {"type": "bus_stop", "name": "x", "lat": 23, "lon": "abc"}}, 400),
            ({"json": {"type": "bus_stop", "name": "x", "lat": 23, "lon": 90, "notes": "y" * 501}}, 400),
            ({"json": ["not", "an", "object"]}, 400),
            ({"data": "type=bus_stop&name=x", "content_type": "application/x-www-form-urlencoded"}, 400),
        ]
        for kwargs, status in bad:
            with self.subTest(kwargs=str(kwargs)[:80]):
                r = self.client.post("/api/research/manual-infrastructure", **kwargs)
                self.assertEqual(r.status_code, status)
                self.assertTrue(r.is_json)
                body = r.get_json()
                self.assertIn("error", body)
                self.assertNotIn("Traceback", r.get_data(as_text=True))
        self.assertFalse(self.store_path.exists())  # rejected requests never create the store
        # fields map for form-level errors
        r = self.client.post("/api/research/manual-infrastructure", json={"type": "bus_stop", "lat": 23, "lon": 90})
        self.assertEqual(r.status_code, 400)
        self.assertIn("name", r.get_json()["fields"])
        # unknown id for PATCH and DELETE
        r = self.client.patch("/api/research/manual-infrastructure/doesnotexist", json={"name": "x"})
        self.assertEqual(r.status_code, 404)
        self.assertTrue(r.is_json)
        r = self.client.delete("/api/research/manual-infrastructure/doesnotexist")
        self.assertEqual(r.status_code, 404)
        self.assertTrue(r.is_json)
        # create a valid pin, then invalid patches leave it untouched
        pid = self.client.post("/api/research/manual-infrastructure", json={
            "type": "school", "name": "Keep me", "lat": 23.1, "lon": 90.5}).get_json()["pin"]["id"]
        for payload in ({}, {"name": ""}, {"type": "bogus"}, {"lat": -91}, {"notes": "z" * 501}):
            with self.subTest(patch=payload):
                r = self.client.patch(f"/api/research/manual-infrastructure/{pid}", json=payload)
                self.assertEqual(r.status_code, 400)
                self.assertIn("error", r.get_json())
        listed = self.client.get("/api/research/manual-infrastructure").get_json()
        self.assertEqual(listed["count"], 1)
        self.assertEqual((listed["pins"][0]["name"], listed["pins"][0]["type"]), ("Keep me", "school"))
        # wrong method stays a 405
        self.assertEqual(self.client.put("/api/research/manual-infrastructure").status_code, 405)

    def test_corrupt_store_returns_500_json(self):
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        self.store_path.write_text("{broken", encoding="utf-8")
        for method, url, kwargs in (
            ("get", "/api/research/manual-infrastructure", {}),
            ("post", "/api/research/manual-infrastructure",
             {"json": {"type": "bus_stop", "name": "x", "lat": 23, "lon": 90}}),
            ("patch", "/api/research/manual-infrastructure/any", {"json": {"name": "x"}}),
            ("delete", "/api/research/manual-infrastructure/any", {}),
        ):
            with self.subTest(method=method):
                r = getattr(self.client, method)(url, **kwargs)
                self.assertEqual(r.status_code, 500)
                self.assertTrue(r.is_json)
                self.assertIn("unreadable", r.get_json()["error"].lower())
                self.assertNotIn("Traceback", r.get_data(as_text=True))
        self.assertEqual(self.store_path.read_text(encoding="utf-8"), "{broken")

    def test_geometry_line_and_polygon_roundtrip_and_validation(self):
        # Line geometry (e.g. a drawn foot overbridge) via POST.
        r = self.client.post("/api/research/manual-infrastructure", json={
            "type": "foot_overbridge", "name": "API drawn foot overbridge", "notes": "drawn as line",
            "geometry_type": "line", "coords": [[23.2, 90.5], [23.3, 90.7]]})
        self.assertEqual(r.status_code, 201)
        pin = r.get_json()["pin"]
        pid = pin["id"]
        self.assertEqual(pin["geometry_type"], "line")
        self.assertEqual(pin["coords"], [[23.2, 90.5], [23.3, 90.7]])
        self.assertEqual(pin["vertex_count"], 2)
        self.assertEqual((pin["lat"], pin["lon"]), (23.25, 90.6))
        self.assertIs(pin["included_in_statistics"], False)
        # PATCH lat/lon translates the whole line on the server.
        r = self.client.patch(f"/api/research/manual-infrastructure/{pid}", json={"lat": 23.35, "lon": 90.8})
        self.assertEqual(r.status_code, 200)
        moved = r.get_json()["pin"]
        self.assertEqual(moved["coords"], [[23.3, 90.7], [23.4, 90.9]])
        self.assertEqual((moved["lat"], moved["lon"]), (23.35, 90.8))
        # PATCH coords redraws the line.
        r = self.client.patch(f"/api/research/manual-infrastructure/{pid}", json={
            "coords": [[23.0, 90.0], [23.02, 90.02]]})
        self.assertEqual(r.status_code, 200)
        redrawn = r.get_json()["pin"]
        self.assertEqual(redrawn["coords"], [[23.0, 90.0], [23.02, 90.02]])
        self.assertEqual((redrawn["lat"], redrawn["lon"]), (23.01, 90.01))
        # Polygon via POST (explicit closing vertex stripped).
        r = self.client.post("/api/research/manual-infrastructure", json={
            "type": "market", "name": "API drawn market area", "geometry_type": "polygon",
            "coords": [[23.0, 90.0], [23.0, 90.02], [23.02, 90.02], [23.02, 90.0], [23.0, 90.0]]})
        self.assertEqual(r.status_code, 201)
        poly = r.get_json()["pin"]
        self.assertEqual(poly["geometry_type"], "polygon")
        self.assertEqual(poly["vertex_count"], 4)
        self.assertEqual((poly["lat"], poly["lon"]), (23.01, 90.01))
        listed = self.client.get("/api/research/manual-infrastructure").get_json()
        self.assertEqual(listed["count"], 2)
        self.assertEqual(listed["geometry_types"], ["point", "line", "polygon"])
        self.assertIs(listed["included_in_statistics"], False)
        # Invalid geometries return 400 JSON with a coords field message and are not stored.
        for payload, fragment in (
            ({"type": "foot_overbridge", "name": "bad", "geometry_type": "line"}, "required"),
            ({"type": "foot_overbridge", "name": "bad", "geometry_type": "line", "coords": [[23.2, 90.5]]}, "2 distinct"),
            ({"type": "market", "name": "bad", "geometry_type": "polygon",
              "coords": [[23.0, 90.0], [23.0, 90.01], [23.0, 90.02]]}, "straight line"),
            ({"type": "market", "name": "bad", "geometry_type": "circle", "coords": [[23.0, 90.0]]}, "point, line or polygon"),
        ):
            with self.subTest(payload=str(payload)[:70]):
                r = self.client.post("/api/research/manual-infrastructure", json=payload)
                self.assertEqual(r.status_code, 400)
                self.assertTrue(r.is_json)
                self.assertIn(fragment.lower(), r.get_json()["error"].lower())
        r = self.client.post("/api/research/manual-infrastructure",
                             json={"type": "foot_overbridge", "name": "bad", "geometry_type": "line"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("coords", r.get_json()["fields"])
        self.assertEqual(self.client.get("/api/research/manual-infrastructure").get_json()["count"], 2)
        # Invalid redraw leaves the stored line untouched.
        r = self.client.patch(f"/api/research/manual-infrastructure/{pid}", json={"coords": [[23, 90]]})
        self.assertEqual(r.status_code, 400)
        self.assertIn("coords", r.get_json()["fields"])
        after = next(x for x in self.client.get("/api/research/manual-infrastructure").get_json()["pins"] if x["id"] == pid)
        self.assertEqual(after["coords"], [[23.0, 90.0], [23.02, 90.02]])
        # Cleanup round-trip.
        self.assertEqual(self.client.delete(f"/api/research/manual-infrastructure/{pid}").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/research/manual-infrastructure/{poly['id']}").status_code, 200)
        self.assertEqual(self.client.get("/api/research/manual-infrastructure").get_json()["count"], 0)

    def test_manual_pins_never_change_osm_payload(self):
        if PROD_BUNDLE is None:
            self.skipTest(PROD_SKIP_REASON or "Production data/research files not present.")
        before = RA.payload_infrastructure(PROD_BUNDLE)
        r = self.client.post("/api/research/manual-infrastructure", json={
            "type": "market", "name": "Not in OSM market", "lat": 23.5, "lon": 90.5})
        self.assertEqual(r.status_code, 201)
        r = self.client.post("/api/research/manual-infrastructure", json={
            "type": "foot_overbridge", "name": "Not in OSM foot overbridge",
            "geometry_type": "line", "coords": [[23.4, 90.5], [23.5, 90.7]]})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(self.client.get("/api/research/manual-infrastructure").get_json()["count"], 2)
        after = RA.payload_infrastructure(PROD_BUNDLE)
        self.assertEqual(before["headline"], after["headline"])
        self.assertEqual(before["infra_table"], after["infra_table"])
        self.assertEqual(before["trend"], after["trend"])
        self.assertEqual(before["map"]["all_infra_mapped_total"], 2531)
        self.assertEqual(after["map"]["all_infra_mapped_total"], 2531)
        self.assertEqual(before["map"]["infra_layers"], after["map"]["infra_layers"])
        self.assertEqual(after["headline"]["near_crashes"], 932)
        self.assertEqual(after["headline"]["selected_infra_mapped_count"], 360)
        self.assertNotIn("manual_pins", after["map"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
