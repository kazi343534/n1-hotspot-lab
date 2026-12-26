"""
N1 Hotspot Lab — local website around the N1 crash hotspot engine.

Run:
    python3 app.py
Then open http://127.0.0.1:5005

Everything is stored locally in ./data.  No cloud, no database.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import math
import os
import re
import shutil
import threading
import time
import traceback
import uuid
import webbrowser
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
from flask import (
    Flask, Response, abort, jsonify, redirect, render_template, request,
    send_file, send_from_directory, url_for,
)

from hotspot_engine import (
    BuildConfig, BuildError, build_hotspots, qualify_streetmap_html,
    _canonical_columns, _read_csv, parse_date_series,
)
from github_store import GitHubStore
import research_analysis as RA

BASE = Path(__file__).resolve().parent


def _asset_version() -> str:
    """Cache-busting token based on the newest static asset or template edit."""
    latest = 0.0
    for folder in (BASE / "static", BASE / "templates"):
        try:
            for path in folder.rglob("*"):
                if path.is_file():
                    latest = max(latest, path.stat().st_mtime)
        except OSError:
            pass
    return str(int(latest))


ASSET_VERSION = _asset_version()

DATA = Path(os.environ.get("N1_DATA_DIR") or (BASE / "data")).expanduser().resolve()
DATASETS_DIR = DATA / "datasets"
TMP_DIR = DATA / "tmp"
TILE_CACHE = DATA / "tile_cache"
STORE_PATH = DATA / "datasets.json"
ROAD_CACHE = BASE / "road_cache_N1.json"
SAMPLE_DIR = BASE / "sample_data"
SAMPLE_QUICK = SAMPLE_DIR / "n1_2015_2016.csv"
SAMPLE_FULL = SAMPLE_DIR / "n1_2012_2026_snapshot.csv"

for folder in (DATA, DATASETS_DIR, TMP_DIR, TILE_CACHE):
    folder.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)s  %(message)s",
    handlers=[
        logging.FileHandler(DATA / "app.log", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger("n1-web")

# Optional GitHub Release storage.  Disabled unless GITHUB_REPO is set, so
# local use keeps the original "everything in ./data" behaviour.
GITHUB = GitHubStore()

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 40 * 1024 * 1024
app.config["JSON_SORT_KEYS"] = False

# The four research modules add their pages and JSON APIs without touching the
# existing upload/build/compare routes or stored datasets.
from research_routes import init_research as _init_research  # noqa: E402

_init_research(app, DATA)

app.jinja_env.filters["nice"] = lambda n: f"{int(n):,}" if n is not None else "—"


def _pct_filter(value) -> str:
    """One decimal, but say '<0.1' instead of rounding a real share to zero."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    if 0 < number < 0.1:
        return "<0.1"
    return f"{number:.1f}"


app.jinja_env.filters["pct"] = _pct_filter

STORE_LOCK = threading.RLock()
JOBS_LOCK = threading.RLock()
EVENTS_LOCK = threading.RLock()
JOBS: dict[str, dict] = {}
EVENTS_CACHE: dict[str, tuple[float, pd.DataFrame]] = {}
EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="hotspot-builder")
PALETTE = [
    "#e2542c", "#146b5e", "#d9a441", "#3f6d9e", "#8d5b8c",
    "#7a8f3a", "#b4553c", "#2b7d8c", "#9b7c4f", "#5d5f8f",
    "#c26c8a", "#4d8f73",
]


# =========================================================================== store
def empty_store() -> dict:
    return {"version": 1, "datasets": []}


def load_store() -> dict:
    with STORE_LOCK:
        if not STORE_PATH.exists():
            return empty_store()
        try:
            with open(STORE_PATH, encoding="utf-8") as f:
                store = json.load(f)
            if not isinstance(store, dict) or "datasets" not in store:
                return empty_store()
            return store
        except Exception:
            log.exception("Could not read %s; starting with an empty index", STORE_PATH)
            return empty_store()


def save_store(store: dict) -> None:
    with STORE_LOCK:
        tmp = STORE_PATH.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(store, f, ensure_ascii=False, indent=1, default=str)
        os.replace(tmp, STORE_PATH)


def get_dataset(store: dict, dataset_id: str) -> dict | None:
    return next((d for d in store["datasets"] if d["id"] == dataset_id), None)


def update_dataset(dataset_id: str, **changes) -> dict | None:
    with STORE_LOCK:
        store = load_store()
        ds = get_dataset(store, dataset_id)
        if ds is None:
            return None
        ds.update(changes)
        ds["updated_at"] = now_iso()
        save_store(store)
        return ds


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def dataset_dir(ds: dict) -> Path:
    return DATASETS_DIR / ds["id"]


def outputs_dir(ds: dict) -> Path:
    return dataset_dir(ds) / "outputs"


def slugify(text: str) -> str:
    text = str(text).strip().lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    return text or "year"


def unique_label(store: dict, base: str) -> str:
    labels = {d["label"] for d in store["datasets"]}
    if base not in labels:
        return base
    i = 2
    while f"{base} ({i})" in labels:
        i += 1
    return f"{base} ({i})"


def new_dataset_id(store: dict, label: str) -> str:
    existing = {d["id"] for d in store["datasets"]}
    for _ in range(20):
        candidate = f"{slugify(label)}-{uuid.uuid4().hex[:6]}"
        if candidate not in existing:
            return candidate
    return f"{slugify(label)}-{uuid.uuid4().hex}"


def upsert_datasets(datasets: list[dict]) -> None:
    with STORE_LOCK:
        store = load_store()
        by_id = {d["id"]: d for d in store["datasets"]}
        for ds in datasets:
            by_id[ds["id"]] = ds
        store["datasets"] = list(by_id.values())
        save_store(store)


def recovery_on_startup() -> None:
    """A build cannot survive a server restart.  Mark stale jobs clearly."""
    with STORE_LOCK:
        store = load_store()
        changed = False
        for ds in store["datasets"]:
            if ds.get("status") in ("queued", "building"):
                if ds.get("build"):
                    ds["status"] = "ready"
                    ds["last_error"] = "The previous rebuild was interrupted. The last good build is still available."
                else:
                    ds["status"] = "error"
                    ds["last_error"] = "The build was interrupted when the server stopped. Run it again."
                changed = True
        if changed:
            save_store(store)


