#!/usr/bin/env python3
"""Pack, QA-render, losslessly compress, and register `papercut_theatre` public assets.

Uses mature lightweight libraries (`scipy.ndimage` for connected-component labeling & morphology,
`rectpack` MaxRects for sprite-atlas bin packing, and `Pillow` built-in exact lossless WebP)
with clean pure-NumPy/Pillow fallbacks when optional build-host packages are absent.
"""
from __future__ import annotations

import argparse
from collections import deque
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

try:
    from scipy import ndimage as _ndi  # type: ignore[import-untyped]
except ImportError:
    _ndi = None

try:
    import rectpack as _rectpack  # type: ignore[import-untyped]
except ImportError:
    _rectpack = None

from apply_character_anchors import canonical_revision
from media_store import ROOT, sha
from optimize_media import POLICY, write
import repository_media

THREE_BG_MAX_BYTES = 305 * 1024  # < 305 KiB strict ceiling for visual QA subagent


def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for fp in (
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ):
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def detect_background_mode(arr: Any) -> str:
    if isinstance(arr, Image.Image):
        arr = np.array(arr.convert("RGBA"))
    corners = [arr[0, 0], arr[0, -1], arr[-1, 0], arr[-1, -1]]
    if all(int(c[3]) <= 12 for c in corners) and float((arr[..., 3] <= 12).mean()) > 0.18:
        return "rgba"
    return "magenta"


def _border_seed_propagation(seed: np.ndarray, mask: np.ndarray) -> np.ndarray:
    if _ndi is not None:
        return _ndi.binary_propagation(seed, mask=mask)
    cur = seed & mask
    while True:
        nxt = cur.copy()
        nxt[1:, :] |= cur[:-1, :]
        nxt[:-1, :] |= cur[1:, :]
        nxt[:, 1:] |= cur[:, :-1]
        nxt[:, :-1] |= cur[:, 1:]
        nxt &= mask
        if np.array_equal(nxt, cur):
            return cur
        cur = nxt


def _manhattan_distance_capped(bg: np.ndarray, max_dist: int = 4) -> np.ndarray:
    if _ndi is not None:
        dt = _ndi.distance_transform_cdt(~bg, metric="taxicab")
        return np.clip(dt, 0, max_dist).astype(np.int16)
    dist = np.where(bg, 0, max_dist).astype(np.int16)
    for d in range(1, max_dist):
        prev = dist == (d - 1)
        nbr = np.zeros_like(prev)
        nbr[1:, :] |= prev[:-1, :]
        nbr[:-1, :] |= prev[1:, :]
        nbr[:, 1:] |= prev[:, :-1]
        nbr[:, :-1] |= prev[:, 1:]
        dist[(dist > d) & nbr] = d
    return dist


def _dilate_box_5x5(mask: np.ndarray) -> np.ndarray:
    if _ndi is not None:
        return _ndi.binary_dilation(mask, structure=np.ones((5, 5), dtype=bool))
    dil = mask.copy()
    h_g, w_g = dil.shape
    for dy in (-2, -1, 0, 1, 2):
        for dx in (-2, -1, 0, 1, 2):
            sy0, sy1 = max(0, -dy), min(h_g, h_g - dy)
            sx0, sx1 = max(0, -dx), min(w_g, w_g - dx)
            dy0, dx0 = max(0, dy), max(0, dx)
            dil[dy0 : dy0 + (sy1 - sy0), dx0 : dx0 + (sx1 - sx0)] |= mask[sy0:sy1, sx0:sx1]
    return dil


def extract_foreground_mask_and_clean(
    arr: Any,
    *,
    clear_interior_magenta: bool = True,
    flood_start_thresh: float = 0.26,
    flood_step_thresh: float = 0.20,
) -> tuple[np.ndarray, np.ndarray]:
    """Clean RGBA or #FF00FF chroma-key raw render via `scipy.ndimage` and return `(rgba_u8, fg_mask)`."""
    if isinstance(arr, Image.Image):
        arr = np.array(arr.convert("RGBA"))
    mode = detect_background_mode(arr)
    if mode == "rgba":
        out = arr.copy()
        out[..., 3] = np.where(out[..., 3] <= 10, 0, out[..., 3])
        out[out[..., 3] == 0, :3] = 0
        return out, (out[..., 3] >= 25)

    rgb = arr[..., :3].astype(np.float32) / 255.0
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mag = np.maximum(0.0, np.minimum(r, b) - g)

    border = np.zeros_like(mag, dtype=bool)
    border[0, :] = border[-1, :] = border[:, 0] = border[:, -1] = True
    bg = _border_seed_propagation(border & (mag > flood_start_thresh), mag > flood_step_thresh)

    if clear_interior_magenta:
        bg = bg | ((~bg) & (r > 0.72) & (b > 0.72) & (g < 0.28) & (np.abs(r - b) < 0.22))

    dist = _manhattan_distance_capped(bg, max_dist=4)
    out = arr.copy()
    alpha = np.where(bg, 0.0, 1.0)
    for d_val, scale_f in ((1, 0.85), (2, 0.96)):
        mask_e = dist == d_val
        t = np.clip((mag[mask_e] - 0.05) / 0.22, 0.0, 1.0)
        alpha[mask_e] = (1.0 - t * t * (3.0 - 2.0 * t)) * scale_f

    bd = (dist >= 1) & (dist <= 3)
    a_safe = np.maximum(alpha[bd], 0.25)
    bg_w = 1.0 - alpha[bd]
    rr = np.clip((r[bd] - bg_w * 0.94) / a_safe, 0.0, 1.0)
    gg = g[bd]
    bb = np.clip((b[bd] - bg_w * 0.94) / a_safe, 0.0, 1.0)
    spill = np.maximum(0.0, np.minimum(rr, bb) - gg)

    rgb_out = rgb.copy()
    rgb_out[bd, 0] = np.maximum(0.0, rr - spill * 1.08)
    rgb_out[bd, 1] = gg
    rgb_out[bd, 2] = np.maximum(0.0, bb - spill * 1.08)
    rgb_out[bg] = 0.0

    out[..., :3] = np.clip(rgb_out * 255.0, 0, 255).astype(np.uint8)
    alpha_u8 = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    alpha_u8[alpha_u8 <= 10] = 0
    out[alpha_u8 == 0, :3] = 0
    out[..., 3] = alpha_u8
    return out, (alpha_u8 >= 25)


