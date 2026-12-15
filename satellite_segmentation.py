"""
Optional satellite land-cover segmentation for hotspot close-ups.

This is the model part of ``Accident_Hotspot_Colab.ipynb`` wired into the
website build.  A pretrained Mask2Former / OpenEarthMap checkpoint labels the
clean Esri satellite crop behind every hotspot close-up, then the app shows:

* a circle-scoped segmentation overlay next to the normal close-up,
* nine land-cover shares measured only inside the hotspot radius (road,
  building, water, tree, grass, bare land, cropland, other paved/developed,
  background),
* the share of road inside the circle within 10 m of water or buildings, and
  water-body counts inside the circle,
* a per-hotspot CSV plus a year-level stacked-bar chart.

Torch and transformers are optional.  The rest of the site keeps working when
they are missing or when the model cannot be downloaded; the build records a
clear status instead of failing.  Install them with:

    pip install -r requirements-segmentation.txt

Environment variables:
    N1_SEGMENTATION_MODEL       preferred Hugging Face repo (comma-separated)
    N1_SEGMENTATION_DEVICE      auto (default), cpu, mps or cuda
    N1_SEGMENTATION_MAX_SIDE    longest side used for inference (default 2048)
    N1_SEGMENTATION_TILE        inference tile size (default 1024)
    N1_SEGMENTATION_THREADS     CPU threads when running on CPU
    N1_SEGMENTATION_ALPHA       overlay opacity, 0..1 (default 0.5)

The model outputs generic LABEL_0..7 names.  Its eight classes follow the
OpenEarthMap order, exactly as the notebook documents; the website notes that
the names are inferred from that order.
"""
from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import logging
import math
import os
import re
import time
from importlib import metadata
from pathlib import Path

import numpy as np
import pandas as pd
from PIL import Image, ImageDraw
from scipy import ndimage

# MPS knows a subset of PyTorch ops.  Setting this before torch is imported
# lets unsupported ops fall back to CPU instead of aborting a build.
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

log = logging.getLogger(__name__)

MODEL_CANDIDATES = [
    "Firework2026/mask2former-satellite",              # Mask2Former (Swin-B), OpenEarthMap
    "mfaytin/mask2former-satellite",                   # same model card, alternate id
    "odil111/segformer-fine-tuned-on-openearthmap",    # SegFormer on OpenEarthMap
]
OEM8 = [
    "bare land",
    "rangeland",
    "developed space (pavement)",
    "road",
    "tree",
    "water",
    "agriculture (cropland)",
    "building",
]

GROUP_KEYS = [
    "road",
    "building",
    "water",
    "tree",
    "grass",
    "bare land",
    "cropland",
    "paved/other developed",
    "other/background",
]
GROUP_LABELS = {
    "road": "Road",
    "building": "Building",
    "water": "Water",
    "tree": "Tree",
    "grass": "Grass / rangeland",
    "bare land": "Bare land",
    "cropland": "Cropland",
    "paved/other developed": "Paved / other developed",
    "other/background": "Other / background",
}
GROUP_COLORS = {
    "road": "#e2542c",
    "building": "#e59a2d",
    "water": "#2f6fdb",
    "tree": "#2f7d43",
    "grass": "#8cbf4a",
    "bare land": "#b99a72",
    "cropland": "#d8c843",
    "paved/other developed": "#8e9296",
    "other/background": "#2b3330",
}
GROUP_RGB = {
    key: tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))
    for key, color in GROUP_COLORS.items()
}
GROUP_CSV = {
    "road": "share_road_pct",
    "building": "share_building_pct",
    "water": "share_water_pct",
    "tree": "share_tree_pct",
    "grass": "share_grass_pct",
    "bare land": "share_bare_land_pct",
    "cropland": "share_cropland_pct",
    "paved/other developed": "share_paved_other_developed_pct",
    "other/background": "share_other_background_pct",
}
NEAR_M = 10.0


class SegmentationUnavailable(RuntimeError):
    """The optional model or its Python dependencies are not available."""


# --------------------------------------------------------------------- helpers
def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.environ.get(name, default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float, low: float, high: float) -> float:
    try:
        return min(high, max(low, float(os.environ.get(name, default))))
    except (TypeError, ValueError):
        return default