# ======================================================================= github
def store_write_blocker():
    """Return an error response when a mutation cannot be saved safely."""
    if GITHUB.state == "restoring":
        return jsonify({
            "error": "Datasets are still being restored from GitHub. Try again in a moment."
        }), 503
    if GITHUB.enabled and not GITHUB.can_write:
        if not GITHUB.token:
            detail = "Add a GITHUB_TOKEN secret in Render so uploads can be saved."
        elif not GITHUB.restore_ok:
            detail = "The startup restore failed, so saving could hide existing datasets. Restart the service to retry."
        else:
            detail = "GitHub backups are disabled by configuration."
        return jsonify({
            "error": f"GitHub storage is not writable. {detail}",
            "store": GITHUB.summary(),
        }), 503
    return None


def backup_dataset_to_github(dataset_id: str) -> None:
    if not GITHUB.can_write:
        return
    try:
        GITHUB.backup_dataset(dataset_id, DATASETS_DIR, STORE_PATH)
    except Exception:
        log.exception("GitHub backup failed for %s", dataset_id)


def backup_index_to_github() -> bool:
    if not GITHUB.can_write:
        return True
    try:
        GITHUB.backup_index(STORE_PATH)
        return True
    except Exception:
        log.exception("GitHub index backup failed")
        return False


# =========================================================================== config
BOOL_FIELDS = {
    "only_n1", "no_dedupe", "no_tiles", "no_zoom_pngs", "segment_closeups",
    "ignore_placeholder_times", "snap_to_n1",
}
INT_FIELDS = {"min_events", "top"}
FLOAT_FIELDS = {"eps_km", "max_snap_m", "death_weight", "window_km", "min_radius", "max_radius"}


def truthy(value) -> bool:
    return str(value).strip().lower() in ("1", "true", "on", "yes", "y")


def coerce_config(values: dict, base: dict | None = None) -> dict:
    clean = dict(base or {})
    for key, value in values.items():
        if key not in BuildConfig.__dataclass_fields__ or key == "tile_url":
            continue
        if key in BOOL_FIELDS:
            clean[key] = value if isinstance(value, bool) else truthy(value)
        elif key in INT_FIELDS:
            try:
                clean[key] = int(float(value))
            except (TypeError, ValueError):
                continue
        elif key in FLOAT_FIELDS:
            try:
                clean[key] = float(value)
            except (TypeError, ValueError):
                continue
        elif key == "method":
            if value in ("auto", "dbscan", "windows"):
                clean[key] = value
    return BuildConfig.from_dict(clean).to_dict()


def config_from_upload_form(form) -> dict:
    values = {
        "top": form.get("top", 7),
        "min_events": form.get("min_events", 2),
        "eps_km": form.get("eps_km", 2.0),
        "window_km": form.get("window_km", 1.0),
        "max_snap_m": form.get("max_snap_m", 1500),
        "death_weight": form.get("death_weight", 3.0),
        "min_radius": form.get("min_radius", 500),
        "max_radius": form.get("max_radius", 1000),
        "method": form.get("method", "auto"),
        "only_n1": form.get("only_n1", ""),
        "no_dedupe": form.get("no_dedupe", ""),
        "ignore_placeholder_times": form.get("ignore_placeholder_times", ""),
        "snap_to_n1": form.get("snap_to_n1", ""),
        "no_tiles": "" if truthy(form.get("satellite", "")) else "on",
        "no_zoom_pngs": "" if truthy(form.get("zoom_pngs", "")) else "on",
        "segment_closeups": form.get("segmentation", ""),
    }
    return coerce_config(values)


DEFAULT_CONFIG = BuildConfig().to_dict()


# =========================================================================== inspect
def inspect_file(path: Path) -> dict:
    """Read an uploaded CSV once, check it, and detect the years it covers."""
    df = _read_csv(str(path))
    df.columns = [str(c).strip().lstrip("\ufeff") for c in df.columns]
    if len(df) == 0:
        raise BuildError("This CSV has a header but no data rows.")
    df = _canonical_columns(df)
    if "latitude" not in df.columns or "longitude" not in df.columns:
        raise BuildError(
            "The file needs latitude and longitude columns. "
            f"Columns found: {', '.join(str(c) for c in df.columns[:12])}"
            + ("…" if len(df.columns) > 12 else "")
        )
    lat = pd.to_numeric(df["latitude"], errors="coerce")
    lon = pd.to_numeric(df["longitude"], errors="coerce")
    usable = int((lat.notna() & lon.notna()).sum())
    if usable == 0:
        raise BuildError("No row has numeric latitude/longitude coordinates, so nothing can be mapped.")

    date_col = "accident_date" if "accident_date" in df.columns else (
        "timestamp" if "timestamp" in df.columns else ("date" if "date" in df.columns else None)
    )
    years: list[int] = []
    undated = 0
    if date_col:
        dates = parse_date_series(df[date_col])
        ys = dates.dropna().dt.year
        years = sorted({int(y) for y in ys.unique()})
        undated = int(dates.isna().sum())
        df["__parsed_date"] = dates
    return {
        "dataframe": df,
        "rows": int(len(df)),
        "usable": usable,
        "missing_coords": int(len(df) - usable),
        "date_col": date_col,
        "years": years,
        "undated": undated,
    }


def label_from_years(years: list[int]) -> str:
    if not years:
        return ""
    if years[0] == years[-1]:
        return str(years[0])
    return f"{years[0]}–{years[-1]}"


def label_from_filename(filename: str) -> str:
    stem = Path(filename).stem
    years = re.findall(r"(?:19|20)\d{2}", stem)
    if years:
        years = sorted({int(y) for y in years})
        if len(years) == 1:
            return str(years[0])
        return f"{years[0]}–{years[-1]}"
    pretty = re.sub(r"[_\-]+", " ", stem).strip()
    return pretty[:60] or "Dataset"


def write_source(df: pd.DataFrame, path: Path) -> None:
    df.to_csv(path, index=False, encoding="utf-8-sig")


