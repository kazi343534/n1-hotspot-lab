#!/usr/bin/env python3
"""Fill the annual OSM snapshot tables in docs/methodology.html and print the PDF.

Run from the repository root or anywhere:
    ../n1env/bin/python3 docs/build_methodology_pdf.py
"""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "research"
DOCS = ROOT / "docs"
TEMPLATE = DOCS / "methodology.html"
FILLED = DOCS / "methodology_filled.html"
PDF = DOCS / "N1_Hotspot_Lab_Methodology.pdf"
DOWNLOADS_COPY = ROOT.parent / "N1_Hotspot_Lab_Methodology.pdf"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

INFRA_KEYS = [
    ("flyover", "Flyover"),
    ("foot_overbridge", "Foot overbridge"),
    ("uturn", "U-turn"),
    ("bridge", "Bridge"),
    ("toll_plaza", "Toll plaza"),
    ("intersection", "Intersection"),
    ("railway_crossing", "Railway crossing"),
    ("bus_stop", "Bus stop"),
    ("market", "Market"),
    ("school", "School"),
    ("fuel_station", "Fuel station"),
    ("commercial_area", "Commercial area"),
]
CONTEXT_KEYS = ["_residential", "_place_town"]
YEARS = list(range(2015, 2027))


def snapshot_path(year: int) -> Path:
    return DATA / ("infrastructure_osm.json" if year == 2026 else f"infrastructure_osm_{year}.json")


def load_snapshot(year: int) -> dict | None:
    path = snapshot_path(year)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def extract_date(d: dict) -> str:
    stamps = d.get("osm_base_timestamps") or []
    if stamps and stamps[0]:
        return str(stamps[0])[:10]
    name = str((d.get("pbf") or {}).get("file") or d.get("source_file") or "")
    m = re.search(r"-(\d{6})\.osm\.pbf", name)
    if m:
        return f"20{m.group(1)[:2]}-{m.group(1)[2:4]}-{m.group(1)[4:6]}"
    return "—"


def extract_name(d: dict) -> str:
    return str((d.get("pbf") or {}).get("file") or d.get("source_file") or "—")


def fmt(n) -> str:
    try:
        return f"{int(n):,}"
    except (TypeError, ValueError):
        return "—"


def build_year_table(snaps: dict[int, dict | None]) -> str:
    rows = []
    total_mapped = total_phys = total_raw = total_removed = 0
    for y in YEARS:
        d = snaps.get(y)
        if not d:
            rows.append(
                f"<tr><td><b>{y}</b></td><td>—</td><td>—</td><td>—</td>"
                f"<td class='num'>—</td><td class='num'>—</td><td class='num'>—</td>"
                f"<td class='num'>—</td><td class='num'>—</td></tr>"
            )
            continue
        counts = d.get("counts_by_type") or {}
        raw_counts = d.get("raw_counts_by_type") or {}
        mapped = sum(int(counts.get(k) or 0) for k, _ in INFRA_KEYS)
        physical = int(d.get("counts_total") or (mapped + sum(int(counts.get(k) or 0) for k in CONTEXT_KEYS)))
        raw = int(d.get("raw_counts_total") or (physical + int((d.get("dedupe") or {}).get("removed_total") or 0)))
        removed = max(raw - physical, 0)
        rail = int(counts.get("railway_crossing") or 0)
        rail_raw = int(raw_counts.get("railway_crossing") or 0)
        total_mapped += mapped
        total_phys += physical
        total_raw += raw
        total_removed += removed
        fname = snapshot_path(y).name
        rows.append(
            f"<tr><td><b>{y}</b></td><td><code>{html.escape(fname)}</code></td>"
            f"<td><code>{html.escape(extract_name(d))}</code></td><td>{extract_date(d)}</td>"
            f"<td class='num'>{fmt(mapped)}</td><td class='num'>{fmt(physical)}</td>"
            f"<td class='num'>{fmt(raw)}</td><td class='num'>{fmt(removed)}</td>"
            f"<td class='num'>{fmt(rail)} / {fmt(rail_raw)}</td></tr>"
        )
    rows.append(
        f"<tr><th colspan='4'>Total across 12 snapshots</th><th class='num'>{fmt(total_mapped)}</th>"
        f"<th class='num'>{fmt(total_phys)}</th><th class='num'>{fmt(total_raw)}</th>"
        f"<th class='num'>{fmt(total_removed)}</th><td>—</td></tr>"
    )
    return (
        "<table class='small-table'>"
        "<thead><tr><th>Year</th><th>Snapshot file</th><th>Geofabrik extract</th><th>Data date</th>"
        "<th class='num'>Mapped (12 types)</th><th class='num'>Physical (incl. context)</th>"
        "<th class='num'>Raw elements</th><th class='num'>Merged / removed</th>"
        "<th class='num'>Railway crossing (mapped / raw)</th></tr></thead>"
        "<tbody>" + "".join(rows) + "</tbody></table>"
    )