def group_of(label) -> str:
    value = str(label).lower()
    if "water" in value:
        return "water"
    if "road" in value:
        return "road"
    if "build" in value:
        return "building"
    if "tree" in value or "forest" in value:
        return "tree"
    if "grass" in value or "range" in value:
        return "grass"
    if "bare" in value or "barren" in value:
        return "bare land"
    if "crop" in value or "agri" in value:
        return "cropland"
    if "pave" in value or "developed" in value or "impervious" in value:
        return "paved/other developed"
    return "other/background"


def _package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def dependency_status() -> dict:
    """Report optional dependencies without importing the heavy packages."""
    missing = [name for name in ("torch", "transformers") if importlib.util.find_spec(name) is None]
    versions = {name: _package_version(name) for name in ("torch", "transformers", "scipy")}
    return {
        "available": not missing,
        "missing": missing,
        "versions": {k: v for k, v in versions.items() if v},
        "install": "pip install -r requirements-segmentation.txt",
    }


def _model_candidates(preferred: str | None = None) -> list[str]:
    value = preferred or os.environ.get("N1_SEGMENTATION_MODEL", "")
    preferred_list = [part.strip() for part in str(value).split(",") if part.strip()]
    candidates = preferred_list + MODEL_CANDIDATES
    seen = set()
    unique = []
    for candidate in candidates:
        if candidate not in seen:
            seen.add(candidate)
            unique.append(candidate)
    return unique


def _effective_labels(id2label: dict) -> tuple[dict[int, str], bool]:
    labels = {int(key): str(value) for key, value in (id2label or {}).items()}
    inferred = bool(labels) and len(labels) == len(OEM8) and all(
        re.fullmatch(r"LABEL_\d+", value, flags=re.IGNORECASE) for value in labels.values()
    )
    if inferred:
        labels = {index: label for index, label in enumerate(OEM8)}
    return labels, inferred


def _web_jpeg(image: Image.Image, path: str, max_width: int = 1200, quality: int = 82) -> None:
    image = image.convert("RGB")
    if image.width > max_width:
        height = max(1, round(image.height * max_width / image.width))
        image = image.resize((max_width, height), Image.LANCZOS)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    image.save(path, "JPEG", quality=quality, optimize=True, progressive=True)


def _shorten(text, limit: int = 30) -> str:
    value = str(text or "Unnamed location")
    return value if len(value) <= limit else value[:limit - 1] + "…"


def circle_mask(size: tuple[int, int], radius_px: float) -> np.ndarray:
    """Boolean mask for a centred circle of ``radius_px`` pixels."""
    width, height = size
    yy, xx = np.ogrid[:height, :width]
    cx, cy = (width - 1) / 2.0, (height - 1) / 2.0
    radius = max(2.0, float(radius_px))
    return ((xx - cx) ** 2 + (yy - cy) ** 2) <= radius ** 2


def _scope_ring(image: Image.Image, mask: np.ndarray) -> Image.Image:
    """Draw a white/orange ring on the circle used for the measurements."""
    result = image.copy()
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return result
    bbox = (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()))
    draw = ImageDraw.Draw(result)
    width = max(2, round(min(image.size) / 320))
    draw.ellipse(bbox, outline=(255, 255, 255), width=width + 2)
    draw.ellipse(bbox, outline=(255, 90, 31), width=width)
    return result