def create_dataset(
    store: dict,
    *,
    label: str,
    source_filename: str,
    df: pd.DataFrame,
    config: dict,
    year_start: int | None,
    year_end: int | None,
    is_sample: bool = False,
    note: str | None = None,
) -> dict:
    ds_id = new_dataset_id(store, label)
    folder = DATASETS_DIR / ds_id
    folder.mkdir(parents=True, exist_ok=True)
    saved = df.drop(columns=[c for c in df.columns if c == "__parsed_date"], errors="ignore")
    write_source(saved, folder / "source.csv")
    ds = {
        "id": ds_id,
        "label": label,
        "source_filename": source_filename,
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "status": "queued",
        "year_start": year_start,
        "year_end": year_end,
        "config": config,
        "build": None,
        "last_error": None,
        "is_sample": is_sample,
        "note": note,
    }
    return ds


# =========================================================================== builds
def friendly_error(exc: Exception) -> str:
    if isinstance(exc, BuildError):
        return str(exc)
    if isinstance(exc, MemoryError):
        return "The build ran out of memory. Try fewer rows or fewer close-up images."
    return f"The build failed: {exc}"


def build_dataset_sync(dataset_id: str, progress=None) -> dict:
    with STORE_LOCK:
        store = load_store()
        ds = get_dataset(store, dataset_id)
        if ds is None:
            raise BuildError("Dataset not found.")
        ds["status"] = "building"
        ds["last_error"] = None
        ds["updated_at"] = now_iso()
        save_store(store)

    folder = dataset_dir(ds)
    source = folder / "source.csv"
    if not source.exists():
        update_dataset(dataset_id, status="error", last_error="The uploaded source.csv is missing.")
        raise BuildError("The uploaded source file is missing.")

    cfg = BuildConfig.from_dict(ds.get("config") or DEFAULT_CONFIG)
    staging = folder / f".outputs-{uuid.uuid4().hex[:8]}"
    staging.mkdir(parents=True, exist_ok=True)
    started = time.time()
    try:
        result = build_hotspots(
            str(source),
            str(staging),
            cfg,
            cache_dir=str(TILE_CACHE),
            road_cache_path=str(ROAD_CACHE),
            progress=progress,
            year_label=ds.get("label"),
        )
        result["dataset_id"] = dataset_id
        result["label"] = ds["label"]
        result["built_at"] = now_iso()
        result["build_seconds"] = round(time.time() - started, 1)
        with open(staging / "build.json", "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1, default=str)

        final = folder / "outputs"
        backup = folder / ".outputs-old"
        if backup.exists():
            shutil.rmtree(backup, ignore_errors=True)
        if final.exists():
            os.replace(final, backup)
        try:
            os.replace(staging, final)
        except Exception:
            if backup.exists() and not final.exists():
                os.replace(backup, final)
            raise
        shutil.rmtree(backup, ignore_errors=True)

        years = result["summary"].get("years") or []
        with STORE_LOCK:
            store = load_store()
            live = get_dataset(store, dataset_id)
            if live is None:
                raise BuildError("The dataset was deleted during the build.")
            live.update({
                "status": "ready",
                "build": result,
                "config": cfg.to_dict(),
                "last_error": None,
                "built_at": result["built_at"],
                "updated_at": now_iso(),
                "year_start": int(min(years)) if years else live.get("year_start"),
                "year_end": int(max(years)) if years else live.get("year_end"),
            })
            save_store(store)
        backup_dataset_to_github(dataset_id)
        return result
    except Exception as exc:
        shutil.rmtree(staging, ignore_errors=True)
        kept = False
        with STORE_LOCK:
            store = load_store()
            live = get_dataset(store, dataset_id)
            if live is not None:
                live["last_error"] = friendly_error(exc)
                live["status"] = "ready" if live.get("build") else "error"
                live["updated_at"] = now_iso()
                save_store(store)
                kept = True
        if kept:
            # A failed build can still have a useful source.csv; save it so
            # the year can be rebuilt after a restart.
            backup_dataset_to_github(dataset_id)
        raise


def job_progress(job_id: str, index: int, total: int, pct: float, message: str) -> None:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return
        job["item_pct"] = round(float(pct), 1)
        job["message"] = message
        job["pct"] = round(((index + max(0.0, min(100.0, pct)) / 100.0) / max(total, 1)) * 100, 1)
        job["updated_at"] = now_iso()


def run_job(job_id: str, dataset_ids: list[str]) -> None:
    with JOBS_LOCK:
        job = JOBS[job_id]
        job["status"] = "running"
        job["started_at"] = now_iso()
        job["updated_at"] = now_iso()
    total = len(dataset_ids)
    ok_count = 0
    for idx, ds_id in enumerate(dataset_ids):
        with JOBS_LOCK:
            job["current_dataset"] = ds_id
            job["item_pct"] = 0
            job["pct"] = round(idx / max(total, 1) * 100, 1)
            job["message"] = "Starting build"
        with STORE_LOCK:
            store = load_store()
            ds = get_dataset(store, ds_id)
            label = ds["label"] if ds else ds_id
        with JOBS_LOCK:
            job["current_label"] = label
        try:
            result = build_dataset_sync(
                ds_id, progress=lambda pct, msg: job_progress(job_id, idx, total, pct, msg))
            ok_count += 1
            with JOBS_LOCK:
                job["results"].append({
                    "dataset_id": ds_id, "label": label, "ok": True,
                    "hotspots": result["summary"]["hotspots_shown"],
                    "crashes": result["metrics"]["crashes"],
                })
        except Exception as exc:
            log.exception("Build failed for %s", ds_id)
            with JOBS_LOCK:
                job["results"].append({
                    "dataset_id": ds_id, "label": label, "ok": False,
                    "error": friendly_error(exc),
                })
        with JOBS_LOCK:
            job["completed"] = idx + 1
            job["pct"] = round((idx + 1) / max(total, 1) * 100, 1)
    with JOBS_LOCK:
        job["status"] = "done" if ok_count == total else ("partial" if ok_count else "error")
        job["completed_at"] = now_iso()
        job["updated_at"] = now_iso()
        job["message"] = "All builds complete" if ok_count == total else "Finished with errors"
        job["current_dataset"] = None


def enqueue_job(dataset_ids: list[str]) -> dict:
    job_id = uuid.uuid4().hex[:12]
    with JOBS_LOCK:
        JOBS[job_id] = {
            "id": job_id,
            "status": "queued",
            "pct": 0,
            "item_pct": 0,
            "total": len(dataset_ids),
            "completed": 0,
            "dataset_ids": dataset_ids,
            "current_dataset": None,
            "current_label": None,
            "message": "Waiting in the build queue",
            "results": [],
            "created_at": now_iso(),
            "updated_at": now_iso(),
            "started_at": None,
            "completed_at": None,
        }
        # keep the memory footprint of old job records bounded
        if len(JOBS) > 60:
            finished = sorted(
                (j for j in JOBS.values() if j["status"] in ("done", "partial", "error")),
                key=lambda j: j.get("created_at", ""),
            )
            for old in finished[:len(JOBS) - 60]:
                JOBS.pop(old["id"], None)
    # Mark every dataset as building as soon as it joins the queue. This keeps
    # the UI honest and prevents a queued dataset from being rebuilt or deleted
    # before the single worker reaches it.
    with STORE_LOCK:
        store = load_store()
        changed = False
        for ds_id in dataset_ids:
            ds = get_dataset(store, ds_id)
            if ds is not None and ds.get("status") != "building":
                ds["status"] = "building"
                ds["last_error"] = None
                ds["updated_at"] = now_iso()
                changed = True
        if changed:
            save_store(store)
    EXECUTOR.submit(run_job, job_id, dataset_ids)
    return JOBS[job_id]


# =========================================================================== views
def ready_datasets(store: dict, require_build: bool = True) -> list[dict]:
    rows = []
    for ds in store["datasets"]:
        if require_build and (ds.get("status") != "ready" or not ds.get("build")):
            continue
        rows.append(ds)
    rows.sort(key=lambda d: (d.get("year_start") or 9999, d.get("year_end") or 9999, d.get("label") or ""))
    return rows


def overview_payload(store: dict) -> dict:
    ready = ready_datasets(store)
    totals = {"crashes": 0, "deaths": 0, "injuries": 0, "hotspots": 0}
    for ds in ready:
        m = ds["build"]["metrics"]
        totals["crashes"] += int(m.get("crashes", 0))
        totals["deaths"] += int(m.get("deaths", 0))
        totals["injuries"] += int(m.get("injuries", 0))
        totals["hotspots"] += int(m.get("hotspots", 0))
    chart = {
        "labels": [ds["label"] for ds in ready],
        "crashes": [int(ds["build"]["metrics"].get("crashes", 0)) for ds in ready],
        "deaths": [int(ds["build"]["metrics"].get("deaths", 0)) for ds in ready],
        "injuries": [int(ds["build"]["metrics"].get("injuries", 0)) for ds in ready],
        "severity": [int(ds["build"]["metrics"].get("severity", 0)) for ds in ready],
    }
    latest = None
    if ready:
        latest = max(ready, key=lambda d: (d.get("year_end") or 0, d.get("built_at") or ""))
    return {"datasets": ready, "totals": totals, "chart": chart, "latest": latest}


@app.context_processor
def inject_store_state():
    return {"store_info": GITHUB.summary(), "asset_version": ASSET_VERSION}


@app.get("/health")
def health():
    return jsonify({"ok": True, "store": GITHUB.state})


@app.get("/api/store")
def api_store():
    return jsonify(GITHUB.summary())


@app.post("/api/store/retry")
def api_store_retry():
    if not GITHUB.can_write:
        return jsonify({"error": "GitHub storage is not writable.", "store": GITHUB.summary()}), 503
    if GITHUB.state in ("saving", "restoring"):
        return jsonify({"error": "A GitHub sync is already running.", "store": GITHUB.summary()}), 409

    def _retry():
        try:
            GITHUB.backup_all(DATASETS_DIR, STORE_PATH)
        except Exception:
            log.exception("Manual GitHub retry failed")

    threading.Thread(target=_retry, daemon=True, name="github-retry").start()
    return jsonify({"ok": True, "store": GITHUB.summary()}), 202


@app.get("/")
def index():
    store = load_store()
    payload = overview_payload(store)
    building = [d for d in store["datasets"] if d.get("status") in ("queued", "building")]
    return render_template("index.html", **payload, building=building, active="overview")


@app.get("/year/<dataset_id>")
def year_page(dataset_id: str):
    store = load_store()
    ds = get_dataset(store, dataset_id)
    if ds is None:
        abort(404)
    all_ready = ready_datasets(store)
    peers = [d for d in all_ready if d["id"] != ds["id"]]
    return render_template(
        "year.html", ds=ds, peers=peers, active="years",
        palette=PALETTE, csv_url=url_for("serve_source", dataset_id=dataset_id),
        imagery_desc=RA.dataset_imagery_descriptor(ds),
    )


@app.get("/compare")
def compare_page():
    store = load_store()
    ready = ready_datasets(store)
    ids = request.args.get("ids", "")
    selected = [i for i in ids.split(",") if i] if ids else [d["id"] for d in ready]
    selected = [i for i in selected if any(d["id"] == i for d in ready)]
    if not selected and ready:
        selected = [d["id"] for d in ready]
    palette = {d["id"]: PALETTE[i % len(PALETTE)] for i, d in enumerate(ready)}
    return render_template(
        "compare.html", datasets=ready, selected=selected, palette=palette,
        active="compare", ready_count=len(ready),
    )


@app.get("/upload")
def upload_page():
    store = load_store()
    return render_template(
        "upload.html", active="upload", datasets=store["datasets"],
        has_quick_sample=SAMPLE_QUICK.exists(), has_full_sample=SAMPLE_FULL.exists(),
    )


# =========================================================================== file serving
@app.get("/files/<dataset_id>/<path:filename>")
def serve_output(dataset_id: str, filename: str):
    store = load_store()
    ds = get_dataset(store, dataset_id)
    if ds is None:
        abort(404)
    outputs = outputs_dir(ds)
    if not outputs.exists():
        abort(404)
    # Existing builds stored hotspot street-map titles without the dataset
    # label; serve them year-qualified (e.g. "Chandina Bus Stand (2018)")
    # without rewriting files on disk. New builds embed the label directly.
    if filename == "n1_hotspot_streetmap.html":
        path = outputs / filename
        if path.is_file():
            html = path.read_text(encoding="utf-8", errors="replace")
            resp = Response(qualify_streetmap_html(html, ds.get("label") or ""), mimetype="text/html")
            resp.headers["Cache-Control"] = "no-cache"
            return resp
    return send_from_directory(outputs, filename, conditional=True)


@app.get("/source/<dataset_id>.csv")
def serve_source(dataset_id: str):
    store = load_store()
    ds = get_dataset(store, dataset_id)
    if ds is None:
        abort(404)
    path = dataset_dir(ds) / "source.csv"
    if not path.exists():
        abort(404)
    stem = slugify(Path(ds.get("source_filename") or ds["label"]).stem)
    return send_file(path, as_attachment=True, download_name=f"{stem or ds['label']}.csv",
                     mimetype="text/csv")


@app.get("/api/datasets/<dataset_id>/download.zip")
def download_dataset_zip(dataset_id: str):
    store = load_store()
    ds = get_dataset(store, dataset_id)
    if ds is None or not ds.get("build"):
        abort(404)
    outputs = outputs_dir(ds)
    if not outputs.exists():
        abort(404)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for root, _, files in os.walk(outputs):
            for name in files:
                full = Path(root) / name
                rel = full.relative_to(outputs)
                zf.write(full, arcname=str(Path(f"n1_{slugify(ds['label'])}") / rel))
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True,
                     download_name=f"n1_hotspots_{slugify(ds['label'])}.zip")


