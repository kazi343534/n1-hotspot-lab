# N1 Hotspot Lab

A local website around the N1 (Dhaka–Chattogram Highway) crash-hotspot agent.
Upload one CSV per year — or one file covering many years — and the site runs
the same cleaning, dedupe, clustering, ranking, map and KML pipeline as
`n1_hotspots_v2.py`. Every year is kept in one searchable archive with a
year-by-year comparison view.

Each hotspot close-up can also get a **satellite land-cover analysis**: a
pretrained OpenEarthMap segmentation model colours the imagery and reports the
share of road, building, water, tree, grass, bare land, cropland and other
paved surface, plus a 10 m roadside metric. The analysis is clipped to each
hotspot's true-radius circle, and a single-year dataset is drawn on satellite
imagery from that year (Esri Wayback) rather than on today's roads. It is
optional — the website works without the heavy libraries and says so in the
gallery.

It can run entirely on your computer, or online on Render with every dataset
stored in a GitHub Release. There is no database server and no hidden cloud
storage — when GitHub storage is enabled, the data lives in your own repository.

---

## Quick start

**Easiest:** double-click `start.command` in Finder. It uses the existing
`../n1env` Python if present; otherwise it creates a local `.venv` and installs
the requirements.

**From Terminal:**

```bash
cd n1_hotspot_web
./run.sh
```

or

```bash
../n1env/bin/python3 app.py
```

Then open <http://127.0.0.1:5005>. Use `--port 5006` (or any free port) if 5005
is busy. Add `--no-browser` to stop the browser opening automatically.

To install the Python libraries yourself:

```bash
python3 -m venv .venv
./.venv/bin/python3 -m pip install -r requirements.txt
./.venv/bin/python3 app.py
```

The satellite land-cover step needs three extra packages and a one-time model
download (about 430 MB). This is optional:

```bash
./.venv/bin/python3 -m pip install -r requirements-segmentation.txt
```

On Apple Silicon the model runs on the Metal GPU (MPS); otherwise it uses the
CPU. A build checks the imports first, so a missing package never breaks the
rest of the site.

The local site is seeded with five years: **2015**, **2016**, **2017**,
**2018** and **2019**. They are marked “Sample” and can be deleted like any
other dataset.

---

## Run online on Render (free)

The repository is <https://github.com/kazi343534/n1-hotspot-lab>. Generated
datasets are stored in the public release
<https://github.com/kazi343534/n1-hotspot-lab/releases/tag/n1-data>, so a free
Render service can lose its disk without losing your years.

1. **Create a GitHub token.** GitHub → *Settings* → *Developer settings* →
   *Personal access tokens* → *Fine-grained tokens* → *Generate new token*.
   - Repository access: **Only select repositories** → `n1-hotspot-lab`.
   - Permissions: **Contents: Read and write**.
   - Copy the token somewhere safe.
2. **Create the Render service.** In Render: *New* → *Blueprint* → connect this
   repository. Render reads `render.yaml`. When prompted, paste the token into
   `GITHUB_TOKEN`. Keep the free plan.
   - The blueprint installs `requirements.txt` only. Satellite land-cover
     analysis stays off there unless you also install
     `requirements-segmentation.txt` (see the note below).
3. **Wait for the first deploy.** On first boot the app downloads the
   `n1-data` release (about 250 MB for the five seeded years) and shows a
   “Restoring datasets from GitHub” banner. The page reloads when it is ready.
4. **Use the site.** Uploads, rebuilds, renames and deletes are saved back to
   the release automatically. If a save fails, a red banner appears with a
   **Retry save** button.

Render’s free service sleeps after 15 minutes without traffic. The next visit
takes about a minute to wake up, plus the time needed to restore the release.
If you use this regularly, the $7/month Starter instance with 2 GB RAM is much
faster and can render large years more comfortably.

**Satellite land-cover analysis on Render:** PyTorch and the ~430 MB model do
not fit comfortably in the free plan’s 512 MB RAM. To run it online, add the
optional packages to the build command and use at least a 2 GB instance:

```yaml
buildCommand: pip install -r requirements.txt -r requirements-segmentation.txt
```

