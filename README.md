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

A fresh local site is seeded with five years: **2015**, **2016**, **2017**,
**2018** and **2019**. They are marked “Sample” and can be deleted like any
other dataset. This workspace's live store instead holds uploaded, non-sample
datasets for **all 12 years 2015–2026** — 13 ready datasets in total, because
2020 was uploaded twice (`2020-f50352` “2020” and `2020-3-f57b26` “2020 (3)”).
The research build dedupes the repeated 2020 upload out of research events and
hotspot rows while Compare still lists both uploads separately.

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

**Every hotspot name on a per-year page carries its dataset label.** The ranked
list, close-up card titles and alt text, land-cover labels, hotspot filter
options, download entries and the embedded standalone map popups/tooltips write
names as `Name (label)` — for example `Chandina Bus Stand (2018)` and, for the
repeated upload, `Fatehpur, Mohipal (2020 (3))`. New builds embed the label in
`n1_hotspot_streetmap.html`; builds created before this change are qualified at
serve time by `qualify_streetmap_html()` without rewriting files on disk.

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
selected dataset's `build.json`; with a single selected year, that year's own
release. The live store carries a dated release for all 12 years: 2015 `28163`
(2015-12-16), 2016 `18966` (2016-12-20), 2017 `25521` (2017-11-16), 2018
`23448` (2018-12-14), 2019 `4756` (2019-12-12), 2020 `29260` (2020-12-16),
2021 `26120` (2021-12-21), 2022 `45134` (2022-12-14), 2023 `56102`
(2023-12-07), 2024 `16453` (2024-12-12), 2025 `13192` (2025-12-18) and 2026
`12718` (2026-12-17).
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

**Hotspot names on Compare include their year.** Map marker tooltips and popup
titles, match-table year cells, per-year leaderboards and the
top-repeating-hotspot note render each year-specific name as `Name (label)`
(e.g. `Chandina Bus Stand (2018)` and `Fatehpur, Mohipal (2020 (3))`), while the
recurring group row keeps its shared Stretch label. The stat note compresses
repeated calendar years, for example `Basantapur Bridge, Batisa Union (2016,
2018–2020, 2024, 2026)`. The API payload still carries the raw `main_place` /
`name` strings; the suffix is composed for display by
`N1Research.hotspotLabel`.

Matching is a comparison aid, not a statistical identity test. If uploaded
datasets overlap (for example a 2015–2016 file plus separate 2015 and 2016
files), totals will double-count those years. The live store contains exactly
such an overlap — `2020-f50352` (“2020”) and the repeated upload
`2020-3-f57b26` (“2020 (3)”) — so Compare shows 13 rows for 12 calendar years
and displays its overlap warning; the research suite dedupes duplicate-year
events and hotspot rows instead.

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

A full project methodology PDF covering every module and the Compare section is
at `docs/N1_Hotspot_Lab_Methodology.pdf` (source `docs/methodology.html`,
rendered by `docs/build_methodology_pdf.py`).

The window is 2015–2026, but a year only has content when a dataset for it has
been built. The live production store has **all 12 years 2015–2026 built**,
carried by **13 ready datasets** because 2020 was uploaded twice
(`2020-3-f57b26`, label “2020 (3)”, alongside `2020-f50352`, label “2020”).
The 13 source files hold 1,813 rows; cleaning/dedupe inside each build produces
1,734 built crash records. Cross-dataset event dedupe (keep-first in ready
order) removes the duplicate 2020 upload's 57 rows, and
`_dedupe_hotspot_rows()` drops any later-dataset hotspot row within 1 km of an
already-kept row for the same calendar year, so research uses **1,677 crash
records** (duplicate 2020 contributes 0 events and 0 hotspot rows). A store
missing a year still shows that year as an explicit gap (“No built dataset”),
never estimated or interpolated; that gap/fallback behaviour is covered by the
synthetic `GapScenarioTests`.

### 1. Accident-type classification