# --------------------------------------------------------------------- segmenter
class Segmenter:
    """Lazy loader around the notebook's pretrained segmentation model."""

    def __init__(
        self,
        preferred_model: str | None = None,
        tile: int | None = None,
        max_side: int | None = None,
        progress=None,
    ):
        self.preferred_model = preferred_model
        self.tile = tile or _env_int("N1_SEGMENTATION_TILE", 1024, 128)
        self.max_side = max_side or _env_int("N1_SEGMENTATION_MAX_SIDE", 2048, 256)
        self.progress = progress or (lambda pct, msg: None)
        self.model = None
        self.processor = None
        self.model_id: str | None = None
        self.arch: str | None = None
        self.device: str | None = None
        self.torch = None
        self.id2label: dict[int, str] = {}
        self.labels_inferred = False
        self.load_seconds: float | None = None
        self._load_attempted = False
        self._load_error: str | None = None

    def info(self) -> dict:
        return {
            "model": self.model_id,
            "arch": self.arch,
            "device": self.device,
            "labels_inferred": self.labels_inferred,
            "labels": list(self.id2label.values()),
            "load_seconds": round(self.load_seconds, 1) if self.load_seconds is not None else None,
        }

    def load(self) -> "Segmenter":
        if self.model is not None and self.processor is not None:
            return self
        if self._load_attempted and self._load_error:
            raise SegmentationUnavailable(self._load_error)
        self._load_attempted = True

        status = dependency_status()
        if not status["available"]:
            self._load_error = (
                "Satellite segmentation needs the optional packages "
                + ", ".join(status["missing"])
                + ". Install them with: "
                + status["install"]
            )
            raise SegmentationUnavailable(self._load_error)

        started = time.time()
        self.progress(2, "Loading the satellite segmentation model (first use downloads about 430 MB)…")
        try:
            import torch
            from transformers import (
                AutoConfig,
                AutoImageProcessor,
                AutoModelForSemanticSegmentation,
                Mask2FormerForUniversalSegmentation,
            )
        except Exception as exc:  # very old/broken install
            self._load_error = f"Could not import the segmentation libraries: {exc}"
            raise SegmentationUnavailable(self._load_error) from exc

        self.torch = torch
        try:
            threads = _env_int("N1_SEGMENTATION_THREADS", min(4, os.cpu_count() or 4), 1)
            torch.set_num_threads(threads)
        except Exception:
            pass

        device = self._pick_device(torch)
        errors: list[str] = []
        for repo in _model_candidates(self.preferred_model):
            model = None
            try:
                log.info("Loading segmentation model %s", repo)
                config = AutoConfig.from_pretrained(repo)
                architectures = getattr(config, "architectures", None) or []
                arch = str(architectures[0]) if architectures else "AutoModelForSemanticSegmentation"
                processor = AutoImageProcessor.from_pretrained(repo)
                if "Mask2Former" in arch:
                    model = Mask2FormerForUniversalSegmentation.from_pretrained(repo, low_cpu_mem_usage=True)
                else:
                    model = AutoModelForSemanticSegmentation.from_pretrained(repo, low_cpu_mem_usage=True)
                model.to(device).eval()
                labels, inferred = _effective_labels(getattr(model.config, "id2label", {}) or {})
                if not labels:
                    raise SegmentationUnavailable(
                        "The checkpoint has no class labels, so another model must be used."
                    )
                self.model = model
                self.processor = processor
                self.model_id = repo
                self.arch = arch
                self.device = device
                self.id2label = labels
                self.labels_inferred = inferred
                self.load_seconds = time.time() - started
                log.info(
                    "Segmentation ready: %s (%s) on %s, classes=%s, %.1fs",
                    repo, arch, device, list(labels.values()), self.load_seconds,
                )
                self.progress(4, f"Land-cover model ready on {device}.")
                return self
            except Exception as exc:
                message = f"{repo}: {type(exc).__name__}: {str(exc)[:240]}"
                errors.append(message)
                log.warning("Could not load segmentation model %s: %s", repo, exc)
                if model is not None:
                    del model
                gc.collect()
                if device == "mps":
                    try:
                        torch.mps.empty_cache()
                    except Exception:
                        pass

        self._load_error = "No segmentation model could be loaded. " + " | ".join(errors)
        raise SegmentationUnavailable(self._load_error)

    @staticmethod
    def _pick_device(torch) -> str:
        requested = (os.environ.get("N1_SEGMENTATION_DEVICE") or "auto").strip().lower()
        if requested in ("cpu",):
            return "cpu"
        if requested in ("cuda", "gpu"):
            return "cuda" if torch.cuda.is_available() else "cpu"
        if requested in ("mps", "metal"):
            available = bool(getattr(getattr(torch, "backends", None), "mps", None)
                             and torch.backends.mps.is_available())
            return "mps" if available else "cpu"
        if torch.cuda.is_available():
            return "cuda"
        try:
            if torch.backends.mps.is_available():
                return "mps"
        except Exception:
            pass
        return "cpu"

    def _forward_tile(self, tile_image: Image.Image, allow_fallback: bool = True) -> np.ndarray:
        assert self.model is not None and self.processor is not None and self.torch is not None
        torch = self.torch
        try:
            inputs = self.processor(images=tile_image, return_tensors="pt")
            inputs = inputs.to(self.device)
            with torch.inference_mode():
                outputs = self.model(**inputs)
            if "Mask2Former" in str(self.arch):
                seg = self.processor.post_process_semantic_segmentation(
                    outputs, target_sizes=[tile_image.size[::-1]]
                )[0]
            else:
                logits = torch.nn.functional.interpolate(
                    outputs.logits,
                    size=tile_image.size[::-1],
                    mode="bilinear",
                    align_corners=False,
                )
                seg = logits.argmax(dim=1)[0]
            return seg.detach().cpu().numpy().astype(np.uint8)
        except Exception as exc:
            if allow_fallback and self.device == "mps":
                log.warning("MPS segmentation failed (%s); retrying this tile on CPU", exc)
                self.model.to("cpu")
                self.device = "cpu"
                gc.collect()
                try:
                    torch.mps.empty_cache()
                except Exception:
                    pass
                return self._forward_tile(tile_image, allow_fallback=False)
            raise

    def segment_image(self, image: Image.Image, tile: int | None = None) -> np.ndarray:
        self.load()
        image = image.convert("RGB")
        tile = tile or self.tile
        width, height = image.size
        segmentation = np.zeros((height, width), dtype=np.uint8)
        for top in range(0, height, tile):
            for left in range(0, width, tile):
                crop = image.crop((left, top, min(left + tile, width), min(top + tile, height)))
                if crop.width == 0 or crop.height == 0:
                    continue
                piece = self._forward_tile(crop)
                segmentation[top:top + crop.height, left:left + crop.width] = piece
        return segmentation

    def prepare_image(self, image: Image.Image) -> Image.Image:
        """Downscale for inference while keeping the crop's aspect ratio."""
        image = image.convert("RGB")
        longest = max(image.size)
        if longest <= self.max_side:
            return image
        ratio = self.max_side / longest
        size = (max(1, round(image.width * ratio)), max(1, round(image.height * ratio)))
        return image.resize(size, Image.LANCZOS)

    def measure(self, segmentation: np.ndarray, m_per_px: float, near_m: float = NEAR_M,
                mask: np.ndarray | None = None) -> tuple[dict, dict]:
        """Measure class shares, optionally only inside a hotspot circle."""
        if mask is None:
            valid = np.ones(segmentation.shape, dtype=bool)
        else:
            valid = np.asarray(mask, dtype=bool)
            if valid.shape != segmentation.shape:
                raise ValueError("The hotspot mask must match the segmentation size.")
        area_px = max(1, int(valid.sum()))
        masks = {
            group: np.isin(
                segmentation,
                [index for index, label in self.id2label.items() if group_of(label) == group],
            )
            for group in GROUP_KEYS
        }
        stats: dict = {}
        for group in GROUP_KEYS:
            inside = masks[group] & valid
            stats[GROUP_CSV[group]] = float(100.0 * inside.sum() / area_px)
        road = masks["road"] & valid
        for group, key in (("water", "road_near_water_pct"), ("building", "road_near_building_pct")):
            target = masks[group] & valid
            if road.any() and target.any():
                distance = ndimage.distance_transform_edt(~target) * m_per_px
                stats[key] = float(100.0 * (road & (distance <= near_m)).sum() / road.sum())
            else:
                stats[key] = 0.0
        water = masks["water"] & valid
        labels, count = ndimage.label(water)
        areas = (ndimage.sum(water, labels, range(1, count + 1)) * m_per_px ** 2
                 if count else np.array([]))
        big = areas[areas >= 100] if len(areas) else areas
        stats["water_bodies_over_100m2"] = int(len(big))
        stats["largest_water_body_m2"] = float(big.max()) if len(big) else 0.0
        stats["road_area_m2"] = float(road.sum() * m_per_px ** 2)
        stats["analysis_area_m2"] = float(area_px * m_per_px ** 2)
        stats["image_area_m2"] = float(segmentation.size * m_per_px ** 2)
        return stats, masks

    def overlay(self, image: Image.Image, segmentation: np.ndarray,
                alpha: float | None = None, mask: np.ndarray | None = None) -> Image.Image:
        """Colour the classes inside ``mask`` and dim everything outside it."""
        alpha = _env_float("N1_SEGMENTATION_ALPHA", 0.5, 0.0, 1.0) if alpha is None else alpha
        image = image.convert("RGB")
        if segmentation.shape != (image.height, image.width):
            segmentation = np.asarray(
                Image.fromarray(segmentation).resize(image.size, Image.NEAREST), dtype=np.uint8
            )
        color = np.zeros((image.height, image.width, 3), dtype=np.uint8)
        for index, label in self.id2label.items():
            color[segmentation == index] = GROUP_RGB[group_of(label)]
        colored = Image.blend(image, Image.fromarray(color), alpha)
        if mask is None:
            return colored
        valid = np.asarray(mask, dtype=bool)
        if valid.shape != (image.height, image.width):
            valid = np.asarray(
                Image.fromarray((valid * 255).astype(np.uint8)).resize(image.size, Image.NEAREST),
                dtype=np.uint8
            ) > 127
        mask_image = Image.fromarray((valid * 255).astype(np.uint8), "L")
        gray = image.convert("L").convert("RGB")
        outside = Image.blend(gray, Image.new("RGB", image.size, (18, 24, 22)), 0.58)
        scoped = Image.composite(colored, outside, mask_image)
        return _scope_ring(scoped, valid)