Then set `N1_SEGMENTATION_DEVICE=cpu` if the instance has no GPU. The first
build downloads the model; later builds reuse it until the service restarts.
When the packages are absent the site still builds and shows the land-cover
status card instead of failing.

The repository and the data release are **public**, as requested. Every CSV,
map and crash record is visible to anyone who finds them.

---

## How GitHub storage works

GitHub storage is disabled by default for local use. Set these environment
variables to turn it on:

| Variable | Meaning |
| --- | --- |
| `GITHUB_REPO` | `owner/repo`, for example `kazi343534/n1-hotspot-lab` |
| `GITHUB_TOKEN` | Fine-grained token with **Contents: Read and write** |
| `GITHUB_DATA_TAG` | Release tag to use; defaults to `n1-data` |
| `N1_GITHUB_RESTORE` | `1` to restore on startup (default), `0` to skip |
| `N1_GITHUB_BACKUP` | `1` to save builds (default), `0` to disable writes |

The app keeps a release containing:

```
index-YYYYmmdd-HHMMSS-xxxxxx.json   newest index (the app keeps the last 3)
dataset-<id>.zip                    source.csv + outputs for one year
```

After a build finishes, that year’s zip is uploaded, then a new index is
uploaded. At startup the newest index is read and any missing dataset zips are
downloaded and unpacked before the banner disappears. Because a new index is
uploaded before old copies are pruned, an interrupted save cannot leave the
release pointing at a dataset that is not there.

Without a token the app can still read a public release, but uploads, rebuilds,
renames and deletes are blocked so data cannot silently disappear on restart.
The token is read from the environment only and is never written to disk.

To seed or inspect the release by hand:

```bash
GITHUB_REPO=kazi343534/n1-hotspot-lab \
GITHUB_TOKEN="$(gh auth token)" \
python3 github_store.py seed --data-dir data

GITHUB_REPO=kazi343534/n1-hotspot-lab \
python3 github_store.py restore --data-dir data
```

---

## What the site does

### Add a year

Open **Upload** and drop in a CSV (or several). The page detects the years from
the date column and can split a multi-year file into one dataset per year.
Uploads are built one at a time in the background; the page shows live progress.

Required columns:

- `latitude`, `longitude` — decimal degrees. Common aliases such as `lat`,
  `lon`, `lng` are accepted.

Helpful columns (case and spacing are forgiving):

| Column | Used for |
| --- | --- |
| `accident_date` / `date` / `timestamp` | year splitting, monthly trend, hold-out test |
| `accident_time` / `time` | time-of-day chart, night share |
| `death_count` / `deaths` / `killed` | severity score |
| `injury_count` / `injuries` / `injured` | severity score |
| `village_area` / `place` / `location` | hotspot names |
| `district`, `police_station`, `vehicle_type`, `accident_type` | summaries and filters |
| `source_url` | links in the crash log and KML |
| `snap_distance_m` | distance moved when snapping; points above the threshold are labelled “needs checking” |

Rows without usable coordinates are dropped and counted in the build report.

### Build options

The defaults mirror `n1_hotspots_v2.py`:

| Setting | Default |
| --- | --- |
| clustering method | `auto` (`dbscan` or `windows`) |
| DBSCAN gap / window radius | 2 km / 1 km |
| crashes needed per hotspot | 2 |
| top hotspots | 7 |
| severity | deaths × 3 + injuries |
| maximum snap distance | 1500 m |
| circle radius | 500–1000 m, scaled by severity |
| satellite PNGs, close-up PNGs | on |
| historical imagery | on for single-year files (Wayback release checked before use) |
| satellite land-cover analysis | on (skipped with a notice if the optional packages are missing) |

The advanced panel also exposes the auto-method decision, death weight, circle
sizes, placeholder-time handling, an `only_n1` road filter, duplicate merging,
and an optional **snap to the N1 centreline** step. Snapping uses the cached
`road_cache_N1.json` geometry, so no internet is needed for it.

`auto` starts with DBSCAN and switches to the sliding-window method when DBSCAN
glues too much of the road into one cluster (more than 30% of reliable crashes
and at least 20 crashes, or a cluster spanning more than 6 km).

### Per-year page

Each ready dataset has six views:

- **Live map** — the standalone Leaflet map, embedded. Hotspot circles use their
  true radius; click any point for details.
- **Satellite map** — the overview PNG plus the build report (rows, duplicates,
  reliable points, method, hold-out score).
- **Hotspot close-ups** — one satellite image per ranked hotspot, with a
  full-size PNG download. When land-cover analysis is on, a **Close-up / Land
  cover** switch shows the model overlay, class shares, roadside metrics and
  its own PNG, JPEG and CSV downloads.
- **Crash log** — searchable, sortable, filterable by hotspot and by location
  reliability; exportable as CSV.
- **Trends** — monthly crashes/deaths, 24-hour profile, vehicles, accident
  types and districts.
- **Downloads** — KML, ranked CSV, clean events CSV, standalone HTML map,
  overview PNG, close-ups, original source CSV, and a ZIP of everything.

**Rebuild** re-runs the agent on the same source with new settings. **Delete**
removes the source and every generated file.

### Satellite land cover

The segmentation step is the model part of `Accident_Hotspot_Colab.ipynb`.
For every hotspot it takes a **tight, pin-free satellite crop** (2.5× the
hotspot radius, before any pins, circles or scale bar are drawn) and labels
each pixel with a pretrained OpenEarthMap model, by default
`Firework2026/mask2former-satellite`. The crop is fetched at zoom 17 (about
1.1 m/px on the N1 corridor) and processed in 1024 px tiles, so the circle is
not squeezed down with the surrounding landscape. Measurements and the visible
colour are then clipped to the true hotspot circle; everything outside it is
dimmed and excluded from the shares.

A single-year build resolves the newest Esri Wayback release for that year
(2015 → 2015-12-16, 2016 → 2016-12-20, and so on). Before the build uses a
release it checks every tile under every hotspot crop and falls back to the
previous release, or finally to current imagery, if a tile is missing. The
page and CSV record the release date. Multi-year or undated files use current
imagery because no single historical date fits them.

The gallery shows the coloured overlay and nine shares: road, building, water,
tree, grass/rangeland, bare land, cropland, paved/other developed and
other/background. The same panel reports:

- the share of road pixels within 10 m of water,
- the share of road pixels within 10 m of buildings,
- the number of water bodies of at least 100 m² and the largest one,
- road area in m² and the crop resolution in m/px.

These are **land-cover** measurements from a model trained on other regions,
not road-engineering facts. Check the overlay before treating a share as a
cause; U-turns and foot overbridges are not detected. The labels are inferred
from the checkpoint's generic `LABEL_0…7` names using the OpenEarthMap order
documented in the notebook.

The model is loaded once per build (cached weights, about 4 s/tile on an M1 GPU
and slower on CPU). Tune it with:

| Variable | Default | Meaning |
| --- | --- | --- |
| `N1_SEGMENTATION_MODEL` | `Firework2026/mask2former-satellite` | preferred Hugging Face repo; comma-separated fallbacks allowed |
| `N1_SEGMENTATION_DEVICE` | `auto` | `auto`, `cpu`, `mps` or `cuda` |
| `N1_SEGMENTATION_MAX_SIDE` | `2048` | longest side fed to the model |
| `N1_SEGMENTATION_TILE` | `1024` | inference tile size |
| `N1_SEGMENTATION_THREADS` | up to 4 | CPU threads |
| `N1_SEGMENTATION_ALPHA` | `0.5` | overlay opacity |

If `torch` / `transformers` are missing or the model cannot be downloaded, the
build still succeeds and the gallery shows an explanatory status card with a
**Rebuild with land cover** button. The checkbox is available on the upload form
and in the rebuild dialog; turn it off for a faster build.

### Compare

**Compare** puts the selected years on one map and matches their top hotspots
within 1, 2, 3 or 5 km. Greedy matching allows at most one hotspot per year per
matched cluster, and only the top hotspots of each build are compared. The page
includes:

- yearly totals and a grouped chart,
- a recurring-hotspot map with year colours,
- a match table (rank, crashes, deaths, severity per year),
- per-year leaderboards,
- a CSV export of the comparison.

Matching is a comparison aid, not a statistical identity test. If uploaded
datasets overlap (for example a 2015–2016 file plus separate 2015 and 2016
files), totals will double-count those years.