Every crash's original `accident_type` text is preserved and classified by
fixed, explainable rules into eight categories: pedestrian-related, head-on,
rear-end, motorcycle-related, sideswipe/overtaking, loss of control/overturning,
run-off-road, and other/mixed/unspecified. Ambiguous wording is not guessed:
conflicting mechanism cues, generic collision wording, and missing values go to
“other” with the reason recorded. In the current 2015–2026 research build (1,677 crashes after duplicate-year
dedupe; 2,729 deaths, 4,526 injuries), 850 of 1,677 crashes (50.7%) carry a
clear mechanism cue; 827 are other (37 mixed, 790 unspecified; 0 empty), and
the raw `accident_type` column has 431 unique values. Category totals are:
pedestrian-related 401 (530 deaths / 185 injuries), head-on 39 (73 / 144),
rear-end 116 (167 / 314), motorcycle-related 81 (116 / 31), sideswipe/overtaking
1 (0 / 2), loss of control/overturning 185 (300 / 1,223), run-off-road 27
(76 / 247) and other 827 (1,467 / 2,380). District totals: Cumilla 550,
Chattogram 461, Narayanganj 204, Feni 167, Munshiganj 149 and Dhaka 146.
Classification is aspatial, so all 1,677 research crashes — including the 50
with untrusted geocodes — take part here; the duplicate 2020 upload contributes
0 events. The page shows raw wording, classification, cues/reasons, counts
and percentages, severity by category, 2015–2026 trend, district comparison,
and a searchable/sortable raw-value table. Filters: year, district, category,
hotspot status.

### 2. Hotspots vs matched non-hotspot controls

After duplicate-year dedupe (`_dedupe_hotspot_rows`, keep-first per site and
calendar year within 1 km), the current build clusters **82 hotspot-year rows**
(5 in 2015 plus 7 in each of 2016–2026) into **34 tracked sites** (`S01`–`S34`).
Site numbering is stable so the fixed control snapshot stays aligned: the 22
historical sites (`S01`–`S22`) keep the 2015–2019 numbering and their
2015–2019 weighted anchor centroids (also used for the matching section and
urban/rural setting), while newer-only sites are appended as `S23` Matuail,
Jatrabari (Dhaka; 2023), `S24` Sanarpar (Narayanganj; 2020), `S25` Malikhil,
Daudkandi (Cumilla; 2023), `S26` Harikhola, Chandina (Cumilla; 2020), `S27`
Paduar Bazar (Cumilla; 2026), `S28` Miabazar (Cumilla; 2024), `S29` Atgram
rastar matha (Cumilla; 2026), `S30` BSCIC Industrial Area (Feni; 2023–2024),
`S31` Muhuriganj (Feni; 2024), `S32` Baratakia Rail Crossing, Mirsarai
(Chattogram; 2022), `S33` Uttar Banshbaria, Banshbaria Union (Chattogram; 2025)
and `S34` Kumira (Chattogram; 2025). Each site is matched 1:1 to a non-hotspot N1
control in `data/research/control_sites.json` on the same district, highway
section and urban/rural OSM proxy. Controls are resampled N1 centreline points
more than 2 km from every historical hotspot and at least 2 km from one another.
In the current build **21 pairs are matched** (`C01`–`C21`, `P01`–`P21`);
**S06 and S23–S34 are unmatched** (`S06` because no candidate in its district
passed Nominatim verification; `S23`–`S34` post-date the fixed control snapshot,
which was built from the 24 legacy sites). A rough nearest-crash estimate is
rejected when Nominatim contradicts the district; a candidate is never
relabelled to the hotspot's district. All 21 matched controls are
Nominatim-verified and have `landcover_status = ok`. The fixed snapshot means
newer members nudge combined site centroids closer than the original 2 km
exclusion: among the 21 matched pairs the closest is `P06` C06–S07 at **1.84 km**
(`P10` C10–S11 is 2.04 km, `P17` C17–S18 2.01 km, `P14` C14–S15 2.01 km); every
pair still matches on district, section and setting. Legacy controls also sit
under 2 km from a legacy site (`C01`–`S01` 1.95 km, `C04`–`S06` 1.76 km,
`C06`–`S07` 1.84 km), and newer-only sites come closer still to existing
controls (`C16`–`S30` 0.18 km, `C07`–`S25` 0.62 km, `C02`–`S24` 1.14 km,
`C19`–`S32` 1.67 km); controls are at least 2.007 km apart (C04–C05). The 21
pairs cover districts Chattogram 4, Cumilla 10, Dhaka 1, Feni 2, Munshiganj 2
and Narayanganj 2; sections central 3, north 14 and south 4; settings rural 9
and urban 12.

The module compares **53 metrics** — 4 road-geometry, 36 infrastructure
(12 types × 250/500/1000 m), 9 land-cover shares, 4 crash-burden figures — with
two-sided paired Wilcoxon signed-rank tests on valid pair differences (at least
5 non-zero pairs) and Benjamini–Hochberg FDR across the **16-test family**.
**16 inferential tests are valid; 9 have nominal p < 0.05 and 5 survive
BH-FDR q < 0.05**:

- lower cropland share (median 11.80% vs 40.88%, p = 0.000007, q = 0.000112;
  1 hotspot higher / 20 lower);
- higher mapped built-up proxy share (14.26% vs 5.56%, p = 0.001154, q = 0.007328;
  19 higher / 2 lower);
- higher mapped building share (8.91% vs 3.22%, p = 0.001374, q = 0.007328;
  18 higher / 3 lower);
- higher road share (3.43% vs 2.38%, p = 0.009133, q = 0.036532;
  13 higher / 8 lower);
- more mapped bridges within 1,000 m (median 1 vs 0, mean 1.095 vs 0.429,
  p = 0.014961, q = 0.047875, 11 hotspots higher / 3 lower / 7 ties).

Four nominal-only results do **not** survive FDR at 16 tests: higher grass share
(30.67% vs 18.16%, p = 0.021571, q = 0.057523; 16 higher / 5 lower), more mapped
foot overbridges within 500 m (mean 0.381 vs 0.048, sum 8 vs 1, p = 0.03125,
q = 0.070112, 6 hotspots higher / 0 lower / 15 ties), higher vegetation proxy
share (57.66% vs 44.40%, p = 0.035056, q = 0.070112; 16 higher / 5 lower) and
more mapped bridges within 500 m (mean 0.667 vs 0.190, sum 14 vs 4,
p = 0.043701, q = 0.077691, 10 higher / 3 lower / 8 ties). Other valid tests are
not significant — U-turns within 1 km (p = 1.0, 2 higher / 3 lower / 16 ties),
foot overbridges within 1 km (p = 0.117, q = 0.188), bridges within 250 m
(p = 0.183, q = 0.243), curvature (p = 0.585, q = 0.669), water share
(p = 0.179, q = 0.243), tree share (p = 0.288, q = 0.354) and bare-land share
(p = 0.765, q = 0.816). **16 low-count contrasts** have fewer than 5 non-zero
pairs and are **not tested**: 15 infrastructure rows — `infra_flyover_250/500/1000m`,
`infra_foot_overbridge_250m`, `infra_uturn_250/500m`,
`infra_toll_plaza_250/500/1000m`, `infra_intersection_250/500/1000m` and
`infra_railway_crossing_250/500/1000m` — and one road-geometry row
(`sharp_turns_ge_30deg`, zero non-zero pairs). Twenty-one comparisons are
**descriptive only**: 15 circular POI rows (bus stop, market, school, fuel
station and commercial area are used to define the urban/rural setting) and 6
context rows (N1 length and nearest distance because hotspot points are crash
centroids while controls lie on the centreline, plus four area crash-burden rows
because hotspots were selected for crash clustering). Crash-level contrast uses
the 1,627 trusted-geocode crashes: 513 inside exported hotspot circles vs 1,114
outside (986 vs 1,657 deaths; 1,990 vs 2,350 injuries; 467 vs 991 fatal crashes;
192.2 vs 148.7 deaths per 100 crashes; 387.9 vs 211.0 injuries per 100; mean
severity 9.65 vs 6.57; two-sided Mann–Whitney p < 0.001 for deaths per crash and
severity; category-mix chi-square 13.06, df = 7, p = 0.07063, 12.5% of expected
cells below 5). It is marked descriptive only because hotspots were selected for
crash clustering and the outside group includes crashes near hotspots outside
the exported circles; those p-values describe separation, not an inferential
effect. The 50 untrusted records are excluded. Road width, median width, traffic
volume and speed limits are **not available** and are listed explicitly as
unavailable rather than estimated.

The matched-pairs map opens on **all built years** — 21 matched pairs (21
hotspot sites shown), 21 controls, 21 pair links and 1,627 trusted crash dots —
and adds map-only year chips for 2015–2026 without changing the filters, tables
or statistical tests. All 12 years are built, each with its own year-specific OSM
snapshot (`snapshot_kind = "year_specific"`) and dated Wayback release, and the
chips switch the map client-side to that year’s active matched pairs, snapshot
layers and overlays:

| Year | Pairs | Hotspots shown | Untrusted | Mapped OSM features | Notes |
| --- | --- | --- | --- | --- | --- |
| 2015 | 4 (P04, P10, P11, P21) | 5 | 0 | 537 | 25 crashes; S06 unmatched |
| 2016 | 6 (P06, P07, P12, P15, P19, P20) | 7 | 0 | 613 | 104 crashes; S06 unmatched |
| 2017 | 7 | 7 | 0 | 1,177 | 95 crashes |
| 2018 | 7 | 7 | 3 | 1,294 | 100 rows, 97 trusted |
| 2019 | 7 | 7 | 1 | 1,396 | 99 rows, 98 trusted |
| 2020 | 5 (P01, P05, P06, P15, P16) | 7 | 0 | 1,428 | 57 crashes; S24, S26 unmatched |
| 2021 | 7 | 7 | 20 | 1,438 | 92 rows, 72 trusted |
| 2022 | 6 | 7 | 12 | 1,558 | 122 rows, 110 trusted; S32 unmatched |
| 2023 | 4 (P01, P02, P03, P18) | 7 | 6 | 1,999 | 150 rows, 144 trusted; S23, S25, S30 unmatched |
| 2024 | 4 (P03, P10, P15, P19) | 7 | 1 | 2,394 | 194 rows, 193 trusted; S28, S30, S31 unmatched |
| 2025 | 4 (P02, P10, P16, P18) | 7 | 0 | 2,434 | 286 crashes; S06, S33, S34 unmatched |
| 2026 | 5 (P06, P09, P15, P16, P20) | 7 | 7 | 2,531 | 353 rows, 346 trusted; S27, S29 unmatched |

A view for a year with no built crash dataset (synthetic gap case) would keep
that year's snapshot layers and leave pairs, controls, links and crashes empty;
nothing is estimated. In a year view, hotspot rank, crashes, deaths, injuries,
radius and land cover are year-specific — land cover uses that year’s ranked
circle segmentation (`members[year].seg`). Matched controls were segmented once
using the matched hotspot’s latest circle radius and imagery year, so control
land cover in every year view is that same latest-matched value (for example
C10 keeps 2019 imagery in the 2015 view and appears only in years when its
hotspot is ranked) and is labelled **not year-specific**. The duplicate 2020
upload (`2020-3-f57b26`) is deduped out before hotspot rows are assembled, so
2020 has 5 pairs / 7 ranked sites / 57 crashes once. Every map view draws all 12
mapped OSM infrastructure types with real point/line/polygon geometry, clickable
feature popups, hover tooltips and a 12-item show/hide legend. OSM
infrastructure follows the map year: every built-year view carries that year's
own snapshot layers (`infrastructure_osm_<year>.json` for 2015–2025, the base
2026 snapshot for 2026), the all-built-years/default view uses the base 2026
snapshot, and a missing snapshot file falls back explicitly to 2026 with a
reason; matched-pair statistics and control data stay on the fixed 2026
OSM/control snapshot.

**Hotspot names carry their year on F2.** Map tooltips, the pair list, the
detail drawer title/place and the pairs table show `Name (label)` in a year
view, using that year's `main_place` when it differs from the canonical site
name, and `Name (latest YYYY)` in the all-built-years view (latest year from
`years_seen`, e.g. `Rayerbagh (latest 2023)`). Controls keep their fixed
snapshot names.

**Base imagery follows the map year on every research map (F2/F3/F4).** Every
built year 2015–2026 uses the dated Esri World Imagery Wayback tile URL recorded
in its own `build.json` `imagery` block, so the satellite base changes when you
switch years: 2015 release `28163` (2015-12-16), 2016 `18966` (2016-12-20),
2017 `25521` (2017-11-16), 2018 `23448` (2018-12-14), 2019 `4756`
(2019-12-12), 2020 `29260` (2020-12-16), 2021 `26120` (2021-12-21), 2022
`45134` (2022-12-14), 2023 `56102` (2023-12-07), 2024 `16453` (2024-12-12),
2025 `13192` (2025-12-18), 2026 `12718` (2026-12-17), served from
`https://wayback.maptiles.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/{release}/{z}/{y}/{x}`
(max native zoom 17). All 13 ready datasets (2020 twice) carry
`imagery.status = ok`. Esri Wayback may HTTP-redirect a tile for an area whose
imagery did not change to the earlier release that last updated that tile (for
example, an unchanged 2016 tile can resolve to release `28163`); this is normal
Wayback behaviour, while the request still carries that year's own release URL.
The all-built-years view uses current Esri World Imagery, and a year without a
built dataset (synthetic gap case) would also use current imagery with an
explicit no-dataset note — no historical map is fabricated for missing years. A
badge on each map states the active imagery label, release/date or
current/no-dataset reason, and the active OSM snapshot label and kind
(year-specific or explicit fallback); the Leaflet base-layer control name also
reflects the active imagery. The 12 OSM infrastructure layers are drawn with
real geometry, colors and clickable details from the selected year's own
snapshot, so switching years changes both the satellite base and the
infrastructure above it. F2 switches imagery and layers client-side with its
year chips (no extra API request) from the payload's `year_imagery` catalog and
per-year `infra_layers`; F3 uses the focus year selected in its filter; F4 uses
its synced year chips/selector.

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