def build_type_table(snaps: dict[int, dict | None]) -> str:
    head = "".join(f"<th class='num'>{y}</th>" for y in YEARS)
    rows = []
    for key, label in INFRA_KEYS:
        cells = []
        for y in YEARS:
            d = snaps.get(y)
            if not d:
                cells.append("<td class='num'>—</td>")
            else:
                val = int((d.get("counts_by_type") or {}).get(key) or 0)
                cells.append(f"<td class='num'>{fmt(val)}</td>")
        rows.append(f"<tr><th>{html.escape(label)}</th>{''.join(cells)}</tr>")
    totals = []
    for y in YEARS:
        d = snaps.get(y)
        if not d:
            totals.append("<td class='num'>—</td>")
        else:
            mapped = sum(int((d.get("counts_by_type") or {}).get(k) or 0) for k, _ in INFRA_KEYS)
            totals.append(f"<td class='num'><b>{fmt(mapped)}</b></td>")
    rows.append(f"<tr><th>All 12 types (mapped)</th>{''.join(totals)}</tr>")
    return (
        "<table class='small-table'>"
        f"<thead><tr><th>Infrastructure type</th>{head}</tr></thead>"
        "<tbody>" + "".join(rows) + "</tbody></table>"
    )


def main() -> int:
    if not TEMPLATE.exists():
        print(f"Missing {TEMPLATE}", file=sys.stderr)
        return 1
    snaps = {y: load_snapshot(y) for y in YEARS}
    missing = [y for y, d in snaps.items() if d is None]
    src = TEMPLATE.read_text(encoding="utf-8")
    year_table = build_year_table(snaps)
    type_table = build_type_table(snaps)
    if "<!--ANNUAL_SNAPSHOT_TABLE-->" not in src:
        print("Placeholder <!--ANNUAL_SNAPSHOT_TABLE--> not found", file=sys.stderr)
        return 1
    out = src.replace("<!--ANNUAL_SNAPSHOT_TABLE-->", year_table)
    out = out.replace("<!--ANNUAL_TYPE_TABLE-->", type_table)
    FILLED.write_text(out, encoding="utf-8")
    print(f"Wrote {FILLED} ({len(out):,} chars); missing snapshots: {missing or 'none'}")

    if not Path(CHROME).exists():
        print("Chrome not found; HTML ready.", file=sys.stderr)
        return 0
    args = [
        CHROME,
        "--headless=new",
        "--disable-gpu",
        "--no-pdf-header-footer",
        "--run-all-compositor-stages-before-draw",
        "--virtual-time-budget=4000",
        f"--print-to-pdf={PDF}",
        FILLED.resolve().as_uri(),
    ]
    proc = subprocess.run(args, capture_output=True, text=True)
    if proc.returncode != 0 or not PDF.exists():
        print("Chrome headless failed:", proc.returncode, proc.stderr[-800:], file=sys.stderr)
        return 1
    shutil.copy2(PDF, DOWNLOADS_COPY)
    size_kb = PDF.stat().st_size / 1024
    print(f"PDF: {PDF} ({size_kb:,.0f} KB)")
    print(f"Copy: {DOWNLOADS_COPY}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
