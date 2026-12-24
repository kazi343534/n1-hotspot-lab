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
other dataset. This workspace also contains an uploaded **2026 incomplete**
dataset, so the current research build covers 2015–2019 and 2026 (2020–2025
remain unbuilt gaps).

### Share a public link with ngrok (optional)

`run_public.sh` starts the site if it is not already running and opens an
ngrok HTTPS tunnel, so other people can use the app without installing
anything. The Flask app itself stays bound to `127.0.0.1`.

```bash
# One-time: install ngrok and add your free authtoken
brew install ngrok/ngrok/ngrok
ngrok config add-authtoken <YOUR_TOKEN>

# Share the site on a random public URL
./run_public.sh

# Require a login and reuse a reserved domain
NGROK_BASIC_AUTH='demo:secret' NGROK_DOMAIN=your-name.ngrok-free.app ./run_public.sh

# Use a different local port if 5005 is busy
PORT=5006 ./run_public.sh
```

The script prints the public URL and keeps the tunnel open until `Ctrl-C`. If
the app was already running, it leaves the app up when the tunnel closes; if
the script started the app, it stops both.

**Security note:** the app has no user accounts. Without
`NGROK_BASIC_AUTH`, anyone with the link can view pages and use the upload /
build endpoints. Use basic auth (or ngrok's dashboard access controls) and
close the tunnel when you are done. The ngrok authtoken stays in your own
ngrok configuration, not in this repository.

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
  true radius; click any point for details. Its satellite base layer uses the
  dated Esri Wayback tile URL recorded in that build's `build.json` (for
  example 2015 → release `28163`, 2019 → release `4756`), with the release,
  date and a zoom-note in a visible badge on the map and a matching note below
  it. A build that recorded no historical release falls back to current Esri
  imagery and says so. Hotspot circles and crash points keep the same symbols
  across years; switching years compares the dated base maps.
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

**The Compare map uses each selected year's dated Esri Wayback base imagery.**
The default base map is the dated Wayback release recorded in the latest
selected dataset's `build.json` (with a single selected year, that year's own
release: 2015 `28163`, 2016 `18966`, 2017 `25521`, 2018 `23448`, 2019 `4756`,
2026 `12718` / 2026-12-17).
Chips above the map switch the base imagery client-side between the selected
years without reloading the API, replacing hotspot overlays, or resetting your
zoom and centre; the map has no current-satellite option. Hotspot circles,
numbers and year colours stay fixed on every base image so year-to-year
infrastructure change can be inspected by switching the dated imagery beneath
them. The view fits all selected hotspots on first render, stays where you
zoom/pan through later changes, and **Fit view** zooms back to all selected
hotspot areas. The legend footer and an imagery note name the active release
and date, and explain that Esri Wayback reuses unchanged tiles, so nearby
years can look identical at low zoom — zoom in for the latest detail a release
actually has. Compare payload datasets (`/api/compare`) carry this same
`imagery` descriptor per selection.

Matching is a comparison aid, not a statistical identity test. If uploaded
datasets overlap (for example a 2015–2016 file plus separate 2015 and 2016
files), totals will double-count those years.

---

## Research suite (2015–2026)

**Research** in the top navigation opens a hub and four research modules that
sit alongside the existing pages. They are read-only over the archive and the
OSM/crash snapshots: nothing here changes `datasets.json`, a dataset folder, an
output CSV, an original field or the OSM snapshot, and no existing page or
route is replaced. The one writable layer is the optional Module 4
manual-infrastructure annotation store, kept in its own JSON file and never
merged into any count or statistic. The modules are computed on request from
each dataset's `outputs/n1_events_clean.csv` and `outputs/build.json`, the
cached hotspot / land-cover results, the N1 centreline cache, and the research
data under `data/research/` (OSM infrastructure snapshot, matched-control
snapshot and, for Module 4, the separate manual annotation store).

| Page | API | Module |
| --- | --- | --- |
| `/research` | `/api/research/overview` | Coverage and data-quality hub: 12-year catalog, module cards, source status, rules, crash/site/feature counts |
| `/research/accident-types` | `/api/research/accident-types` (`year`, `district`, `category`, `hotspot`) | 1 — rule-based accident-type classification |
| `/research/hotspots-vs-controls` | `/api/research/hotspots-vs-controls` (`district`, `section`, `setting`) | 2 — hotspot sites vs matched non-hotspot N1 controls |
| `/research/hotspot-trends` | `/api/research/hotspot-trends` (`year`, `status`, `district`, `section`, `only`) | 3 — year-by-year hotspot change and ranking |
| `/research/infrastructure` | `/api/research/infrastructure` (`year`, `district`, `category`, `hotspot`, `infra`, `threshold`) | 4 — accident type and road-infrastructure associations |