---

## Research suite (2015–2026)

**Research** in the top navigation opens a hub and four research modules that
sit alongside the existing pages. They are read-only over the archive: nothing
here changes `datasets.json`, a dataset folder, an output CSV or an original
field, and no existing page or route is replaced. The modules are computed on
request from each dataset's `outputs/n1_events_clean.csv` and
`outputs/build.json`, the cached hotspot / land-cover results, the N1
centreline cache, and two research snapshots under `data/research/`.

| Page | API | Module |
| --- | --- | --- |
| `/research` | `/api/research/overview` | Coverage and data-quality hub: 12-year catalog, module cards, source status, rules, crash/site/feature counts |
| `/research/accident-types` | `/api/research/accident-types` (`year`, `district`, `category`, `hotspot`) | 1 — rule-based accident-type classification |
| `/research/hotspots-vs-controls` | `/api/research/hotspots-vs-controls` (`district`, `section`, `setting`) | 2 — hotspot sites vs matched non-hotspot N1 controls |
| `/research/hotspot-trends` | `/api/research/hotspot-trends` (`year`, `status`, `district`, `section`, `only`) | 3 — year-by-year hotspot change and ranking |
| `/research/infrastructure` | `/api/research/infrastructure` (`year`, `district`, `category`, `hotspot`, `infra`, `threshold`) | 4 — accident type and road-infrastructure associations |

The window is 2015–2026, but a year only has content when a dataset for it has
been built. The seeded store has 2015–2019; **2020–2026 are shown as explicit
gaps (“No built dataset”), never estimated or interpolated.**

### 1. Accident-type classification

Every crash's original `accident_type` text is preserved and classified by
fixed, explainable rules into eight categories: pedestrian-related, head-on,
rear-end, motorcycle-related, sideswipe/overtaking, loss of control/overturning,
run-off-road, and other/mixed/unspecified. Ambiguous wording is not guessed:
conflicting mechanism cues, generic collision wording, and missing values go to
“other” with the reason recorded. In the current 2015–2019 build, 211 of 423
crashes (49.9%) carry a clear mechanism cue; 212 are other (7 mixed, 205
unspecified). The page shows raw wording, classification, cues/reasons, counts
and percentages, severity by category, 2015–2026 trend, district comparison,
and a searchable/sortable raw-value table. Filters: year, district, category,
hotspot status.

### 2. Hotspots vs matched non-hotspot controls

Each of the 22 tracked hotspot sites (`S01`–`S22`) is matched 1:1 to a
non-hotspot N1 control (`C01`–`C22`) in `data/research/control_sites.json` on
the same district, highway section and urban/rural OSM proxy. Controls are
resampled N1 centreline points more than 2 km from every hotspot and at least
2 km from one another; 21 district labels come from cached Nominatim reverse
geocoding and 1 is a flagged nearest-crash estimate. The module compares 53
metrics — 4 road-geometry, 36 infrastructure (12 types × 250/500/1000 m), 9
land-cover shares, 4 crash-burden figures — with paired two-sided Wilcoxon
tests. 34 comparisons are valid and 14 have p < 0.05 (`n1_nearest_m` is shown
as context only because hotspot coordinates are crash centroids while controls
lie on the centreline; area-crash counts are marked selection-related). Example
findings with n = 22: higher mapped building share (median 7.8% vs 3.3%,
p = 0.014), lower cropland (18.2% vs 40.0%, p = 0.0013), and more markets
within 250 m (p = 0.002). Crash-level contrast uses 419 trusted-geocode crashes:
174 inside exported hotspot sites vs 245 outside (242.0 vs 182.9 deaths per
100 crashes, Wilcoxon p = 0.0008). Road width, median width, traffic volume and
speed limits are **not available** and are listed explicitly as unavailable
rather than estimated.

### 3. Year-by-year hotspot change and ranking