# =========================================================================== API: datasets
@app.get("/api/datasets")
def api_datasets():
    store = load_store()
    rows = []
    for ds in store["datasets"]:
        rows.append({
            "id": ds["id"], "label": ds["label"], "status": ds.get("status"),
            "source_filename": ds.get("source_filename"), "year_start": ds.get("year_start"),
            "year_end": ds.get("year_end"), "is_sample": ds.get("is_sample", False),
            "built_at": ds.get("built_at"), "last_error": ds.get("last_error"),
            "metrics": (ds.get("build") or {}).get("metrics"),
            "thumb": (ds.get("build") or {}).get("outputs", {}).get("thumb"),
        })
    rows.sort(key=lambda d: (d.get("year_start") or 9999, d.get("label") or ""))
    return jsonify({"datasets": rows})


@app.get("/api/datasets/<dataset_id>")
def api_dataset(dataset_id: str):
    store = load_store()
    ds = get_dataset(store, dataset_id)
    if ds is None:
        abort(404)
    return jsonify(ds)


@app.patch("/api/datasets/<dataset_id>")
def api_rename_dataset(dataset_id: str):
    blocked = store_write_blocker()
    if blocked:
        return blocked
    body = request.get_json(silent=True) or {}
    label = str(body.get("label", "")).strip()
    if not label:
        return jsonify({"error": "A label is required."}), 400
    with STORE_LOCK:
        store = load_store()
        ds = get_dataset(store, dataset_id)
        if ds is None:
            abort(404)
        clash = [d for d in store["datasets"] if d["id"] != dataset_id and d["label"] == label]
        if clash:
            return jsonify({"error": "Another dataset already uses that label."}), 409
        ds["label"] = label[:80]
        ds["updated_at"] = now_iso()
        if ds.get("build"):
            ds["build"]["label"] = ds["label"]
        save_store(store)
    backup_index_to_github()
    return jsonify({"ok": True, "label": label[:80]})


