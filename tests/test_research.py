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
import json
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import research_analysis as RA  # noqa: E402
import research_build_controls as RBC  # noqa: E402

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
        self.assertEqual(c["raw_events_in_files"], 423)
        self.assertEqual(c["events_after_dedupe"], 423)
        self.assertEqual(c["untrusted_events"], 4)
        self.assertEqual(c["spatial_events_used"], 419)
        self.assertEqual(c["excluded_from_spatial"], 4)
        self.assertEqual(c["hotspot_rows"], 33)
        self.assertEqual(c["hotspot_sites"], 22)
        self.assertEqual(self.bundle["available_years"], [2015, 2016, 2017, 2018, 2019])
        self.assertEqual(self.bundle["missing_years"], [2020, 2021, 2022, 2023, 2024, 2025, 2026])
        self.assertEqual(self.bundle["latest_year"], 2019)
        # Trusted spatial flags are internally consistent.
        e = self.events
        self.assertEqual(int(e["spatial_ok"].sum()), int((e["trusted"] & e["spatial_ok"]).sum()))
        self.assertEqual(len(e), 423)
        # Raw accident_type column is preserved verbatim.
        self.assertIn("accident_type", e.columns)
        self.assertIn("category", e.columns)
        self.assertTrue(e["accident_type"].notna().all())

    def test_production_hotspot_sites(self):
        sites = self.bundle["sites"]
        self.assertEqual(len(sites), 22)
        self.assertEqual([s["id"] for s in sites], [f"S{n:02d}" for n in range(1, 23)])
        self.assertEqual(sum(len(s["members"]) for s in sites), 33)
        # Sites are ordered north -> south and each has at most one row per year.
        lats = [s["lat"] for s in sites]
        self.assertEqual(lats, sorted(lats, reverse=True))
        for s in sites:
            self.assertEqual(sorted(s["years_seen"]), sorted(int(y) for y in s["members"]))
            self.assertEqual(len(set(s["years_seen"])), len(s["years_seen"]))
        # Every 2019 hotspot row belongs to exactly one site.
        rows_2019 = [h for h in self.bundle["hotspots"] if h["year"] == 2019]
        assigned = [s for s in sites if 2019 in s["years_seen"]]
        self.assertEqual(len(rows_2019), 7)
        self.assertEqual(len(assigned), 7)

    # ------------------------------------------------------------- infrastructure snapshot
    def test_infrastructure_snapshot_loaded_and_counts_match(self):
        infra = self.infra
        self.assertEqual(infra["status"], "ok")
        self.assertEqual(infra["feature_count"], 4144)
        self.assertEqual(sum(infra["counts_by_type"].values()), 4144)
        self.assertEqual(infra["counts_by_type"]["market"], 385)
        self.assertEqual(infra["counts_by_type"]["school"], 965)
        self.assertEqual(infra["counts_by_type"]["uturn"], 4)
        self.assertEqual(len(infra["features_by_type"]["market"]), 385)
        self.assertEqual(set(RA.INFRA_KEYS) - set(infra["indexes"].keys()), set())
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
        self.assertEqual(len(sites), 22)
        self.assertEqual([c["site_id"] for c in sites], [f"C{n:02d}" for n in range(1, 23)])
        hotspot_ids = [s["id"] for s in self.bundle["sites"]]
        self.assertEqual(sorted(c["matched_site_id"] for c in sites), sorted(hotspot_ids))
        self.assertEqual(raw["counts"]["unmatched_sites"], 0)
        self.assertEqual(raw["counts"]["landcover_status"], {"ok": 22})
        hs_by_id = {s["id"]: s for s in self.bundle["sites"]}
        for c in sites:
            h = hs_by_id[c["matched_site_id"]]
            # 1:1 matching on district + section + setting
            self.assertEqual(c["district"], h["district"], c["site_id"])
            self.assertEqual(c["section"], h["section"], c["site_id"])
            self.assertEqual(c["setting"], h["setting"], c["site_id"])
            self.assertIn(c["district_source"], ("nominatim", "nearest_crash_estimate"))
            # >= 2 km from every hotspot site and from every other control
            for s in self.bundle["sites"]:
                self.assertGreaterEqual(
                    RA.haversine_km(c["lat"], c["lon"], s["lat"], s["lon"]), 2.0 - 1e-6, c["site_id"])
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
        self.assertEqual(h["total_crashes"], 423)
        self.assertEqual(h["rule_classified"], 211)
        self.assertEqual(h["other_crashes"], 212)
        self.assertEqual(h["mixed"], 7)
        self.assertEqual(h["unspecified"], 205)
        self.assertEqual(h["empty"], 0)
        self.assertEqual(h["raw_unique_values"], 104)
        self.assertEqual(sum(h["basis"].values()), 423)
        self.assertEqual([r["key"] for r in p["category_table"]], RA.CATEGORY_ORDER)
        self.assertEqual(sum(r["crashes"] for r in p["category_table"]), 423)
        by_key = {r["key"]: r for r in p["category_table"]}
        self.assertEqual(by_key["pedestrian"]["crashes"], 110)
        self.assertEqual(by_key["loss_of_control"]["crashes"], 54)
        self.assertEqual(by_key["head_on"]["crashes"], 16)
        self.assertEqual(by_key["rear_end"]["crashes"], 16)
        self.assertEqual(by_key["run_off_road"]["crashes"], 11)
        self.assertEqual(by_key["motorcycle"]["crashes"], 4)
        self.assertEqual(by_key["sideswipe"]["crashes"], 0)
        self.assertEqual(by_key["other"]["crashes"], 212)
        self.assertEqual(sum(by_key[k]["crashes"] for k in RA.CATEGORY_ORDER), 423)
        self.assertEqual(by_key["other"]["basis_rule"], 0)
        # Raw table: every distinct raw wording preserved, counts sum to total crashes
        raw = p["raw_table"]
        self.assertEqual(len(raw), 104)
        self.assertEqual(sum(r["crashes"] for r in raw), 423)
        self.assertEqual(len(set(r["raw"] for r in raw)), 104)
        self.assertTrue(all(r["raw"] == r["raw"].strip() or r["raw"] == "(empty)" for r in raw))
        # The raw column itself is untouched in the bundle (spot-check a mixed wording)
        mixed_rows = [r for r in raw if r["basis"] == "mixed"]
        self.assertEqual(len(mixed_rows), 7)
        for r in mixed_rows:
            self.assertEqual(r["category"], "other")
            self.assertTrue(r["reason"])
        # Trend covers the full 2015–2026 window with missing years left as gaps
        tr = p["trend"]
        self.assertEqual(tr["labels"], [str(y) for y in range(2015, 2027)])
        self.assertEqual(tr["totals"][:5], [25, 104, 95, 100, 99])
        self.assertEqual(tr["totals"][5:], [None] * 7)
        self.assertEqual(tr["available"], [True] * 5 + [False] * 7)
        for s in tr["series"]:
            self.assertEqual(len(s["counts"]), 12)
            self.assertEqual(s["counts"][5:], [None] * 7)
        self.assertEqual(sum(tr["series"][0]["counts"][:5]), by_key["pedestrian"]["crashes"])
        self.assertEqual(sum(tr["totals"][:5]), 423)
        # District comparison sums to total crashes
        self.assertEqual(sum(d["crashes"] for d in p["by_district"]), 423)
        # selected_year_missing flags absent years and leaves year slice empty
        pm = RA.payload_accident_types(self.bundle, year=2023)
        self.assertTrue(pm["headline"]["selected_year_missing"])
        self.assertEqual(pm["headline"]["total_crashes"], 0)
        self.assertEqual(pm["category_table"][0]["crashes"], 0)
        self.assertEqual(pm["raw_table"], [])
        self.assertEqual(pm["trend"]["totals"][:5], [25, 104, 95, 100, 99])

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
        self.assertEqual(h["hotspot_sites_total"], 22)
        self.assertEqual(h["control_sites_total"], 22)
        self.assertEqual(h["matched_pairs_total"], 22)
        self.assertEqual(h["pairs_in_view"], 22)
        self.assertEqual(h["landcover_pairs_available"], 22)
        self.assertEqual(h["mapped_features_total"], 4144)
        self.assertEqual(h["crash_level_crashes"], 419)
        self.assertEqual(len(p["pairs"]), 22)
        self.assertEqual([pr["pair_id"] for pr in p["pairs"]], [f"P{n:02d}" for n in range(1, 23)])
        for pr in p["pairs"]:
            hs, ct = pr["hotspot"], pr["control"]
            self.assertEqual(pr["district"], ct["district"])
            self.assertGreaterEqual(pr["separation_km"], 2.0 - 1e-6, pr["pair_id"])
            self.assertEqual(set(hs["infra"].keys()), {"250", "500", "1000"})
            self.assertEqual(set(ct["infra"].keys()), {"250", "500", "1000"})
            self.assertEqual(len(hs["infra"]["500"]), len(RA.INFRA_KEYS))
            self.assertEqual(len(ct["infra"]["500"]), len(RA.INFRA_KEYS))
            self.assertTrue(pr["pair_id"])
        # 22 hotspot sites are 1:1 with the 22 controls
        hs_ids = [pr["hotspot"]["site_id"] for pr in p["pairs"]]
        ct_ids = [pr["control"]["site_id"] for pr in p["pairs"]]
        self.assertEqual(sorted(hs_ids), [f"S{n:02d}" for n in range(1, 23)])
        self.assertEqual(sorted(ct_ids), [f"C{n:02d}" for n in range(1, 23)])
        self.assertEqual(len(set(hs_ids)), 22)
        self.assertEqual(len(set(ct_ids)), 22)
        # Comparison groups: 4 road geometry (1 context-only), 36 infra, 9 landcover, 4 crash burden
        groups = {g["key"]: g["count"] for g in p["comparison_groups"]}
        self.assertEqual(groups, {"road_geometry": 4, "infrastructure": 36,
                                  "landcover": 9, "crash_burden": 4})
        comps = p["comparisons"]
        self.assertEqual(len(comps), 53)
        self.assertEqual(sum(1 for c in comps if c["group"] == "landcover"), 9)
        for c in comps:
            if c["group"] == "landcover":
                self.assertEqual(c["n_available"], 22)
            self.assertEqual(c["n_pairs"], 22)
            self.assertIn("valid", c["test"])
            if c["test"]["valid"]:
                self.assertIsNotNone(c["test"]["p"])
                self.assertGreaterEqual(c["test"]["p"], 0.0)
                self.assertLessEqual(c["test"]["p"], 1.0)
            else:
                self.assertTrue(c["test"].get("reason"))
        # n1_nearest_m is context-only and NOT counted as a valid test
        n1 = [c for c in comps if c["key"] == "n1_nearest_m"][0]
        self.assertTrue(n1.get("context_only"))
        self.assertFalse(n1["test"]["valid"])
        self.assertIn("context only", n1["test"]["reason"].lower())
        # Counts are derived from the tests themselves
        valid = [c for c in comps if c["test"]["valid"]]
        sig = [c for c in valid if c["test"]["p"] < 0.05]
        self.assertEqual(h["valid_tests"], len(valid))
        self.assertEqual(h["significant_tests_p05"], len(sig))
        self.assertEqual(h["valid_tests"], 34)
        self.assertEqual(h["significant_tests_p05"], 14)
        # Key production results (two-sided paired Wilcoxon)
        by_key = {c["key"]: c for c in comps}
        bld = by_key["landcover_building"]
        self.assertAlmostEqual(bld["hotspot"]["median"], 7.815, places=2)
        self.assertAlmostEqual(bld["control"]["median"], 3.29, places=2)
        self.assertAlmostEqual(bld["test"]["p"], 0.01409, places=4)
        crop = by_key["landcover_cropland"]
        self.assertAlmostEqual(crop["hotspot"]["median"], 18.235, places=2)
        self.assertAlmostEqual(crop["control"]["median"], 39.975, places=2)
        self.assertAlmostEqual(crop["test"]["p"], 0.00126, places=4)
        mkt = by_key["infra_market_250m"]
        self.assertAlmostEqual(mkt["test"]["p"], 0.00195, places=4)
        area = by_key["area_crashes_all"]
        self.assertTrue(area["selection_related"])
        self.assertAlmostEqual(area["hotspot"]["median"], 9.5, places=2)
        self.assertAlmostEqual(area["control"]["median"], 2.0, places=2)
        self.assertAlmostEqual(area["test"]["p"], 0.00008, places=5)
        # Unavailable metrics explicitly declared, never zero-filled
        unavailable_keys = {u["key"] for u in p["unavailable_metrics"]}
        self.assertTrue({"road_width_m", "median_width_m", "traffic_volume", "speed_limit"} <= unavailable_keys)
        for u in p["unavailable_metrics"]:
            self.assertTrue(u["reason"].lower().startswith("not available"))
        # Crash-level in/out contrast
        cl = p["crash_level"]
        self.assertEqual(cl["crashes_used"], 419)
        self.assertEqual(cl["excluded_untrusted"], 4)
        g = {x["key"]: x for x in cl["groups"]}
        self.assertEqual(g["in"]["crashes"], 174)
        self.assertEqual(g["out"]["crashes"], 245)
        self.assertEqual(g["in"]["crashes"] + g["out"]["crashes"], cl["crashes_used"])
        self.assertAlmostEqual(g["in"]["deaths_per_100_crashes"], 242.0, places=1)
        self.assertAlmostEqual(g["out"]["deaths_per_100_crashes"], 182.9, places=1)
        self.assertTrue(cl["tests"]["category_mix"]["valid"])
        self.assertTrue(cl["tests"]["deaths_per_crash"]["valid"])
        self.assertAlmostEqual(cl["tests"]["deaths_per_crash"]["p"], 0.00075, places=5)
        self.assertAlmostEqual(cl["tests"]["severity"]["p"], 0.00044, places=5)
        # Strata summaries
        self.assertEqual({r["value"]: r["pairs"] for r in p["strata"]["by_district"]},
                         {"Chattogram": 4, "Cumilla": 10, "Dhaka": 1, "Feni": 2,
                          "Munshiganj": 3, "Narayanganj": 2})
        self.assertEqual({r["value"]: r["pairs"] for r in p["strata"]["by_section"]},
                         {"central": 3, "north": 15, "south": 4})
        self.assertEqual({r["value"]: r["pairs"] for r in p["strata"]["by_setting"]},
                         {"rural": 9, "urban": 13})
        # Map payload keeps hotspot, controls and trusted crash points separate
        self.assertEqual(len(p["map"]["hotspots"]), 22)
        self.assertEqual(len(p["map"]["controls"]), 22)
        self.assertEqual(len(p["map"]["links"]), 22)
        self.assertEqual(len(p["map"]["crashes"]), 419)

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
        self.assertEqual(p4["headline"]["pairs_in_view"], 22)
        # When control_sites.json is missing the crash-level contrast still works
        b = dict(self.bundle)
        b["controls"] = {"status": "unavailable", "reason": "No control-site file found."}
        pu = RA.payload_hotspot_controls(b)
        self.assertFalse(pu["available"])
        self.assertIn("No control-site file", pu["reason"])
        self.assertEqual(pu["pairs"], [])
        self.assertEqual(pu["comparisons"], [])
        self.assertEqual(pu["headline"]["pairs_in_view"], 0)
        self.assertEqual([g["crashes"] for g in pu["crash_level"]["groups"]], [174, 245])
        self.assertEqual(len(pu["map"]["crashes"]), 419)

    # ------------------------------------------------------------- Feature 3
    def test_feature3_sites_status_and_rankings(self):
        p = RA.payload_hotspot_trends(self.bundle)
        h = p["headline"]
        self.assertEqual(h["sites_total"], 22)
        self.assertEqual(h["sites_in_view"], 22)
        self.assertEqual(h["focus_year"], 2019)
        self.assertTrue(h["focus_year_available"])
        self.assertEqual(h["hotspots_in_focus_year"], 7)
        self.assertEqual(h["status_counts_all"],
                         {"persistent": 1, "declining": 2, "emerging": 4, "disappeared": 15, "no_data": 0})
        self.assertEqual(h["status_counts_filtered"], h["status_counts_all"])
        self.assertEqual(h["new_site_ids"], ["S10", "S14", "S15", "S18"])
        self.assertEqual(h["dropped_site_ids"], ["S02", "S03", "S09", "S19"])
        self.assertEqual(h["prev_year"], 2018)
        self.assertEqual(h["latest_year"], 2019)
        self.assertAlmostEqual(h["area_share_of_n1_focus_pct"], 52.5, places=1)
        self.assertEqual(h["area_radius_km"], 1.0)
        self.assertEqual(h["match_km"], 1.0)
        # 12 yearly rankings, 5 built + 7 explicit no-data rows
        yr = p["yearly_rankings"]
        self.assertEqual([r["year"] for r in yr], list(range(2015, 2027)))
        self.assertEqual([r["available"] for r in yr], [True] * 5 + [False] * 7)
        self.assertEqual([r["count"] for r in yr], [5, 7, 7, 7, 7, 0, 0, 0, 0, 0, 0, 0])
        for r in yr[:5]:
            self.assertEqual(len(r["hotspots"]), r["count"])
            self.assertEqual([x["rank"] for x in r["hotspots"]], list(range(1, r["count"] + 1)))
            for x in r["hotspots"]:
                self.assertIn("area_crashes", x)
                self.assertIn("site_id", x)
        for r in yr[5:]:
            self.assertEqual(r["hotspots"], [])
            self.assertIsNone(r["n1_crashes"])
            self.assertIsNone(r["tracked"])
        # Focus year
        fy = p["focus_year"]
        self.assertEqual(fy["year"], 2019)
        self.assertEqual(fy["count"], 7)
        self.assertEqual(len(fy["hotspots"]), 7)
        self.assertEqual(fy["n1_crashes"], 99)
        self.assertEqual(fy["n1_deaths"], 223)
        self.assertEqual(fy["n1_injuries"], 371)
        self.assertEqual(fy["tracked"]["crashes"], 52)
        self.assertEqual(fy["tracked"]["deaths"], 139)
        self.assertEqual(fy["tracked"]["injuries"], 199)
        # Sites and yearly matrix
        sites = p["sites"]
        self.assertEqual(len(sites), 22)
        for s in sites:
            self.assertEqual(len(s["yearly"]), 12)
            self.assertEqual([y["year"] for y in s["yearly"]], list(range(2015, 2027)))
            self.assertEqual(sorted(s["yearly"][i]["year"] for i in range(12)), list(range(2015, 2027)))
            missing = [y for y in s["yearly"] if y["year"] >= 2020]
            self.assertTrue(all((not y["available"]) and y["area_crashes"] is None for y in missing))
            self.assertEqual(set(s["profile"]["infra"].keys()), {"250", "500", "1000"})
            self.assertEqual(s["status"], RA.compute_site_status(s, 2019, self.bundle["available_years"]))
            self.assertIn("status_note", s)
            if s["status"] == "disappeared":
                self.assertIn("not proof of safety", s["status_note"].lower())
                # Area counts for the latest available year are still reported.
                self.assertIsNotNone(s["area_latest_crashes"])
                self.assertEqual(s["area_latest_year"], 2019)
        # n1_by_year covers all 12 years
        n1 = p["n1_by_year"]
        self.assertEqual(len(n1), 12)
        self.assertEqual([r["year"] for r in n1], list(range(2015, 2027)))
        self.assertEqual([r["crashes"] for r in n1[:5]], [25, 104, 95, 100, 99])
        self.assertTrue(all(r["crashes"] is None and not r["available"] for r in n1[5:]))
        # Tracked trend
        tt = p["tracked_trend"]
        self.assertEqual(tt["labels"], [str(y) for y in range(2015, 2027)])
        self.assertEqual([b["crashes"] for b in tt["by_year"][:5]], [15, 50, 55, 51, 52])
        self.assertTrue(all(b["crashes"] is None for b in tt["by_year"][5:]))
        # Status definitions exposed for the UI
        self.assertEqual([d["key"] for d in p["status_definitions"]],
                         ["persistent", "declining", "emerging", "disappeared", "no_data"])
        # UI helper options (category definitions, infra types) are present in payload
        self.assertEqual(len(p["options"]["categories"]), 8)
        self.assertEqual(len(p["options"]["infra_types"]), 12)

    def test_feature3_filters_and_missing_year(self):
        p = RA.payload_hotspot_trends(self.bundle, year=2019, only="hotspots")
        self.assertEqual(p["headline"]["sites_in_view"], 7)
        self.assertEqual(sorted(s["id"] for s in p["sites"]),
                         ["S10", "S11", "S14", "S15", "S16", "S17", "S18"])
        pe = RA.payload_hotspot_trends(self.bundle, status="emerging")
        self.assertEqual(pe["headline"]["sites_in_view"], 4)
        self.assertTrue(all(s["status"] == "emerging" for s in pe["sites"]))
        self.assertEqual(pe["headline"]["status_counts_filtered"]["emerging"], 4)
        self.assertEqual(pe["headline"]["status_counts_filtered"]["disappeared"], 0)
        pd = RA.payload_hotspot_trends(self.bundle, district="Dhaka")
        self.assertTrue(all(s["district"] == "Dhaka" for s in pd["sites"]))
        self.assertGreater(pd["headline"]["sites_in_view"], 0)
        # Year with no built dataset: focus year empty; latest-year status still shown;
        # trend and rankings keep the 12-year timeline with No data rows.
        pm = RA.payload_hotspot_trends(self.bundle, year=2023)
        self.assertEqual(pm["filters"]["year"], 2023)
        self.assertFalse(pm["filters"]["focus_year_available"])
        self.assertFalse(pm["focus_year"]["available"])
        self.assertEqual(pm["focus_year"]["count"], 0)
        self.assertEqual(pm["focus_year"]["hotspots"], [])
        self.assertEqual(pm["focus_year"]["year"], 2023)
        self.assertEqual(pm["headline"]["status_counts_filtered"],
                         {"persistent": 1, "declining": 2, "emerging": 4, "disappeared": 15, "no_data": 0})
        self.assertEqual(pm["headline"]["new_site_ids"], [])
        self.assertEqual(pm["headline"]["dropped_site_ids"], [])
        self.assertEqual(len(pm["tracked_trend"]["labels"]), 12)
        self.assertEqual([b["crashes"] for b in pm["tracked_trend"]["by_year"][:5]], [15, 50, 55, 51, 52])
        row_2023 = [r for r in pm["yearly_rankings"] if r["year"] == 2023][0]
        self.assertFalse(row_2023["available"])
        self.assertEqual(row_2023["hotspots"], [])
        # All-year (ok) selection and invalid fallbacks
        pa = RA.payload_hotspot_trends(self.bundle, year="all", status="bogus", only="bogus",
                                       district="", section="bogus")
        self.assertEqual(pa["filters"]["year"], 2019)
        self.assertEqual(pa["filters"]["status"], "all")
        self.assertEqual(pa["filters"]["only"], "all")
        self.assertEqual(pa["filters"]["district"], "all")
        self.assertEqual(pa["filters"]["section"], "all")

    # ------------------------------------------------------------- Feature 4
    def test_feature4_infrastructure_spatial_association(self):
        p = RA.payload_infrastructure(self.bundle)
        self.assertTrue(p["available"])
        h = p["headline"]
        self.assertEqual(h["crashes_in_view"], 423)
        self.assertEqual(h["spatial_crashes_used"], 419)
        self.assertEqual(h["excluded_untrusted"], 4)
        self.assertEqual(h["excluded_invalid_coordinates"], 0)
        self.assertEqual(h["selected_infra"], "market")
        self.assertEqual(h["selected_threshold_m"], 500)
        self.assertEqual(h["near_crashes"], 250)
        self.assertAlmostEqual(h["near_share_pct"], 59.7, places=1)
        self.assertEqual(h["near_deaths"], 508)
        self.assertEqual(h["near_injuries"], 767)
        self.assertEqual(h["selected_infra_mapped_count"], 385)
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
                self.assertLessEqual(nb["crashes"], 419)
                self.assertEqual(sum(nb["categories"].values()), nb["crashes"])
                self.assertGreaterEqual(nb["fatal_crashes"], 0)
                self.assertLessEqual(nb["fatal_crashes"], nb["crashes"])
            # Monotone in distance threshold
            counts = [r["near"][t]["crashes"] for t in ("100", "250", "500", "1000")]
            self.assertEqual(counts, sorted(counts))
            self.assertTrue(r["coverage_note"])
            self.assertEqual(r["low_coverage"], r["key"] in RA.LOW_COVERAGE_TYPES)
        by_key = {r["key"]: r for r in tbl}
        self.assertEqual(by_key["market"]["near"]["500"]["crashes"], 250)
        self.assertEqual(by_key["bus_stop"]["near"]["500"]["crashes"], 218)
        self.assertEqual(by_key["school"]["near"]["500"]["crashes"], 237)
        self.assertEqual(by_key["uturn"]["mapped_count"], 4)
        # Medians (km) for key infrastructure types
        self.assertAlmostEqual(by_key["bus_stop"]["nearest_km"]["median"], 0.383, places=2)
        self.assertAlmostEqual(by_key["market"]["nearest_km"]["median"], 0.358, places=2)
        self.assertAlmostEqual(by_key["school"]["nearest_km"]["median"], 0.417, places=2)
        self.assertAlmostEqual(by_key["fuel_station"]["nearest_km"]["median"], 0.48, places=2)
        self.assertAlmostEqual(by_key["bridge"]["nearest_km"]["median"], 0.73, places=2)
        self.assertAlmostEqual(by_key["foot_overbridge"]["nearest_km"]["median"], 1.627, places=2)
        self.assertAlmostEqual(by_key["railway_crossing"]["nearest_km"]["median"], 8.02, places=2)
        # Selected comparison for the default view
        sel = p["selected"]
        self.assertEqual(sel["infra"], "market")
        self.assertEqual(sel["threshold_m"], 500)
        self.assertEqual(sel["near_crashes"], 250)
        self.assertTrue(sel["low_coverage"])
        self.assertIn("spatial association", sel["mix_test_note"].lower())
        mt = sel["mix_test"]
        self.assertTrue(mt["valid"])
        self.assertAlmostEqual(mt["chi2"], 9.84, places=2)
        self.assertAlmostEqual(mt["p"], 0.1317, places=4)
        # Crash-level summary tables agree with the trusted spatial total
        all_cat = [r for r in p["by_category"] if r["key"] == "all"][0]
        self.assertEqual(all_cat["all_crashes"], 419)
        self.assertEqual(sum(r["all_crashes"] for r in p["by_category"] if r["key"] != "all"), 419)
        self.assertEqual(sum(r["crashes"] for r in p["by_district"]), 419)
        self.assertEqual(sum(r["crashes"] for r in p["by_hotspot"]), 419)
        self.assertAlmostEqual(all_cat["near_share_pct"], 59.7, places=1)
        # Trend across 2015–2026 ignores the year filter; missing years are None
        tr = p["trend"]
        self.assertEqual(tr["years"], list(range(2015, 2027)))
        self.assertEqual(tr["labels"], [str(y) for y in range(2015, 2027)])
        self.assertEqual(tr["available"], [True] * 5 + [False] * 7)
        self.assertEqual(len(tr["thresholds"]), 4)
        for t in ("100", "250", "500", "1000"):
            block = tr["thresholds"][t]
            self.assertEqual(len(block["near"]), 12)
            self.assertEqual(len(block["total"]), 12)
            self.assertEqual(len(block["near_deaths"]), 12)
            self.assertEqual(len(block["near_injuries"]), 12)
            self.assertEqual(block["near"][5:], [None] * 7)
            self.assertEqual(block["total"][5:], [None] * 7)
            self.assertEqual(block["total"][:5], [25, 104, 95, 97, 98])
            self.assertTrue(all(a <= b for a, b in zip(block["near"][:5], block["total"][:5])))
        self.assertEqual(tr["thresholds"]["500"]["near"][:5], [16, 56, 58, 53, 67])
        # Map keeps crashes and mapped features separate
        m = p["map"]
        self.assertEqual(len(m["crashes"]), 419)
        self.assertEqual(len(m["infra_features"]), 385)
        self.assertEqual(m["selected_infra"], "market")
        self.assertEqual(m["threshold_m"], 500)
        self.assertEqual(m["infra_mapped_total"], 385)  # selected type (market) features on map
        self.assertEqual(h["infra_snapshot"]["feature_count"], 4144)
        # Limitations shown with the results
        lim = " ".join(p["limitations"]).lower()
        self.assertIn("spatial association only", lim)
        self.assertIn("no traffic-volume", lim)
        self.assertEqual(len(p["options"]["categories"]), 8)
        self.assertEqual(len(p["options"]["infra_types"]), 12)
        self.assertEqual([t["value"] for t in p["options"]["thresholds"]], [100, 250, 500, 1000])

    def test_feature4_filters_thresholds_and_missing_year(self):
        p = RA.payload_infrastructure(self.bundle, infra="bridge")
        self.assertEqual(p["filters"]["infra"], "bridge")
        self.assertEqual(p["headline"]["selected_infra"], "bridge")
        self.assertEqual(p["headline"]["near_crashes"], 153)
        self.assertEqual(p["filters"]["threshold"], 500)
        pb = RA.payload_infrastructure(self.bundle, infra="bus_stop", threshold=250, year=2019)
        self.assertEqual(pb["filters"]["threshold"], 250)
        self.assertEqual(pb["headline"]["selected_threshold_m"], 250)
        self.assertEqual(pb["headline"]["selected_infra"], "bus_stop")
        self.assertEqual(pb["headline"]["crashes_in_view"], 99)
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
        self.assertGreaterEqual(p1000["headline"]["near_crashes"], 250)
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
        self.assertEqual(len(pd["infra_table"]), 12)
        # Missing year: crash view empty, map empty, trend intact with explicit No data gaps
        pm = RA.payload_infrastructure(self.bundle, year=2023)
        self.assertEqual(pm["filters"]["year"], 2023)
        self.assertTrue(pm["filters"]["selected_year_missing"])
        self.assertTrue(pm["headline"]["selected_year_missing"])
        self.assertEqual(pm["headline"]["crashes_in_view"], 0)
        self.assertEqual(pm["headline"]["spatial_crashes_used"], 0)
        self.assertEqual(pm["headline"]["near_crashes"], 0)
        self.assertEqual(pm["map"]["crashes"], [])
        self.assertEqual(len(pm["map"]["infra_features"]), 385)
        self.assertEqual(pm["selected"]["mix_test"]["valid"], False)
        self.assertIn("No crashes", pm["selected"]["mix_test"]["reason"])
        self.assertEqual(pm["trend"]["years"], list(range(2015, 2027)))
        self.assertEqual(pm["trend"]["thresholds"]["500"]["near"][:5], [16, 56, 58, 53, 67])
        self.assertEqual(pm["trend"]["thresholds"]["500"]["near"][5:], [None] * 7)
        all_cat = [r for r in pm["by_category"] if r["key"] == "all"][0]
        self.assertEqual(all_cat["all_crashes"], 0)
        self.assertEqual(pm["by_district"], [])
        # Unavailable infrastructure snapshot degrades explicitly
        b = dict(self.bundle)
        b["infra"] = {"status": "unavailable", "reason": "No OSM infrastructure snapshot found."}
        pu = RA.payload_infrastructure(b)
        self.assertFalse(pu["available"])
        self.assertIn("No OSM infrastructure", pu["reason"])
        self.assertEqual(pu["infra_table"], [])
        self.assertIsNone(pu["selected"])
        self.assertEqual(pu["headline"]["infra_available"], False)

    # ------------------------------------------------------------- Hub
    def test_research_hub_payload(self):
        p = RA.payload_research_hub(self.bundle)
        self.assertEqual(p["period"], {"start": 2015, "end": 2026})
        self.assertEqual(p["available_years"], [2015, 2016, 2017, 2018, 2019])
        self.assertEqual(p["missing_years"], [2020, 2021, 2022, 2023, 2024, 2025, 2026])
        self.assertEqual(p["latest_year"], 2019)
        self.assertEqual(len(p["year_catalog"]), 12)
        self.assertEqual([c["year"] for c in p["year_catalog"]], list(range(2015, 2027)))
        self.assertEqual([c["available"] for c in p["year_catalog"]], [True] * 5 + [False] * 7)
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
        self.assertEqual(dq["counts"]["events_after_dedupe"], 423)
        self.assertEqual(dq["counts"]["hotspot_sites"], 22)
        self.assertEqual(dq["infrastructure"]["feature_count"], 4144)
        self.assertEqual(dq["controls"]["status"], "ok")
        self.assertEqual(dq["controls"]["counts"]["controls"], 22)
        self.assertEqual(dq["controls"]["counts"]["unmatched_sites"], 0)
        self.assertEqual(dq["controls"]["district_source_counts"],
                         {"nominatim": 21, "nearest_crash_estimate": 1})
        self.assertEqual(dq["duplicates_removed"], 0)
        self.assertEqual(dq["read_errors"], [])
        self.assertEqual(p["sources"]["infrastructure"]["status"], "ok")
        self.assertEqual(p["sources"]["controls"]["status"], "ok")
        self.assertEqual(p["rules"]["site_match_km"], 1.0)
        self.assertEqual(p["rules"]["thresholds_m"], [100, 250, 500, 1000])
        self.assertEqual(p["rules"]["trusted_only_for_spatial"], True)
        self.assertEqual(p["meta"]["missing_years"], [2020, 2021, 2022, 2023, 2024, 2025, 2026])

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
                                         "chartProxProfile", "infraTableWrap", "research-tabs"],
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
        self.assertEqual(ov["latest_year"], 2019)

        r = self.client.get("/api/research/accident-types")
        self.assertEqual(r.status_code, 200)
        f1 = r.get_json()
        self.assertEqual(f1["headline"]["total_crashes"], 423)
        self.assertEqual(len(f1["raw_table"]), 104)

        r = self.client.get("/api/research/accident-types?year=2019&district=Dhaka&category=pedestrian&hotspot=in")
        self.assertEqual(r.status_code, 200)
        f1f = r.get_json()
        self.assertEqual(f1f["filters"], {"year": 2019, "district": "Dhaka", "category": "pedestrian",
                                          "hotspot": "in", "selected_year_missing": False})

        r = self.client.get("/api/research/accident-types?year=2023")
        self.assertEqual(r.status_code, 200)
        f1m = r.get_json()
        self.assertTrue(f1m["headline"]["selected_year_missing"])
        self.assertEqual(f1m["headline"]["total_crashes"], 0)

        r = self.client.get("/api/research/hotspots-vs-controls")
        self.assertEqual(r.status_code, 200)
        f2 = r.get_json()
        self.assertTrue(f2["available"])
        self.assertEqual(f2["headline"]["pairs_in_view"], 22)
        self.assertEqual(f2["headline"]["valid_tests"], 34)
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
        self.assertEqual(len(f3["sites"]), 22)
        self.assertEqual(f3["focus_year"]["count"], 7)
        self.assertIn("categories", f3["options"])
        self.assertIn("infra_types", f3["options"])

        r = self.client.get("/api/research/hotspot-trends?year=2023")
        self.assertEqual(r.status_code, 200)
        f3m = r.get_json()
        self.assertFalse(f3m["focus_year"]["available"])
        self.assertEqual(f3m["focus_year"]["count"], 0)

        r = self.client.get("/api/research/infrastructure")
        self.assertEqual(r.status_code, 200)
        f4 = r.get_json()
        self.assertTrue(f4["available"])
        self.assertEqual(f4["headline"]["spatial_crashes_used"], 419)
        self.assertEqual(f4["headline"]["near_crashes"], 250)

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
        self.assertTrue(f4m["filters"]["selected_year_missing"])
        self.assertEqual(f4m["headline"]["crashes_in_view"], 0)
        self.assertEqual(f4m["map"]["crashes"], [])
        self.assertEqual(len(f4m["trend"]["thresholds"]["500"]["near"]), 12)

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