After duplicate-year dedupe (`_dedupe_hotspot_rows`, keep-first per site and
calendar year within 1 km), hotspot rows are matched across years within 1 km
into **34 sites and 82 hotspot-year rows** (5 rows in 2015 plus 7 in each of
2016–2026), keeping at most one row per site per year. A site's status is
computed at the latest available year from its presence in the exported top list
and its hotspot crash count versus its peak. In the current build the built
years have 5, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7, 7 hotspots in 2015–2026 (the
duplicate 2020 upload contributes 0 rows). At the latest year 2026, 1 site is
persistent (`S17` Mohipal), 0 declining, 6 emerging (`S07`, `S10`, `S16`,
`S21`, `S27`, `S29`) and 27 disappeared. Comparing the 2026 and previous
available 2025 rankings, `S07`, `S10`, `S16`, `S21`, `S27` and `S29` are new and
`S02`, `S06`, `S11`, `S19`, `S33` and `S34` dropped out. The 2026 focus has 353
N1 rows, 346 trusted spatial (7 untrusted), 477 deaths and 821 injuries; the
tracked 1 km area around all sites held 206 of the 346 trusted geocoded N1
crashes (**59.5%**; 304 deaths, 542 injuries). Across the built years the
tracked-area counts are 17, 56, 60, 64, 66, 43, 41, 72, 83, 104, 146 and 206,
against N1 spatial totals 25, 104, 95, 97, 98, 57, 72, 110, 144, 193, 286 and 346
(N1 all-row totals 25, 104, 95, 100, 99, 57, 92, 122, 150, 194, 286 and 353;
untrusted rows 0, 0, 0, 3, 1, 0, 20, 12, 6, 1, 0 and 7 are excluded from both
numerator and denominator and reported on the page). The focus tracked-area
count/share respects the current site filters (`district`, `section`, `status`,
`only`), while exported rankings stay global. The page includes yearly rankings
for all 12 built years 2015–2026 (a store missing a year would show “No built
dataset” for it), a Location × Year matrix, a tracked-versus-N1 trend, status
definitions and a click-through site profile drawer (yearly table, area vs
hotspot chart, land cover, infrastructure, road geometry, crash categories). The
tracked-sites map also draws all 12 mapped OSM infrastructure layers from the
focus year's OSM snapshot with real point/line/polygon geometry, clickable
popups and the same 12-item legend, restacked underneath the tracked site
markers and radius circles. The map and payload follow the focus year: all 12
layers come from the focus year's own OSM snapshot (2015–2025 annual files, 2026
base; every focus year in the live store resolves `snapshot_kind =
"year_specific"`, explicit fallback if a file is absent) and set
`map.all_infra_mapped_total` and `map.infra_snapshot` (default 2026: 2,531
mapped features). Its base imagery follows the focus year selected in the year
filter: every built year 2015–2026 uses that year’s dated Esri Wayback tiles
(2015 release `28163` … 2026 release `12718`), while a focus year with no built
dataset (synthetic gap case) would use current Esri imagery with an explicit
no-dataset note; tracked sites and radius circles remain at the latest available
year. **Hotspot names carry their year on F3:** the focus-year ranking and all
12 yearly ranking lists show each hotspot's year-specific `main_place` with
that year, e.g. `Chauddagram Bazar Bus Stand, Chauddagram, Cumilla (2019)`
(with the canonical site name in a smaller sub-line when it differs), while
all-years views (matrix, status list, map tooltip, profile drawer) show
`Site (latest YYYY)`, e.g. `Mohipal (latest 2026)`. **“Disappeared” only means
the site is not in the latest exported top
list; it is not proof of safety**, and the site's real 1 km area crash counts
stay visible.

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