Module 4 also exposes a separate writable annotation API for user-added
missing infrastructure: `GET`/`POST /api/research/manual-infrastructure` and
`PATCH`/`DELETE /api/research/manual-infrastructure/<pin_id>`. Records live in
`data/research/manual_infrastructure.json`, not in the OSM snapshot, and every
list/create/update/delete response carries `included_in_statistics: false`.

The window is 2015–2026, but a year only has content when a dataset for it has
been built. The current production store has six built datasets: **2015–2019
and 2026** (the 2026 dataset is the user-uploaded “2026 incomplete” build);
**2020–2025 are shown as explicit gaps (“No built dataset”), never estimated or
interpolated.**

### 1. Accident-type classification

Every crash's original `accident_type` text is preserved and classified by
fixed, explainable rules into eight categories: pedestrian-related, head-on,
rear-end, motorcycle-related, sideswipe/overtaking, loss of control/overturning,
run-off-road, and other/mixed/unspecified. Ambiguous wording is not guessed:
conflicting mechanism cues, generic collision wording, and missing values go to
“other” with the reason recorded. In the current 2015–2019 + 2026 build, 339
of 686 crashes (49.4%) carry a clear mechanism cue; 347 are other (15 mixed, 332
unspecified; 0 empty), and the raw `accident_type` column has 191 unique values.
The page shows raw wording, classification, cues/reasons, counts
and percentages, severity by category, 2015–2026 trend, district comparison,
and a searchable/sortable raw-value table. Filters: year, district, category,
hotspot status.

### 2. Hotspots vs matched non-hotspot controls

The current build clusters hotspot rows into **24 tracked sites** (`S01`–`S24`).
Site numbering is stable so the fixed control snapshot stays aligned: the 22
historical sites (`S01`–`S22`) keep the 2015–2019 numbering and their
2015–2019 weighted anchor centroids (also used for the matching section and
urban/rural setting), while the two 2026-only sites are appended as `S23`
Paduar Bazar and `S24` Atgram. Each site is matched 1:1 to a non-hotspot N1
control in `data/research/control_sites.json` on the same district, highway
section and urban/rural OSM proxy. Controls are resampled N1 centreline points
more than 2 km from every historical hotspot and at least 2 km from one another.
In the current build **21 pairs are matched** (`C01`–`C21`, `P01`–`P21`);
**S06, S23 and S24 are unmatched** (`S06` because no candidate in its district
passed Nominatim verification; `S23`/`S24` post-date the fixed control snapshot).
A rough nearest-crash estimate is rejected when Nominatim contradicts the
district; a candidate is never relabelled to the hotspot's district. All 21
matched controls are Nominatim-verified and have `landcover_status = ok`. The
fixed snapshot means new 2026 members nudge two combined site centroids
slightly inside the original 2 km exclusion (`P06` C06–S07 is 1.88 km and `P10`
C10–S11 is 1.95 km); all other pairs are at least 2 km apart and every pair
still matches on district, section and setting. The 21 pairs cover districts
Chattogram 4, Cumilla 10, Dhaka 1, Feni 2, Munshiganj 2 and Narayanganj 2;
sections central 3, north 14 and south 4; settings rural 9 and urban 12.

The module compares **53 metrics** — 4 road-geometry, 36 infrastructure
(12 types × 250/500/1000 m), 9 land-cover shares, 4 crash-burden figures — with
two-sided paired Wilcoxon signed-rank tests on valid pair differences (at least
5 non-zero pairs) and Benjamini–Hochberg FDR across the 18-test family.
**18 inferential tests are valid; 7 have nominal p < 0.05 and 4 survive
BH-FDR q < 0.05**:

- lower cropland share (median 13.63% vs 40.88%, p = 0.000031, q = 0.000558);
- higher mapped built-up proxy share (16.63% vs 5.56%, p = 0.000354, q = 0.003186);
- higher mapped building share (8.26% vs 3.22%, p = 0.002151, q = 0.012906);
- more mapped bridges within 1,000 m (median 1 vs 0, mean 1.143 vs 0.429,
  p = 0.009033, q = 0.040648, 11 hotspots higher / 2 lower / 8 ties).