Hotspot rows are matched across years within 1 km into 22 sites, keeping at
most one row per site per year. A site's status is computed at the latest
available year from its presence in the exported top list and its hotspot
crash count versus its peak. In the 2015–2019 build: 5, 7, 7, 7 and 7 hotspots
per year; at the latest year 2019, 1 site is persistent, 2 declining, 4
emerging (S10, S14, S15, S18) and 15 disappeared. Comparing the 2019 and 2018
rankings, S10, S14, S15 and S18 are new and S02, S03, S09 and S19 dropped out.
The tracked 1 km area around all sites held 52 of the 99 N1 crashes in 2019
(52.5%). The page includes yearly rankings for all 12 years (7 as “No built
dataset”), a Location × Year matrix, a tracked-versus-N1 trend, status
definitions and a click-through site profile drawer (yearly table, area vs
hotspot chart, land cover, infrastructure, road geometry, crash categories).
**“Disappeared” only means the site is not in the latest exported top list; it
is not proof of safety**, and the site's real 1 km area crash counts stay
visible.

### 4. Accident type and road-infrastructure relationships

A dated OpenStreetMap snapshot (`data/research/infrastructure_osm.json`, built
from the Geofabrik Bangladesh PBF) contributes 4,144 mapped features in the
corridor: 3,707 across 12 infrastructure types plus 437 residential/place
context points for the urban proxy. For every trusted crash, straight-line
distance to the nearest mapped feature of each type is computed; the page
uses thresholds of 100 m, 250 m, 500 m and 1 km. Spatial statistics use the
419 crashes with trusted geocodes (4 untrusted records are excluded and shown
as excluded). Default view: market within 500 m holds 250 of 419 crashes
(59.7%, 508 deaths, 767 injuries); its category mix difference is not
significant (chi-square 9.84, p = 0.13). Median nearest distance is 0.36 km for
markets, 0.38 km for bus stops, 0.73 km for bridges and 8.02 km for railway
crossings. The page has an infrastructure table across all four thresholds,
category/district/hotspot breakdowns, 2015–2026 trend, Leaflet map of crashes
and selected features, and low-coverage warnings. **Everything here is a
spatial association, not a causal effect.** Low-coverage types (U-turns,
commercial areas, intersections, markets) are flagged because OSM mapping is
partial.

### Shared rules and reused components

- **Shared spatial constants** in `research_analysis.py`: 1 km site match and
  1 km site-area radius; 250/500/1000 m infrastructure catchments; 100/250/500/1000 m
  crash-distance thresholds; highway sections north ≥ 23.25°N, central
  22.90–23.25°N, south < 22.90°N; urban if at least 3 mapped school / market /
  bus stop / fuel station / commercial points lie within 500 m, otherwise
  rural (an OSM proxy, not an administrative classification).
- **Reused existing pieces, not rebuilt:** the existing Flask app, dataset
  store and build outputs (`n1_events_clean.csv`, `build.json`), hotspot sites
  and their cached land-cover segmentation, `road_cache_N1.json`, the base
  layout/nav/footer and design tokens in `static/css/style.css`, shared
  `N1.escapeHtml`/formatting helpers from `app.js`, and the existing Chart.js
  and Leaflet includes in `base.html`. New shared front-end helpers live in
  `static/js/research_common.js`; each module has its own page template, JS
  file and `/api/research/...` endpoint. `scipy` (already in
  `requirements.txt`) runs the paired tests; Pyosmium is only needed to
  regenerate the OSM snapshot.
- **Consistency and honesty rules:** crash-level and location-level figures
  are kept separate; counts are never fabricated, missing years and missing
  files produce explicit “No built dataset” / “unavailable” messages; original
  raw values stay intact; identical-model land cover is compared for controls;
  untrusted geocodes never enter spatial calculations.

### Regenerating the research snapshots

`data/` is gitignored, so these runtime files are built locally (or by your
deployment) rather than committed:

```bash
# 1) OSM infrastructure snapshot -> data/research/infrastructure_osm.json
#    Needs `python -m pip install osmium`; downloads the Geofabrik Bangladesh
#    extract unless --pbf points to a local copy.
../n1env/bin/python3 research_osm_fetch.py
# or: ../n1env/bin/python3 research_osm_fetch.py --pbf /path/to/bangladesh-latest.osm.pbf

# 2) Matched control sites -> data/research/control_sites.json (+ caches)
#    Reads road_cache_N1.json, the OSM snapshot and existing hotspot land cover;
#    uses cached Nominatim responses and cached control segmentation.
../n1env/bin/python3 research_build_controls.py
#    Flags: --no-landcover (skip segmentation), --force-geocode,
#           --landcover-limit N, --geocode-delay SECONDS
```