@app.delete("/api/datasets/<dataset_id>")
def api_delete_dataset(dataset_id: str):
    blocked = store_write_blocker()
    if blocked:
        return blocked
    with STORE_LOCK:
        store = load_store()
        ds = get_dataset(store, dataset_id)
        if ds is None:
            abort(404)
        if ds.get("status") == "building":
            return jsonify({"error": "This dataset is building. Wait for the build to finish before deleting it."}), 409
        store["datasets"] = [d for d in store["datasets"] if d["id"] != dataset_id]
        save_store(store)
    shutil.rmtree(DATASETS_DIR / dataset_id, ignore_errors=True)
    with EVENTS_LOCK:
        EVENTS_CACHE.pop(dataset_id, None)
    warning = None
    if GITHUB.can_write:
        try:
            GITHUB.delete_dataset(dataset_id, STORE_PATH)
        except Exception as exc:
            log.exception("GitHub delete failed for %s", dataset_id)
            warning = f"Deleted locally, but GitHub cleanup failed: {exc}"
    return jsonify({"ok": True, "warning": warning})


# =========================================================================== API: upload
def prepare_upload_targets(items: list[dict], split_by_year: bool, custom_label: str,
                           config: dict) -> list[dict]:
    """Turn inspected files into the dataset records that will be built."""
    created: list[dict] = []
    with STORE_LOCK:
        store = load_store()
        for item in items:
            filename = item["filename"]
            info = item["info"]
            df = info["dataframe"]
            years = info["years"]
            if split_by_year and len(years) > 1:
                for year in years:
                    sub = df[df["__parsed_date"].dt.year == year]
                    if sub.empty:
                        continue
                    label = unique_label(store, str(year))
                    ds = create_dataset(
                        store, label=label, source_filename=filename, df=sub,
                        config=config, year_start=year, year_end=year,
                        is_sample=item.get("is_sample", False),
                    )
                    store["datasets"].append(ds)
                    created.append(ds)
                if info["undated"]:
                    undated = df[df["__parsed_date"].isna()]
                    if len(undated):
                        label = unique_label(store, f"{label_from_years(years)} undated")
                        ds = create_dataset(
                            store, label=label, source_filename=filename, df=undated,
                            config=config, year_start=None, year_end=None,
                            is_sample=item.get("is_sample", False),
                            note=f"{len(undated)} rows had no readable date.",
                        )
                        store["datasets"].append(ds)
                        created.append(ds)
            else:
                if custom_label and len(items) == 1:
                    base = custom_label
                elif years:
                    base = label_from_years(years)
                else:
                    base = label_from_filename(filename)
                label = unique_label(store, base)
                ds = create_dataset(
                    store, label=label, source_filename=filename, df=df,
                    config=config,
                    year_start=min(years) if years else None,
                    year_end=max(years) if years else None,
                    is_sample=item.get("is_sample", False),
                )
                store["datasets"].append(ds)
                created.append(ds)
        save_store(store)
    return [get_dataset(load_store(), ds["id"]) for ds in created]