Three nominal-only results do **not** survive FDR at 18 tests: more mapped foot
overbridges within 500 m (p = 0.015625, q = 0.05625, 7 hotspots higher / 0
lower / 14 ties, 9 vs 1 features summed across the 21 pairs), higher grass
share (25.76% vs 18.16%, p = 0.029015, q = 0.087045) and higher road share
(2.97% vs 2.38%, p = 0.04208, q = 0.108206). Bridges within 500 m are just
above the nominal threshold (p = 0.057129, q = 0.125). U-turns produce one
valid test at 1 km (p = 1.0, 2 higher / 3 lower / 16 ties); the 250 m and 500 m
U-turn rows are among 14 low-count contrasts (13 infrastructure rows and one
road-geometry row) that have fewer than 5 non-zero pairs and are **not tested**.
Twenty-one comparisons are **descriptive only**: 15 circular POI rows (bus stop,
market, school, fuel station and commercial area are used to define the
urban/rural setting) and 6 context rows (N1 length and nearest distance because
hotspot points are crash centroids while controls lie on the centreline, plus
four area crash-burden rows because hotspots were selected for crash
clustering). Crash-level contrast uses the 682 trusted-geocode crashes: 230
inside exported hotspot circles vs 452 outside (230.4 vs 155.3 deaths per 100
crashes; 489.1 vs 236.7 injuries per 100; mean severity 11.8 vs 7.03;
two-sided Mann–Whitney p < 0.001 for deaths per crash and severity;
category-mix chi-square 12.23, df = 6, p = 0.05695, 14.3% of expected cells
below 5). It is marked descriptive only because hotspots were selected for
crash clustering and the outside group includes crashes near hotspots outside
the exported circles; those p-values describe separation, not an inferential
effect. Road width, median width, traffic volume and speed limits are **not
available** and are listed explicitly as unavailable rather than estimated.

The matched-pairs map opens on **all built years** — 21 matched pairs (21
hotspot sites shown), 21 controls, 21 pair links and 682 trusted crash dots —
and adds map-only year chips for 2015–2026 without changing the filters, tables
or statistical tests. Built years switch the map client-side to that year’s
active matched pairs and overlays: 2015 has 4 pairs / 5 ranked sites (S06
unmatched) / 25 crashes; 2016 has 6 pairs / 7 ranked sites (S06 unmatched) /
104 crashes; 2017–2019 have 7 pairs and 7 ranked sites each / 95, 97 and 98
trusted crashes (the 2018 and 2019 builds have 100 and 99 rows with 3 and 1
untrusted geocodes excluded); 2026 has 5 pairs / 7 ranked sites (S23 and S24
unmatched) / 263 trusted crashes. 2020–2025 are explicit **“No built dataset”**
views with empty pair, control, link and crash layers and nothing estimated.
In a year view, hotspot rank, crashes, deaths, injuries, radius and land cover
are year-specific — land cover uses that year’s ranked circle segmentation
(`members[year].seg`). Matched controls were segmented once using the matched
hotspot’s latest circle radius and imagery year, so control land cover in every
year view is that same latest-matched value (for example C10 keeps 2019 imagery
in the 2015 view) and is labelled **not year-specific**. Every map view draws
all 12 mapped OSM infrastructure types with real point/line/polygon geometry,
clickable feature popups, hover tooltips and a 12-item show/hide legend; OSM
infrastructure comes from the dated snapshot and is not year-specific.

**Base imagery follows the map year on every research map (F2/F3/F4).** Each
built year (2015–2019 and 2026) uses the dated Esri World Imagery Wayback tile
URL recorded in its own `build.json` `imagery` block, so the satellite base
changes when you switch years: 2015 release `28163` (2015-12-16), 2016 `18966`
(2016-12-20), 2017 `25521` (2017-11-16), 2018 `23448` (2018-12-14), 2019
`4756` (2019-12-12), 2026 `12718` (2026-12-17), served from
`https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/{release}/{z}/{y}/{x}`
(max native zoom 17). Esri Wayback may HTTP-redirect a tile for an area whose
imagery did not change to the earlier release that last updated that tile (for
example, an unchanged 2016 tile can resolve to release `28163`); this is normal
Wayback behaviour, while the request still carries that year's own release URL.
The all-built-years view and years without a built dataset (2020–2025) use
current Esri World Imagery — no historical map is fabricated for missing years. A badge on each map states the active imagery
label, release/date or current/no-built-dataset reason, and that the OSM
markers are a dated snapshot (not year-specific); the Leaflet base-layer
control name also reflects the active imagery. The 12 OSM infrastructure
layers are still drawn with the same real geometry, colors and clickable
details in every year, because only one dated OSM snapshot exists — year-to-year
physical change is inspected in the dated satellite imagery beneath the shared
overlay. F2 switches imagery client-side with its year chips (no extra API
request) from the payload's `year_imagery` catalog; F3 uses the focus year
selected in its filter; F4 uses its synced year chips/selector (`map.imagery`).