If either snapshot is missing the research pages still load and explain what
is unavailable: Module 2 keeps the crash-level in/out contrast with empty
pair tables, Module 4 reports the infrastructure snapshot unavailable, and the
hub shows the source status.

### Tests

```bash
../n1env/bin/python3 -m unittest tests.test_research -v
```

34 `unittest` tests cover the classifier rules and cache safety, clustering,
status rules, synthetic and production control-matching constraints, all four
module payloads and filters, the hub, strict JSON responses, all five research
pages/APIs and the existing pages/routes/assets. Pure rule tests always run;
production-data tests skip cleanly when `data/` is absent.

### Data limitations

- The production store has built datasets for **2015–2019 only**; 2020–2026
  are explicit gaps. `sample_data/n1_2012_2026_snapshot.csv` is for temporary
  tests and is never loaded as production data.
- Four of 423 crash records lack trusted geocodes and are excluded from all
  spatial work (F2 crash-level, F3 area counts, F4); they remain in F1's
  aspatial classification totals. Deduplication removed 0 records in the
  current build.
- The OSM infrastructure snapshot is a single dated extract with partial
  coverage; U-turns, commercial areas, intersections and markets are
  low-coverage types and counts are minimum mapped counts, not a complete
  inventory. Road width, median width, traffic volume and speed limits are not
  available in the source data.
- Urban/rural setting is an OSM POI proxy; land-cover shares come from a
  pretrained segmentation model, not ground survey; the N1 land cover is
  inferred.
- Module 2 has only 22 matched pairs and paired tests are exploratory; the
  hotspot/control comparison is an observational contrast, not a causal
  evaluation. Module 4 reports spatial associations only.
- Hotspot status labels (“persistent”, “declining”, “emerging”,
  “disappeared”) describe presence in the exported top lists and hotspot crash
  counts; they do not prove that a location is safe or unsafe.

---

## Outputs

Each build writes the same files as the original agent into
`data/datasets/<id>/outputs/`:

```
n1_hotspots_ranked.csv
n1_events_clean.csv
n1_hotspot_map.png
n1_hotspot_1.png … n1_hotspot_N.png   (if close-ups are on)
n1_hotspot_1_segment_source.jpg …     tight satellite crop fed to the model
n1_hotspot_1_satellite.jpg …          circle-scoped satellite view
n1_hotspot_1_segmentation.png …       coloured land-cover overlay (circle only)
n1_landcover_summary.csv              per-hotspot circle shares and metrics
n1_landcover_chart.png                stacked-bar chart of all hotspots
n1_hotspot_streetmap.html
n1_hotspots.kml
web/                                   website previews (JPEG/thumbnails)
build.json                             full JSON result stored by the site
```

The build JSON includes an `imagery` block (year, Wayback release/date, source
and any fallback note), plus an `outputs.segmentation` block with the model
name, device, status and every hotspot's circle shares and roadside values.
Each hotspot in `build.hotspots` also carries a `landcover` copy, which is what
the year page renders.

The engine’s ranked CSV, clean-events CSV, KML and no-tile overview PNG are
byte-for-byte identical to `n1_hotspots_v2.py` on the tested years; the
standalone street-map HTML matches as well.

---

## Project layout

