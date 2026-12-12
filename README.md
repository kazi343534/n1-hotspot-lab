# N1 Hotspot Lab

A local website around the N1 (Dhaka–Chattogram Highway) crash-hotspot agent.
Upload one CSV per year — or one file covering many years — and the site runs
the same cleaning, dedupe, clustering, ranking, map and KML pipeline as
`n1_hotspots_v2.py`. Every year is kept in one searchable archive with a
year-by-year comparison view.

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
  full-size PNG download.
- **Crash log** — searchable, sortable, filterable by hotspot and by location
  reliability; exportable as CSV.
- **Trends** — monthly crashes/deaths, 24-hour profile, vehicles, accident
  types and districts.
- **Downloads** — KML, ranked CSV, clean events CSV, standalone HTML map,
  overview PNG, close-ups, original source CSV, and a ZIP of everything.

**Rebuild** re-runs the agent on the same source with new settings. **Delete**
removes the source and every generated file.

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

## Outputs

Each build writes the same files as the original agent into
`data/datasets/<id>/outputs/`:

```
n1_hotspots_ranked.csv
n1_events_clean.csv
n1_hotspot_map.png
n1_hotspot_1.png … n1_hotspot_N.png   (if close-ups are on)
n1_hotspot_streetmap.html
n1_hotspots.kml
web/                                   website previews (JPEG/thumbnails)
build.json                             full JSON result stored by the site
```

The engine’s ranked CSV, clean-events CSV, KML and no-tile overview PNG are
byte-for-byte identical to `n1_hotspots_v2.py` on the tested years; the
standalone street-map HTML matches as well.

---

## Project layout

```
n1_hotspot_web/
├── app.py               Flask app: store, jobs, upload, pages, APIs
├── hotspot_engine.py    refactored build_hotspots() — clustering, maps, KML
├── github_store.py      restore/save dataset zips in a GitHub Release
├── wsgi.py              production entry point for Gunicorn / Render
├── render.yaml          free Render web service blueprint
├── road_cache_N1.json   cached OpenStreetMap N1 centreline (optional snapping)
├── sample_data/
│   ├── n1_2015_2016.csv
│   └── n1_2012_2026_snapshot.csv
├── templates/           Jinja pages (overview, year, compare, upload)
├── static/              CSS, JS, favicon
├── data/
│   ├── datasets.json    dataset index
│   ├── datasets/        per-dataset source + outputs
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
callback receives `(percent, message)` for the web job queue.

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
  with seven close-ups is typically 8–15 seconds locally; on Render’s free
  0.1-CPU instance expect minutes, plus the GitHub upload.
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
contributors. Imagery: Esri World Imagery.