**Switching years on F2/F3/F4 keeps your current zoom and centre.** A research
map fits its features only on first render or when a non-year filter changes
(district, section, setting, status, category, hotspot, infrastructure type or
threshold); switching only the map/focus year swaps the dated base imagery and
overlays in place. Each research map note repeats that Esri Wayback reuses
unchanged tiles, so nearby years can look identical at low zoom and you should
zoom in for the latest detail each release actually has. Static JS/CSS and
Live-map iframe URLs carry a `?v=<asset_version>` cache-busting query so
browsers load the updated map code and generated maps after a deploy.

### 3. Year-by-year hotspot change and ranking

Hotspot rows are matched across years within 1 km into 24 sites and 40
hotspot-year rows, keeping at most one row per site per year. A site's status
is computed at the latest available year from its presence in the exported top
list and its hotspot crash count versus its peak. In the current build the
built years have 5, 7, 7, 7, 7 hotspots in 2015–2019 and 7 in 2026; at the
latest year 2026, 3 sites are persistent (`S10`, `S11`, `S16`), 0 declining, 4
emerging (`S07`, `S08`, `S23`, `S24`) and 17 disappeared. Comparing the 2026 and
previous available 2019 rankings, `S07`, `S08`, `S23` and `S24` are new and
`S14`, `S15`, `S17` and `S18` dropped out. The tracked 1 km area around all
sites held 126 of the 263 trusted geocoded N1 crashes in 2026 (**47.9%**; 2026
has no untrusted rows). Across the built years the tracked-area counts are 15,
52, 57, 55, 54 and 126, against N1 spatial totals 25, 104, 95, 97, 98 and 263
(2018 had 3 untrusted geocodes and 2019 had 1, excluded from both numerator
and denominator and reported on the page). The focus tracked-area count/share
respects the current site filters (`district`, `section`, `status`, `only`),
while exported rankings stay global. The page includes yearly rankings for all
12 years (6 as “No built dataset”), a Location × Year matrix, a
tracked-versus-N1 trend, status definitions and a click-through site profile
drawer (yearly table, area vs hotspot chart, land cover, infrastructure, road
geometry, crash categories). The tracked-sites map also draws all 12 mapped
OSM infrastructure layers from the dated snapshot with real point/line/polygon
geometry, clickable popups and the same 12-item legend, restacked underneath
the tracked site markers and radius circles. Its base imagery follows the focus
year selected in the year filter: 2015–2019 and 2026 use that year’s dated Esri
Wayback tiles (for example 2015 release `28163`, 2026 release `12718`), while
2020–2025 have no built dataset and use current Esri imagery with an explicit
no-dataset note; tracked sites and radius circles remain at the latest
available year.
**“Disappeared” only means the site is not in the latest exported top list; it
is not proof of safety**, and the site's real 1 km area crash counts stay
visible.

### 4. Accident type and road-infrastructure relationships

A dated OpenStreetMap snapshot (`data/research/infrastructure_osm.json`,
schema 2, built from the Geofabrik Bangladesh PBF) contributes **2,980
deduplicated physical features** from **4,187 raw mapped elements** (1,207
duplicates or component members merged). It holds **2,531 features across 12
infrastructure types** plus **449 context points** (437 residential areas and
12 place/town points) used only for the urban/rural proxy. Raw → deduplicated
counts per type: railway crossings 756 → 3, bridges 321 → 209, flyovers
51 → 8, foot overbridges 124 → 99, toll plazas 22 → 10, intersections
198 → 169, U-turns 24 → 14, bus stops 485 → 409, markets 385 → 360, schools
968 → 876, fuel stations 375 → 346 and commercial areas 29 → 28. The snapshot
was fetched `2026-12-21T07:42:29+00:00` (370.5 s parse) and records its
provenance: PBF `bangladesh-261216.osm.pbf` (356,362,755 bytes, SHA-256
`8bd43207c279fd61778b1a0daf92d4c9a78c7fb4bf2daf3cb0bc121c62d2a300`,
OSM base timestamp `2026-12-16T21:21:18Z`, replication sequence 4971, osmium
1.16.0), © OpenStreetMap contributors, ODbL 1.0.