# --------------------------------------------------------------------- outputs
def _flat_row(
    item: dict,
    info: dict,
    stats: dict,
    m_per_px: float,
    image: Image.Image,
    overlay_png: str,
    overlay_web: str,
    satellite_web: str,
) -> dict:
    shares = [
        {
            "key": group,
            "label": GROUP_LABELS[group],
            "color": GROUP_COLORS[group],
            "pct": round(float(stats[GROUP_CSV[group]]), 2),
        }
        for group in GROUP_KEYS
    ]
    row = {
        "rank": int(item.get("rank") or 0),
        "hotspot": str(item.get("hotspot") or item.get("main_place") or ""),
        "main_place": str(item.get("main_place") or item.get("hotspot") or ""),
        "district": str(item.get("district") or ""),
        "crashes": int(item.get("crashes") or 0),
        "deaths": int(item.get("deaths") or 0),
        "injuries": int(item.get("injuries") or 0),
        "latitude": float(item["lat"]) if item.get("lat") is not None else None,
        "longitude": float(item["lon"]) if item.get("lon") is not None else None,
        "radius_m": int(item.get("radius_m") or 0),
        "scope": "hotspot radius",
        "analysis_area_m2": round(float(stats.get("analysis_area_m2") or 0.0), 1),
        "near_m": float(NEAR_M),
        "model": info.get("model"),
        "arch": info.get("arch"),
        "device": info.get("device"),
        "m_per_px": round(float(m_per_px), 3),
        "image_width": int(image.width),
        "image_height": int(image.height),
        "overlay_png": overlay_png,
        "overlay_web": overlay_web,
        "satellite_web": satellite_web,
        "shares": shares,
        "road_near_water_pct": round(float(stats["road_near_water_pct"]), 2),
        "road_near_building_pct": round(float(stats["road_near_building_pct"]), 2),
        "water_bodies_over_100m2": int(stats["water_bodies_over_100m2"]),
        "largest_water_body_m2": round(float(stats["largest_water_body_m2"]), 1),
        "largest_water_body_ha": round(float(stats["largest_water_body_m2"]) / 10000.0, 2),
        "road_area_m2": round(float(stats["road_area_m2"]), 1),
        "road_area_ha": round(float(stats["road_area_m2"]) / 10000.0, 2),
    }
    imagery = item.get("imagery") or {}
    row.update({
        "imagery_year": imagery.get("year"),
        "imagery_date": imagery.get("date"),
        "imagery_release": imagery.get("release"),
        "imagery_source": imagery.get("source"),
    })
    for group in GROUP_KEYS:
        row[GROUP_CSV[group]] = round(float(stats[GROUP_CSV[group]]), 2)
    return row


