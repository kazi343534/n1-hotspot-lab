"""Persist N1 Hotspot Lab datasets as GitHub Release assets.

The app normally writes everything under ./data.  On a host with an ephemeral
filesystem (Render's free plan, for example) that data disappears whenever the
service restarts.  This module keeps the same data in a GitHub Release:

    n1-data (release)
      index.json                 <- a copy of data/datasets.json
      dataset-<id>.zip           <- one zip per year (source.csv + outputs/)
      tiles.zip                  <- optional seed of the satellite tile cache

After every successful build the dataset zip and the index are replaced.  At
startup the release is downloaded back into the local data directory.

Configuration (environment variables):

    GITHUB_REPO=owner/repo          required to enable storage
    GITHUB_TOKEN=github_pat_...     required to write; reads work on public repos
    GITHUB_DATA_TAG=n1-data         optional release tag
    N1_GITHUB_RESTORE=1             restore on startup (default 1)
    N1_GITHUB_BACKUP=1              back up builds (default 1)

The token is only ever read from the environment; it is never written to disk
or included in logs.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path

log = logging.getLogger("n1-web.github")

API = os.environ.get("GITHUB_API", "https://api.github.com").rstrip("/")
UPLOADS = os.environ.get("GITHUB_UPLOADS", "https://uploads.github.com").rstrip("/")
USER_AGENT = "n1-hotspot-lab/1.0"


class StoreError(RuntimeError):
    """A helpful error from the GitHub storage layer."""


def _json_bytes(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _safe_extract(zip_path: Path, destination: Path) -> None:
    """Extract a zip without allowing entries to escape the destination."""
    destination = destination.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.infolist():
            target = (destination / member.filename).resolve()
            if target != destination and destination not in target.parents:
                raise StoreError(f"Unsafe path in data archive: {member.filename}")
        zf.extractall(destination)


class GitHubStore:
    def __init__(
        self,
        repo: str | None = None,
        token: str | None = None,
        tag: str | None = None,
        restore_on_start: bool | None = None,
        backup: bool | None = None,
    ):
        self.repo = (repo or os.environ.get("GITHUB_REPO") or "").strip().strip("/")
        self.token = (token if token is not None else os.environ.get("GITHUB_TOKEN") or "").strip()
        self.tag = (tag or os.environ.get("GITHUB_DATA_TAG") or "n1-data").strip()
        self.restore_on_start = (
            restore_on_start
            if restore_on_start is not None
            else os.environ.get("N1_GITHUB_RESTORE", "1").strip().lower() not in ("0", "false", "no")
        )
        self.backup_enabled = (
            backup
            if backup is not None
            else os.environ.get("N1_GITHUB_BACKUP", "1").strip().lower() not in ("0", "false", "no")
        )
        self._lock = threading.RLock()
        self._release: dict | None = None
        self.state = "disabled" if not self.repo else ("idle" if self.token else "read-only")
        self.message = (
            "Local storage"
            if not self.repo
            else (
                "GitHub storage ready"
                if self.token
                else "GitHub storage is read-only: add a GITHUB_TOKEN secret to save changes"
            )
        )
        self.error: str | None = None
        self.last_sync: str | None = None
        self.asset_count = 0
        # Flipped to False while a startup restore is running (and left False
        # if it fails) so a later upload cannot replace the remote index with
        # an incomplete local one.
        self.restore_ok = True

    # ------------------------------------------------------------------ state
    @property
    def enabled(self) -> bool:
        return bool(self.repo)

    @property
    def can_write(self) -> bool:
        return bool(self.repo and self.token and self.backup_enabled and self.restore_ok)

    def summary(self) -> dict:
        return {
            "enabled": self.enabled,
            "repo": self.repo,
            "tag": self.tag,
            "state": self.state,
            "restoring": self.state == "restoring",
            "saving": self.state == "saving",
            "can_write": self.can_write,
            "restore_ok": self.restore_ok,
            "message": self.message,
            "error": self.error,
            "last_sync": self.last_sync,
            "asset_count": self.asset_count,
        }

    def _set(self, state: str | None = None, message: str | None = None,
             error: str | None = None, synced: bool = False) -> None:
        with self._lock:
            if state:
                self.state = state
            if message is not None:
                self.message = message
            self.error = error
            if synced:
                self.last_sync = time.strftime("%Y-%m-%dT%H:%M:%S%z")

    # ------------------------------------------------------------------- HTTP
    def _request(self, method: str, url: str, *, data: bytes | None = None,
                 content_type: str | None = None, auth: bool = True,
                 timeout: int = 300) -> tuple[int, bytes, dict]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
        }
        if auth and self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if content_type:
            headers["Content-Type"] = content_type
        if data is not None:
            headers["Content-Length"] = str(len(data))
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read(), dict(resp.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), dict(exc.headers)
        except urllib.error.URLError as exc:
            raise StoreError(f"Could not reach GitHub: {exc.reason}") from exc

    def _api(self, method: str, path: str, payload=None, *, timeout: int = 300) -> tuple[int, dict | None]:
        data = _json_bytes(payload) if payload is not None else None
        status, body, _ = self._request(
            method, f"{API}{path}", data=data,
            content_type="application/json" if data is not None else None,
            timeout=timeout,
        )
        if not body:
            return status, None
        try:
            return status, json.loads(body.decode("utf-8"))
        except json.JSONDecodeError:
            return status, None

    def _api_error(self, status: int, body: dict | None, action: str) -> StoreError:
        message = ""
        if isinstance(body, dict):
            message = str(body.get("message") or "")
        if status == 403 and "rate limit" in message.lower():
            return StoreError(
                "GitHub's anonymous API rate limit has been reached. "
                "Add a GITHUB_TOKEN secret so the app can read and write reliably."
            )
        if status in (401, 403):
            return StoreError(
                f"GitHub rejected the credentials while trying to {action}. "
                "Check that GITHUB_TOKEN is valid and has Contents: read and write access."
            )
        if status == 404:
            return StoreError(
                f"GitHub could not find the repository '{self.repo}' while trying to {action}. "
                "Check GITHUB_REPO (it should look like owner/repo)."
            )
        return StoreError(f"GitHub API returned {status} while trying to {action}. {message}".strip())

    def _download(self, url: str, destination: Path, *, auth: bool,
                  accept: str | None = None) -> None:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        if accept:
            req.add_header("Accept", accept)
        if auth and self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=300) as resp, open(destination, "wb") as out:
                shutil.copyfileobj(resp, out, length=1024 * 1024)
        except urllib.error.HTTPError as exc:
            raise StoreError(f"Could not download a GitHub data asset (HTTP {exc.code}).") from exc
        except urllib.error.URLError as exc:
            raise StoreError(f"Could not download a GitHub data asset: {exc.reason}") from exc

    # ---------------------------------------------------------------- release
    def _get_release(self, *, create: bool = False) -> dict | None:
        if self._release is not None:
            return self._release
        status, body = self._api("GET", f"/repos/{self.repo}/releases/tags/{urllib.parse.quote(self.tag)}")
        if status == 200 and isinstance(body, dict):
            self._release = body
            return body
        if status == 404 and not create:
            return None
        if status == 404 and create:
            status, body = self._api("POST", f"/repos/{self.repo}/releases", {
                "tag_name": self.tag,
                "name": "N1 Hotspot data",
                "body": "Datasets generated by N1 Hotspot Lab. Managed automatically by the app.",
                "draft": False,
                "prerelease": False,
            })
            if status not in (200, 201) or not isinstance(body, dict):
                raise self._api_error(status, body, "create the data release")
            self._release = body
            return body
        raise self._api_error(status, body, "read the data release")

    def _assets(self, release: dict) -> list[dict]:
        url = release.get("assets_url") or f"{API}/repos/{self.repo}/releases/{release['id']}/assets"
        status, body = self._api("GET", url.replace(API, "") + "?per_page=100")
        if status != 200 or not isinstance(body, list):
            raise self._api_error(status, body if isinstance(body, dict) else None, "list stored datasets")
        self.asset_count = len(body)
        return body

    def _scrape_assets(self) -> list[dict]:
        """List release assets from GitHub's public HTML, without the API.

        Anonymous API calls are limited to 60 per hour.  A public repository's
        release page exposes the same asset links, so a read-only deployment
        can still restore itself if that limit is exhausted or no token is set.
        """
        url = f"https://github.com/{self.repo}/releases/expanded_assets/{urllib.parse.quote(self.tag)}"
        status, body, _ = self._request("GET", url, auth=False, timeout=60)
        if status == 404:
            return []
        if status != 200:
            raise StoreError(f"GitHub release page returned HTTP {status}.")
        html = body.decode("utf-8", "replace")
        assets: dict[str, dict] = {}
        pattern = re.compile(r'href="([^"]+/releases/download/[^"]+/([^"/?]+))"')
        for match in pattern.finditer(html):
            href = match.group(1).replace("&amp;", "&")
            if href.startswith("/"):
                href = "https://github.com" + href
            name = urllib.parse.unquote(match.group(2))
            assets[name] = {"name": name, "browser_download_url": href, "created_at": ""}
        self.asset_count = len(assets)
        return list(assets.values())

    def _find_asset(self, assets: list[dict], name: str) -> dict | None:
        return next((a for a in assets if a.get("name") == name), None)

    def _delete_asset(self, asset: dict) -> None:
        status, body = self._api("DELETE", f"/repos/{self.repo}/releases/assets/{asset['id']}")
        if status not in (204, 200):
            raise self._api_error(status, body, f"remove {asset.get('name')}")

    def _upload_asset(self, release: dict, name: str, path: Path) -> dict:
        assets = self._assets(release)
        existing = self._find_asset(assets, name)
        if existing:
            self._delete_asset(existing)
        size = path.stat().st_size
        url = (
            f"{UPLOADS}/repos/{self.repo}/releases/{release['id']}/assets"
            f"?name={urllib.parse.quote(name)}"
        )
        # Stream the file instead of loading it all into memory; a year of
        # close-up PNGs can be 40+ MB.
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/octet-stream",
            "Content-Length": str(size),
        }
        req = urllib.request.Request(url, data=None, method="POST", headers=headers)
        try:
            with open(path, "rb") as src:
                # urllib needs a bytes-like body; read in one go. Dataset zips
                # stay well below the 100 MB GitHub asset limit.
                req.data = src.read()
            with urllib.request.urlopen(req, timeout=600) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(detail)
            except json.JSONDecodeError:
                parsed = None
            raise self._api_error(exc.code, parsed, f"upload {name}") from exc
        except urllib.error.URLError as exc:
            raise StoreError(f"Could not upload {name} to GitHub: {exc.reason}") from exc
        self._set(synced=True)
        return body

    # ---------------------------------------------------------------- backup
    def _zip_dataset(self, dataset_id: str, datasets_dir: Path, meta: dict | None,
                     destination: Path) -> None:
        folder = datasets_dir / dataset_id
        if not folder.exists():
            raise StoreError(f"Dataset folder is missing: {folder}")
        with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
            for root, dirs, files in os.walk(folder):
                dirs[:] = [d for d in dirs if not d.startswith(".outputs-")]
                for name in files:
                    full = Path(root) / name
                    rel = full.relative_to(folder)
                    zf.write(full, arcname=str(Path(dataset_id) / rel))
            if meta:
                zf.writestr(f"{dataset_id}/dataset.json", json.dumps(meta, ensure_ascii=False, indent=1, default=str))

    def _upload_index(self, release: dict, store_path: Path) -> None:
        """Upload the index under a unique name, then prune old copies.

        Replacing an asset means deleting it first in the GitHub API.  Using a
        new name avoids a window where no index exists if the process dies
        halfway through the upload.
        """
        name = f"index-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.json"
        self._upload_asset(release, name, store_path)
        try:
            indexes = [
                a for a in self._assets(release)
                if str(a.get("name", "")).endswith(".json") and str(a.get("name", "")).startswith("index")
            ]
            indexes.sort(key=lambda a: (a.get("created_at") or "", a.get("name") or ""), reverse=True)
            for old in indexes[3:]:
                self._delete_asset(old)
        except Exception:
            log.warning("Could not prune old index assets", exc_info=True)

    def backup_index(self, store_path: Path) -> None:
        """Upload just datasets.json (small)."""
        if not self.can_write:
            return
        with self._lock:
            self._set("saving", "Saving the dataset index to GitHub…")
            try:
                release = self._get_release(create=True)
                self._upload_index(release, store_path)
                self._set("idle", "GitHub storage is up to date", synced=True)
            except Exception as exc:
                self._fail(exc, "Could not save the dataset index")
                raise

    def backup_dataset(self, dataset_id: str, datasets_dir: Path, store_path: Path) -> None:
        """Upload one dataset zip, then refresh the index."""
        if not self.can_write:
            return
        with self._lock:
            self._set("saving", f"Saving {dataset_id} to GitHub…")
            tmp = Path(tempfile.mkdtemp(prefix="n1-gh-")) / f"dataset-{dataset_id}.zip"
            try:
                store = json.loads(store_path.read_text(encoding="utf-8"))
                meta = next((d for d in store.get("datasets", []) if d.get("id") == dataset_id), None)
                self._zip_dataset(dataset_id, datasets_dir, meta, tmp)
                release = self._get_release(create=True)
                self._upload_asset(release, f"dataset-{dataset_id}.zip", tmp)
                # Index last: it must never point at a dataset asset that has
                # not finished uploading.
                self._upload_index(release, store_path)
                self._set("idle", "GitHub storage is up to date", synced=True)
                log.info("Backed up %s (%s)", dataset_id, _human(tmp.stat().st_size))
            except Exception as exc:
                self._fail(exc, f"Could not save {dataset_id}")
                raise
            finally:
                shutil.rmtree(tmp.parent, ignore_errors=True)

    def delete_dataset(self, dataset_id: str, store_path: Path) -> None:
        """Refresh the index first, then remove the now-unreferenced asset."""
        if not self.can_write:
            return
        with self._lock:
            self._set("saving", f"Removing {dataset_id} from GitHub…")
            try:
                release = self._get_release(create=True)
                self._upload_index(release, store_path)
                assets = self._assets(release)
                asset = self._find_asset(assets, f"dataset-{dataset_id}.zip")
                if asset:
                    self._delete_asset(asset)
                self._set("idle", "GitHub storage is up to date", synced=True)
            except Exception as exc:
                self._fail(exc, f"Could not remove {dataset_id}")
                raise

    def backup_all(self, datasets_dir: Path, store_path: Path) -> None:
        """Retry every dataset upload.  Used by the banner's retry button."""
        if not self.can_write:
            return
        with self._lock:
            try:
                store = json.loads(store_path.read_text(encoding="utf-8"))
            except Exception:
                store = {"datasets": []}
            ids = [d.get("id") for d in store.get("datasets", []) if d.get("id")]
            self._set("saving", f"Saving {len(ids)} dataset(s) to GitHub…")
            try:
                for idx, dataset_id in enumerate(ids, 1):
                    self._set("saving", f"Saving {dataset_id} ({idx}/{len(ids)}) to GitHub…")
                    tmp = Path(tempfile.mkdtemp(prefix="n1-gh-")) / f"dataset-{dataset_id}.zip"
                    try:
                        meta = next((d for d in store.get("datasets", []) if d.get("id") == dataset_id), None)
                        self._zip_dataset(dataset_id, datasets_dir, meta, tmp)
                        release = self._get_release(create=True)
                        self._upload_asset(release, f"dataset-{dataset_id}.zip", tmp)
                    finally:
                        shutil.rmtree(tmp.parent, ignore_errors=True)
                release = self._get_release(create=True)
                self._upload_index(release, store_path)
                self._set("idle", "GitHub storage is up to date", synced=True)
            except Exception as exc:
                self._fail(exc, "Could not finish saving datasets")
                raise

    def _fail(self, exc: Exception, prefix: str) -> None:
        message = f"{prefix}: {exc}"
        log.error(message)
        self._set("error", message, error=str(exc))

    # --------------------------------------------------------------- restore
    def restore(self, datasets_dir: Path, store_path: Path) -> dict:
        """Download the release index and any datasets not present locally."""
        with self._lock:
            if not self.enabled:
                return {"ok": True, "restored": 0, "skipped": True}
            self.restore_ok = False
            self._set("restoring", "Restoring datasets from GitHub…")
            try:
                release = None
                api_error: Exception | None = None
                try:
                    release = self._get_release(create=False)
                except StoreError as exc:
                    api_error = exc
                    log.warning("GitHub release API unavailable (%s); trying the public release page", exc)

                assets: list[dict] = []
                if release:
                    try:
                        assets = self._assets(release)
                    except StoreError as exc:
                        if self.token:
                            raise
                        api_error = exc
                        log.warning("GitHub asset API unavailable (%s); trying the public release page", exc)

                if not assets and not self.token:
                    try:
                        assets = self._scrape_assets()
                    except StoreError as exc:
                        log.warning("Could not read the public release page: %s", exc)

                if not assets:
                    if api_error:
                        raise api_error
                    self.restore_ok = True
                    if self.token:
                        self._set("idle", "No GitHub data release yet", synced=True)
                    else:
                        self._set("read-only", "Read-only: add a GITHUB_TOKEN secret to save changes", synced=True)
                    return {"ok": True, "restored": 0, "missing_release": True}
                by_name = {a.get("name"): a for a in assets}
                remote_index: dict = {}
                index_assets = [
                    a for a in assets
                    if str(a.get("name", "")).startswith("index") and str(a.get("name", "")).endswith(".json")
                ]
                index_assets.sort(key=lambda a: (a.get("created_at") or "", a.get("name") or ""), reverse=True)
                index_asset = index_assets[0] if index_assets else None
                if index_asset:
                    with tempfile.TemporaryDirectory(prefix="n1-gh-") as td:
                        dest = Path(td) / "index.json"
                        self._download_asset(index_asset, dest)
                        try:
                            remote_index = json.loads(dest.read_text(encoding="utf-8"))
                        except Exception:
                            remote_index = {}
                remote_rows = remote_index.get("datasets", []) if isinstance(remote_index, dict) else []
                if not isinstance(remote_rows, list):
                    remote_rows = []

                local = _read_json(store_path) or {"version": 1, "datasets": []}
                local_rows = local.get("datasets", [])
                by_id = {d.get("id"): d for d in local_rows}
                datasets_dir.mkdir(parents=True, exist_ok=True)

                restored = 0
                skipped = 0
                for row in remote_rows:
                    dataset_id = row.get("id")
                    if not dataset_id:
                        continue
                    folder = datasets_dir / dataset_id
                    if dataset_id in by_id and folder.exists():
                        skipped += 1
                        continue
                    asset = by_name.get(f"dataset-{dataset_id}.zip")
                    if not asset:
                        log.warning("GitHub index lists %s but its zip is missing", dataset_id)
                        continue
                    if folder.exists():
                        shutil.rmtree(folder, ignore_errors=True)
                    with tempfile.TemporaryDirectory(prefix="n1-gh-") as td:
                        zip_path = Path(td) / "dataset.zip"
                        self._set("restoring", f"Restoring {row.get('label') or dataset_id} from GitHub…")
                        self._download_asset(asset, zip_path)
                        _safe_extract(zip_path, datasets_dir)
                    restored += 1
                    by_id[dataset_id] = row

                if restored or not store_path.exists():
                    local["version"] = local.get("version", 1)
                    # Preserve local ordering, then append newly restored years.
                    seen = set()
                    merged = []
                    for row in local_rows + list(by_id.values()):
                        rid = row.get("id")
                        if rid and rid not in seen:
                            seen.add(rid)
                            merged.append(row)
                    local["datasets"] = merged
                    store_path.parent.mkdir(parents=True, exist_ok=True)
                    tmp = store_path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(local, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
                    os.replace(tmp, store_path)

                self.restore_ok = True
                if self.token:
                    self._set("idle", "GitHub storage is up to date", synced=True)
                else:
                    self._set("read-only", "Read-only: add a GITHUB_TOKEN secret to save changes", synced=True)
                log.info("Restored %s dataset(s) from GitHub (%s skipped)", restored, skipped)
                return {"ok": True, "restored": restored, "skipped": skipped,
                        "assets": self.asset_count}
            except Exception as exc:
                self._fail(exc, "Could not restore data from GitHub")
                raise

    def _download_asset(self, asset: dict, destination: Path) -> None:
        # Prefer the browser URL: it works for public repositories and avoids
        # sending the token to the asset CDN.  For a private repository, fall
        # back to the API endpoint, which needs the octet-stream Accept header.
        browser = asset.get("browser_download_url")
        if browser:
            self._download(browser, destination, auth=False)
            return
        api = asset.get("url")
        if not api:
            raise StoreError(f"No download URL for asset {asset.get('name')}")
        self._download(api, destination, auth=True, accept="application/octet-stream")


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _human(size: int) -> str:
    return f"{size / (1024 * 1024):.1f} MB" if size >= 1024 * 1024 else f"{size / 1024:.0f} KB"


# --------------------------------------------------------------------- CLI
def _cli() -> None:
    parser = argparse.ArgumentParser(description="Inspect or seed N1 GitHub Release storage")
    parser.add_argument("command", choices=["status", "seed", "restore"])
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPO", ""))
    parser.add_argument("--tag", default=os.environ.get("GITHUB_DATA_TAG", "n1-data"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    store = GitHubStore(repo=args.repo, tag=args.tag)
    data = Path(args.data_dir).resolve()
    datasets = data / "datasets"
    index = data / "datasets.json"
    if not store.enabled:
        parser.error("Set GITHUB_REPO=owner/repo (or pass --repo).")
    if args.command == "status":
        print(json.dumps({**store.summary(), "data_dir": str(data)}, indent=2))
        return
    if args.command == "seed" and not store.token:
        parser.error("Set GITHUB_TOKEN to a token with Contents: read and write.")
    if args.command == "seed":
        store.backup_all(datasets, index)
        print("Seed complete:", json.dumps(store.summary(), indent=2))
    else:
        result = store.restore(datasets, index)
        print("Restore complete:", json.dumps(result, indent=2))


if __name__ == "__main__":
    _cli()