**Railway crossings are restricted to the N1 highway itself.** A
`railway=level_crossing` node is retained only when the same node is shared by
both a highway way whose `ref` contains `N1` and a mapped railway way; nearby
level-crossing nodes are clustered within 25 m. Of 346 raw clusters, 69 had no
mapped road way (143 nodes) and 273 were side-road, service-road, yard or
otherwise non-N1 crossings (599 nodes), leaving 4 N1 clusters (14 nodes).
Retained N1 clusters whose centroids lie within 100 m of one another — the two
one-way carriageways of a divided N1 at the same physical crossing — are merged
into one feature, leaving **3 physical crossings** (member counts 4, 4 and 6;
the Cumilla crossing merges two carriageway clusters 47 m apart). All three lie
within 6 m of the cached N1 centreline (3.4–5.9 m). Crossings on side, service
or yard roads near the highway are therefore not counted as N1 crossings, and
1,207 removed elements include the 753 non-N1/duplicate railway-crossing nodes.

**U-turns combine tagged turning points and mapped N1 median crossovers.** A
`highway=turning_loop` / `turning_circle` element is kept as mapped (4 nodes:
two unnamed turning circles, “Dwanbazr mor” and “GEC circle”). In addition, an N1 median
U-turn is recognised when OSM maps it as a pair of one-way `*_link` crossover
ways (base class matching N1, 20–120 m long) between two distinct one-way
(`oneway=yes`) N1 carriageways; directional pairs with midpoints within 150 m
sharing an N1 way are merged into one physical U-turn, and a lone link is kept
only when its name explicitly says U-turn / ইউ-টার্ন. Of 59,353 short candidate
ways examined, 21 qualified as one-way N1 crossover links: 20 formed 10 paired
physical U-turn sites (two line parts each, including the named “Sanarpar
Uturn” / “মৌচাক ইউটার্ন” pair) and 1 unpaired unnamed link was excluded as a
junction slip. Together with the 4 tagged points this gives **14 physical
U-turns from 24 raw mapped elements** (20 directional links merged into 10
paired sites; 4 point features and 10 two-part line features). Two-way
connectors are excluded, and U-turns that are not mapped this way are not
counted. Tagged nodes are kept one per OSM element; the two unnamed/“Dwanbazr
mor” turning-circle nodes about 25 m apart are retained as two mapped elements
because OSM does not say whether they are opposite carriageways or a duplicate.

**POI names no longer merge on comma-separated address fragments.** Name
matching keeps the full normalised name plus the part before the first comma
(while still honouring semicolon/pipe-separated alternatives and alias tags);
trailing comma-separated road/locality/city fragments are not treated as
alternative names. This prevents distinct markets, schools, bus stops or fuel
stations that merely share a locality token from being merged, so the current
snapshot has 360 markets (385 raw, 25 merged), 876 schools (968 raw, 92
merged), 409 bus stops (485 raw, 76 merged) and 346 fuel stations (375 raw, 29
merged). Name-based deduplication still cannot prove that two differently
named nearby POIs are distinct physical places.

For every trusted crash, straight-line great-circle distance to the nearest
mapped feature of each type is computed from real point/line/polygon geometry,
not from feature centroids; a crash inside a mapped polygon has distance 0
(only 3 crash–type pairs are zero, all crashes inside mapped intersection
polygons). Representative label coordinates are computed from geometry (polygon
area centroid, polyline half-length midpoint or point; multipart features
weighted by area/length), while every distance query uses the full geometry.