def _write_summary(rows: list[dict], out_dir: str) -> str:
    columns = [
        "rank", "hotspot", "district", "crashes", "deaths", "injuries",
        "latitude", "longitude", "radius_m", "scope", "analysis_area_m2", "near_m",
        "imagery_year", "imagery_date", "imagery_release", "imagery_source",
        "model", "arch", "device", "m_per_px", "image_width", "image_height",
    ] + [GROUP_CSV[group] for group in GROUP_KEYS] + [
        "road_near_water_pct", "road_near_building_pct",
        "water_bodies_over_100m2", "largest_water_body_m2", "road_area_m2",
    ]
    flat = []
    for row in rows:
        flat.append({column: row.get(column) for column in columns})
    path = os.path.join(out_dir, "n1_landcover_summary.csv")
    pd.DataFrame(flat, columns=columns).to_csv(path, index=False, encoding="utf-8")
    return "n1_landcover_summary.csv"


def _write_chart(rows: list[dict], out_dir: str) -> tuple[str | None, str | None]:
    if not rows:
        return None, None
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        labels = [f"#{row['rank']} {_shorten(row['hotspot'], 28)}" for row in rows]
        values = {group: np.array([row[GROUP_CSV[group]] for row in rows], dtype=float)
                  for group in GROUP_KEYS}
        fig, ax = plt.subplots(figsize=(10.6, max(3.2, 0.52 * len(rows) + 2.0)))
        left = np.zeros(len(rows), dtype=float)
        for group in GROUP_KEYS:
            ax.barh(labels, values[group], left=left, color=GROUP_COLORS[group],
                    label=GROUP_LABELS[group], height=0.62, edgecolor="white", linewidth=0.45)
            left += values[group]
        ax.set_xlim(0, 100)
        ax.invert_yaxis()
        ax.set_xlabel("% inside the hotspot circle")
        ax.set_title("Land cover inside ranked hotspot circles", loc="left", fontsize=13, fontweight="bold")
        ax.grid(axis="x", color="#e4ddcf", linewidth=0.7)
        ax.set_axisbelow(True)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.16), ncol=5, frameon=False, fontsize=8.5)
        fig.tight_layout()
        png_name = "n1_landcover_chart.png"
        png_path = os.path.join(out_dir, png_name)
        fig.savefig(png_path, dpi=150, bbox_inches="tight")
        plt.close(fig)
        web_path = os.path.join(out_dir, "web", "landcover_chart.jpg")
        with Image.open(png_path) as chart:
            _web_jpeg(chart, web_path, max_width=1400, quality=84)
        return png_name, "web/landcover_chart.jpg"
    except Exception:
        log.exception("Could not draw the land-cover chart")
        return None, None