**Every year 2015–2025 has its own dated OSM snapshot.** To let the maps show
historical infrastructure, each year `Y` uses the Geofabrik Bangladesh extract
dated 1 January of `Y+1` (the end-of-year state), written to
`data/research/infrastructure_osm_<Y>.json` by the same scanner
(`bangladesh-160101.osm.pbf` → 2015, …, `bangladesh-260101.osm.pbf` → 2025);
2026 keeps the base snapshot above, unchanged. Each annual file carries the same
12 layers, schema, corridor filter, dedupe rules and provenance fields, and may
legitimately have a mapped count of 0 for a type (for example railway crossings
in 2015–2017). Labels read “OSM Y snapshot · Geofabrik extract <date>” for
Y &lt; 2020 and “OSM Y snapshot · OSM data <date>” for Y ≥ 2020; the base/current
label is “Current OSM snapshot (2026) · OSM data 2026-12-16”. If a requested
year's file is absent the loader returns the 2026 base with
`snapshot_kind = "fallback"`, `is_year_specific = false` and an explicit
`snapshot_fallback_reason` that the UI shows. On F4 the selected year's snapshot
drives the map layers, `all_infra_mapped_total`, proximity tables, crash
distances, `near` flags and the trend's distances and near counts; `all`
(default) uses the base 2026 snapshot. The default figures below are therefore
base-2026 figures. Manual annotations stay separate from every snapshot and statistic.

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
(6 crash–type pairs across the 12 types: 5 crashes inside mapped intersection
polygons and 1 inside a school polygon). Representative label coordinates are
computed from geometry (polygon area centroid, polyline half-length midpoint or
point; multipart features weighted by area/length), while every distance query
uses the full geometry.

The page uses thresholds of 100 m, 250 m, 500 m and 1 km. The default all-years
view has 1,677 crashes in view and spatial statistics use the **1,627 crashes
with trusted geocodes** (50 untrusted records are excluded and shown as
excluded); the duplicate 2020 upload contributes 0 events. Default view:
markets within 500 m hold 932 of 1,627 crashes (57.3%, 1,512 deaths, 2,233
injuries); their category-mix difference is exploratory (chi-square 14.96,
df = 7, p = 0.03649; 12.5% of expected cells below 5). Median nearest distance
is 0.396 km for fuel stations, 0.414 km for schools, 0.415 km for markets,
0.477 km for bus stops, 0.713 km for bridges, 1.533 km for foot overbridges,
10.337 km for U-turns (IQR 2.357–27.131 km) and 47.623 km for railway crossings
(IQR 21.481–60.102 km; mean 42.444 km). At 500 m, 932 crashes are near a mapped
market, 911 near a fuel station, 891 near a school, 832 near a bus stop, 658
near a bridge, 447 near a foot overbridge, 176 near an intersection, 135 near a
U-turn, 66 near a toll plaza, 62 near a commercial area, 45 near a flyover and
5 near a railway crossing; at 1 km, 1,290 are near a fuel station, 1,172 near a
school, 1,169 near a market, 1,105 near a bus stop, 1,003 near a bridge, 655
near a foot overbridge, 340 near an intersection, 199 near a U-turn, 137 near a
commercial area, 130 near a toll plaza, 56 near a flyover and 20 near a railway
crossing (mapped feature counts across the 12 types: 360 markets, 876 schools,
346 fuel stations, 409 bus stops, 209 bridges, 99 foot overbridges, 14 U-turns,
28 commercial areas, 10 toll plazas, 169 intersections, 8 flyovers and 3 railway
crossings). No crash lies within 250 m of a retained railway crossing; the 5
crashes within 500 m (13 deaths, 10 injuries, 5 fatal crashes; 1 in a hotspot)
occurred in 2016 (2 crashes, 7 deaths), 2017 (1, 3), 2021 (1, 2) and 2026 (1, 1),
in Cumilla (3) and Chattogram (2); 20 crashes (62 deaths, 51 injuries, 20 fatal,
5 in hotspots) lie within 1 km. The page has an infrastructure table across all
four thresholds, category/district/hotspot breakdowns, a 2015–2026 trend
(trusted spatial crashes only: totals 25, 104, 95, 97, 98, 57, 72, 110, 144,
193, 286 and 346 for 2015–2026; near-market-500 m 16, 57, 59, 54, 67, 29, 38,
59, 77, 110, 160 and 206; near-railway-500 m 0, 2, 1, 0, 0, 0, 1, 0, 0, 0, 0 and
1, with railway near-500 deaths 0, 7, 3, 0, 0, 0, 2, 0, 0, 0, 0 and 1 and
injuries 0, 0, 0, 0, 0, 0, 10, 0, 0, 0, 0 and 0; these default figures use the
base 2026 snapshot — selecting another year recomputes the distances and near
counts from that year's own OSM snapshot. The year filter is not applied to the
trend, while district, category and hotspot filters are), a Leaflet map, and
low-coverage warnings. The map has interactive year chips synced to the year
selector (all 12 years 2015–2026 are built and selectable; a store missing a
year would show an explicit “No built dataset” state); the map title and
caption state the active year, and a missing crash year would keep all 12 mapped
infrastructure layers from its own annual OSM snapshot while crash dots stay
empty. OSM infrastructure follows the selected year (2015–2025 annual files,
2026 base; `all` uses the 2026 base; every year view in the live store resolves
`snapshot_kind = "year_specific"` and missing snapshot files are explicit
fallbacks), and a year with no built crash dataset would still draw its own
snapshot. Base imagery also follows the map year: every built year 2015–2026
uses its own dated Esri Wayback tile URL (2015 `28163` / 2015-12-16, 2016
`18966` / 2016-12-20, 2017 `25521` / 2017-11-16, 2018 `23448` / 2018-12-14,
2019 `4756` / 2019-12-12, 2020 `29260` / 2020-12-16, 2021 `26120` / 2021-12-21,
2022 `45134` / 2022-12-14, 2023 `56102` / 2023-12-07, 2024 `16453` / 2024-12-12,
2025 `13192` / 2025-12-18, 2026 `12718` / 2026-12-17), while the all-years view
uses current Esri World Imagery and a year with no built dataset (synthetic gap)
would use current imagery with an explicit note; manual pins are drawn on top in
every year and remain excluded from OSM counts and statistics. The map shows
**all 12 infrastructure types at once** in distinct colours (in the default
all-years view, the base snapshot's 2,531 mapped features plus 449 context
points = 2,980; 2015–2025 draw their own snapshot's mapped counts 537, 613,
1,177, 1,294, 1,396, 1,428, 1,438, 1,558, 1,999, 2,394 and 2,434 in the same 12
layers) with a legend below the map carrying exactly 12 items, each with a
checkbox and clickable count. All vector layers share one Leaflet canvas with a
5 px hit tolerance so thin lines, polygon boundaries, rounded markers and crash
dots are reliably clickable; the selected type is restacked above the crash
dots, and crash layers sit in the Leaflet layer control.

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