The page uses thresholds of 100 m, 250 m, 500 m and 1 km. Spatial statistics
use the 682 crashes with trusted geocodes (4 untrusted records are excluded and
shown as excluded). Default view: markets within 500 m hold 412 of 682 crashes
(60.4%, 736 deaths, 1,128 injuries); their category-mix difference is
exploratory and not significant (chi-square 5.36, df = 6, p = 0.49911; 0.0% of
expected cells below 5). Median nearest distance is 0.342 km for markets,
0.438 km for bus stops, 0.422 km for schools, 0.447 km for fuel stations,
0.686 km for bridges, 1.609 km for foot overbridges, 12.034 km for U-turns
(IQR 3.1–27.757 km) and 40.861 km for railway crossings (IQR 18.373–56.617 km).
At 500 m, 412 crashes are near a mapped market, 376 near a school, 363 near a
fuel station, 354 near a bus stop, 285 near a bridge, 187 near a foot
overbridge, 42 near a U-turn, 31 near a commercial area, 29 near a toll plaza,
63 near an intersection, 15 near a flyover and 4 near a railway crossing; at
1 km, 68 crashes are near a mapped U-turn and 14 near a railway crossing
(mapped feature counts across the 12 types: 360 markets, 876 schools, 346 fuel
stations, 409 bus stops, 209 bridges, 99 foot overbridges, 14 U-turns, 28
commercial areas, 10 toll plazas, 169 intersections, 8 flyovers and 3 railway
crossings). No crash lies within 250 m of a retained railway crossing; the 4
crashes within 500 m (11 deaths) occurred in 2016 (2 crashes, 7 deaths), 2017
(1 crash, 3 deaths) and 2026 (1 crash, 1 death), in Cumilla (3 crashes, 8
deaths) and Chattogram (1 crash, 3 deaths), and 14 crashes (51 deaths, 40
injuries) lie within 1 km. The page has an infrastructure table across all four
thresholds, category/district/hotspot breakdowns, a 2015–2026 trend (trusted
spatial crashes only: 2015–2019 and 2026 totals 25, 104, 95, 97, 98 and 263;
near-market-500 m 16, 57, 59, 54, 67, gaps for 2020–2025 and 159 in 2026;
near-railway-500 m 0, 2, 1, 0, 0, gaps and 1 in 2026; the year filter is not
applied to the trend, while district, category and hotspot filters are), a
Leaflet map, and low-coverage warnings. The map has interactive year chips
synced to the year selector (built 2015–2019 and 2026, and explicit “No built
dataset” 2020–2025 states); the map title and caption state the active year,
and a missing year keeps all 12 mapped infrastructure layers while crash dots
stay empty. Base imagery also follows the map year: built years use their own
dated Esri Wayback tile URL (2015 `28163` / 2015-12-16, 2016 `18966` /
2016-12-20, 2017 `25521` / 2017-11-16, 2018 `23448` / 2018-12-14, 2019 `4756` /
2019-12-12, 2026 `12718` / 2026-12-17), while the all-built-years view and
2020–2025 use current Esri World Imagery; manual pins are drawn on top in every
year and remain excluded from OSM counts and statistics. The map shows **all 12
infrastructure types at once** in distinct colours (2,531 mapped features plus
449 context points = 2,980) with a legend below the map carrying exactly 12
items, each with a checkbox and clickable count. All vector layers share one
Leaflet canvas with a 5 px hit tolerance so thin lines, polygon boundaries,
rounded markers and crash dots are reliably clickable; the selected type is
restacked above the crash dots, and crash layers sit in the Leaflet layer
control.

- **Click any mapped OSM feature** (point, line or polygon) to open a popup with
  its name — or an explicit `Unnamed <type>` title plus a no-name note when OSM
  records no name — OSM category, element type/id (merged multipart clusters
  show `cluster/<id>`), geometry (and member-part count when multipart), merged
  OSM member count when applicable, OSM tags, alternative names when recorded
  (for example the Bengali name of Nilkhet Book Market), and representative
  coordinates. Hovering shows a short tooltip with type, name and OSM element id.
- **Click any crash dot** for its crash category, year, district,
  deaths/injuries, distance to the selected infrastructure type, threshold
  status and place.

Names and popup details are read from the snapshot only and do not change any
counts. Below the map, the **Manual infrastructure** panel lets you add
infrastructure that OSM does not map as a **point pin, line or area (polygon)**:

- Choose **Point**, **Line** or **Area** and click **Drop a pin / Draw line /
  Draw area on map**. For a line or area, click the map to add vertices (for an
  area, click around the boundary). Double-click the last point, press Enter, or
  click **Finish line** / **Finish area** to finish; Backspace or **Undo last
  point** removes the last vertex and Esc cancels. Draft vertices can be dragged
  to adjust them before finishing. While a drawing/move mode is active, the
  shared vector pane ignores pointer events so every click on the map adds a
  vertex or moves the shape — even when it lands on an OSM feature, crash dot
  or saved manual shape — instead of opening a popup.
- Saved lines and areas use the chosen infrastructure type's colour with a white
  casing, a dashed body (plus a translucent fill for areas) matching the OSM
  vector style, with hover tooltips, click popups and a geometry summary. A
  draggable type-colour handle sits at the line's half-length midpoint or the
  area's centroid. Point pins remain draggable teardrop markers.