def generate_hotspot(
    segmenter: Segmenter,
    item: dict,
    out_dir: str,
) -> dict:
    """Segment the tight crop around one hotspot radius and write its overlay + stats."""
    clean_path = item.get("clean_path")
    if not clean_path or not os.path.exists(clean_path):
        raise SegmentationUnavailable("The clean satellite crop is missing for this hotspot.")
    width_m = float(item.get("width_m") or 0)
    if width_m <= 0:
        raise SegmentationUnavailable("The satellite crop has no usable geographic width.")
    radius_m = float(item.get("radius_m") or width_m / 2.5)
    rank = int(item["rank"])
    with Image.open(clean_path) as source:
        source = source.convert("RGB")
        image = segmenter.prepare_image(source)
    m_per_px = width_m / max(1, image.width)
    radius_px = radius_m / width_m * image.width
    mask = circle_mask(image.size, radius_px)
    segmentation = segmenter.segment_image(image)
    stats, _ = segmenter.measure(segmentation, m_per_px, mask=mask)
    overlay_image = segmenter.overlay(image, segmentation, mask=mask)
    satellite_scope = segmenter.overlay(image, segmentation, alpha=0.0, mask=mask)
    overlay_png = f"n1_hotspot_{rank}_segmentation.png"
    overlay_web = f"web/hotspot_{rank}_segmentation.jpg"
    satellite_web = f"web/hotspot_{rank}_satellite.jpg"
    overlay_image.save(os.path.join(out_dir, overlay_png), "PNG", optimize=True)
    _web_jpeg(overlay_image, os.path.join(out_dir, overlay_web), max_width=1100, quality=86)
    _web_jpeg(satellite_scope, os.path.join(out_dir, satellite_web), max_width=1100, quality=86)
    return _flat_row(
        item=item,
        info=segmenter.info(),
        stats=stats,
        m_per_px=m_per_px,
        image=image,
        overlay_png=overlay_png,
        overlay_web=overlay_web,
        satellite_web=satellite_web,
    )