@app.post("/api/upload")
def api_upload():
    blocked = store_write_blocker()
    if blocked:
        return blocked
    files = request.files.getlist("files")
    if not files:
        return jsonify({"error": "Choose at least one CSV file."}), 400
    split_by_year = truthy(request.form.get("split_by_year", "on"))
    custom_label = str(request.form.get("label", "")).strip()[:80]
    config = config_from_upload_form(request.form)

    saved_paths: list[Path] = []
    items = []
    try:
        for f in files:
            name = f.filename or "upload.csv"
            if not name.lower().endswith((".csv", ".txt")):
                return jsonify({"error": f"{name}: only CSV files can be uploaded."}), 400
            safe = re.sub(r"[^A-Za-z0-9._\- ]+", "_", name)[:120] or "upload.csv"
            tmp = TMP_DIR / f"{uuid.uuid4().hex}_{safe}"
            f.save(tmp)
            saved_paths.append(tmp)
            if tmp.stat().st_size == 0:
                return jsonify({"error": f"{name}: the file is empty."}), 400
            try:
                info = inspect_file(tmp)
            except BuildError as exc:
                return jsonify({"error": f"{name}: {exc}"}), 400
            items.append({"filename": name, "path": tmp, "info": info})
        cfg = BuildConfig.from_dict(config).to_dict()
        created = prepare_upload_targets(items, split_by_year, custom_label, cfg)
    finally:
        for p in saved_paths:
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass
    if not created:
        return jsonify({"error": "No datasets could be created from those files."}), 400
    job = enqueue_job([d["id"] for d in created])
    return jsonify({
        "job": job,
        "datasets": [{"id": d["id"], "label": d["label"]} for d in created],
    }), 202


@app.post("/api/sample")
def api_sample():
    blocked = store_write_blocker()
    if blocked:
        return blocked
    body = request.get_json(silent=True) or {}
    which = body.get("sample", "quick")
    path = SAMPLE_FULL if which == "full" else SAMPLE_QUICK
    if not path.exists():
        return jsonify({"error": "The bundled sample file is missing."}), 404
    try:
        info = inspect_file(path)
    except BuildError as exc:
        return jsonify({"error": str(exc)}), 400
    if which == "full":
        # the full snapshot is huge; only build the years the user asked for
        wanted = body.get("years") or []
        wanted = {int(y) for y in wanted if str(y).isdigit()}
        years = [y for y in info["years"] if (not wanted or y in wanted)]
        if not years:
            return jsonify({"error": "Choose at least one year to build."}), 400
        df = info["dataframe"]
        base_store = load_store()
        created = []
        with STORE_LOCK:
            for year in years:
                sub = df[df["__parsed_date"].dt.year == year]
                if sub.empty:
                    continue
                label = unique_label(base_store, str(year))
                ds = create_dataset(
                    base_store, label=label, source_filename=path.name, df=sub,
                    config=DEFAULT_CONFIG, year_start=year, year_end=year,
                    is_sample=True,
                )
                base_store["datasets"].append(ds)
                created.append(ds)
            save_store(base_store)
        created = [get_dataset(load_store(), d["id"]) for d in created]
    else:
        items = [{"filename": path.name, "path": path, "info": info, "is_sample": True}]
        created = prepare_upload_targets(items, True, "", DEFAULT_CONFIG)
    if not created:
        return jsonify({"error": "The sample did not contain any usable rows."}), 400
    job = enqueue_job([d["id"] for d in created])
    return jsonify({
        "job": job,
        "datasets": [{"id": d["id"], "label": d["label"]} for d in created],
    }), 202


@app.post("/api/datasets/<dataset_id>/rebuild")
def api_rebuild(dataset_id: str):
    blocked = store_write_blocker()
    if blocked:
        return blocked
    body = request.get_json(silent=True) or {}
    with STORE_LOCK:
        store = load_store()
        ds = get_dataset(store, dataset_id)
        if ds is None:
            abort(404)
        if ds.get("status") == "building":
            return jsonify({"error": "This dataset is already building."}), 409
        cfg = coerce_config(body, base=ds.get("config") or DEFAULT_CONFIG)
        ds["config"] = cfg
        ds["status"] = "building"
        ds["last_error"] = None
        ds["updated_at"] = now_iso()
        save_store(store)
    job = enqueue_job([dataset_id])
    return jsonify({"job": job}), 202


@app.get("/api/jobs/<job_id>")
def api_job(job_id: str):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if job is None:
            abort(404)
        return jsonify(job)


# =========================================================================== API: events
EVENT_COLUMNS = [
    "accident_date", "village_area", "district", "police_station", "deaths", "injuries",
    "severity", "hotspot_rank", "trusted", "vehicle_type", "accident_type", "source_url",
    "snap_distance_m", "latitude", "longitude", "hour", "date", "division",
]