- Manual features can be edited (type, name, notes), redrawn while preserving
  the typed type/name/notes until **Save pin**/**Update pin** is pressed, moved
  by dragging the pin/handle or using **Move** and clicking the map, hidden or
  shown, and deleted from the list or popup. Reloading the page restores them
  from the server store.
- The store is `data/research/manual_infrastructure.json` (schema 2) with
  `geometry_type` `point|line|polygon` and `coords` as `[[lat, lon], ...]`;
  legacy lat/lon-only records still load as points. Validation allows at most
  500 vertices, removes consecutive duplicate points, strips an explicit
  polygon closing vertex, requires at least 2 distinct points for a line and at
  least 3 distinct points plus at least 1 m² for a polygon, and rejects missing
  coordinates. Sending only `lat`/`lon` to PATCH translates every vertex of a
  line or area server-side; point, polyline midpoint and area-centroid anchors
  use the same equirectangular formulas in the browser and on the server.
- **Manual annotations are deliberately excluded from every OSM count, chart,
  distance index and statistic** (every record and API response carries
  `included_in_statistics: false`). Adding, moving, editing or deleting them
  never changes the OSM snapshot counts, legend counts or any statistic.

**Everything here is a spatial association, not a causal effect.** Low-coverage types (U-turns,
commercial areas, intersections, markets) are flagged because OSM mapping is
partial; mapped counts are minimum mapped counts, not a complete inventory, and
OSM mapping completeness cannot be field-verified here.

### Shared rules and reused components

- **Shared spatial constants** in `research_analysis.py`: 1 km site match and
  1 km site-area radius; 250/500/1000 m infrastructure catchments; 100/250/500/1000 m
  crash-distance thresholds; highway sections north ≥ 23.25°N, central
  22.90–23.25°N, south < 22.90°N; urban if at least 3 mapped school / market /
  bus stop / fuel station / commercial features lie within 500 m, otherwise
  rural (an OSM proxy, not an administrative classification). F3 tracked-area
  shares use trusted geocoded crashes in both numerator and denominator; F4
  distances use trusted spatial crashes only and real feature geometry, and its
  trend ignores the year filter.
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
  untrusted geocodes never enter spatial calculations; inferential, descriptive
  and circular comparisons are labelled separately; OSM coverage is reported
  as mapped minimum counts.

### Regenerating the research snapshots

`data/` is gitignored, so these runtime files are built locally (or by your
deployment) rather than committed:

```bash
# 1) OSM infrastructure snapshot (schema 2) -> data/research/infrastructure_osm.json
#    Needs `python -m pip install osmium`; downloads the Geofabrik Bangladesh
#    extract unless --pbf points to a local copy. A full PBF parse takes ~6–10
#    min and writes deduplicated physical features, real geometry, per-type raw
#    and physical counts and PBF SHA-256/timestamp provenance. Railway level
#    crossings are kept only where an N1 highway way and a mapped railway way
#    share the level_crossing node (side-road/service/yard crossings excluded),
#    and N1 clusters within 100 m (divided carriageways) are merged. U-turns
#    combine tagged turning_loop/turning_circle elements with paired one-way
#    N1 *_link median crossovers (20–120 m, pairs within 150 m merged). POI
#    name matching uses the full name and the part before the first comma only,
#    not comma-separated address fragments.
../n1env/bin/python3 research_osm_fetch.py
# or: ../n1env/bin/python3 research_osm_fetch.py --pbf /path/to/bangladesh-261216.osm.pbf --out /path/to/output.json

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

82 `unittest` tests cover the classifier rules and cache safety, clustering and
stable site numbering, status rules, dated-imagery descriptors and year-specific
research map payloads, N1-only railway-crossing filtering and 100 m dual-carriageway
merging, U-turn crossover extraction/pairing and comma-address POI name
matching, synthetic and production control-matching constraints,
polygon-centroid/representative-point precision and snapshot schema-2 counts
and geometry grounding, all four module payloads (including the all-type F4
map layers, curated feature tags/name variants and crash-to-N1 rail proximity)
and filters, the hub, strict JSON responses, all five research pages/APIs and
the existing pages/routes/assets, plus the manual-infrastructure store and API
(point/line/area create-read-update-delete round-trips, legacy point loading,
vertex limits, duplicate/closing-vertex normalisation, degenerate geometry
rejection, server-side translation and anchor consistency, separate-file
persistence, OSM payload/counts unchanged when manual shapes exist, and the F4
HTML/JS/CSS hooks). Pure rule tests always run; production-data tests skip
cleanly when `data/` is absent.

### Data limitations

- The current production store has built datasets for **2015–2019 and 2026**
  (the 2026 dataset is the user-uploaded “2026 incomplete” build); 2020–2025
  are explicit gaps. `sample_data/n1_2012_2026_snapshot.csv` is for temporary
  tests and is never loaded as production data.
- Four of 686 crash records lack trusted geocodes (3 in 2018 and 1 in 2019) and
  are excluded from all spatial work (F2 crash-level, F3 area counts and
  shares, F4); they remain in F1's aspatial classification totals. Crash-record
  deduplication removed 0 records in the current build. The 2026 “incomplete”
  dataset contributes 263 crashes, all with trusted geocodes; one 2026 row
  carries a geocode far outside the N1 corridor (2.78°N, 91.57°E), so it stays
  in 2026 spatial denominators and distance means/maxima but lies near no
  mapped feature and does not change near-feature counts.
- The OSM infrastructure snapshot is a single dated extract (OSM base
  `2026-12-16T21:21:18Z`, fetched `2026-12-21T07:42:29+00:00`) with partial
  coverage: **4,187 raw mapped elements were deduplicated to 2,980 physical
  features (1,207 merged/removed)**. Railway level crossings are restricted to
  mapped `railway=level_crossing` nodes shared by both an N1 highway way (ref
  contains `N1`) and a mapped railway way, with divided-carriageway N1 clusters
  within 100 m merged into one physical crossing; side-road, service and yard
  crossings near N1 are excluded, so a real N1 crossing that is unmapped or not
  connected to an N1 way in OSM cannot be counted. Retained crossings: 3 (from
  756 raw nodes; 4 N1 clusters, 14 valid nodes, 1 merge within 100 m, 273
  clusters/599 nodes not on N1 and 69 clusters/143 nodes with no mapped road
  way excluded). U-turns combine explicitly tagged
  `highway=turning_loop`/`turning_circle` elements with N1 median U-turns
  mapped as paired one-way `*_link` crossovers between opposing one-way N1
  carriageways (20–120 m links, directional pairs within 150 m merged into one
  site; a lone unnamed crossover link is excluded as a junction slip); U-turns
  not mapped in either form cannot be counted, and the resulting 14 physical
  U-turns (4 tagged points + 10 paired crossover sites) are a mapped minimum.
  Tagged turning nodes are kept one per OSM element, so the two turning-circle
  nodes about 25 m apart at Dwanbazr mor remain two mapped elements rather than
  a guessed merge.
  Name-based POI dedupe keeps the full normalised name plus the part before the
  first comma and does not treat comma-separated address fragments as
  alternative names, so distinct POIs sharing a locality token are not merged;
  conversely, differently named nearby duplicates of one physical POI may stay
  as separate mapped features. OSM mapping completeness and ground truth
  **cannot be verified in the field**; mapped counts are minimum mapped counts,
  not a complete inventory. U-turns, commercial areas, intersections and
  markets are low-coverage types. Road width, median width, traffic volume and
  posted speed limits are not available in the source data and are listed as
  unavailable rather than estimated. Representative label coordinates come from
  geometry (area centroid / half-length midpoint / point; multipart weighted
  average) and may fall outside an individual part of a multipart feature,
  though inside its combined bounding box; all distance calculations use the
  full point/line/polygon geometry.
- Urban/rural setting is an OSM POI proxy; land-cover shares come from a
  pretrained segmentation model, not ground survey; the N1 land cover is
  inferred. District matching in F2 relies on Nominatim reverse geocoding and
  cannot be field-verified beyond the returned district.
- Module 2 has **24 tracked sites but 21 matched pairs** (`S06`, `S23` and
  `S24` unmatched; the fixed control snapshot predates the 2026 dataset) and
  paired tests are exploratory: only 18 inferential tests are valid, BH-FDR
  q-values are computed within that 18-test family, 21 comparisons are
  descriptive only (15 circular with the urban/rural proxy) and 14 low-count
  contrasts (13 infrastructure rows and one road-geometry row) are not tested.
  Crash-level p-values are descriptive separation only. The hotspot/control
  comparison is an observational contrast, not a causal evaluation. Module 4
  reports spatial associations only; category-mix chi-square tests are
  exploratory with expected cells below 5, and the F4 trend ignores the year
  filter.
- Hotspot status labels (“persistent”, “declining”, “emerging”,
  “disappeared”) describe presence in the exported top lists and hotspot crash
  counts; they do not prove that a location is safe or unsafe. F3 tracked-area
  shares use trusted geocoded crashes in both numerator and denominator and
  show the excluded untrusted count.
- Manual infrastructure points, lines and areas are **unverified user
  annotations**, not OSM data or field-verified ground truth. They are stored
  separately in `data/research/manual_infrastructure.json` (at most 2,000
  records, 500 vertices per geometry) and are excluded from every OSM count,
  chart, distance index and statistic; adding or deleting them cannot change
  any OSM snapshot figure. The manual anchor (point, polyline midpoint or
  area centroid) is a representative location only, and manual shapes do not
  participate in crash-distance calculations. Because they are runtime data,
  they are not included in the built datasets or in the OSM snapshot.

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
├── research_routes.py   research pages + /api/research/* routes
├── research_manual_infra.py  separate manual point/line/area annotation store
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
│   ├── research/        OSM infrastructure, matched controls, manual store, caches
│   ├── tile_cache/      downloaded Esri satellite tiles
│   ├── tmp/             transient uploads
│   └── app.log
├── run.sh
├── run_public.sh        start the app + ngrok public tunnel (optional)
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