def segment_closeups(
    items: list[dict],
    out_dir: str,
    progress=None,
    preferred_model: str | None = None,
) -> dict:
    """
    Segment every hotspot's tight satellite crop, measuring only its circle.

    ``items`` needs ``rank``, ``hotspot``/``main_place``, ``clean_path``,
    ``width_m`` (geographic width of the crop) and ``radius_m``.  A failure on
    one hotspot does not discard the others.
    """
    progress = progress or (lambda pct, msg: None)
    info = dependency_status()
    result = {
        "status": "off",
        "model": None,
        "arch": None,
        "device": None,
        "near_m": NEAR_M,
        "groups": [
            {"key": group, "label": GROUP_LABELS[group], "color": GROUP_COLORS[group]}
            for group in GROUP_KEYS
        ],
        "rows": [],
        "summary_csv": None,
        "chart_png": None,
        "chart_web": None,
        "error": None,
        "dependencies": info,
    }
    if not items:
        result["status"] = "no_closeups"
        result["error"] = "This build has no hotspot close-up images."
        return result
    if not info["available"]:
        result["status"] = "unavailable"
        result["error"] = (
            "Satellite segmentation was skipped because "
            + ", ".join(info["missing"])
            + " is not installed. Install it with: "
            + info["install"]
        )
        return result

    segmenter = Segmenter(preferred_model=preferred_model, progress=progress)
    try:
        segmenter.load()
    except SegmentationUnavailable as exc:
        result["status"] = "unavailable"
        result["error"] = str(exc)
        return result

    result.update({key: value for key, value in segmenter.info().items()
                   if key in ("model", "arch", "device", "labels")})
    result["labels_inferred"] = segmenter.labels_inferred
    total = len(items)
    errors = []
    for index, item in enumerate(items):
        pct = 94 + 5 * index / max(total, 1)
        progress(pct, f"Reading land cover for hotspot #{item.get('rank')} ({index + 1} of {total})…")
        try:
            row = generate_hotspot(segmenter, item, out_dir)
            result["rows"].append(row)
            progress(pct + 4 / max(total, 1),
                     f"Land cover done for hotspot #{row['rank']} "
                     f"({row['share_road_pct']:.0f}% road, {row['share_water_pct']:.0f}% water).")
        except Exception as exc:
            log.exception("Segmentation failed for hotspot %s", item.get("rank"))
            errors.append(f"hotspot #{item.get('rank')}: {exc}")
        finally:
            gc.collect()

    if result["rows"]:
        result["summary_csv"] = _write_summary(result["rows"], out_dir)
        result["chart_png"], result["chart_web"] = _write_chart(result["rows"], out_dir)
        result["status"] = "partial" if errors else "ok"
        if errors:
            result["error"] = "Some hotspots could not be segmented: " + " | ".join(errors)
    else:
        result["status"] = "error"
        result["error"] = "No hotspot could be segmented. " + " | ".join(errors)
    progress(99, "Land-cover analysis complete.")
    return result


# --------------------------------------------------------------------------- CLI
def _cli() -> None:
    parser = argparse.ArgumentParser(description="Satellite land-cover segmentation for N1 hotspots")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Show whether torch/transformers are installed")
    one = sub.add_parser("segment", help="Segment one clean satellite crop")
    one.add_argument("--image", required=True, help="Clean satellite PNG/JPG")
    one.add_argument("--out", required=True, help="Output directory")
    one.add_argument("--rank", type=int, default=1)
    one.add_argument("--width-m", type=float, required=True, help="Geographic width of the crop in metres")
    one.add_argument("--radius-m", type=float, default=None,
                     help="Hotspot circle radius in metres (default: width/2.5)")
    one.add_argument("--name", default="Hotspot")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.command == "status":
        print(json.dumps(dependency_status(), indent=2))
        return

    os.makedirs(args.out, exist_ok=True)
    result = segment_closeups(
        [{
            "rank": args.rank,
            "hotspot": args.name,
            "main_place": args.name,
            "clean_path": args.image,
            "width_m": args.width_m,
            "radius_m": args.radius_m if args.radius_m is not None else args.width_m / 2.5,
        }],
        args.out,
        progress=lambda pct, msg: print(f"{pct:5.1f}%  {msg}"),
    )
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, indent=2, default=str))
    if result["rows"]:
        print("overlay:", os.path.join(args.out, result["rows"][0]["overlay_png"]))
        print("summary:", os.path.join(args.out, result["summary_csv"]))


if __name__ == "__main__":
    _cli()