def load_events(ds: dict) -> pd.DataFrame:
    path = outputs_dir(ds) / "n1_events_clean.csv"
    if not path.exists():
        return pd.DataFrame()
    mtime = path.stat().st_mtime
    with EVENTS_LOCK:
        cached = EVENTS_CACHE.get(ds["id"])
        if cached and cached[0] == mtime:
            return cached[1]
    df = pd.read_csv(path, encoding="utf-8-sig", low_memory=False)
    keep = [c for c in EVENT_COLUMNS if c in df.columns]
    df = df[keep].copy()
    for col in ("village_area", "district", "police_station", "vehicle_type", "accident_type", "source_url"):
        if col in df.columns:
            df[col] = df[col].fillna("").astype(str)
    for col in ("deaths", "injuries", "severity", "hotspot_rank", "snap_distance_m", "latitude", "longitude", "hour"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    if "trusted" in df.columns:
        df["trusted"] = df["trusted"].astype(str).str.lower().isin(("true", "1", "yes"))
    existing = [c for c in EVENT_COLUMNS if c in df.columns]
    df = df[existing]
    with EVENTS_LOCK:
        EVENTS_CACHE[ds["id"]] = (mtime, df)
    return df


def _clean_event_value(v):
    if v is None:
        return None
    if isinstance(v, float) and (np.isnan(v)):
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return float(v)
    if pd.isna(v):
        return None
    return v


@app.get("/api/datasets/<dataset_id>/events")
def api_events(dataset_id: str):
    store = load_store()
    ds = get_dataset(store, dataset_id)
    if ds is None:
        abort(404)
    df = load_events(ds)
    if df.empty:
        return jsonify({"total": 0, "page": 1, "per_page": 25, "pages": 0, "rows": []})

    q = str(request.args.get("q", "")).strip().lower()
    hotspot = str(request.args.get("hotspot", "")).strip()
    reliable = request.args.get("reliable", "")
    sort = request.args.get("sort", "date_desc")
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1
    try:
        per_page = min(200, max(5, int(request.args.get("per_page", 25))))
    except ValueError:
        per_page = 25

    view = df
    if q:
        search_cols = [c for c in ("village_area", "district", "police_station", "vehicle_type",
                                   "accident_type", "accident_date", "source_url") if c in view.columns]
        mask = pd.Series(False, index=view.index)
        for c in search_cols:
            mask |= view[c].astype(str).str.lower().str.contains(re.escape(q), na=False, regex=True)
        view = view[mask]
    if hotspot == "unranked":
        if "hotspot_rank" in view.columns:
            view = view[view["hotspot_rank"].isna()]
    elif hotspot and hotspot.isdigit():
        if "hotspot_rank" in view.columns:
            view = view[view["hotspot_rank"] == int(hotspot)]
    if reliable == "1" and "trusted" in view.columns:
        view = view[view["trusted"]]
    elif reliable == "0" and "trusted" in view.columns:
        view = view[~view["trusted"]]

    if sort == "deaths_desc" and "deaths" in view.columns:
        view = view.sort_values(["deaths", "injuries"], ascending=False, kind="stable")
    elif sort == "injuries_desc" and "injuries" in view.columns:
        view = view.sort_values(["injuries", "deaths"], ascending=False, kind="stable")
    elif sort == "severity_desc" and "severity" in view.columns:
        view = view.sort_values("severity", ascending=False, kind="stable")
    elif sort == "date_asc" and "date" in view.columns:
        view = view.assign(_d=pd.to_datetime(view["date"], errors="coerce")).sort_values("_d", ascending=True, kind="stable").drop(columns="_d")
    elif "date" in view.columns:
        view = view.assign(_d=pd.to_datetime(view["date"], errors="coerce")).sort_values("_d", ascending=False, kind="stable").drop(columns="_d")

    total = int(len(view))
    pages = max(1, int(np.ceil(total / per_page))) if total else 0
    page = min(page, pages) if pages else 1
    page_rows = view.iloc[(page - 1) * per_page: page * per_page]
    rows = []
    for _, r in page_rows.iterrows():
        rows.append({
            "date": _clean_event_value(r.get("accident_date")),
            "place": _clean_event_value(r.get("village_area")) or "Unknown place",
            "district": _clean_event_value(r.get("district")) or "—",
            "police_station": _clean_event_value(r.get("police_station")) or "—",
            "deaths": _clean_event_value(r.get("deaths")) or 0,
            "injuries": _clean_event_value(r.get("injuries")) or 0,
            "severity": _clean_event_value(r.get("severity")) or 0,
            "hotspot_rank": _clean_event_value(r.get("hotspot_rank")),
            "trusted": bool(r.get("trusted")) if "trusted" in page_rows.columns and not pd.isna(r.get("trusted")) else False,
            "vehicle": _clean_event_value(r.get("vehicle_type")) or "—",
            "accident_type": _clean_event_value(r.get("accident_type")) or "—",
            "source_url": _clean_event_value(r.get("source_url")) or "",
            "snap_distance_m": _clean_event_value(r.get("snap_distance_m")),
        })
    return jsonify({
        "total": total, "page": page, "per_page": per_page, "pages": pages, "rows": rows,
        "hotspots": [int(x) for x in sorted(df["hotspot_rank"].dropna().unique())] if "hotspot_rank" in df.columns else [],
    })


# =========================================================================== API: compare
def haversine_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math_radians(lat1), math_radians(lat2)
    dphi = math_radians(lat2 - lat1)
    dlambda = math_radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(a)))


def math_radians(v):
    return v * 3.141592653589793 / 180.0


def compare_payload(selected_ids: list[str], match_km: float = 2.0) -> dict:
    store = load_store()
    available = ready_datasets(store)
    by_id = {d["id"]: d for d in available}
    datasets = [by_id[i] for i in selected_ids if i in by_id]
    datasets.sort(key=lambda d: (d.get("year_start") or 9999, d.get("year_end") or 9999, d.get("label") or ""))
    if not datasets:
        return {"error": "Select at least one built year.", "datasets": [], "groups": [], "chart": None}

    payload_datasets = []
    points = []
    for idx, ds in enumerate(datasets):
        build = ds["build"]
        metrics = build["metrics"]
        payload_datasets.append({
            "id": ds["id"], "label": ds["label"], "year_start": ds.get("year_start"),
            "year_end": ds.get("year_end"), "palette_index": idx, "color": PALETTE[idx % len(PALETTE)],
            "metrics": metrics, "hotspots": build.get("hotspots", []),
            "method": build.get("summary", {}).get("method"),
            "holdout": build.get("summary", {}).get("holdout"),
            "built_at": ds.get("built_at"),
            # Dated Esri Wayback imagery recorded in this dataset's own build.json.
            "imagery": RA.dataset_imagery_descriptor(ds),
        })
        for h in build.get("hotspots", []):
            points.append({
                "dataset_index": idx, "dataset_id": ds["id"], "rank": h["rank"],
                "lat": h["lat"], "lon": h["lon"], "radius_m": h["radius_m"],
                "crashes": h["crashes"], "deaths": h["deaths"], "injuries": h["injuries"],
                "severity": h["severity"], "main_place": h["main_place"],
                "district": h["district"], "night_share": h.get("night_share"),
            })

    points.sort(key=lambda p: (-p["severity"], -p["crashes"]))
    groups: list[dict] = []
    for p in points:
        best = None
        best_dist = None
        for g in groups:
            if p["dataset_index"] in g["_members"]:
                continue
            d = haversine_km(p["lat"], p["lon"], g["lat"], g["lon"])
            if d <= match_km and (best_dist is None or d < best_dist):
                best = g
                best_dist = d
        if best is not None:
            n_before = best["_crash_weight"]
            n_after = n_before + p["crashes"]
            best["lat"] = (best["lat"] * n_before + p["lat"] * p["crashes"]) / max(n_after, 1)
            best["lon"] = (best["lon"] * n_before + p["lon"] * p["crashes"]) / max(n_after, 1)
            best["_crash_weight"] = n_after
            best["_members"][p["dataset_index"]] = p
            best["dataset_ids"].append(p["dataset_id"])
        else:
            groups.append({
                "lat": p["lat"], "lon": p["lon"], "_crash_weight": p["crashes"],
                "_members": {p["dataset_index"]: p}, "dataset_ids": [p["dataset_id"]],
            })

    out_groups = []
    for idx, g in enumerate(groups):
        members = {}
        total_crashes = total_deaths = total_injuries = total_severity = 0
        names = []
        for ds_index, p in g["_members"].items():
            ds = datasets[ds_index]
            members[ds["id"]] = {
                "rank": p["rank"], "crashes": p["crashes"], "deaths": p["deaths"],
                "injuries": p["injuries"], "severity": p["severity"],
                "radius_m": p["radius_m"], "main_place": p["main_place"],
                "night_share": p.get("night_share"),
            }
            total_crashes += p["crashes"]
            total_deaths += p["deaths"]
            total_injuries += p["injuries"]
            total_severity += p["severity"]
            names.append(str(p["main_place"]))
        latest_member = None
        for ds_idx in sorted(g["_members"].keys(), reverse=True):
            latest_member = g["_members"][ds_idx]
            break
        from collections import Counter
        name = Counter(names).most_common(1)[0][0] if names else "Unnamed location"
        out_groups.append({
            "id": idx,
            "name": name,
            "district": latest_member["district"] if latest_member else "",
            "lat": round(g["lat"], 6),
            "lon": round(g["lon"], 6),
            "years_seen": len(members),
            "total_crashes": total_crashes,
            "total_deaths": total_deaths,
            "total_injuries": total_injuries,
            "total_severity": total_severity,
            "members": members,
        })
    out_groups.sort(key=lambda x: (-x["years_seen"], -x["total_severity"], -x["total_crashes"]))

    chart = {
        "labels": [d["label"] for d in payload_datasets],
        "crashes": [int(d["metrics"].get("crashes", 0)) for d in payload_datasets],
        "deaths": [int(d["metrics"].get("deaths", 0)) for d in payload_datasets],
        "injuries": [int(d["metrics"].get("injuries", 0)) for d in payload_datasets],
        "severity": [int(d["metrics"].get("severity", 0)) for d in payload_datasets],
        "hotspots": [int(d["metrics"].get("hotspots", 0)) for d in payload_datasets],
    }
    return {
        "datasets": payload_datasets,
        "groups": out_groups,
        "chart": chart,
        "match_km": match_km,
        "recurring": sum(1 for g in out_groups if g["years_seen"] >= 2),
    }