```
n1_hotspot_web/
├── app.py               Flask app: store, jobs, upload, pages, APIs
├── hotspot_engine.py    refactored build_hotspots() — clustering, maps, KML
├── historical_imagery.py  year → Esri Wayback release + tile coverage check
├── satellite_segmentation.py  optional OpenEarthMap land-cover model + CLI
├── github_store.py      restore/save dataset zips in a GitHub Release
├── research_analysis.py  research suite rules + payloads (modules 1–4, hub)
├── research_routes.py   read-only research pages + /api/research/* routes
├── research_osm_fetch.py  Geofabrik OSM PBF → infrastructure snapshot
├── research_build_controls.py  matched non-hotspot N1 control sites
├── tests/
│   └── test_research.py unittest suite for the research suite
├── wsgi.py              production entry point for Gunicorn / Render
├── render.yaml          free Render web service blueprint
├── road_cache_N1.json   cached OpenStreetMap N1 centreline (optional snapping)
├── sample_data/
│   ├── n1_2015_2016.csv
│   └── n1_2012_2026_snapshot.csv
├── templates/           Jinja pages (overview, year, compare, upload, research_*)
├── static/              CSS, JS (app, compare, research_*), favicon
├── data/
│   ├── datasets.json    dataset index
│   ├── datasets/        per-dataset source + outputs
│   ├── research/        OSM infrastructure, matched controls, caches
│   ├── tile_cache/      downloaded Esri satellite tiles
│   ├── tmp/             transient uploads
│   └── app.log
├── run.sh
└── start.command
```

The dataset index is a plain JSON file. All paths are relative to the project,
so the folder can be moved or copied as a unit. Set `N1_DATA_DIR` to store
`data/` somewhere else (useful on a host with a mounted disk).

---

## Engine use from Python

```python
from hotspot_engine import BuildConfig, build_hotspots

result = build_hotspots(
    "crashes_2024.csv",
    "out_2024",
    BuildConfig(top=7, method="auto"),
    road_cache_path="road_cache_N1.json",
)
print(result["summary"])
```

`build_hotspots` accepts a `BuildConfig` or a plain dict. A `progress`
callback receives `(percent, message)` for the web job queue. Set
`BuildConfig(segment_closeups=True)` to run the optional land-cover model.

The segmentation module also has a small command line for checking an install
or testing one image:

```bash
python3 satellite_segmentation.py status
python3 satellite_segmentation.py segment \
  --image data/datasets/<id>/outputs/n1_hotspot_1_segment_source.jpg \
  --width-m 1875 --radius-m 750 --rank 1 --name "Hotspot #1" --out /tmp/segtest
```

---

## Notes and troubleshooting

- **Internet is optional for local builds.** Satellite PNG tiles are downloaded
  once and cached in `data/tile_cache/`; the build works from the cache
  afterwards. The pages load Chart.js, Leaflet and Google Fonts from CDNs, so
  charts and embedded maps need a connection. The PNGs, CSVs, KML and tables do
  not. GitHub storage and Render obviously need a connection.
- **Fixing a failed GitHub save:** a red banner appears and builds keep working
  locally. Press **Retry save** (or `POST /api/store/retry`) to upload every
  dataset again. If the service restarts before it succeeds, the last saved
  release is restored and the unfinished change is lost.
- **One build at a time.** Jobs run in a single background worker. A full year
  with seven close-ups is typically 8–15 seconds locally; land-cover analysis
  adds 10–60 seconds per hotspot (MPS GPU or CPU). On Render’s free 0.1-CPU
  instance expect minutes, plus the GitHub upload.
- **Upload limit** is 40 MB per request. The CSV is stored under
  `data/datasets/<id>/source.csv`.
- **Port already in use:** `./run.sh --port 5006`.
- **Interrupted build:** if the server stops mid-build, the year page shows the
  last successful build and an explanation; press Rebuild.
- **Reset everything (local):** stop the server and delete `data/` (or just
  `data/datasets/` and `data/datasets.json`). Tiles and the sample CSVs can
  stay. The site recreates the folders on start.
- **Reset everything (GitHub storage):** deleting the local `data/` folder is
  not enough — the release is restored on the next start. Delete datasets from
  the site, or delete the `n1-data` release in GitHub and let the app create a
  new one.
- **Render free plan:** 0.1 CPU / 512 MB RAM. Most years build fine, but a year
  with dozens of close-ups may be slow or run out of memory. Move the service
  to a Starter instance if that happens.
- **Logs:** `data/app.log` locally; the Render dashboard shows server logs.
- **No shell or admin commands are run by the site.** It only reads/writes
  inside this project folder and binds to `127.0.0.1` by default.

---

## Credit

Mechanism and output formats: the original N1 accident agent
(`n1_hotspots_v2.py` / `n1_hotspots_full.py`). Road geometry: OpenStreetMap
contributors. Imagery: Esri World Imagery and Esri World Imagery Wayback.