# 1b) Annual OSM snapshots 2015–2025 -> data/research/infrastructure_osm_<year>.json
#     Year Y uses the Geofabrik extract dated 1 January of Y+1 (end-of-year
#     state): bangladesh-<YY+1>0101.osm.pbf -> infrastructure_osm_<Y>.json.
#     The 2026 view reuses infrastructure_osm.json above; do not overwrite it
#     with a January extract. Each build takes several minutes and uses about
#     1 GB of RAM, so run at most two extracts concurrently on an 8 GB machine.
for y in 2015 2016 2017 2018 2019 2020 2021 2022 2023 2024 2025; do
  yy=$(printf '%02d' $(( (y + 1) % 100 )))
  curl -sSL -o "bangladesh-${yy}0101.osm.pbf" \
    "https://download.geofabrik.de/asia/bangladesh-${yy}0101.osm.pbf"
  ../n1env/bin/python3 research_osm_fetch.py \
    --pbf "bangladesh-${yy}0101.osm.pbf" \
    --out "data/research/infrastructure_osm_${y}.json"
done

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

92 `unittest` tests cover the classifier rules and cache safety, clustering and
stable site numbering, status rules, year-qualified hotspot labels (helper
behaviour in Node, Compare/F2/F3/year-page markup, streetmap generator and
serve-time qualification/idempotence, including the duplicate `2020 (3)`
upload), dated-imagery descriptors and year-specific
research map payloads, the per-year OSM snapshot loader (2015–2025 annual files,
2026 base, `current` vs `year_specific` vs explicit fallback metadata and
F2/F3/F4 fallback payloads), duplicate-year hotspot-row dedupe
(`_dedupe_hotspot_rows` drops later-dataset rows within 1 km per site/year and
keep-first event dedupe removes the repeated 2020 upload from research), a
synthetic gap/fallback store (`GapScenarioTests`: only 2015–2019 and 2026 built,
2020–2025 absent, all-years and missing-year views) so missing-year behaviour
stays tested even though the live store builds all 12 years, N1-only
railway-crossing filtering and 100 m dual-carriageway merging, U-turn crossover
extraction/pairing and comma-address POI name matching, synthetic and production
control-matching constraints, polygon-centroid/representative-point precision
and snapshot schema-2 counts and geometry grounding, all four module payloads
(including the all-type F4 map layers, curated feature tags/name variants and
crash-to-N1 rail proximity) and filters, Compare (13 ready datasets including
the duplicate 2020 upload, each with its own dated imagery descriptor), the hub,
strict JSON responses, all five research pages/APIs and the existing
pages/routes/assets, plus the
manual-infrastructure store and API (point/line/area
create-read-update-delete round-trips, legacy point loading, vertex limits,
duplicate/closing-vertex normalisation, degenerate geometry rejection,
server-side translation and anchor consistency, separate-file persistence, OSM
payload/counts unchanged when manual shapes exist, and the F4 HTML/JS/CSS hooks).
Pure rule tests always run; production-data tests skip cleanly when `data/` is
absent.