@app.get("/api/compare")
def api_compare():
    ids = [i for i in str(request.args.get("ids", "")).split(",") if i]
    try:
        match_km = min(20.0, max(0.2, float(request.args.get("match_km", 2.0))))
    except ValueError:
        match_km = 2.0
    if not ids:
        store = load_store()
        ids = [d["id"] for d in ready_datasets(store)]
    return jsonify(compare_payload(ids, match_km))


@app.get("/api/compare/export")
def api_compare_export():
    ids = [i for i in str(request.args.get("ids", "")).split(",") if i]
    store = load_store()
    if not ids:
        ids = [d["id"] for d in ready_datasets(store)]
    try:
        match_km = min(20.0, max(0.2, float(request.args.get("match_km", 2.0))))
    except ValueError:
        match_km = 2.0
    data = compare_payload(ids, match_km)
    datasets = data["datasets"]
    buf = io.StringIO()
    writer = csv.writer(buf)
    header = ["Location", "District", "Years seen", "Total crashes", "Total deaths", "Total injuries"]
    for ds in datasets:
        header += [f"{ds['label']} rank", f"{ds['label']} crashes", f"{ds['label']} deaths",
                   f"{ds['label']} injuries", f"{ds['label']} severity"]
    writer.writerow(header)
    for g in data["groups"]:
        row = [g["name"], g["district"], g["years_seen"], g["total_crashes"], g["total_deaths"], g["total_injuries"]]
        for ds in datasets:
            m = g["members"].get(ds["id"])
            row += [m["rank"], m["crashes"], m["deaths"], m["injuries"], m["severity"]] if m else ["", "", "", "", ""]
        writer.writerow(row)
    return Response(
        "\ufeff" + buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=n1_year_comparison.csv"},
    )


# =========================================================================== errors
@app.errorhandler(404)
def not_found(_):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Not found"}), 404
    return render_template("404.html", active=""), 404


@app.errorhandler(413)
def too_large(_):
    return jsonify({"error": "That file is larger than 40 MB. Split it into smaller year files."}), 413


@app.errorhandler(500)
def server_error(exc):
    log.exception("Unhandled error: %s", exc)
    if request.path.startswith("/api/"):
        return jsonify({"error": "An unexpected server error occurred. Check data/app.log."}), 500
    return render_template("500.html", active=""), 500


# =========================================================================== bootstrap
_INITIALISED = False


def _restore_from_github() -> None:
    try:
        GITHUB.restore(DATASETS_DIR, STORE_PATH)
        # A build cannot survive a restart, including one that happened while
        # the previous instance was restoring.
        recovery_on_startup()
    except Exception:
        log.exception("Could not restore datasets from GitHub")


def initialise() -> None:
    global _INITIALISED
    if _INITIALISED:
        return
    _INITIALISED = True

    recovery_on_startup()
    # A first run has no tile cache.  Reusing a cache from the original agent
    # folder makes the first build much faster, if it is still around.
    legacy_tiles = Path.home() / "Downloads" / "tile_cache"
    if not any(TILE_CACHE.iterdir()) and legacy_tiles.exists():
        log.info("Copying satellite tile cache from %s", legacy_tiles)
        shutil.copytree(legacy_tiles, TILE_CACHE, dirs_exist_ok=True)

    if GITHUB.enabled and GITHUB.restore_on_start:
        GITHUB.restore_ok = False
        log.info("Restoring datasets from GitHub release %s (%s)", GITHUB.tag, GITHUB.repo)
        threading.Thread(target=_restore_from_github, daemon=True, name="github-restore").start()


def main():
    parser = argparse.ArgumentParser(description="N1 Hotspot Lab")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5005)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    initialise()
    if not args.no_browser:
        threading.Timer(1.1, lambda: webbrowser.open(f"http://{args.host}:{args.port}")).start()
    print(f"\n  N1 Hotspot Lab  →  http://{args.host}:{args.port}\n")
    app.run(host=args.host, port=args.port, debug=False, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