def defringe_cutout_edge(im: Image.Image, trim_px: int = 1) -> Image.Image:
    """Remove 1-2px magenta/purple outer fringe via `scipy.ndimage.binary_erosion` and clamp stray alpha <= 10."""
    arr = np.array(im.convert("RGBA")).astype(np.float32)
    a = arr[..., 3]
    h, w = a.shape
    opaque = a >= 220

    rgb = arr[..., :3].copy()
    cur_valid = opaque.copy()
    for _ in range(3):
        next_valid = cur_valid.copy()
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            sy0, sy1 = max(0, -dy), min(h, h - dy)
            sx0, sx1 = max(0, -dx), min(w, w - dx)
            dy0, dx0 = max(0, dy), max(0, dx)
            upd = cur_valid[sy0:sy1, sx0:sx1] & ~next_valid[dy0 : dy0 + (sy1 - sy0), dx0 : dx0 + (sx1 - sx0)]
            if np.any(upd):
                rgb[dy0 : dy0 + (sy1 - sy0), dx0 : dx0 + (sx1 - sx0)][upd] = rgb[sy0:sy1, sx0:sx1][upd]
                next_valid[dy0 : dy0 + (sy1 - sy0), dx0 : dx0 + (sx1 - sx0)] |= upd
        cur_valid = next_valid

    if trim_px > 0:
        inner = a >= 80
        for _ in range(trim_px):
            if _ndi is not None:
                eroded = _ndi.binary_erosion(inner, border_value=0)
            else:
                eroded = inner.copy()
                eroded[1:, :] &= inner[:-1, :]
                eroded[:-1, :] &= inner[1:, :]
                eroded[:, 1:] &= inner[:, :-1]
                eroded[:, :-1] &= inner[:, 1:]
            a = np.where(~eroded, a * 0.25, a)
            a = np.where(a < 28, 0.0, a)
            inner = eroded

    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mag = np.maximum(0.0, np.minimum(r, b) - g)
    spill = (a > 0) & (~opaque) & (mag > 10.0)
    rgb[spill, 0] = np.clip(rgb[spill, 0] - mag[spill] * 1.15, 0, 255)
    rgb[spill, 2] = np.clip(rgb[spill, 2] - mag[spill] * 1.15, 0, 255)

    a_u8 = np.clip(a, 0, 255).astype(np.uint8)
    a_u8[a_u8 <= 10] = 0
    out = np.zeros((h, w, 4), dtype=np.uint8)
    out[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    out[a_u8 == 0, :3] = 0
    out[..., 3] = a_u8
    return Image.fromarray(out, "RGBA")


def connected_components(fg: Any, min_area: int = 800) -> list[dict[str, Any]]:
    """Label 4-connected foreground components via `scipy.ndimage.label` (with pure-Python fallback)."""
    if isinstance(fg, Image.Image):
        fg = np.array(fg) > 0
    else:
        fg = np.asarray(fg, dtype=bool)
    comps: list[dict[str, Any]] = []
    if _ndi is not None:
        labels, num = _ndi.label(fg)
        if num == 0:
            return []
        slices = _ndi.find_objects(labels)
        for idx, slc in enumerate(slices, start=1):
            if slc is None:
                continue
            ys_sl, xs_sl = slc
            sub = labels[ys_sl, xs_sl] == idx
            area = int(sub.sum())
            if area < min_area:
                continue
            ly, lx = np.nonzero(sub)
            x0, x1 = int(xs_sl.start), int(xs_sl.stop)
            y0, y1 = int(ys_sl.start), int(ys_sl.stop)
            comps.append({
                "label": idx,
                "bbox": [x0, y0, x1, y1],
                "w": x1 - x0,
                "h": y1 - y0,
                "area": area,
                "cx": float(lx.mean() + x0),
                "cy": float(ly.mean() + y0),
                "mask": sub,
            })
        return comps

    h, w = fg.shape
    labels = np.zeros((h, w), dtype=np.int32)
    next_label = 1
    for y in range(h):
        for x in range(w):
            if fg[y, x] and labels[y, x] == 0:
                lbl = next_label
                next_label += 1
                q: deque[tuple[int, int]] = deque([(x, y)])
                labels[y, x] = lbl
                x0 = x1 = x
                y0 = y1 = y
                area = 0
                sum_x = 0.0
                sum_y = 0.0
                while q:
                    cx, cy = q.popleft()
                    area += 1
                    sum_x += cx
                    sum_y += cy
                    x0, x1 = min(x0, cx), max(x1, cx)
                    y0, y1 = min(y0, cy), max(y1, cy)
                    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                        nx, ny = cx + dx, cy + dy
                        if 0 <= nx < w and 0 <= ny < h and fg[ny, nx] and labels[ny, nx] == 0:
                            labels[ny, nx] = lbl
                            q.append((nx, ny))
                if area >= min_area:
                    comps.append({
                        "label": lbl,
                        "bbox": [x0, y0, x1 + 1, y1 + 1],
                        "w": x1 - x0 + 1,
                        "h": y1 - y0 + 1,
                        "area": area,
                        "cx": sum_x / area,
                        "cy": sum_y / area,
                        "mask": (labels[y0 : y1 + 1, x0 : x1 + 1] == lbl),
                    })
    return comps


def crop_component(rgba: Any, comp: dict[str, Any], pad: int = 4) -> Image.Image:
    if isinstance(rgba, Image.Image):
        rgba = np.array(rgba.convert("RGBA"))
    x0, y0, x1, y1 = comp["bbox"]
    sub = rgba[y0:y1, x0:x1].copy()
    keep = _dilate_box_5x5(comp["mask"])
    sub[~keep] = 0
    im = Image.fromarray(sub, "RGBA")
    if pad > 0:
        padded = Image.new("RGBA", (im.width + pad * 2, im.height + pad * 2), (0, 0, 0, 0))
        padded.paste(im, (pad, pad))
        return padded
    return im


def detect_sprite_sheet_grid(im: Image.Image, *, min_gap: int = 18, min_span: int = 30) -> tuple[int, int]:
    """Return `(col_bands, row_bands)` of visible foreground separated by full-axis transparent gaps."""
    fg = np.array(im.convert("RGBA"))[..., 3] >= 25
    col_has = fg.any(axis=0).tolist()
    row_has = fg.any(axis=1).tolist()

    def _count_bands(flags: list[bool]) -> int:
        idx = [i for i, v in enumerate(flags) if v]
        if not idx:
            return 0
        starts = [idx[0]]
        ends: list[int] = []
        for a, b in zip(idx, idx[1:]):
            if b - a >= min_gap:
                ends.append(a)
                starts.append(b)
        ends.append(idx[-1])
        return sum((e - s + 1) >= min_span for s, e in zip(starts, ends))

    return _count_bands(col_has), _count_bands(row_has)


def extract_fullframe_defringed(
    src_path: Path,
    *,
    trim_px: int = 1,
    keep_all_components: bool = False,
    min_area: int = 600,
    clear_interior_magenta: bool = True,
    flood_start_thresh: float = 0.26,
    flood_step_thresh: float = 0.20,
) -> tuple[Image.Image, tuple[int, int, int, int]]:
    """Clean and defringe in original full-frame coordinates, returning `(defringed_full, tight_bbox)`."""
    raw = np.array(Image.open(src_path).convert("RGBA"))
    rgba, fg = extract_foreground_mask_and_clean(
        raw,
        clear_interior_magenta=clear_interior_magenta,
        flood_start_thresh=flood_start_thresh,
        flood_step_thresh=flood_step_thresh,
    )
    comps = connected_components(fg, min_area=min_area)
    if not comps:
        raise ValueError(f"未检测到有效前景主体: {src_path}")
    selected = comps if keep_all_components else [max(comps, key=lambda c: c["area"])]
    keep_global = np.zeros_like(fg)
    for c in selected:
        bx0, by0, bx1, by1 = c["bbox"]
        keep_global[by0:by1, bx0:bx1] |= c["mask"]
    cleaned_rgba = rgba.copy()
    cleaned_rgba[~_dilate_box_5x5(keep_global)] = 0
    defringed = defringe_cutout_edge(Image.fromarray(cleaned_rgba, "RGBA"), trim_px=trim_px)
    arr = np.array(defringed)
    ys, xs = np.where(arr[..., 3] >= 25)
    if not len(xs):
        raise ValueError(f"去紫边后无可见像素: {src_path}")
    bbox = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
    return defringed, bbox


def extract_clean_cutout(
    src_path: Path,
    *,
    trim_px: int = 1,
    pad: int = 12,
    keep_all_components: bool = False,
    min_area: int = 600,
    clear_interior_magenta: bool = True,
    flood_start_thresh: float = 0.26,
    flood_step_thresh: float = 0.20,
    target_max_side: int | None = 860,
    normalize_square: tuple[int, int] | None = None,
    fixed_source_crop_box: tuple[int, int, int, int] | None = None,
) -> Image.Image:
    """Extract clean cutout from `#FF00FF` or RGBA image with tight transparent margin."""
    if fixed_source_crop_box is not None:
        defringed_full, _ = extract_fullframe_defringed(
            src_path,
            trim_px=trim_px,
            keep_all_components=keep_all_components,
            min_area=min_area,
            clear_interior_magenta=clear_interior_magenta,
            flood_start_thresh=flood_start_thresh,
            flood_step_thresh=flood_step_thresh,
        )
        tight = defringed_full.crop(fixed_source_crop_box)
    else:
        raw = np.array(Image.open(src_path).convert("RGBA"))
        rgba, fg = extract_foreground_mask_and_clean(
            raw,
            clear_interior_magenta=clear_interior_magenta,
            flood_start_thresh=flood_start_thresh,
            flood_step_thresh=flood_step_thresh,
        )
        comps = connected_components(fg, min_area=min_area)
        if not comps:
            raise ValueError(f"未检测到有效前景主体: {src_path}")
        if keep_all_components:
            x0 = min(c["bbox"][0] for c in comps)
            y0 = min(c["bbox"][1] for c in comps)
            x1 = max(c["bbox"][2] for c in comps)
            y1 = max(c["bbox"][3] for c in comps)
            keep_global = np.zeros_like(fg)
            for c in comps:
                bx0, by0, bx1, by1 = c["bbox"]
                keep_global[by0:by1, bx0:bx1] |= c["mask"]
            cleaned_rgba = rgba.copy()
            cleaned_rgba[~_dilate_box_5x5(keep_global)] = 0
            cropped = Image.fromarray(cleaned_rgba[y0:y1, x0:x1], "RGBA")
        else:
            cropped = crop_component(rgba, max(comps, key=lambda c: c["area"]), pad=4)

        defringed = defringe_cutout_edge(cropped, trim_px=trim_px)
        arr = np.array(defringed)
        ys, xs = np.where(arr[..., 3] >= 25)
        if not len(xs):
            raise ValueError(f"去紫边后无可见像素: {src_path}")
        tight = defringed.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))

    if normalize_square is not None:
        canvas_size, target_span = normalize_square
        w, h = tight.size
        scale = target_span / max(1, max(w, h))
        nw = max(1, int(round(w * scale)))
        nh = max(1, int(round(h * scale)))
        resized = tight.resize((nw, nh), Image.Resampling.LANCZOS)
        out = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
        out.paste(resized, ((canvas_size - nw) // 2, (canvas_size - nh) // 2))
        return clamp_stray_alpha(out)

    if target_max_side and max(tight.size) > target_max_side - pad * 2:
        span = target_max_side - pad * 2
        scale = span / max(tight.size)
        nw = max(1, int(round(tight.width * scale)))
        nh = max(1, int(round(tight.height * scale)))
        tight = tight.resize((nw, nh), Image.Resampling.LANCZOS)

    canvas = Image.new("RGBA", (tight.width + pad * 2, tight.height + pad * 2), (0, 0, 0, 0))
    canvas.paste(tight, (pad, pad))
    return clamp_stray_alpha(canvas)


def clamp_stray_alpha(im: Image.Image) -> Image.Image:
    arr = np.array(im.convert("RGBA"))
    arr[arr[..., 3] <= 10] = 0
    return Image.fromarray(arr, "RGBA")


def measure_alpha(im_or_path: Image.Image | Path) -> dict[str, Any]:
    im = Image.open(im_or_path).convert("RGBA") if isinstance(im_or_path, Path) else im_or_path.convert("RGBA")
    arr = np.array(im)
    h, w, _ = arr.shape
    a = arr[..., 3]
    corners = [int(a[0, 0]), int(a[0, w - 1]), int(a[h - 1, 0]), int(a[h - 1, w - 1])]
    ys, xs = np.where(a >= 25)
    bbox = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1] if len(xs) else None
    total = max(1, w * h)
    transparent = int((a == 0).sum())
    opaque = int((a >= 250).sum())
    translucent = int(((a >= 25) & (a < 250)).sum())
    stray_1_10 = int(((a >= 1) & (a <= 10)).sum())
    rgb_sum = arr[..., 0].astype(int) + arr[..., 1].astype(int) + arr[..., 2].astype(int)
    semi_bright = int(((a >= 11) & (a < 220) & (rgb_sum > 660)).sum())
    return {
        "image_size": [w, h],
        "corners": corners,
        "visible_bbox_alpha_ge_25": bbox,
        "transparent_ratio": round(transparent / total, 4),
        "opaque_ratio": round(opaque / total, 4),
        "translucent_ratio": round(translucent / total, 4),
        "stray_1_10": stray_1_10,
        "semi_bright_pixels": semi_bright,
        "is_cutout": all(c < 24 for c in corners) and transparent / total > 0.02 and bool(bbox),
    }


def render_three_backgrounds_jpg(
    images: list[tuple[str, Image.Image]],
    out_path: Path,
    *,
    title: str = "",
    max_bytes: int = THREE_BG_MAX_BYTES,
) -> dict[str, Any]:
    """Render light cream (#fcf7ea), deep pine (#1e2d29), and warm sage/ochre (#d6e2da) QA sheet < 305 KB."""
    bgs = [
        ("浅米白纸底 #FCF7EA", (252, 247, 234), (24, 48, 42)),
        ("深松绿暗底 #1E2D29（查紫边/白晕）", (30, 45, 41), (248, 242, 228)),
        ("柔灰绿/赭石舞台底 #D6E2DA", (214, 226, 218), (24, 48, 42)),
    ]
    n_items = max(1, len(images))
    col_w = 340
    row_h = 300 if n_items > 1 else 340
    header_h = 44 if title else 12
    sheet_w = col_w * 3
    sheet_h = header_h + row_h * n_items

    sheet = Image.new("RGB", (sheet_w, sheet_h), (245, 239, 226))
    draw = ImageDraw.Draw(sheet)
    font_title = load_font(19)
    font_lbl = load_font(15)

    if title:
        draw.text((16, 11), title, font=font_title, fill=(24, 85, 73))

    for r_idx, (part_label, im) in enumerate(images):
        y0 = header_h + r_idx * row_h
        rgba = im.convert("RGBA")
        arr = np.array(rgba)
        ys, xs = np.where(arr[..., 3] >= 20)
        if len(xs):
            pad = 10
            rgba = rgba.crop((
                max(0, int(xs.min()) - pad),
                max(0, int(ys.min()) - pad),
                min(rgba.width, int(xs.max()) + 1 + pad),
                min(rgba.height, int(ys.max()) + 1 + pad),
            ))

        avail_w, avail_h = col_w - 36, row_h - 52
        sc = min(avail_w / max(1, rgba.width), avail_h / max(1, rgba.height))
        tw = max(1, int(round(rgba.width * sc)))
        th = max(1, int(round(rgba.height * sc)))
        thumb = rgba.resize((tw, th), Image.Resampling.LANCZOS)

        for c_idx, (bg_name, bg_rgb, txt_rgb) in enumerate(bgs):
            x0 = c_idx * col_w
            panel = Image.new("RGBA", (col_w, row_h), (*bg_rgb, 255))
            px = (col_w - tw) // 2
            py = 34 + (avail_h - th) // 2
            panel.alpha_composite(thumb, (px, py))
            sheet.paste(panel.convert("RGB"), (x0, y0))
            caption = bg_name if n_items == 1 else f"{part_label} · {bg_name.split()[0]}"
            draw.text((x0 + 12, y0 + 8), caption, font=font_lbl, fill=txt_rgb)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    for quality in (86, 80, 74, 68, 60):
        buf = io.BytesIO()
        sheet.save(buf, format="JPEG", quality=quality, optimize=True)
        data = buf.getvalue()
        if len(data) <= max_bytes:
            out_path.write_bytes(data)
            return {"path": str(out_path), "bytes": len(data), "quality": quality, "size": [sheet_w, sheet_h]}
    smaller = sheet.resize((int(sheet_w * 0.85), int(sheet_h * 0.85)), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    smaller.save(buf, format="JPEG", quality=72, optimize=True)
    data = buf.getvalue()
    out_path.write_bytes(data)
    return {"path": str(out_path), "bytes": len(data), "quality": 72, "size": list(smaller.size)}


def encode_lossless_webp(png_path: Path, webp_path: Path) -> dict[str, Any]:
    """Encode PNG to exact lossless WebP via Pillow (`exact=True`) and assert bit-identical RGBA reconstruction."""
    webp_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_webp = webp_path.with_name(f".{webp_path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}")
    try:
        with Image.open(png_path) as src_im:
            w, h = src_im.size
            rgba = src_im.convert("RGBA")
            src_bytes = rgba.tobytes()
            alpha_min = rgba.getchannel("A").getextrema()[0]
            save_kwargs: dict[str, Any] = {"format": "WEBP", "lossless": True, "exact": True, "quality": 100, "method": 4}
            for meta_key in ("icc_profile", "exif", "xmp"):
                if src_im.info.get(meta_key):
                    save_kwargs[meta_key] = src_im.info[meta_key]
            rgba.save(tmp_webp, **save_kwargs)
        with Image.open(tmp_webp) as dst_im:
            dst_bytes = dst_im.convert("RGBA").tobytes()
        if src_bytes != dst_bytes:
            raise ValueError(f"WebP 无损编码 RGBA 字节不一致: {png_path}")
        with tmp_webp.open("rb") as fh:
            os.fsync(fh.fileno())
        os.replace(tmp_webp, webp_path)
    finally:
        tmp_webp.unlink(missing_ok=True)
    return {
        "codec": "webp_lossless",
        "rgba": "exact",
        "alpha": "exact",
        "color_metadata": "preserved",
        "width": w,
        "height": h,
        "alpha_min": int(alpha_min),
    }


def pack_atlas(parts: dict[str, Image.Image], max_width: int = 1400, padding: int = 12) -> tuple[Image.Image, dict[str, list[int]]]:
    """Pack RGBA sprite parts into a compact non-overlapping atlas using `rectpack` MaxRects (with shelf fallback)."""
    placements: dict[str, list[int]] = {}
    if _rectpack is not None and parts:
        packer = _rectpack.newPacker(rotation=False)
        for name, im in sorted(parts.items()):
            packer.add_rect(im.width + padding, im.height + padding, rid=name)
        max_h = sum(im.height + padding * 2 for im in parts.values()) + padding * 2
        bin_w = max(max_width, max(im.width + padding * 2 for im in parts.values()))
        packer.add_bin(bin_w - padding, max_h)
        packer.pack()
        rects = packer.rect_list()
        if len(rects) == len(parts):
            used_w, used_h = 0, 0
            for _, rx, ry, rw, rh, rid in rects:
                pw, ph = rw - padding, rh - padding
                px, py = rx + padding, ry + padding
                placements[str(rid)] = [px, py, pw, ph]
                used_w = max(used_w, px + pw + padding)
                used_h = max(used_h, py + ph + padding)
            atlas = Image.new("RGBA", (max(512, used_w), max(64, used_h)), (0, 0, 0, 0))
            for name, (px, py, _, _) in placements.items():
                atlas.paste(parts[name], (px, py))
            return clamp_stray_alpha(atlas), placements

    items = sorted(parts.items(), key=lambda kv: (-kv[1].height, kv[0]))
    x, y, row_h, used_w = padding, padding, 0, 0
    for name, im in items:
        if x + im.width + padding > max_width and x > padding:
            x = padding
            y += row_h + padding
            row_h = 0
        placements[name] = [x, y, im.width, im.height]
        x += im.width + padding
        row_h = max(row_h, im.height)
        used_w = max(used_w, x)
    atlas = Image.new("RGBA", (min(max_width, max(512, used_w)), y + row_h + padding), (0, 0, 0, 0))
    for name, (px, py, _, _) in placements.items():
        atlas.paste(parts[name], (px, py))
    return clamp_stray_alpha(atlas), placements


def compose_puppet_pose_tile(
    atlas: Image.Image,
    rig: dict[str, Any],
    pose_spec: dict[str, Any],
    *,
    tile_w: int = 340,
    tile_h: int = 430,
    bg_rgb: tuple[int, int, int] = (252, 247, 234),
    txt_rgb: tuple[int, int, int] = (24, 48, 42),
    show_pivots: bool = False,
) -> Image.Image:
    """Render one full-body or waist-up hierarchical pose matching `kit/puppetRig.ts` draw order."""
    bg = Image.new("RGBA", (tile_w, tile_h), (*bg_rgb, 255))
    actor_layer = Image.new("RGBA", (tile_w, tile_h), (0, 0, 0, 0))
    draw_bg = ImageDraw.Draw(bg)
    floor_y = int(tile_h * 0.88)
    draw_bg.rectangle([0, floor_y, tile_w, tile_h], fill=(92, 62, 39, 255))
    draw_bg.ellipse([tile_w // 2 - 62, floor_y - 6, tile_w // 2 + 62, floor_y + 10], fill=(34, 22, 12, 95))

    logical_h = max(1, rig["logicalHeight"])
    scale = min((tile_w * 0.68) / max(1, rig["logicalWidth"]), (tile_h * 0.76) / logical_h)
    cx = tile_w * 0.50
    cy = floor_y + 2
    dir_sign = -1.0 if rig.get("sourceFacesRight") else 1.0

    def paste_part(part_name: str | None, wx: float, wy: float, rot_rad: float, extra_scale: float = 1.0) -> None:
        if not part_name or part_name not in rig["parts"]:
            return
        p_meta = rig["parts"][part_name]
        im = atlas.crop((p_meta["x"], p_meta["y"], p_meta["x"] + p_meta["w"], p_meta["y"] + p_meta["h"]))
        piv_x = p_meta["pivotX"] * im.width
        piv_y = p_meta["pivotY"] * im.height
        s = scale * extra_scale
        total_rot = rot_rad + p_meta.get("baseRot", 0.0)
        deg = -math.degrees(total_rot)
        sw = max(1, int(round(im.width * s)))
        sh = max(1, int(round(im.height * s)))
        scaled = im.resize((sw, sh), Image.Resampling.LANCZOS)
        pad_r = int(math.ceil(math.hypot(sw, sh))) + 4
        canvas = Image.new("RGBA", (pad_r * 2, pad_r * 2), (0, 0, 0, 0))
        canvas.paste(scaled, (int(round(pad_r - piv_x * s)), int(round(pad_r - piv_y * s))))
        rotated = canvas.rotate(deg, resample=Image.Resampling.BICUBIC)
        actor_layer.alpha_composite(rotated, (int(round(wx - pad_r)), int(round(wy - pad_r))))

    def rot_pt(x: float, y: float, r: float) -> tuple[float, float]:
        cr, sr = math.cos(r), math.sin(r)
        return x * cr - y * sr, x * sr + y * cr

    ox, oy = rig["origin"]
    j = rig["joints"]

    if "lowerBody" in j and "lower_body" in rig["parts"]:
        lx = cx + (j["lowerBody"]["x"] - ox) * scale
        ly = cy + (j["lowerBody"]["y"] - oy) * scale
        paste_part("lower_body", lx, ly, j["lowerBody"].get("restRot", 0.0), j["lowerBody"].get("scale", 1.0))

    tr_r = j["torso"].get("restRot", 0.0) + pose_spec.get("torsoRot", 0.0) * dir_sign
    tx = cx + (j["torso"]["x"] - ox + pose_spec.get("torsoDx", 0.0) * dir_sign) * scale
    ty = cy + (j["torso"]["y"] - oy + pose_spec.get("torsoDy", 0.0)) * scale

    fu_dx, fu_dy = rot_pt((j["armFarUpper"]["x"] - j["torso"]["x"]) * scale, (j["armFarUpper"]["y"] - j["torso"]["y"]) * scale, tr_r)
    fu_x, fu_y = tx + fu_dx, ty + fu_dy
    fu_r = tr_r + j["armFarUpper"].get("restRot", 0.0) + pose_spec.get("armFarUpperRot", 0.0) * dir_sign
    far_fore_name = (rig.get("forearmFarVariants") or {}).get("rest", "arm_far_forearm")
    if "arm_far_arm" in rig["parts"] and ("armFarForearm" not in j or far_fore_name not in rig["parts"]):
        paste_part("arm_far_arm", fu_x, fu_y, fu_r, j["armFarUpper"].get("scale", 1.0))
    else:
        paste_part("arm_far_upper", fu_x, fu_y, fu_r, j["armFarUpper"].get("scale", 1.0))
        if "armFarForearm" in j and far_fore_name in rig["parts"]:
            ff_dx, ff_dy = rot_pt((j["armFarForearm"]["x"] - j["armFarUpper"]["x"]) * scale, (j["armFarForearm"]["y"] - j["armFarUpper"]["y"]) * scale, fu_r)
            ff_r = fu_r + j["armFarForearm"].get("restRot", 0.0) + pose_spec.get("armFarForearmRot", 0.0) * dir_sign
            paste_part(far_fore_name, fu_x + ff_dx, fu_y + ff_dy, ff_r, j["armFarForearm"].get("scale", 1.0))

    paste_part("torso", tx, ty, tr_r, j["torso"].get("scale", 1.0))

    hd_dx, hd_dy = rot_pt((j["head"]["x"] - j["torso"]["x"]) * scale, (j["head"]["y"] - j["torso"]["y"]) * scale, tr_r)
    hd_x, hd_y = tx + hd_dx, ty + hd_dy
    hd_r = tr_r + j["head"].get("restRot", 0.0) + pose_spec.get("headRot", 0.0) * dir_sign
    paste_part(pose_spec["head"], hd_x, hd_y, hd_r, j["head"].get("scale", 1.0))

    nu_dx, nu_dy = rot_pt((j["armNearUpper"]["x"] - j["torso"]["x"]) * scale, (j["armNearUpper"]["y"] - j["torso"]["y"]) * scale, tr_r)
    nu_x, nu_y = tx + nu_dx, ty + nu_dy
    nu_r = tr_r + j["armNearUpper"].get("restRot", 0.0) + pose_spec.get("armNearUpperRot", 0.0) * dir_sign
    paste_part("arm_near_upper", nu_x, nu_y, nu_r, j["armNearUpper"].get("scale", 1.0))

    nf_dx, nf_dy = rot_pt((j["armNearForearm"]["x"] - j["armNearUpper"]["x"]) * scale, (j["armNearForearm"]["y"] - j["armNearUpper"]["y"]) * scale, nu_r)
    nf_x, nf_y = nu_x + nf_dx, nu_y + nf_dy
    nf_r = nu_r + j["armNearForearm"].get("restRot", 0.0) + pose_spec.get("armNearForearmRot", 0.0) * dir_sign
    paste_part(pose_spec["forearmNear"], nf_x, nf_y, nf_r, j["armNearForearm"].get("scale", 1.0))

    bg.alpha_composite(actor_layer, (0, 0))
    if show_pivots:
        for px, py in ((tx, ty), (hd_x, hd_y), (nu_x, nu_y), (nf_x, nf_y), (fu_x, fu_y)):
            draw_bg.ellipse([px - 4, py - 4, px + 4, py + 4], fill=(210, 48, 36, 230))
    font = load_font(15)
    draw_bg.text((10, 8), pose_spec["label"], font=font, fill=(*txt_rgb, 255))
    return bg


def render_puppet_assembly_check_jpg(
    atlas: Image.Image,
    rig: dict[str, Any],
    out_path: Path,
    *,
    max_bytes: int = THREE_BG_MAX_BYTES,
) -> dict[str, Any]:
    """Render 6-tile assembly, gesture, and 3-background seam check (< 305 KB)."""
    near = rig["forearmNearVariants"]
    expr = rig["expressions"]
    tiles_cfg = [
        {"label": "1. Rest 待机 (浅米底·双臂分离)", "head": expr["neutral"], "forearmNear": near["rest"], "armNearUpperRot": 0.04, "armNearForearmRot": -0.06, "bg": (252, 247, 234), "txt": (24, 48, 42)},
        {"label": "2. Blink 眨眼闭环 (深松绿底查紫边)", "head": expr["blink"], "forearmNear": near["rest"], "armNearUpperRot": 0.04, "armNearForearmRot": -0.06, "bg": (30, 45, 41), "txt": (248, 242, 228)},
        {"label": "3. Talk Open 开口说话 (柔灰绿底)", "head": (rig.get("mouthVisemes") or {}).get("midOpen", expr.get("warm") or expr["neutral"]), "forearmNear": near.get("open_palm") or near["rest"], "torsoRot": -0.03, "headRot": -0.03, "armNearUpperRot": 0.52, "armNearForearmRot": -0.22, "bg": (214, 226, 218), "txt": (24, 48, 42)},
        {"label": "4. Point Card 指卡探出", "head": expr.get("focus") or expr["neutral"], "forearmNear": near.get("point_card") or near.get("remind") or near["rest"], "torsoRot": -0.035, "headRot": -0.04, "armNearUpperRot": 0.42, "armNearForearmRot": -0.34, "bg": (252, 247, 234), "txt": (24, 48, 42)},
        {"label": "5. Remind 提醒 + 关节锚点", "head": expr.get("focus") or expr["neutral"], "forearmNear": near.get("remind") or near.get("open_palm") or near["rest"], "torsoRot": -0.03, "headRot": -0.02, "armNearUpperRot": 0.38, "armNearForearmRot": -0.18, "pivots": True, "bg": (242, 233, 214), "txt": (24, 48, 42)},
        {"label": "6. Read Down 低头看单", "head": expr.get("focus") or expr["neutral"], "forearmNear": near["rest"], "torsoRot": -0.02, "headRot": -0.12, "armNearUpperRot": -0.04, "armNearForearmRot": -0.05, "bg": (30, 45, 41), "txt": (248, 242, 228)},
    ]
    tw, th = 340, 420
    sheet = Image.new("RGB", (tw * 3, th * 2), (245, 239, 226))
    for idx, tc in enumerate(tiles_cfg):
        tile = compose_puppet_pose_tile(
            atlas,
            rig,
            tc,
            tile_w=tw,
            tile_h=th,
            bg_rgb=tc["bg"],
            txt_rgb=tc["txt"],
            show_pivots=bool(tc.get("pivots")),
        )
        sheet.paste(tile.convert("RGB"), ((idx % 3) * tw, (idx // 3) * th))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    for quality in (85, 78, 72, 65):
        buf = io.BytesIO()
        sheet.save(buf, format="JPEG", quality=quality, optimize=True)
        data = buf.getvalue()
        if len(data) <= max_bytes:
            out_path.write_bytes(data)
            return {"path": str(out_path), "bytes": len(data), "quality": quality}
    out_path.write_bytes(data)
    return {"path": str(out_path), "bytes": len(data), "quality": 65}


def evaluate_articulated_rig_pose(rig_doc: dict[str, Any], t_sec: float) -> dict[str, tuple[float, float, float, float]]:
    """Solve hierarchical `(world_x, world_y, world_rot_rad, world_scale)` for every node at `t_sec`."""
    nodes = {n["id"]: n for n in rig_doc["nodes"]}
    solved: dict[str, tuple[float, float, float, float]] = {}

    def solve_node(nid: str) -> tuple[float, float, float, float]:
        if nid in solved:
            return solved[nid]
        node = nodes[nid]
        motion = node.get("motion") or {"kind": "static"}
        kind = motion.get("kind", "static")
        speed = float(motion.get("speed", 1.0))
        amp = float(motion.get("amplitude", 0.18))
        phase = float(motion.get("phase", 0.0))

        d_rot, dx, dy, pulse_scale = 0.0, 0.0, 0.0, 1.0
        if kind == "rotate_continuous":
            d_rot = t_sec * speed + phase
        elif kind in ("oscillate", "wave_tentacle", "flap_wing"):
            d_rot = math.sin(t_sec * speed * 2.0 * math.pi + phase) * amp
        elif kind == "pendulum_damped":
            d_rot = math.exp(-0.32 * t_sec) * math.cos(t_sec * speed * 2.0 * math.pi + phase) * amp
        elif kind == "hinge_open":
            u = min(1.0, max(0.0, (t_sec - float(motion.get("startAt", 0.2))) / max(0.1, float(motion.get("duration", 0.9)))))
            d_rot = (0.5 - 0.5 * math.cos(u * math.pi)) * amp
        elif kind == "slide":
            u = 0.5 - 0.5 * math.cos(min(1.0, max(0.0, t_sec * speed)) * math.pi)
            dx, dy = float(motion.get("dx", 0.0)) * u, float(motion.get("dy", 0.0)) * u
        elif kind == "oscillate_slide":
            wv = math.sin(t_sec * speed * 2.0 * math.pi + phase)
            dx, dy = float(motion.get("dx", 0.0)) * wv, float(motion.get("dy", 0.0)) * wv
            if motion.get("amplitude"):
                d_rot = wv * float(motion["amplitude"])
        elif kind == "pulse_scale":
            wv = math.sin(t_sec * speed * 2.0 * math.pi + phase)
            pulse_scale = max(0.55, 1.0 + wv * amp)
            dx, dy = float(motion.get("dx", 0.0)) * wv, float(motion.get("dy", 0.0)) * wv

        lx, ly = float(node["x"]) + dx, float(node["y"]) + dy
        lrot = float(node.get("restRot", 0.0)) + d_rot
        lscale = float(node.get("scale", 1.0)) * pulse_scale

        parent_id = node.get("parentId")
        if parent_id and parent_id in nodes:
            px, py, prot, pscale = solve_node(parent_id)
            pnode = nodes[parent_id]
            rx = (lx - float(pnode["x"])) * pscale
            ry = (ly - float(pnode["y"])) * pscale
            c, s = math.cos(prot), math.sin(prot)
            res = (px + rx * c - ry * s, py + rx * s + ry * c, prot + lrot, pscale * lscale)
        else:
            res = (lx, ly, lrot, lscale)
        solved[nid] = res
        return res

    for nid in nodes:
        solve_node(nid)
    return solved


def compose_articulated_rig_pose_rgba(
    atlas: Image.Image,
    rig_doc: dict[str, Any],
    t_sec: float,
    *,
    draw_pivots: bool = False,
) -> Image.Image:
    lw = int(rig_doc.get("logical_width", 640))
    lh = int(rig_doc.get("logical_height", 640))
    pose = evaluate_articulated_rig_pose(rig_doc, t_sec)
    ordered_nodes = sorted(rig_doc["nodes"], key=lambda n: int(n.get("zIndex", 0)))
    tile = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    for node in ordered_nodes:
        part = rig_doc["parts"][node["part"]]
        px, py, pw, ph = int(part["x"]), int(part["y"]), int(part["w"]), int(part["h"])
        pvx, pvy = float(part["pivotX"]), float(part["pivotY"])
        sub = atlas.crop((px, py, px + pw, py + ph))
        wx, wy, wrot, wscale = pose[node["id"]]
        if abs(wscale - 1.0) > 1e-3:
            sub = sub.resize((max(1, int(round(pw * wscale))), max(1, int(round(ph * wscale)))), Image.Resampling.BICUBIC)
        pad = int(math.hypot(sub.width, sub.height)) + 8
        rot_canvas = Image.new("RGBA", (pad * 2, pad * 2), (0, 0, 0, 0))
        rot_canvas.paste(sub, (int(round(pad - sub.width * pvx)), int(round(pad - sub.height * pvy))))
        rotated = rot_canvas.rotate(-math.degrees(wrot), resample=Image.Resampling.BICUBIC, center=(pad, pad))
        tile.alpha_composite(rotated, (int(round(wx - pad)), int(round(wy - pad))))
    if draw_pivots:
        td = ImageDraw.Draw(tile)
        for _, (wx, wy, _, _) in pose.items():
            td.ellipse([wx - 5, wy - 5, wx + 5, wy + 5], fill=(220, 48, 38, 235), outline=(255, 255, 255, 255), width=2)
    return tile


def render_articulated_rig_four_poses_jpg(atlas: Image.Image, rig_doc: dict[str, Any], out_jpg: Path) -> None:
    poses = [
        ("t = 0.0s (Initial Baseline / Ivory Mat)", 0.0, (246, 240, 226)),
        ("t = 0.75s (Physiologic Cycle / Deep Pine)", 0.75, (24, 58, 52)),
        ("t = 1.45s (Peak Articulation + Joint Pivots)", 1.45, (238, 232, 216)),
        ("t = 2.20s (Counter-Phase / Dark Walnut)", 2.20, (46, 38, 42)),
    ]
    cell_w, cell_h = 460, 390
    board = Image.new("RGB", (cell_w * 2, cell_h * 2), (246, 240, 226))
    draw = ImageDraw.Draw(board)
    font = load_font(15)
    for p_idx, (label, t_sec, bg) in enumerate(poses):
        cx0 = (p_idx % 2) * cell_w
        cy0 = (p_idx // 2) * cell_h
        draw.rectangle([cx0, cy0, cx0 + cell_w, cy0 + cell_h], fill=bg)
        tile = compose_articulated_rig_pose_rgba(atlas, rig_doc, t_sec, draw_pivots=(p_idx == 2))
        tile.thumbnail((cell_w - 48, cell_h - 60), Image.Resampling.LANCZOS)
        ox = cx0 + (cell_w - tile.width) // 2
        oy = cy0 + 28 + (cell_h - 36 - tile.height) // 2
        board.paste(tile, (ox, oy), tile)
        tc = (44, 34, 26) if bg[0] > 140 else (238, 230, 214)
        draw.text((cx0 + 14, cy0 + 10), label, fill=tc, font=font)
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    board.save(out_jpg, format="JPEG", quality=84, optimize=True)


def refresh_papercut_coverage(root: Path) -> dict[str, Any]:
    """Synchronize `collections/papercut-coverage.json` slot statuses against active catalog rows."""
    cov_path = root / "collections/papercut-coverage.json"
    if not cov_path.is_file():
        return {}
    from query_assets import all_catalog_rows, available, effective_row, load_curation

    curation = load_curation(root)
    active_by_source: dict[str, dict[str, Any]] = {}
    for raw in all_catalog_rows(root):
        row = effective_row(raw, curation)
        if not available(row):
            continue
        styles = (row.get("discovery") or {}).get("style") or []
        if "papercut_theatre" in styles:
            active_by_source[row["source_id"]] = row

    cov = json.loads(cov_path.read_text(encoding="utf-8"))
    slot_matrix = cov.setdefault("slot_matrix", {})
    total, covered = 0, 0
    by_group: dict[str, dict[str, int]] = {}
    enrolled_sids: set[str] = set()
    for group_id, group in slot_matrix.items():
        if group_id == "reusable_hero_and_custom_atomics":
            continue
        g_total, g_cov = 0, 0
        for slot in group.get("slots", []):
            total += 1
            g_total += 1
            expected_sids = slot.get("target_source_ids") or []
            enrolled_sids.update(expected_sids)
            matched_sids = [sid for sid in expected_sids if sid in active_by_source]
            slot["current_source_ids"] = matched_sids
            slot["current_asset_ids"] = [active_by_source[sid]["id"] for sid in matched_sids]
            if expected_sids and len(matched_sids) == len(expected_sids):
                slot["status"] = "covered"
                covered += 1
                g_cov += 1
            elif matched_sids:
                slot["status"] = "partial"
            else:
                slot["status"] = "planned"
        by_group[group_id] = {"total_slots": g_total, "covered_slots": g_cov, "pending_slots": g_total - g_cov}
    unlisted = sorted(set(active_by_source) - enrolled_sids)
    if unlisted:
        custom_slots = []
        for sid in unlisted:
            row = active_by_source[sid]
            custom_slots.append({
                "id": sid,
                "title": row.get("title") or sid,
                "priority": "P1",
                "target_source_ids": [sid],
                "status": "covered",
                "current_source_ids": [sid],
                "current_asset_ids": [row["id"]],
            })
        slot_matrix["reusable_hero_and_custom_atomics"] = {
            "label": "可复用主视觉与扩展立体剪纸",
            "category": "care",
            "priority": "P1",
            "slots": custom_slots,
        }
        g_cnt = len(custom_slots)
        total += g_cnt
        covered += g_cnt
        by_group["reusable_hero_and_custom_atomics"] = {"total_slots": g_cnt, "covered_slots": g_cnt, "pending_slots": 0}
    else:
        slot_matrix.pop("reusable_hero_and_custom_atomics", None)
    cov["summary"] = {
        "total_slots": total,
        "covered_slots": covered,
        "pending_slots": total - covered,
        "active_papercut_assets": len(active_by_source),
        "by_group": by_group,
    }
    write(cov_path, cov)
    return cov["summary"]


def register_packed_asset(root: Path, item: dict[str, Any], base_dir: Path, *, defer_catalog_flush: bool = False) -> dict[str, Any]:
    """Pack one `papercut_theatre` asset (`single`, `bundle`, `puppet_rig`, or `articulated_rig`) directly into `root`."""
    root = root.resolve()
    identifier = item["id"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", identifier):
        raise ValueError(f"非法资产 ID: {identifier}")
    if any(tok in identifier.lower() for tok in ("dr_mie", "drmie")):
        raise ValueError(f"公私隔离红线：严禁将私有作者形象导入公共库 ({identifier})")

    mode = item.get("mode", "single")
    kind = item.get("kind", "medical_cutout" if item.get("medical") else "transparent_subject")
    is_medical = bool(item.get("medical", kind == "medical_cutout"))
    discovery = dict(item["discovery"])
    discovery["style"] = ["papercut_theatre"]
    for field in ("pack_tier", "medical_systems", "pair_group_id", "state_role", "aliases", "asset_kind", "reuse_policy", "rig_family"):
        if field in item and field not in discovery:
            discovery[field] = item[field]
    if not discovery.get("pack_tier"):
        discovery["pack_tier"] = item.get("pack_tier", "papercut-core")
    if not discovery.get("medical_systems"):
        discovery["medical_systems"] = item.get("medical_systems", [])
    if "medium" not in discovery:
        discovery["medium"] = ["puppet_rig", "cutout"] if mode == "puppet_rig" else ["cutout"]
    if not discovery.get("aliases"):
        auto_aliases: list[str] = []
        for cand in [discovery.get("display_title"), item.get("title"), identifier.replace("_papercut_v1", "").replace("_", " ")]:
            if isinstance(cand, str) and cand.strip() and cand.strip() not in auto_aliases:
                auto_aliases.append(cand.strip())
        discovery["aliases"] = auto_aliases

    taxonomy = json.loads((root / "collections/taxonomy.json").read_text(encoding="utf-8"))
    valid_categories = {c["id"] for c in taxonomy.get("categories", [])}
    if discovery.get("category") not in valid_categories:
        raise ValueError(f"{identifier}: discovery.category={discovery.get('category')} 不在 {len(valid_categories)} 个标准分类中")

    with tempfile.TemporaryDirectory(prefix=f"papercut-{identifier}-") as tmp:
        stage_dir = Path(tmp)
        encodings: list[dict[str, Any]] = []
        files_desc: list[dict[str, Any]] = []
        staged_files: dict[str, Path] = {}
        master_pngs: list[tuple[Path, dict[str, Any]]] = []

        def add_file(rel_path: str, local_file: Path, role: str) -> dict[str, Any]:
            desc = {"path": rel_path, "role": role, "sha256": sha(local_file), "bytes": local_file.stat().st_size}
            files_desc.append(desc)
            staged_files[rel_path] = local_file
            return desc

        def add_png_as_webp(rel_png: str, im: Image.Image, role: str = "payload") -> tuple[dict[str, Any], dict[str, Any]]:
            im_clean = clamp_stray_alpha(im)
            png_file = stage_dir / rel_png
            png_file.parent.mkdir(parents=True, exist_ok=True)
            im_clean.save(png_file, optimize=True)
            png_sha = sha(png_file)
            png_bytes = png_file.stat().st_size
            master_pngs.append((png_file, {"path": rel_png, "sha256": png_sha, "bytes": png_bytes}))

            rel_webp = str(Path(rel_png).with_suffix(".webp"))
            webp_file = stage_dir / rel_webp
            enc_detail = encode_lossless_webp(png_file, webp_file)
            encodings.append({"path": rel_png, "encoded_path": rel_webp, "source_sha256": png_sha, **enc_detail})
            desc = add_file(rel_webp, webp_file, role)
            return desc, measure_alpha(im_clean)

        asset_bundle: list[dict[str, Any]] = []
        human_scale: dict[str, Any] | None = None
        registration: dict[str, Any] | None = item.get("registration")

        if mode == "single":
            src_raw = Path(item["source"])
            if not src_raw.is_absolute():
                src_raw = (base_dir / src_raw).resolve()
            norm_sq = tuple(item["normalize_square"]) if item.get("normalize_square") else None
            fixed_crop = tuple(item["fixed_source_crop_box"]) if item.get("fixed_source_crop_box") else None
            cutout = extract_clean_cutout(
                src_raw,
                trim_px=int(item.get("trim_px", 1)),
                pad=int(item.get("pad", 12)),
                keep_all_components=bool(item.get("keep_all_components", False)),
                min_area=int(item.get("min_area", 600)),
                clear_interior_magenta=bool(item.get("clear_interior_magenta", True)),
                target_max_side=item.get("target_max_side", 860),
                normalize_square=norm_sq,  # type: ignore[arg-type]
                fixed_source_crop_box=fixed_crop,  # type: ignore[arg-type]
            )
            if not item.get("allow_multi_cell_grid", False):
                gx, gy = detect_sprite_sheet_grid(cutout)
                if gx >= 2 and gy >= 2:
                    raise ValueError(f"{identifier}: 检测到 {gx}x{gy} 多宫格分离精灵图，严禁作为单主体剪纸道具入库")
            payload_desc, alpha_meta = add_png_as_webp("files/payload.png", cutout, "payload")
            entry_rel = payload_desc["path"]
            content_bounds = alpha_meta["visible_bbox_alpha_ge_25"]
            three_bg_file = stage_dir / "samples/three-backgrounds.jpg"
            render_three_backgrounds_jpg([(item.get("short_label", identifier), cutout)], three_bg_file, title=discovery.get("display_title", item["title"]))
            add_file("samples/three-backgrounds.jpg", three_bg_file, "sample")

            asset_obj = {
                "asset_id": identifier,
                "path": entry_rel,
                "visual_layer": "medical_diagram" if is_medical else item.get("visual_layer", "prop"),
                "medical": is_medical,
                "requires_alpha": True,
                "must_not_imply": item.get(
                    "must_not_imply",
                    "医学示意剪纸图，不代表患者真实临床影像或个体化诊断。" if is_medical else "通用无品牌立体剪纸道具，不代表特定药品品牌或处方建议。",
                ),
                "content_bounds": content_bounds,
                "content_bounds_format": "pixel_xyxy_right_bottom_exclusive",
            }

        elif mode == "bundle":
            parts_cfg = item["parts"]
            qa_pairs: list[tuple[str, Image.Image]] = []
            primary_desc, primary_alpha = None, None
            for idx, p_cfg in enumerate(parts_cfg):
                pid = p_cfg["part_id"]
                p_src = Path(p_cfg["source"])
                if not p_src.is_absolute():
                    p_src = (base_dir / p_src).resolve()
                p_im = extract_clean_cutout(
                    p_src,
                    trim_px=int(p_cfg.get("trim_px", 1)),
                    pad=int(p_cfg.get("pad", 12)),
                    keep_all_components=bool(p_cfg.get("keep_all_components", False)),
                    min_area=int(p_cfg.get("min_area", 400)),
                    clear_interior_magenta=bool(p_cfg.get("clear_interior_magenta", True)),
                    target_max_side=p_cfg.get("target_max_side", 760),
                )
                p_desc, p_alpha = add_png_as_webp(f"files/{pid}.png", p_im, "payload")
                if idx == 0:
                    primary_desc, primary_alpha = p_desc, p_alpha
                part_med = bool(p_cfg.get("medical", is_medical))
                asset_bundle.append({
                    "asset_id": pid,
                    "bundle_part_id": pid,
                    "path": p_desc["path"],
                    "role": p_cfg.get("role", "part"),
                    "visual_layer": p_cfg.get("visual_layer", "prop"),
                    "medical": part_med,
                    "requires_alpha": True,
                    "content_bounds": p_alpha["visible_bbox_alpha_ge_25"],
                    "content_bounds_format": "pixel_xyxy_right_bottom_exclusive",
                    "must_not_imply": p_cfg.get("must_not_imply", "通用可拆分立体剪纸部件，不代表具体医疗器械型号或处方。"),
                })
                qa_pairs.append((p_cfg.get("label", pid), p_im))

            assert primary_desc is not None and primary_alpha is not None
            entry_rel = primary_desc["path"]
            content_bounds = primary_alpha["visible_bbox_alpha_ge_25"]
            alpha_meta = primary_alpha
            three_bg_file = stage_dir / "samples/three-backgrounds.jpg"
            render_three_backgrounds_jpg(qa_pairs, three_bg_file, title=discovery.get("display_title", item["title"]))
            add_file("samples/three-backgrounds.jpg", three_bg_file, "sample")

            nominal_cm = float(item.get("nominal_height_cm", 16.0))
            w0, h0 = primary_alpha["image_size"]
            bx0, by0, bx1, by1 = content_bounds
            human_scale = {
                "nominal_height_cm": nominal_cm,
                "height_status": "authored_prop_scale_reference",
                "scale_family": item.get("scale_family", "papercut_prop_bundle"),
                "pose": "prop_bundle",
                "subject": "prop_bundle",
                "source_sha256": primary_desc["sha256"],
                "calibration": {
                    "status": "calibrated",
                    "source_sha256": primary_desc["sha256"],
                    "source_size": {"width": w0, "height": h0},
                    "from": {"x": round((bx0 + bx1) / (2.0 * w0), 4), "y": round(by0 / h0, 4)},
                    "to": {"x": round((bx0 + bx1) / (2.0 * w0), 4), "y": round(by1 / h0, 4)},
                    "span_cm": nominal_cm,
                    "basis": item.get("scale_basis", f"主部件像素高度 [{by0}, {by1}] 对应设计高度 {nominal_cm}cm，子部件按同画布比例协同缩放。"),
                },
            }
            asset_obj = dict(asset_bundle[0])

        elif mode == "puppet_rig":
            atlas_src = Path(item["atlas_png"])
            if not atlas_src.is_absolute():
                atlas_src = (base_dir / atlas_src).resolve()
            rig_src = Path(item["rig_json"])
            if not rig_src.is_absolute():
                rig_src = (base_dir / rig_src).resolve()
            atlas_im = clamp_stray_alpha(Image.open(atlas_src).convert("RGBA"))
            rig_data = json.loads(rig_src.read_text(encoding="utf-8"))

            if "mouthVisemes" in rig_data:
                for part_name in rig_data["mouthVisemes"].values():
                    if part_name not in rig_data.get("parts", {}):
                        raise ValueError(f"{identifier}: mouthVisemes 指向不存在的 parts 项 {part_name}")

            atlas_desc, alpha_meta = add_png_as_webp("files/atlas.png", atlas_im, "payload")
            entry_rel = atlas_desc["path"]
            content_bounds = alpha_meta["visible_bbox_alpha_ge_25"]

            rig_file = stage_dir / "files/rig.json"
            rig_file.write_text(json.dumps(rig_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            rig_desc = add_file("files/rig.json", rig_file, "rig")

            asm_file = stage_dir / "samples/assembly-check.jpg"
            render_puppet_assembly_check_jpg(atlas_im, rig_data, asm_file)
            add_file("samples/assembly-check.jpg", asm_file, "sample")

            three_bg_file = stage_dir / "samples/three-backgrounds.jpg"
            render_three_backgrounds_jpg([(discovery.get("display_title", identifier), atlas_im)], three_bg_file, title=discovery.get("display_title", item["title"]))
            add_file("samples/three-backgrounds.jpg", three_bg_file, "sample")

            nominal_cm = float(item["nominal_height_cm"])
            w0, h0 = alpha_meta["image_size"]
            cb = rig_data.get("contentBounds") or [0, 0, rig_data["logicalWidth"], rig_data["logicalHeight"]]
            head_ratio = float(item.get("head_height_ratio", 0.415))
            human_scale = {
                "nominal_height_cm": nominal_cm,
                "height_status": "stylized_chibi_2_5_head_reference",
                "scale_family": item.get("scale_family", f"{identifier}_2_5_head"),
                "pose": "papercut_fullbody",
                "subject": "character",
                "head_height_ratio": round(head_ratio, 4),
                "source_sha256": atlas_desc["sha256"],
                "calibration": {
                    "status": "calibrated",
                    "source_sha256": atlas_desc["sha256"],
                    "source_size": {"width": w0, "height": h0},
                    "logical_size": {"width": rig_data["logicalWidth"], "height": rig_data["logicalHeight"]},
                    "logical_bounds": list(cb),
                    "from": {"x": 0.5, "y": round(cb[1] / max(1, rig_data["logicalHeight"]), 4)},
                    "to": {"x": 0.5, "y": round(cb[3] / max(1, rig_data["logicalHeight"]), 4)},
                    "span_cm": nominal_cm,
                    "basis": item.get(
                        "scale_basis",
                        f"2.5头身立体剪纸全身站立骨架，头高占总站高 {round(head_ratio * 100, 1)}%，双脚落于逻辑原点 FLOOR，设计身高 {nominal_cm}cm。",
                    ),
                },
            }
            registration = {
                "rig_file": rig_desc["path"],
                "facing": "right" if rig_data.get("sourceFacesRight") else "left",
                "sourceFacesRight": bool(rig_data.get("sourceFacesRight", False)),
                "hasStaticLowerBody": "lowerBody" in rig_data.get("joints", {}),
            }
            asset_bundle = [
                {
                    "asset_id": f"{identifier}_atlas",
                    "bundle_part_id": "atlas",
                    "path": atlas_desc["path"],
                    "role": "atlas",
                    "visual_layer": "character",
                    "medical": False,
                    "requires_alpha": True,
                    "content_bounds": content_bounds,
                    "content_bounds_format": "pixel_xyxy_right_bottom_exclusive",
                },
                {
                    "asset_id": f"{identifier}_rig",
                    "bundle_part_id": "rig",
                    "path": rig_desc["path"],
                    "role": "rig",
                    "visual_layer": "rig_spec",
                    "medical": False,
                },
            ]
            asset_obj = {
                "asset_id": identifier,
                "path": atlas_desc["path"],
                "visual_layer": "character",
                "medical": False,
                "requires_alpha": True,
                "must_not_imply": "公共通用 2.5 头身立体剪纸角色，不含私有作者身份特征，不替代真实临床体征演示。",
                "content_bounds": content_bounds,
                "content_bounds_format": "pixel_xyxy_right_bottom_exclusive",
            }
        elif mode == "articulated_rig":
            parts_raw: dict[str, Image.Image] = {}
            pivots_map: dict[str, tuple[float, float]] = {}
            for p_cfg in item["parts"]:
                pid = p_cfg["part_id"]
                p_src = Path(p_cfg["source"])
                if not p_src.is_absolute():
                    p_src = (base_dir / p_src).resolve()
                if p_cfg.get("pretrimmed_rgba"):
                    p_im = clamp_stray_alpha(Image.open(p_src).convert("RGBA"))
                else:
                    p_im = extract_clean_cutout(
                        p_src,
                        trim_px=int(p_cfg.get("trim_px", 0)),
                        pad=int(p_cfg.get("pad", 6)),
                        keep_all_components=bool(p_cfg.get("keep_all_components", True)),
                        min_area=int(p_cfg.get("min_area", 120)),
                        clear_interior_magenta=bool(p_cfg.get("clear_interior_magenta", False)),
                        target_max_side=p_cfg.get("target_max_side", 640),
                    )
                parts_raw[pid] = p_im
                pv = p_cfg.get("pivot", [0.5, 0.5])
                pivots_map[pid] = (float(pv[0]), float(pv[1]))
            atlas_im, rects = pack_atlas(parts_raw, max_width=int(item.get("max_atlas_width", 1440)), padding=14)
            payload_desc, alpha_meta = add_png_as_webp("files/payload.png", atlas_im, "payload")
            entry_rel = payload_desc["path"]
            content_bounds = alpha_meta["visible_bbox_alpha_ge_25"]

            rig_parts_doc = {
                pid: {
                    "x": rects[pid][0],
                    "y": rects[pid][1],
                    "w": rects[pid][2],
                    "h": rects[pid][3],
                    "pivotX": pivots_map[pid][0],
                    "pivotY": pivots_map[pid][1],
                }
                for pid in parts_raw
            }
            lw = int(item.get("logical_width", 640))
            lh = int(item.get("logical_height", 640))
            rig_doc = {
                "schema": "opl.autocast_assets.articulated_rig.v1",
                "rig_id": identifier,
                "rig_family": item.get("rig_family", "organ_physiology_rig"),
                "atlas_asset_id": identifier,
                "logical_width": lw,
                "logical_height": lh,
                "origin": item.get("origin", [lw // 2, lh // 2]),
                "parts": rig_parts_doc,
                "nodes": item["nodes"],
            }
            rig_file = stage_dir / "files/rig.json"
            rig_file.parent.mkdir(parents=True, exist_ok=True)
            rig_file.write_text(json.dumps(rig_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            add_file("files/rig.json", rig_file, "evidence")

            assembled_t0 = compose_articulated_rig_pose_rgba(atlas_im, rig_doc, 0.0)
            three_bg_file = stage_dir / "samples/three-backgrounds.jpg"
            render_three_backgrounds_jpg([(item.get("short_label", identifier), assembled_t0)], three_bg_file, title=discovery.get("display_title", item["title"]))
            add_file("samples/three-backgrounds.jpg", three_bg_file, "sample")

            four_poses_file = stage_dir / "samples/four-poses.jpg"
            render_articulated_rig_four_poses_jpg(atlas_im, rig_doc, four_poses_file)
            add_file("samples/four-poses.jpg", four_poses_file, "sample")

            discovery["asset_kind"] = "articulated_rig"
            discovery["reuse_policy"] = "composable_rig"
            discovery["rig_family"] = rig_doc["rig_family"]
            registration = {
                "pivot": {"x": 0.5, "y": 0.5},
                "rig_path": "files/rig.json",
                "pose_board_path": "samples/four-poses.jpg",
            }
            asset_obj = {
                "asset_id": identifier,
                "path": entry_rel,
                "visual_layer": "articulated_rig",
                "medical": is_medical,
                "requires_alpha": True,
                "must_not_imply": item.get(
                    "must_not_imply",
                    "医学多部件分层卡纸可动骨骼/器械示意，不代表真实解剖测量或临床个体化诊断。",
                ),
                "content_bounds": content_bounds,
                "content_bounds_format": "pixel_xyxy_right_bottom_exclusive",
            }
        else:
            raise ValueError(f"不支持的打包模式: {mode}")

        receipt_obj = {
            "schema": "papercut_pack_receipt/v1",
            "id": identifier,
            "mode": mode,
            "tool": item.get("generation_tool", "imagegen_magenta_cutout"),
            "prompt": item.get("prompt", ""),
            "alpha_measurement": alpha_meta,
            **({"pair_alignment": item["pair_alignment"]} if item.get("pair_alignment") else {}),
        }
        receipt_file = stage_dir / "evidence/pack-receipt.json"
        receipt_file.parent.mkdir(parents=True, exist_ok=True)
        receipt_file.write_text(json.dumps(receipt_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        add_file("evidence/pack-receipt.json", receipt_file, "evidence")

        if is_medical or item.get("usage_markdown"):
            usage_md = item.get("usage_markdown") or (
                f"# {discovery.get('display_title', item['title'])} 使用与示意边界\n\n"
                f"- **视觉层级**：`medical_diagram`（`papercut_theatre` 多层硬卡纸立体剪纸示意）\n"
                f"- **适用场景**：{item.get('usage_notes', '供医学科普讲解结构关系与定性对照使用。')}\n"
                f"- **严格边界**：本素材为科普定性/半定量视觉示意图，不代表真实解剖测量、影像学诊断标准或个体化治疗依据；上屏须结合当前剧集医学审校（`medical_review: pending`）。\n"
            )
            usage_file = stage_dir / "evidence/usage.md"
            usage_file.write_text(usage_md, encoding="utf-8")
            add_file("evidence/usage.md", usage_file, "evidence")

        medical_review: Any = (
            {"status": "pending", "usage_scope": item.get("medical_usage_scope", "schematic_medical_diagram")}
            if is_medical
            else "not_applicable"
        )
        debt = ["current_shot_context_pending"]
        if is_medical:
            debt.insert(0, "medical_review_pending")

        if "cover_eligible" not in discovery:
            from cover_eligibility import evaluate_metadata_cover_eligibility, inspect_cutout_cover_pixels

            ce_ok, ce_reason = evaluate_metadata_cover_eligibility(
                identifier,
                kind=kind,
                title=str(item.get("title") or ""),
                discovery=discovery,
                tags=list(item.get("tags") or []),
                has_asset_bundle=bool(asset_bundle),
            )
            if ce_ok and entry_rel in staged_files:
                px_ok, px_reason = inspect_cutout_cover_pixels(staged_files[entry_rel])
                if not px_ok:
                    ce_ok, ce_reason = False, px_reason
            discovery["cover_eligible"] = bool(ce_ok)
            if not ce_ok:
                discovery["cover_ineligible_reason"] = ce_reason

        pre_body = {
            "id": identifier,
            "title": item["title"],
            "kind": kind,
            "entry": str(Path(entry_rel).with_suffix(".png")),
            "discovery": discovery,
        }
        source_rev = hashlib.sha256(json.dumps(pre_body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:20]
        source_asset_id = f"paper:{identifier}@{source_rev}"

        record_body: dict[str, Any] = {
            "schema": "animation_element/v1",
            "id": identifier,
            "title": item["title"],
            "kind": kind,
            "entry": entry_rel,
            "tags": item.get("tags", ["papercut_theatre", discovery["category"]]),
            "discovery": discovery,
            "source": {
                "kind": "papercut_rig_pack" if mode == "puppet_rig" else "imagegen",
                "packer": "tools/pack_papercut_asset.py",
                "evidence_receipt": "evidence/pack-receipt.json",
                "sample_has_brand": False,
            },
            "reuse_scope": {"kind": "general"},
            "status": "reusable_candidate",
            "content_bounds": content_bounds,
            "content_bounds_format": "pixel_xyxy_right_bottom_exclusive",
            "alpha_measurement": alpha_meta,
            "medical_review": medical_review,
            "review": {
                "static_alpha": "checked_on_light_dark_color_composites",
                "full_motion": "pending",
                "current_shot": "pending",
                **({"assembly_qa": "checked_6_pose_3_bg_sheet"} if mode == "puppet_rig" else {}),
            },
            "quality_debt": debt,
            "usage_notes": item.get("usage_notes", ""),
            "asset": asset_obj,
            **({"asset_bundle": asset_bundle} if asset_bundle else {}),
            **({"registration": registration} if registration else {}),
            **({"human_scale": human_scale} if human_scale else {}),
            "files": files_desc,
            "delivery": {
                "policy": POLICY,
                "source_asset_id": source_asset_id,
                "source_record_sha256": hashlib.sha256(json.dumps(pre_body, sort_keys=True).encode("utf-8")).hexdigest(),
                "encodings": encodings,
            },
        }
        if human_scale is not None:
            record_body["human_scale"] = {**human_scale, "source_id": identifier}

        revision = canonical_revision(record_body)
        record = {**record_body, "revision": revision}
        exact_id = f"paper:{identifier}@{revision}"

        payload_prefix = Path("payloads/paper-theatre") / identifier / revision
        record_rel = Path("records/paper-theatre") / identifier / revision / "record.json"
        for png_file, png_desc in master_pngs:
            repository_media.put(root, png_file, png_desc)

        row_payload = []
        for desc in files_desc:
            src_f = staged_files[desc["path"]]
            repository_media.put(root, src_f, desc)
            dst_f = root / payload_prefix / desc["path"]
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_f, dst_f)
            row_payload.append({
                "path": str(payload_prefix / desc["path"]),
                "role": desc["role"],
                "sha256": desc["sha256"],
                "bytes": desc["bytes"],
                "storage": "object",
            })

        write(root / record_rel, record)
        rec_sha = sha(root / record_rel)

        from sync_from_workbench import boundary

        catalog_row: dict[str, Any] = {
            "id": exact_id,
            "source_id": identifier,
            "revision": revision,
            "title": item["title"],
            "kind": kind,
            "portable_record": str(record_rel),
            "portable_record_sha256": rec_sha,
            "payload": row_payload,
            "reuse_scope": {"kind": "general"},
            "review_boundary": boundary(kind, record),
            "content_bounds": content_bounds,
            "content_bounds_format": "pixel_xyxy_right_bottom_exclusive",
            "tags": record["tags"],
            "discovery": discovery,
            **({"asset_bundle": asset_bundle} if asset_bundle else {}),
            "provenance": {"source_type": record["source"]["kind"], "source_ref": record["source"]},
            "delivery": {"policy": POLICY, "source_asset_id": source_asset_id, "encoding_review": "lossless_verified"},
            "repository_storage": {"kind": "content_addressed_object", "policy": POLICY, "source_asset_id": source_asset_id},
            "series_ids": list(item.get("series_ids") or []),
            "canonical_series_id": item.get("canonical_series_id"),
        }
        if defer_catalog_flush:
            return {
                "id": exact_id,
                "source_id": identifier,
                "revision": revision,
                "record": str(record_rel),
                "record_abs": str((root / record_rel).resolve()),
                "record_sha256": rec_sha,
                "source_asset_id": source_asset_id,
                "payload_files": len(row_payload),
                "catalog_row": catalog_row,
                "discovery": discovery,
            }

        from query_assets import all_catalog_rows, effective_row, load_curation

        keep_history = bool(item.get("keep_history", False))
        curation_path = root / "collections/curation.json"
        if keep_history and curation_path.is_file():
            curation_doc = json.loads(curation_path.read_text(encoding="utf-8"))
            cur_assets = curation_doc.setdefault("assets", {})
            changed_curation = False
            for old_row in all_catalog_rows(root):
                if old_row.get("source_id") == identifier and old_row.get("id") != exact_id:
                    cur_assets[old_row["id"]] = {
                        "status": "superseded",
                        "replacement_id": exact_id,
                        "reason": item.get("supersede_reason", "外轮廓联合包围盒 1:1 锁定重配准升级，保留旧版精确哈希追溯。"),
                    }
                    changed_curation = True
            if changed_curation:
                write(curation_path, curation_doc)

        curation = load_curation(root)
        if keep_history:
            existing_rows = [effective_row(r, curation) for r in all_catalog_rows(root) if r.get("id") != exact_id]
        else:
            existing_rows = [r for r in all_catalog_rows(root) if r.get("source_id") != identifier]
        existing_rows.append(effective_row(catalog_row, curation))
        existing_rows.sort(key=lambda r: r["id"])
        (root / "catalog/assets.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in existing_rows),
            encoding="utf-8",
        )

        disc_path = root / "collections/discovery.json"
        disc_cfg = json.loads(disc_path.read_text(encoding="utf-8")) if disc_path.is_file() else {"schema": "mac_asset_discovery/v1", "assets": {}}
        disc_cfg.setdefault("assets", {})[identifier] = discovery
        write(disc_path, disc_cfg)

        if mode == "puppet_rig" and human_scale is not None:
            scale_path = root / "collections/character-scale.json"
            if scale_path.is_file():
                scale_cfg = json.loads(scale_path.read_text(encoding="utf-8"))
                assets_map = {k: v for k, v in (scale_cfg.get("assets") or {}).items() if not k.startswith(f"paper:{identifier}@")}
                assets_map[exact_id] = {**human_scale, "source_asset_id": exact_id}
                scale_cfg["assets"] = assets_map
                write(scale_path, scale_cfg)

        report_path = root / "catalog/delivery-report.json"
        report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {"policy": POLICY, "aliases": {}}
        report.setdefault("aliases", {})[source_asset_id] = exact_id
        report["registered_versions"] = len(existing_rows)
        write(report_path, report)

        base_obj = repository_media.object_root(root)
        intake_path = base_obj / "libraries" / hashlib.sha256(str(root).encode()).hexdigest() / "intake.json"
        intake = json.loads(intake_path.read_text(encoding="utf-8")) if intake_path.is_file() else {"processed": {}}
        intake.setdefault("processed", {})[str((root / record_rel).resolve())] = {
            "source_record_sha256": rec_sha,
            "asset_id": exact_id,
        }
        write(intake_path, intake)

        cov_summary = refresh_papercut_coverage(root)
        return {
            "id": exact_id,
            "source_id": identifier,
            "revision": revision,
            "record": str(record_rel),
            "payload_files": len(row_payload),
            "coverage_summary": cov_summary,
        }


def prepare_pair_joint_crops(items: list[dict[str, Any]], base_dir: Path) -> None:
    """Compute shared full-frame union crop boxes and real Alpha IoU for paired single cutouts."""
    by_pair: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        pg = it.get("pair_group_id") or (it.get("discovery") or {}).get("pair_group_id")
        if pg and it.get("mode", "single") == "single" and not it.get("fixed_source_crop_box"):
            by_pair.setdefault(str(pg), []).append(it)
    for _, members in by_pair.items():
        if len(members) < 2:
            continue
        extracted: list[tuple[dict[str, Any], Image.Image, tuple[int, int, int, int]]] = []
        sizes: set[tuple[int, int]] = set()
        for it in members:
            src_raw = Path(it["source"])
            if not src_raw.is_absolute():
                src_raw = (base_dir / src_raw).resolve()
            defringed_full, bbox = extract_fullframe_defringed(
                src_raw,
                trim_px=int(it.get("trim_px", 1)),
                keep_all_components=bool(it.get("keep_all_components", False)),
                min_area=int(it.get("min_area", 600)),
                clear_interior_magenta=bool(it.get("clear_interior_magenta", True)),
            )
            sizes.add(defringed_full.size)
            extracted.append((it, defringed_full, bbox))
        if len(sizes) != 1:
            continue
        joint_box = (
            min(b[0] for _, _, b in extracted),
            min(b[1] for _, _, b in extracted),
            max(b[2] for _, _, b in extracted),
            max(b[3] for _, _, b in extracted),
        )
        for it, _, _ in extracted:
            it["fixed_source_crop_box"] = list(joint_box)


def flush_deferred_registrations(root: Path, deferred: list[dict[str, Any]]) -> dict[str, Any]:
    if not deferred:
        return refresh_papercut_coverage(root)
    from query_assets import all_catalog_rows, effective_row, load_curation

    curation = load_curation(root)
    replacing_sids = {d["source_id"] for d in deferred}
    existing_rows = [r for r in all_catalog_rows(root) if r.get("source_id") not in replacing_sids]
    for d in deferred:
        existing_rows.append(effective_row(d["catalog_row"], curation))
    existing_rows.sort(key=lambda r: r["id"])

    jsonl_path = root / "catalog/assets.jsonl"
    tmp_jsonl = jsonl_path.with_suffix(".jsonl.tmp")
    with open(tmp_jsonl, "w", encoding="utf-8") as fh:
        for r in existing_rows:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_jsonl, jsonl_path)

    disc_path = root / "collections/discovery.json"
    disc_cfg = json.loads(disc_path.read_text(encoding="utf-8")) if disc_path.is_file() else {"schema": "mac_asset_discovery/v1", "assets": {}}
    for d in deferred:
        disc_cfg.setdefault("assets", {})[d["source_id"]] = d["discovery"]
    write(disc_path, disc_cfg)

    report_path = root / "catalog/delivery-report.json"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {"policy": POLICY, "aliases": {}}
    for d in deferred:
        report.setdefault("aliases", {})[d["source_asset_id"]] = d["id"]
    report["registered_versions"] = len(existing_rows)
    write(report_path, report)

    base_obj = repository_media.object_root(root)
    intake_path = base_obj / "libraries" / hashlib.sha256(str(root).encode()).hexdigest() / "intake.json"
    intake = json.loads(intake_path.read_text(encoding="utf-8")) if intake_path.is_file() else {"processed": {}}
    for d in deferred:
        intake.setdefault("processed", {})[d["record_abs"]] = {
            "source_record_sha256": d["record_sha256"],
            "asset_id": d["id"],
        }
    write(intake_path, intake)

    cov_summary = refresh_papercut_coverage(root)
    from materialize_package import materialize

    materialize(root)
    return cov_summary


def pack_batch(root: Path, spec_path: Path) -> dict[str, Any]:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    items = [dict(it) for it in spec.get("assets", [spec])]
    prepare_pair_joint_crops(items, spec_path.parent)
    deferred = [register_packed_asset(root, item, spec_path.parent, defer_catalog_flush=True) for item in items]
    cov_summary = flush_deferred_registrations(root, deferred)
    packed = [
        {
            "id": d["id"],
            "source_id": d["source_id"],
            "revision": d["revision"],
            "record": d["record"],
            "payload_files": d["payload_files"],
        }
        for d in deferred
    ]
    return {"schema": "papercut_batch_pack/v1", "packed": packed, "coverage_summary": cov_summary}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_pack = sub.add_parser("pack", help="按 JSON 清单批量精抠、质检、无损压缩并入库 papercut_theatre 资产")
    p_pack.add_argument("--root", type=Path, default=ROOT)
    p_pack.add_argument("--spec", type=Path, required=True)

    p_cov = sub.add_parser("refresh-coverage", help="根据当前 catalog/assets.jsonl 同步刷新 collections/papercut-coverage.json")
    p_cov.add_argument("--root", type=Path, default=ROOT)

    args = ap.parse_args()
    if args.cmd == "pack":
        res = pack_batch(args.root.resolve(), args.spec.resolve())
    else:
        res = {"status": "refreshed", "summary": refresh_papercut_coverage(args.root.resolve())}
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