### Data limitations

- The live production store has built datasets for **all 12 years 2015–2026**
  (13 ready datasets, because 2020 was uploaded twice: `2020-f50352` “2020” and
  `2020-3-f57b26` “2020 (3)”). The 13 source files hold 1,813 rows; each build's
  cleaning/dedupe produces 1,734 built crash records. Cross-dataset event dedupe
  (keep-first in ready order) removes the duplicate 2020 upload's 57 rows, and
  `_dedupe_hotspot_rows()` drops any later-dataset hotspot row within 1 km of an
  already-kept row for the same calendar year, leaving **1,677 research
  crash records** (duplicate 2020 contributes 0 events and 0 hotspot rows).
  Compare still lists each upload separately and warns about the overlap. A
  store missing a year would show it as an explicit “No built dataset” gap; the
  gap/fallback path is covered by the synthetic `GapScenarioTests`.
  `sample_data/n1_2012_2026_snapshot.csv` is for temporary tests and is never
  loaded as production data.
- 50 of the 1,677 research records lack trusted geocodes (3 in 2018, 1 in 2019,
  20 in 2021, 12 in 2022, 6 in 2023, 1 in 2024 and 7 in 2026) and are excluded
  from all spatial work (F2 crash-level, F3 area counts and shares, F4); they
  remain in F1's aspatial classification totals and crash-row counts. The 2026
  dataset is `2026-2df2a3` (“2026”): 353 crashes, 346 trusted spatial rows (7
  untrusted), 477 deaths and 821 injuries, built with dated Wayback release
  12718 (2026-12-17).
- The base OSM infrastructure snapshot (2026) is a single dated extract (OSM
  base `2026-12-16T21:21:18Z`, fetched `2026-12-21T07:42:29+00:00`) with partial
  coverage: **4,187 raw mapped elements were deduplicated to 2,980 physical
  features (1,207 merged/removed)**. The 2015–2025 annual snapshots come from
  Geofabrik extracts dated 1 January of the following year; their mapped counts
  grow over time and reflect what OSM had mapped by each extract date, so
  counts are not directly comparable across years as a complete inventory.
  Railway level crossings are restricted to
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
- Module 2 has **34 tracked sites but 21 matched pairs** (`S06` and `S23`–`S34`
  unmatched; the fixed control snapshot was built when only S01–S24 existed)
  and paired tests are exploratory: only 16 inferential tests are valid, BH-FDR
  q-values are computed within that 16-test family (5 survive FDR, 4 nominal
  only), 21 comparisons are descriptive only (15 circular with the urban/rural
  proxy, 6 contextual) and 16 low-count contrasts (15 infrastructure rows and
  `sharp_turns_ge_30deg`) are not tested — the remaining road-geometry metric
  `curvature_deg_per_km` is valid but not significant (p = 0.585). Crash-level
  p-values are descriptive separation only. The hotspot/control comparison is an
  observational contrast, not a causal evaluation. Module 4 reports spatial
  associations only; category-mix chi-square tests are exploratory with expected
  cells below 5, and the F4 trend ignores the year filter.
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
├── docs/
│   ├── methodology.html          methodology source (annual tables filled at build time)
│   ├── build_methodology_pdf.py  fills tables + renders PDF with headless Chrome
│   └── N1_Hotspot_Lab_Methodology.pdf  full project methodology PDF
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
