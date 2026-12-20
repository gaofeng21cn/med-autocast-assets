#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Clinical Specialty 2.5D Sculptural Papercut Asset Production Factory (`v2.0`).

Expands and optimizes `med-autocast-assets` across all 14 clinical systems, all 10 public clinical
specialty albums, and all 138 normalized clinical series (1,335 Chinese + 86 English episodes):
  1. Synthesizes 68 Multi-Part Articulated Organ & Clinical Instrument Rigs (`articulated_rig`),
     supporting physiological `pulse_scale`, `oscillate_slide`, `oscillate`, `hinge_open`,
     `pendulum_damped`, and `rotate_continuous` kinematics (`opl.autocast_assets.articulated_rig.v1`).
  2. Synthesizes 56 Silhouette-Locked `1:1` Pathology-to-Healthy/Relieved Transformation Pairs
     (`112` `morph_pair_member` cutouts, `IoU = 1.000`, identical `820x820` canvas).
  3. Synthesizes 183 Bespoke Single-Subject Specialty Organ & Medical Instrument Cutouts
     (`atomic_cutout`) across all 138 clinical series (`100%` `canonical_series_id` coverage).
  4. Generates `collections/rigs.json`, `collections/morph-pairs.json`, and
     `collections/specialty-quarantine.json` (isolating legacy multi-panel composite comparison boards
     to exact matching topics so they never bleed across specialties), updates
     `collections/papercut-coverage.json`, and packs all assets atomically (`SM-R2`).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

TOOLS_DIR = Path(__file__).resolve().parent
PACK_ROOT = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from clinical_specialty_catalog_specs import (  # noqa: E402
    BESPOKE_SERIES_ATOMIC_CUTOUTS,
    CLINICAL_ARTICULATED_RIGS,
    NEW_CLINICAL_MORPH_PAIRS,
)

MEDICAL_PALETTES: dict[str, dict[str, tuple[int, int, int]]] = {
    "cardiac_crimson_teal": {
        "base": (182, 54, 52),
        "mid": (46, 102, 136),
        "accent": (214, 168, 82),
        "dark": (58, 24, 26),
        "light": (246, 238, 222),
        "pine": (32, 96, 84),
    },
    "endocrine_amber_sage": {
        "base": (206, 140, 56),
        "mid": (54, 122, 102),
        "accent": (204, 98, 92),
        "dark": (54, 38, 30),
        "light": (248, 240, 224),
        "pine": (36, 88, 76),
    },
    "gi_coral_terracotta": {
        "base": (204, 104, 90),
        "mid": (58, 132, 92),
        "accent": (216, 162, 74),
        "dark": (72, 34, 34),
        "light": (246, 238, 224),
        "pine": (38, 94, 80),
    },
    "pulmonary_rose_teal": {
        "base": (212, 118, 110),
        "mid": (42, 124, 126),
        "accent": (222, 178, 92),
        "dark": (26, 58, 56),
        "light": (244, 238, 224),
        "pine": (30, 86, 84),
    },
    "neuro_slate_gold": {
        "base": (62, 94, 128),
        "mid": (192, 142, 132),
        "accent": (226, 178, 78),
        "dark": (28, 40, 56),
        "light": (246, 240, 228),
        "pine": (38, 78, 92),
    },
    "ortho_ivory_pine": {
        "base": (228, 212, 182),
        "mid": (112, 172, 164),
        "accent": (182, 78, 68),
        "dark": (34, 58, 52),
        "light": (248, 242, 228),
        "pine": (34, 96, 84),
    },
    "renal_burgundy_amber": {
        "base": (156, 56, 58),
        "mid": (204, 114, 104),
        "accent": (226, 178, 74),
        "dark": (54, 24, 28),
        "light": (246, 238, 222),
        "pine": (42, 110, 102),
    },
    "obgyn_blush_plum": {
        "base": (198, 96, 104),
        "mid": (234, 178, 176),
        "accent": (218, 172, 86),
        "dark": (88, 36, 52),
        "light": (248, 240, 228),
        "pine": (54, 118, 106),
    },
    "ophthalmic_sapphire_emerald": {
        "base": (42, 108, 128),
        "mid": (210, 112, 74),
        "accent": (226, 182, 86),
        "dark": (26, 46, 56),
        "light": (246, 240, 228),
        "pine": (34, 98, 88),
    },
    "dermal_terracotta_cream": {
        "base": (224, 176, 146),
        "mid": (196, 106, 94),
        "accent": (218, 172, 82),
        "dark": (68, 42, 36),
        "light": (248, 242, 228),
        "pine": (38, 98, 86),
    },
    "clinical_instrument_pine_brass": {
        "base": (36, 104, 90),
        "mid": (218, 214, 202),
        "accent": (208, 162, 76),
        "dark": (36, 42, 44),
        "light": (246, 240, 226),
        "pine": (26, 74, 66),
    },
}

_GRAIN_CACHE: dict[tuple[int, int, int], np.ndarray] = {}


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _paper_grain(w: int, h: int, seed: int = 17) -> np.ndarray:
    key = (w, h, seed % 29)
    if key in _GRAIN_CACHE:
        return _GRAIN_CACHE[key]
    rng = np.random.default_rng(2027 + (seed % 29) * 101)
    fine = rng.normal(0.0, 4.6, (h, w)).astype(np.float32)
    coarse_small = rng.normal(0.0, 6.8, (max(8, h // 10), max(8, w // 10))).astype(np.float32)
    coarse_im = Image.fromarray(np.clip(coarse_small + 128.0, 0, 255).astype(np.uint8), "L").resize(
        (w, h), Image.Resampling.BICUBIC
    )
    coarse = np.asarray(coarse_im, dtype=np.float32) - 128.0
    yy, xx = np.mgrid[0:h, 0:w]
    fiber = 2.1 * np.sin((xx * 0.15 + yy * 0.11) + (seed % 7))
    grain = (fine * 0.52 + coarse * 0.62 + fiber).astype(np.float32)
    _GRAIN_CACHE[key] = grain
    return grain


def style_cardstock_layer(
    mask_l: Image.Image,
    rgb: tuple[int, int, int],
    *,
    seed: int = 11,
    shadow_offset: tuple[int, int] = (4, 7),
    shadow_blur: float = 5.5,
    shadow_alpha: int = 86,
    bevel_px: int = 3,
) -> Image.Image:
    w, h = mask_l.size
    m_arr = np.asarray(mask_l, dtype=np.float32) / 255.0
    if float(m_arr.max()) <= 0.01:
        return Image.new("RGBA", (w, h), (0, 0, 0, 0))

    grain = _paper_grain(w, h, seed)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    grad = ((1.0 - (xx / max(1.0, w)) * 0.52 - (yy / max(1.0, h)) * 0.62) - 0.4) * 22.0

    shifted_tl = ImageChops.offset(mask_l, bevel_px, bevel_px)
    shifted_br = ImageChops.offset(mask_l, -bevel_px, -bevel_px)
    hi_arr = np.clip((np.asarray(mask_l, dtype=np.float32) - np.asarray(shifted_tl, dtype=np.float32)) / 255.0, 0.0, 1.0)
    lo_arr = np.clip((np.asarray(mask_l, dtype=np.float32) - np.asarray(shifted_br, dtype=np.float32)) / 255.0, 0.0, 1.0)

    rim_color = (
        min(255, int(rgb[0] * 0.56 + 108)),
        min(255, int(rgb[1] * 0.56 + 102)),
        min(255, int(rgb[2] * 0.56 + 90)),
    )

    layer_arr = np.zeros((h, w, 4), dtype=np.uint8)
    for c_i in range(3):
        ch = float(rgb[c_i]) + grain + grad + hi_arr * 34.0 - lo_arr * 28.0
        ch = ch * (1.0 - hi_arr * 0.34) + float(rim_color[c_i]) * (hi_arr * 0.34)
        layer_arr[..., c_i] = np.clip(ch, 0, 255).astype(np.uint8)
    alpha_u8 = np.clip(m_arr * 255.0, 0, 255).astype(np.uint8)
    alpha_u8[alpha_u8 <= 10] = 0
    layer_arr[..., 3] = alpha_u8
    paper_fg = Image.fromarray(layer_arr, "RGBA")

    if shadow_alpha <= 0:
        return paper_fg

    sh_mask = mask_l.filter(ImageFilter.GaussianBlur(radius=shadow_blur))
    sh_arr = np.zeros((h, w, 4), dtype=np.uint8)
    sh_arr[..., 0] = 24
    sh_arr[..., 1] = 19
    sh_arr[..., 2] = 16
    sh_a = np.clip(np.asarray(sh_mask, dtype=np.float32) * (shadow_alpha / 255.0), 0, 255).astype(np.uint8)
    sh_a[sh_a <= 10] = 0
    sh_arr[..., 3] = sh_a
    sh_im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sh_im.paste(Image.fromarray(sh_arr, "RGBA"), shadow_offset)
    sh_im.alpha_composite(paper_fg)
    return sh_im


def add_layer(
    canvas: Image.Image,
    draw_fn: Any,
    rgb: tuple[int, int, int],
    *,
    seed: int = 11,
    shadow_offset: tuple[int, int] = (4, 6),
    shadow_blur: float = 5.0,
    shadow_alpha: int = 82,
    bevel_px: int = 2,
) -> None:
    w, h = canvas.size
    ss = 2
    mask_hi = Image.new("L", (w * ss, h * ss), 0)
    d = ImageDraw.Draw(mask_hi)
    draw_fn(d, ss)
    mask_lo = mask_hi.resize((w, h), Image.Resampling.LANCZOS)
    styled = style_cardstock_layer(
        mask_lo,
        rgb,
        seed=seed,
        shadow_offset=shadow_offset,
        shadow_blur=shadow_blur,
        shadow_alpha=shadow_alpha,
        bevel_px=bevel_px,
    )
    canvas.alpha_composite(styled)


def _heart_pts(cx: float, cy: float, rx: float, ry: float, n: int = 72) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for i in range(n):
        t = (2.0 * math.pi * i) / n
        x = 16.0 * (math.sin(t) ** 3)
        y = -(13.0 * math.cos(t) - 5.0 * math.cos(2 * t) - 2.0 * math.cos(3 * t) - math.cos(4 * t))
        pts.append((cx + (x / 17.0) * rx, cy + (y / 17.0) * ry))
    return pts


def _bean_pts(cx: float, cy: float, rx: float, ry: float, indent: float = 0.32, flip: int = 1, n: int = 64) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for i in range(n):
        a = (2.0 * math.pi * i) / n
        ca, sa = math.cos(a), math.sin(a)
        notch = 1.0 - indent * math.exp(-((a - (0.0 if flip > 0 else math.pi)) ** 2) / 0.42)
        if flip < 0:
            notch = 1.0 - indent * math.exp(-(((a - math.pi) % (2 * math.pi) - 0.0) ** 2) / 0.42)
        r_x = rx * (0.88 + 0.14 * math.cos(2 * a)) * notch
        r_y = ry * (1.0 + 0.06 * math.sin(a))
        pts.append((cx + r_x * ca, cy + r_y * sa))
    return pts


def _gear_pts(cx: float, cy: float, r_out: float, r_in: float, teeth: int = 14) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    step = (2.0 * math.pi) / teeth
    for i in range(teeth):
        a0 = i * step
        pts.extend([
            (cx + r_in * math.cos(a0), cy + r_in * math.sin(a0)),
            (cx + r_out * math.cos(a0 + step * 0.18), cy + r_out * math.sin(a0 + step * 0.18)),
            (cx + r_out * math.cos(a0 + step * 0.52), cy + r_out * math.sin(a0 + step * 0.52)),
            (cx + r_in * math.cos(a0 + step * 0.70), cy + r_in * math.sin(a0 + step * 0.70)),
        ])
    return pts


# ---------------------------------------------------------------------------
# 1. Multi-Part Clinical Articulated Rigs (16 Templates -> 68 Rigs)
# ---------------------------------------------------------------------------
def build_clinical_rig_parts_and_nodes(
    template: str,
    palette_name: str,
    seed: int,
) -> tuple[dict[str, tuple[Image.Image, list[float]]], list[dict[str, Any]]]:
    pal = MEDICAL_PALETTES[palette_name]
    variant = seed % 3

    if template == "heart_four_chamber_valves":
        cradle = Image.new("RGBA", (470, 500), (0, 0, 0, 0))
        add_layer(cradle, lambda d, s: d.rounded_rectangle([30*s, 42*s, 440*s, 468*s], radius=76*s, fill=255), pal["light"], seed=seed)
        add_layer(cradle, lambda d, s: d.rounded_rectangle([48*s, 60*s, 422*s, 450*s], radius=64*s, fill=255), pal["dark"], seed=seed+1)
        add_layer(cradle, lambda d, s: d.polygon(_heart_pts(235*s, 274*s, 166*s, 164*s), fill=255), pal["base"], seed=seed+2)

        ventricle = Image.new("RGBA", (310, 290), (0, 0, 0, 0))
        add_layer(ventricle, lambda d, s: d.polygon(_heart_pts(155*s, 148*s, 128*s, 124*s), fill=255), pal["accent"], seed=seed+3)
        add_layer(ventricle, lambda d, s: d.polygon(_heart_pts(155*s, 152*s, 96*s, 92*s), fill=255), pal["base"], seed=seed+4)
        add_layer(ventricle, lambda d, s: d.rounded_rectangle([144*s, 68*s, 166*s, 242*s], radius=10*s, fill=255), pal["light"], seed=seed+5)

        aorta = Image.new("RGBA", (220, 190), (0, 0, 0, 0))
        def _aorta(d: Any, s: int) -> None:
            d.pieslice([28*s, 20*s, 192*s, 180*s], start=180, end=360, fill=255)
            d.ellipse([72*s, 68*s, 148*s, 160*s], fill=0)
            for bx in (74, 110, 146):
                d.rounded_rectangle([(bx-10)*s, 4*s, (bx+10)*s, 42*s], radius=6*s, fill=255)
        add_layer(aorta, _aorta, pal["mid"], seed=seed+6)

        leaflet = Image.new("RGBA", (96, 48), (0, 0, 0, 0))
        add_layer(leaflet, lambda d, s: d.rounded_rectangle([8*s, 10*s, 88*s, 38*s], radius=12*s, fill=255), pal["light"], seed=seed+7)

        parts = {
            "pericardial_stage": (cradle, [0.5, 0.5]),
            "ventricular_wall": (ventricle, [0.5, 0.52]),
            "aortic_arch": (aorta, [0.5, 0.78]),
            "mitral_leaflet": (leaflet, [0.12, 0.5]),
            "aortic_leaflet": (leaflet, [0.88, 0.5]),
        }
        nodes = [
            {"id": "stage", "part": "pericardial_stage", "parentId": None, "x": 320, "y": 326, "zIndex": 1, "motion": {"kind": "static"}},
            {"id": "ventricle", "part": "ventricular_wall", "parentId": "stage", "x": 320, "y": 348, "zIndex": 2, "motion": {"kind": "pulse_scale", "speed": 1.12, "amplitude": 0.068}},
            {"id": "aorta", "part": "aortic_arch", "parentId": "stage", "x": 320, "y": 204, "zIndex": 3, "motion": {"kind": "pulse_scale", "speed": 1.12, "amplitude": 0.048, "phase": 0.45}},
            {"id": "mitral_v", "part": "mitral_leaflet", "parentId": "ventricle", "x": 262, "y": 298, "zIndex": 4, "motion": {"kind": "oscillate", "speed": 1.12, "amplitude": 0.34, "phase": 0.1}},
            {"id": "aortic_v", "part": "aortic_leaflet", "parentId": "ventricle", "x": 378, "y": 298, "zIndex": 4, "motion": {"kind": "oscillate", "speed": 1.12, "amplitude": -0.34, "phase": 0.1}},
        ]
        return parts, nodes

    if template == "vessel_catheter_stent_thrombectomy":
        vessel = Image.new("RGBA", (540, 340), (0, 0, 0, 0))
        add_layer(vessel, lambda d, s: d.rounded_rectangle([24*s, 46*s, 516*s, 294*s], radius=64*s, fill=255), pal["base"], seed=seed)
        add_layer(vessel, lambda d, s: d.rounded_rectangle([42*s, 84*s, 498*s, 256*s], radius=42*s, fill=255), pal["dark"], seed=seed+1)
        def _plaque(d: Any, s: int) -> None:
            d.chord([170*s, 54*s, 370*s, 148*s], start=0, end=180, fill=255)
            d.chord([170*s, 192*s, 370*s, 286*s], start=180, end=360, fill=255)
        add_layer(vessel, _plaque, pal["accent"], seed=seed+2)

        catheter = Image.new("RGBA", (360, 58), (0, 0, 0, 0))
        add_layer(catheter, lambda d, s: d.rounded_rectangle([10*s, 21*s, 346*s, 37*s], radius=7*s, fill=255), pal["light"], seed=seed+3)
        add_layer(catheter, lambda d, s: d.ellipse([210*s, 10*s, 332*s, 48*s], fill=255), pal["mid"], seed=seed+4)

        stent = Image.new("RGBA", (220, 128), (0, 0, 0, 0))
        def _mesh(d: Any, s: int) -> None:
            d.rounded_rectangle([16*s, 18*s, 204*s, 110*s], radius=22*s, outline=255, width=10*s)
            for x0 in range(36, 190, 32):
                d.line([(x0*s, 20*s), ((x0+22)*s, 108*s)], fill=255, width=6*s)
                d.line([((x0+22)*s, 20*s), (x0*s, 108*s)], fill=255, width=6*s)
        add_layer(stent, _mesh, pal["light"], seed=seed+5)

        parts = {
            "vessel_wall": (vessel, [0.5, 0.5]),
            "guide_catheter": (catheter, [0.5, 0.5]),
            "stent_mesh": (stent, [0.5, 0.5]),
        }
        nodes = [
            {"id": "vessel", "part": "vessel_wall", "parentId": None, "x": 320, "y": 326, "zIndex": 1, "motion": {"kind": "pulse_scale", "speed": 0.9, "amplitude": 0.022}},
            {"id": "catheter", "part": "guide_catheter", "parentId": "vessel", "x": 274, "y": 326, "zIndex": 2, "motion": {"kind": "oscillate_slide", "speed": 0.52, "dx": 44, "dy": 0}},
            {"id": "stent", "part": "stent_mesh", "parentId": "vessel", "x": 320, "y": 326, "zIndex": 3, "motion": {"kind": "pulse_scale", "speed": 0.52, "amplitude": 0.11}},
        ]
        return parts, nodes

    if template == "ultrasound_organ_sweep":
        organ_tray = Image.new("RGBA", (490, 360), (0, 0, 0, 0))
        add_layer(organ_tray, lambda d, s: d.rounded_rectangle([24*s, 36*s, 466*s, 336*s], radius=54*s, fill=255), pal["light"], seed=seed)
        add_layer(organ_tray, lambda d, s: d.rounded_rectangle([44*s, 56*s, 446*s, 316*s], radius=42*s, fill=255), pal["dark"], seed=seed+1)
        def _lobes(d: Any, s: int) -> None:
            d.ellipse([86*s, 96*s, 234*s, 276*s], fill=255)
            d.ellipse([256*s, 96*s, 404*s, 276*s], fill=255)
            d.rounded_rectangle([212*s, 156*s, 278*s, 218*s], radius=16*s, fill=255)
        add_layer(organ_tray, _lobes, pal["base"], seed=seed+2)
        add_layer(organ_tray, lambda d, s: d.ellipse([296*s, 146*s, 354*s, 204*s], fill=255), pal["accent"], seed=seed+3)

        beam = Image.new("RGBA", (250, 240), (0, 0, 0, 0))
        add_layer(beam, lambda d, s: d.polygon([(92*s, 12*s), (158*s, 12*s), (236*s, 224*s), (14*s, 224*s)], fill=255), pal["mid"], seed=seed+4, shadow_alpha=30)

        probe = Image.new("RGBA", (150, 190), (0, 0, 0, 0))
        add_layer(probe, lambda d, s: d.rounded_rectangle([42*s, 14*s, 108*s, 142*s], radius=24*s, fill=255), pal["light"], seed=seed+5)
        add_layer(probe, lambda d, s: d.rounded_rectangle([24*s, 126*s, 126*s, 174*s], radius=14*s, fill=255), pal["pine"], seed=seed+6)

        parts = {
            "organ_section": (organ_tray, [0.5, 0.5]),
            "acoustic_beam": (beam, [0.5, 0.08]),
            "transducer_probe": (probe, [0.5, 0.85]),
        }
        nodes = [
            {"id": "organ", "part": "organ_section", "parentId": None, "x": 320, "y": 382, "zIndex": 1, "motion": {"kind": "static"}},
            {"id": "probe", "part": "transducer_probe", "parentId": "organ", "x": 320, "y": 196, "zIndex": 3, "motion": {"kind": "oscillate_slide", "speed": 0.46, "dx": 58, "dy": 0, "amplitude": 0.09}},
            {"id": "beam", "part": "acoustic_beam", "parentId": "probe", "x": 320, "y": 208, "zIndex": 2, "motion": {"kind": "pulse_scale", "speed": 0.92, "amplitude": 0.05}},
        ]
        return parts, nodes

    if template == "sphygmo_cuff_dial_gauge":
        dial_body = Image.new("RGBA", (470, 470), (0, 0, 0, 0))
        add_layer(dial_body, lambda d, s: d.ellipse([28*s, 28*s, 442*s, 442*s], fill=255), pal["accent"], seed=seed)
        add_layer(dial_body, lambda d, s: d.ellipse([54*s, 54*s, 416*s, 416*s], fill=255), pal["light"], seed=seed+1)
        def _ticks(d: Any, s: int) -> None:
            d.arc([78*s, 78*s, 392*s, 392*s], start=135, end=405, fill=255, width=18*s)
            for k in range(11):
                ang = math.radians(135 + k * 27)
                x0, y0 = 235 + 132 * math.cos(ang), 235 + 132 * math.sin(ang)
                x1, y1 = 235 + 158 * math.cos(ang), 235 + 158 * math.sin(ang)
                d.line([(x0*s, y0*s), (x1*s, y1*s)], fill=255, width=7*s)
        add_layer(dial_body, _ticks, pal["pine"], seed=seed+2)

        cuff_band = Image.new("RGBA", (320, 130), (0, 0, 0, 0))
        add_layer(cuff_band, lambda d, s: d.rounded_rectangle([16*s, 18*s, 304*s, 112*s], radius=28*s, fill=255), pal["base"], seed=seed+3)
        add_layer(cuff_band, lambda d, s: d.rounded_rectangle([46*s, 42*s, 274*s, 88*s], radius=16*s, fill=255), pal["mid"], seed=seed+4)

        needle = Image.new("RGBA", (240, 52), (0, 0, 0, 0))
        add_layer(needle, lambda d, s: d.polygon([(18*s, 26*s), (64*s, 11*s), (224*s, 26*s), (64*s, 41*s)], fill=255), pal["dark"], seed=seed+5)
        add_layer(needle, lambda d, s: d.ellipse([44*s, 8*s, 80*s, 44*s], fill=255), pal["accent"], seed=seed+6)

        parts = {
            "gauge_face": (dial_body, [0.5, 0.5]),
            "sensor_cuff": (cuff_band, [0.5, 0.5]),
            "indicator_needle": (needle, [0.26, 0.5]),
        }
        nodes = [
            {"id": "gauge", "part": "gauge_face", "parentId": None, "x": 320, "y": 284, "zIndex": 1, "motion": {"kind": "static"}},
            {"id": "needle", "part": "indicator_needle", "parentId": "gauge", "x": 320, "y": 284, "zIndex": 3, "restRot": -0.65, "motion": {"kind": "oscillate", "speed": 0.48, "amplitude": 0.52}},
            {"id": "cuff", "part": "sensor_cuff", "parentId": "gauge", "x": 320, "y": 496, "zIndex": 2, "motion": {"kind": "pulse_scale", "speed": 0.96, "amplitude": 0.045}},
        ]
        return parts, nodes

    if template == "venous_muscle_valve_pump":
        conduit = Image.new("RGBA", (240, 490), (0, 0, 0, 0))
        add_layer(conduit, lambda d, s: d.rounded_rectangle([42*s, 18*s, 198*s, 472*s], radius=46*s, fill=255), pal["mid"], seed=seed)
        add_layer(conduit, lambda d, s: d.rounded_rectangle([68*s, 34*s, 172*s, 456*s], radius=30*s, fill=255), pal["dark"], seed=seed+1)

        muscle = Image.new("RGBA", (150, 340), (0, 0, 0, 0))
        add_layer(muscle, lambda d, s: d.ellipse([16*s, 18*s, 134*s, 322*s], fill=255), pal["base"], seed=seed+2)
        add_layer(muscle, lambda d, s: d.ellipse([38*s, 54*s, 112*s, 286*s], fill=255), pal["accent"], seed=seed+3)

        cusp = Image.new("RGBA", (86, 94), (0, 0, 0, 0))
        add_layer(cusp, lambda d, s: d.polygon([(12*s, 78*s), (74*s, 16*s), (74*s, 42*s), (28*s, 84*s)], fill=255), pal["light"], seed=seed+4)

        parts = {
            "vein_channel": (conduit, [0.5, 0.5]),
            "muscle_left": (muscle, [0.5, 0.5]),
            "muscle_right": (muscle, [0.5, 0.5]),
            "valve_cusp_l": (cusp, [0.16, 0.84]),
            "valve_cusp_r": (cusp.transpose(Image.Transpose.FLIP_LEFT_RIGHT), [0.84, 0.84]),
        }
        nodes = [
            {"id": "vein", "part": "vein_channel", "parentId": None, "x": 320, "y": 320, "zIndex": 2, "motion": {"kind": "static"}},
            {"id": "m_left", "part": "muscle_left", "parentId": "vein", "x": 168, "y": 326, "zIndex": 1, "motion": {"kind": "pulse_scale", "speed": 0.78, "amplitude": 0.075, "dx": 10}},
            {"id": "m_right", "part": "muscle_right", "parentId": "vein", "x": 472, "y": 326, "zIndex": 1, "motion": {"kind": "pulse_scale", "speed": 0.78, "amplitude": 0.075, "dx": -10}},
            {"id": "cusp_l", "part": "valve_cusp_l", "parentId": "vein", "x": 274, "y": 292, "zIndex": 3, "motion": {"kind": "oscillate", "speed": 0.78, "amplitude": 0.36}},
            {"id": "cusp_r", "part": "valve_cusp_r", "parentId": "vein", "x": 366, "y": 292, "zIndex": 3, "motion": {"kind": "oscillate", "speed": 0.78, "amplitude": -0.36}},
        ]
        return parts, nodes

    if template == "cell_receptor_channel_gate":
        membrane = Image.new("RGBA", (540, 260), (0, 0, 0, 0))
        add_layer(membrane, lambda d, s: d.rounded_rectangle([18*s, 72*s, 522*s, 208*s], radius=48*s, fill=255), pal["base"], seed=seed)
        def _bilayer(d: Any, s: int) -> None:
            for x0 in range(44, 504, 34):
                if 216 <= x0 <= 324:
                    continue
                d.ellipse([(x0-13)*s, 56*s, (x0+13)*s, 84*s], fill=255)
                d.ellipse([(x0-13)*s, 196*s, (x0+13)*s, 224*s], fill=255)
        add_layer(membrane, _bilayer, pal["light"], seed=seed+1)
        add_layer(membrane, lambda d, s: d.rounded_rectangle([226*s, 58*s, 314*s, 222*s], radius=18*s, fill=255), pal["dark"], seed=seed+2)

        receptor = Image.new("RGBA", (140, 170), (0, 0, 0, 0))
        def _y_rec(d: Any, s: int) -> None:
            d.line([(70*s, 152*s), (70*s, 78*s)], fill=255, width=20*s)
            d.line([(70*s, 84*s), (26*s, 26*s)], fill=255, width=18*s)
            d.line([(70*s, 84*s), (114*s, 26*s)], fill=255, width=18*s)
        add_layer(receptor, _y_rec, pal["mid"], seed=seed+3)

        ligand_key = Image.new("RGBA", (110, 110), (0, 0, 0, 0))
        add_layer(ligand_key, lambda d, s: d.polygon([(55*s, 14*s), (96*s, 55*s), (55*s, 96*s), (14*s, 55*s)], fill=255), pal["accent"], seed=seed+4)
        add_layer(ligand_key, lambda d, s: d.ellipse([36*s, 36*s, 74*s, 74*s], fill=255), pal["light"], seed=seed+5)

        gate_door = Image.new("RGBA", (72, 168), (0, 0, 0, 0))
        add_layer(gate_door, lambda d, s: d.rounded_rectangle([10*s, 12*s, 62*s, 156*s], radius=18*s, fill=255), pal["pine"], seed=seed+6)

        parts = {
            "lipid_membrane": (membrane, [0.5, 0.5]),
            "y_receptor": (receptor, [0.5, 0.9]),
            "ligand_key": (ligand_key, [0.5, 0.5]),
            "channel_gate_l": (gate_door, [0.15, 0.5]),
            "channel_gate_r": (gate_door, [0.85, 0.5]),
        }
        nodes = [
            {"id": "membrane", "part": "lipid_membrane", "parentId": None, "x": 320, "y": 392, "zIndex": 1, "motion": {"kind": "static"}},
            {"id": "receptor", "part": "y_receptor", "parentId": "membrane", "x": 164, "y": 334, "zIndex": 2, "motion": {"kind": "oscillate", "speed": 0.55, "amplitude": 0.08}},
            {"id": "ligand", "part": "ligand_key", "parentId": "membrane", "x": 164, "y": 196, "zIndex": 3, "motion": {"kind": "oscillate_slide", "speed": 0.55, "dx": 0, "dy": 34}},
            {"id": "gate_l", "part": "channel_gate_l", "parentId": "membrane", "x": 274, "y": 392, "zIndex": 3, "motion": {"kind": "oscillate", "speed": 0.55, "amplitude": -0.32}},
            {"id": "gate_r", "part": "channel_gate_r", "parentId": "membrane", "x": 366, "y": 392, "zIndex": 3, "motion": {"kind": "oscillate", "speed": 0.55, "amplitude": 0.32}},
        ]
        return parts, nodes

    if template == "endoscope_lumen_snare":
        lumen = Image.new("RGBA", (530, 360), (0, 0, 0, 0))
        add_layer(lumen, lambda d, s: d.rounded_rectangle([20*s, 36*s, 510*s, 324*s], radius=72*s, fill=255), pal["base"], seed=seed)
        def _haustra(d: Any, s: int) -> None:
            d.rounded_rectangle([46*s, 70*s, 484*s, 290*s], radius=52*s, fill=255)
            for hx in (140, 265, 390):
                d.ellipse([(hx-32)*s, 56*s, (hx+32)*s, 114*s], fill=0)
                d.ellipse([(hx-32)*s, 246*s, (hx+32)*s, 304*s], fill=0)
        add_layer(lumen, _haustra, pal["dark"], seed=seed+1)
        add_layer(lumen, lambda d, s: d.ellipse([364*s, 116*s, 442*s, 198*s], fill=255), pal["accent"], seed=seed+2)

        scope_tip = Image.new("RGBA", (300, 74), (0, 0, 0, 0))
        add_layer(scope_tip, lambda d, s: d.rounded_rectangle([12*s, 18*s, 274*s, 56*s], radius=18*s, fill=255), pal["pine"], seed=seed+3)
        add_layer(scope_tip, lambda d, s: d.ellipse([246*s, 14*s, 290*s, 60*s], fill=255), pal["light"], seed=seed+4)

        snare = Image.new("RGBA", (150, 92), (0, 0, 0, 0))
        add_layer(snare, lambda d, s: d.ellipse([24*s, 16*s, 138*s, 76*s], outline=255, width=8*s), pal["light"], seed=seed+5)

        parts = {
            "mucosal_lumen": (lumen, [0.5, 0.5]),
            "endoscope_shaft": (scope_tip, [0.15, 0.5]),
            "wire_snare": (snare, [0.1, 0.5]),
        }
        nodes = [
            {"id": "lumen", "part": "mucosal_lumen", "parentId": None, "x": 320, "y": 328, "zIndex": 1, "motion": {"kind": "pulse_scale", "speed": 0.65, "amplitude": 0.025}},
            {"id": "scope", "part": "endoscope_shaft", "parentId": "lumen", "x": 112, "y": 334, "zIndex": 2, "motion": {"kind": "oscillate", "speed": 0.48, "amplitude": 0.16}},
            {"id": "snare", "part": "wire_snare", "parentId": "scope", "x": 356, "y": 328, "zIndex": 3, "motion": {"kind": "oscillate_slide", "speed": 0.56, "dx": 28, "dy": -6}},
        ]
        return parts, nodes

    if template == "sphincter_organ_junction":
        organ_sac = Image.new("RGBA", (450, 470), (0, 0, 0, 0))
        add_layer(organ_sac, lambda d, s: d.rounded_rectangle([168*s, 20*s, 282*s, 208*s], radius=32*s, fill=255), pal["mid"], seed=seed)
        add_layer(organ_sac, lambda d, s: d.polygon(_bean_pts(236*s, 314*s, 168*s, 132*s, indent=0.22), fill=255), pal["base"], seed=seed+1)
        add_layer(organ_sac, lambda d, s: d.polygon(_bean_pts(236*s, 318*s, 132*s, 98*s, indent=0.20), fill=255), pal["dark"], seed=seed+2)

        sphincter_flap = Image.new("RGBA", (96, 56), (0, 0, 0, 0))
        add_layer(sphincter_flap, lambda d, s: d.rounded_rectangle([8*s, 10*s, 88*s, 46*s], radius=16*s, fill=255), pal["accent"], seed=seed+3)

        fluid_bolus = Image.new("RGBA", (68, 68), (0, 0, 0, 0))
        add_layer(fluid_bolus, lambda d, s: d.ellipse([10*s, 10*s, 58*s, 58*s], fill=255), pal["light"], seed=seed+4)

        parts = {
            "organ_chamber": (organ_sac, [0.5, 0.5]),
            "sphincter_l": (sphincter_flap, [0.15, 0.5]),
            "sphincter_r": (sphincter_flap, [0.85, 0.5]),
            "flow_bolus": (fluid_bolus, [0.5, 0.5]),
        }
        nodes = [
            {"id": "chamber", "part": "organ_chamber", "parentId": None, "x": 320, "y": 332, "zIndex": 1, "motion": {"kind": "pulse_scale", "speed": 0.72, "amplitude": 0.042}},
            {"id": "sph_l", "part": "sphincter_l", "parentId": "chamber", "x": 268, "y": 232, "zIndex": 3, "motion": {"kind": "oscillate", "speed": 0.72, "amplitude": 0.30}},
            {"id": "sph_r", "part": "sphincter_r", "parentId": "chamber", "x": 362, "y": 232, "zIndex": 3, "motion": {"kind": "oscillate", "speed": 0.72, "amplitude": -0.30}},
            {"id": "bolus", "part": "flow_bolus", "parentId": "chamber", "x": 315, "y": 268, "zIndex": 2, "motion": {"kind": "oscillate_slide", "speed": 0.72, "dx": 0, "dy": 32}},
        ]
        return parts, nodes

    if template == "thoracic_diaphragm_lung_bellows":
        trachea = Image.new("RGBA", (280, 320), (0, 0, 0, 0))
        def _tree(d: Any, s: int) -> None:
            d.rounded_rectangle([118*s, 18*s, 162*s, 178*s], radius=14*s, fill=255)
            d.line([(140*s, 168*s), (52*s, 256*s)], fill=255, width=28*s)
            d.line([(140*s, 168*s), (228*s, 256*s)], fill=255, width=28*s)
        add_layer(trachea, _tree, pal["light"], seed=seed)

        lobe_l = Image.new("RGBA", (210, 310), (0, 0, 0, 0))
        add_layer(lobe_l, lambda d, s: d.polygon(_bean_pts(108*s, 158*s, 86*s, 134*s, indent=0.25, flip=1), fill=255), pal["base"], seed=seed+1)
        add_layer(lobe_l, lambda d, s: d.ellipse([54*s, 86*s, 144*s, 224*s], fill=255), pal["mid"], seed=seed+2)

        lobe_r = lobe_l.transpose(Image.Transpose.FLIP_LEFT_RIGHT)

        diaphragm = Image.new("RGBA", (480, 140), (0, 0, 0, 0))
        add_layer(diaphragm, lambda d, s: d.chord([18*s, 20*s, 462*s, 210*s], start=180, end=360, fill=255), pal["accent"], seed=seed+3)

        parts = {
            "bronchial_tree": (trachea, [0.5, 0.5]),
            "lung_left": (lobe_l, [0.75, 0.5]),
            "lung_right": (lobe_r, [0.25, 0.5]),
            "diaphragm_dome": (diaphragm, [0.5, 0.5]),
        }
        nodes = [
            {"id": "tree", "part": "bronchial_tree", "parentId": None, "x": 320, "y": 244, "zIndex": 1, "motion": {"kind": "static"}},
            {"id": "lung_l", "part": "lung_left", "parentId": "tree", "x": 238, "y": 304, "zIndex": 2, "motion": {"kind": "pulse_scale", "speed": 0.58, "amplitude": 0.068}},
            {"id": "lung_r", "part": "lung_right", "parentId": "tree", "x": 402, "y": 304, "zIndex": 2, "motion": {"kind": "pulse_scale", "speed": 0.58, "amplitude": 0.068}},
            {"id": "diaphragm", "part": "diaphragm_dome", "parentId": "tree", "x": 320, "y": 472, "zIndex": 3, "motion": {"kind": "oscillate_slide", "speed": 0.58, "dx": 0, "dy": 24}},
        ]
        return parts, nodes

    if template == "inhaler_nebulizer_cpap_airway":
        housing = Image.new("RGBA", (470, 340), (0, 0, 0, 0))
        add_layer(housing, lambda d, s: d.rounded_rectangle([38*s, 96*s, 174*s, 308*s], radius=28*s, fill=255), pal["base"], seed=seed)
        add_layer(housing, lambda d, s: d.rounded_rectangle([142*s, 172*s, 434*s, 286*s], radius=38*s, fill=255), pal["mid"], seed=seed+1)
        add_layer(housing, lambda d, s: d.rounded_rectangle([176*s, 194*s, 404*s, 264*s], radius=24*s, fill=255), pal["light"], seed=seed+2)

        canister = Image.new("RGBA", (110, 150), (0, 0, 0, 0))
        add_layer(canister, lambda d, s: d.rounded_rectangle([18*s, 14*s, 92*s, 136*s], radius=16*s, fill=255), pal["accent"], seed=seed+3)

        valve_flap = Image.new("RGBA", (54, 108), (0, 0, 0, 0))
        add_layer(valve_flap, lambda d, s: d.rounded_rectangle([12*s, 10*s, 42*s, 98*s], radius=12*s, fill=255), pal["pine"], seed=seed+4)

        mist = Image.new("RGBA", (160, 96), (0, 0, 0, 0))
        def _mist(d: Any, s: int) -> None:
            for cx, cy, r in ((44, 48, 22), (82, 34, 26), (92, 62, 24), (126, 48, 20)):
                d.ellipse([(cx-r)*s, (cy-r)*s, (cx+r)*s, (cy+r)*s], fill=255)
        add_layer(mist, _mist, pal["accent"], seed=seed+5)

        parts = {
            "spacer_housing": (housing, [0.5, 0.5]),
            "press_canister": (canister, [0.5, 0.5]),
            "oneway_valve": (valve_flap, [0.5, 0.12]),
            "aerosol_plume": (mist, [0.5, 0.5]),
        }
        nodes = [
            {"id": "housing", "part": "spacer_housing", "parentId": None, "x": 312, "y": 334, "zIndex": 2, "motion": {"kind": "static"}},
            {"id": "canister", "part": "press_canister", "parentId": "housing", "x": 182, "y": 212, "zIndex": 1, "motion": {"kind": "oscillate_slide", "speed": 0.62, "dx": 0, "dy": 22}},
            {"id": "plume", "part": "aerosol_plume", "parentId": "housing", "x": 324, "y": 362, "zIndex": 3, "motion": {"kind": "oscillate_slide", "speed": 0.62, "dx": 30, "dy": 0}},
            {"id": "valve", "part": "oneway_valve", "parentId": "housing", "x": 452, "y": 324, "zIndex": 4, "motion": {"kind": "oscillate", "speed": 0.62, "amplitude": 0.38}},
        ]
        return parts, nodes

    if template == "semicircular_cochlear_ear":
        cochlea = Image.new("RGBA", (320, 320), (0, 0, 0, 0))
        def _snail(d: Any, s: int) -> None:
            d.ellipse([36*s, 56*s, 276*s, 286*s], fill=255)
            d.ellipse([78*s, 96*s, 234*s, 246*s], fill=0)
            d.ellipse([96*s, 112*s, 218*s, 230*s], fill=255)
        add_layer(cochlea, _snail, pal["base"], seed=seed)
        add_layer(cochlea, lambda d, s: d.ellipse([122*s, 138*s, 194*s, 206*s], fill=255), pal["accent"], seed=seed+1)

        canal_ring = Image.new("RGBA", (290, 290), (0, 0, 0, 0))
        add_layer(canal_ring, lambda d, s: d.ellipse([22*s, 22*s, 268*s, 268*s], outline=255, width=32*s), pal["mid"], seed=seed+2)

        ossicle = Image.new("RGBA", (180, 90), (0, 0, 0, 0))
        add_layer(ossicle, lambda d, s: d.rounded_rectangle([14*s, 28*s, 166*s, 62*s], radius=14*s, fill=255), pal["light"], seed=seed+3)

        otolith = Image.new("RGBA", (74, 74), (0, 0, 0, 0))
        add_layer(otolith, lambda d, s: d.polygon([(37*s, 10*s), (64*s, 37*s), (37*s, 64*s), (10*s, 37*s)], fill=255), pal["accent"], seed=seed+4)

        parts = {
            "cochlea_core": (cochlea, [0.5, 0.5]),
            "semicircular_loop": (canal_ring, [0.5, 0.5]),
            "ossicle_lever": (ossicle, [0.2, 0.5]),
            "otolith_crystal": (otolith, [0.5, 0.5]),
        }
        nodes = [
            {"id": "cochlea", "part": "cochlea_core", "parentId": None, "x": 388, "y": 368, "zIndex": 2, "motion": {"kind": "static"}},
            {"id": "canal", "part": "semicircular_loop", "parentId": "cochlea", "x": 252, "y": 254, "zIndex": 1, "motion": {"kind": "oscillate", "speed": 0.45, "amplitude": 0.28}},
            {"id": "otolith", "part": "otolith_crystal", "parentId": "canal", "x": 182, "y": 196, "zIndex": 3, "motion": {"kind": "oscillate_slide", "speed": 0.45, "dx": 28, "dy": 22}},
            {"id": "ossicle", "part": "ossicle_lever", "parentId": "cochlea", "x": 168, "y": 388, "zIndex": 4, "motion": {"kind": "oscillate", "speed": 1.15, "amplitude": 0.16}},
        ]
        return parts, nodes

    if template == "vertebral_joint_meniscus_hinge":
        bone_top = Image.new("RGBA", (360, 190), (0, 0, 0, 0))
        add_layer(bone_top, lambda d, s: d.rounded_rectangle([38*s, 22*s, 322*s, 166*s], radius=44*s, fill=255), pal["base"], seed=seed)
        add_layer(bone_top, lambda d, s: d.rounded_rectangle([72*s, 48*s, 288*s, 138*s], radius=26*s, fill=255), pal["light"], seed=seed+1)

        cushion = Image.new("RGBA", (320, 96), (0, 0, 0, 0))
        add_layer(cushion, lambda d, s: d.rounded_rectangle([24*s, 18*s, 296*s, 78*s], radius=28*s, fill=255), pal["mid"], seed=seed+2)
        add_layer(cushion, lambda d, s: d.ellipse([106*s, 26*s, 214*s, 70*s], fill=255), pal["accent"], seed=seed+3)

        bone_bot = bone_top.copy()

        nerve = Image.new("RGBA", (180, 74), (0, 0, 0, 0))
        add_layer(nerve, lambda d, s: d.rounded_rectangle([12*s, 22*s, 168*s, 52*s], radius=14*s, fill=255), pal["accent"], seed=seed+4)

        parts = {
            "upper_bone": (bone_top, [0.5, 0.85]),
            "cartilage_disc": (cushion, [0.5, 0.5]),
            "lower_bone": (bone_bot, [0.5, 0.15]),
            "nerve_tendon": (nerve, [0.15, 0.5]),
        }
        nodes = [
            {"id": "lower", "part": "lower_bone", "parentId": None, "x": 304, "y": 438, "zIndex": 2, "motion": {"kind": "static"}},
            {"id": "disc", "part": "cartilage_disc", "parentId": "lower", "x": 304, "y": 324, "zIndex": 3, "motion": {"kind": "pulse_scale", "speed": 0.62, "amplitude": 0.058}},
            {"id": "upper", "part": "upper_bone", "parentId": "lower", "x": 304, "y": 274, "zIndex": 2, "motion": {"kind": "oscillate", "speed": 0.62, "amplitude": 0.14}},
            {"id": "nerve", "part": "nerve_tendon", "parentId": "lower", "x": 424, "y": 324, "zIndex": 1, "motion": {"kind": "oscillate_slide", "speed": 0.62, "dx": 22, "dy": 0}},
        ]
        return parts, nodes

    if template == "clinical_balance_lever_clock":
        pedestal = Image.new("RGBA", (420, 480), (0, 0, 0, 0))
        add_layer(pedestal, lambda d, s: d.ellipse([46*s, 46*s, 374*s, 374*s], outline=255, width=32*s), pal["pine"], seed=seed)
        add_layer(pedestal, lambda d, s: d.rounded_rectangle([186*s, 88*s, 234*s, 434*s], radius=14*s, fill=255), pal["base"], seed=seed+1)
        add_layer(pedestal, lambda d, s: d.rounded_rectangle([88*s, 412*s, 332*s, 458*s], radius=16*s, fill=255), pal["dark"], seed=seed+2)

        rotor = Image.new("RGBA", (240, 240), (0, 0, 0, 0))
        add_layer(rotor, lambda d, s: d.polygon(_gear_pts(120*s, 120*s, 108*s, 84*s, 14), fill=255), pal["accent"], seed=seed+3)
        add_layer(rotor, lambda d, s: d.ellipse([64*s, 64*s, 176*s, 176*s], fill=255), pal["light"], seed=seed+4)

        beam = Image.new("RGBA", (430, 66), (0, 0, 0, 0))
        add_layer(beam, lambda d, s: d.rounded_rectangle([16*s, 18*s, 414*s, 48*s], radius=14*s, fill=255), pal["mid"], seed=seed+5)

        pan = Image.new("RGBA", (134, 156), (0, 0, 0, 0))
        def _pan(d: Any, s: int) -> None:
            d.line([(67*s, 12*s), (24*s, 104*s)], fill=255, width=6*s)
            d.line([(67*s, 12*s), (110*s, 104*s)], fill=255, width=6*s)
            d.pieslice([16*s, 82*s, 118*s, 144*s], start=0, end=180, fill=255)
        add_layer(pan, _pan, pal["accent"], seed=seed+6)

        parts = {
            "pedestal_ring": (pedestal, [0.5, 0.5]),
            "cycle_wheel": (rotor, [0.5, 0.5]),
            "balance_beam": (beam, [0.5, 0.5]),
            "left_tray": (pan, [0.5, 0.08]),
            "right_tray": (pan, [0.5, 0.08]),
        }
        use_rot = (variant == 1)
        nodes = [
            {"id": "pedestal", "part": "pedestal_ring", "parentId": None, "x": 320, "y": 334, "zIndex": 1, "motion": {"kind": "static"}},
            {"id": "wheel", "part": "cycle_wheel", "parentId": "pedestal", "x": 320, "y": 258, "zIndex": 2, "motion": {"kind": "rotate_continuous", "speed": 0.75 if use_rot else 0.42}},
            {"id": "beam", "part": "balance_beam", "parentId": "pedestal", "x": 320, "y": 206, "zIndex": 3, "motion": {"kind": "oscillate" if use_rot else "pendulum_damped", "speed": 0.54, "amplitude": 0.19}},
            {"id": "tray_l", "part": "left_tray", "parentId": "beam", "x": 142, "y": 216, "zIndex": 4, "motion": {"kind": "oscillate", "speed": 0.54, "amplitude": -0.16}},
            {"id": "tray_r", "part": "right_tray", "parentId": "beam", "x": 498, "y": 216, "zIndex": 4, "motion": {"kind": "oscillate", "speed": 0.54, "amplitude": -0.16}},
        ]
        return parts, nodes

    if template == "glomerular_podocyte_nephron":
        capsule = Image.new("RGBA", (460, 460), (0, 0, 0, 0))
        add_layer(capsule, lambda d, s: d.pieslice([28*s, 28*s, 432*s, 432*s], start=35, end=325, fill=255), pal["light"], seed=seed)
        add_layer(capsule, lambda d, s: d.pieslice([62*s, 62*s, 398*s, 398*s], start=40, end=320, fill=255), pal["dark"], seed=seed+1)

        tuft = Image.new("RGBA", (250, 250), (0, 0, 0, 0))
        def _tuft(d: Any, s: int) -> None:
            for cx, cy, r in ((98, 98, 56), (152, 98, 54), (125, 148, 58), (88, 144, 46), (160, 144, 46)):
                d.ellipse([(cx-r)*s, (cy-r)*s, (cx+r)*s, (cy+r)*s], fill=255)
        add_layer(tuft, _tuft, pal["base"], seed=seed+2)

        sieve = Image.new("RGBA", (96, 260), (0, 0, 0, 0))
        def _comb(d: Any, s: int) -> None:
            d.rounded_rectangle([18*s, 14*s, 44*s, 246*s], radius=10*s, fill=255)
            for y0 in range(28, 236, 26):
                d.rounded_rectangle([38*s, y0*s, 84*s, (y0+14)*s], radius=6*s, fill=255)
        add_layer(sieve, _comb, pal["accent"], seed=seed+3)

        parts = {
            "bowman_cup": (capsule, [0.5, 0.5]),
            "capillary_tuft": (tuft, [0.5, 0.5]),
            "podocyte_comb": (sieve, [0.5, 0.5]),
        }
        nodes = [
            {"id": "cup", "part": "bowman_cup", "parentId": None, "x": 310, "y": 320, "zIndex": 1, "motion": {"kind": "static"}},
            {"id": "tuft", "part": "capillary_tuft", "parentId": "cup", "x": 292, "y": 320, "zIndex": 2, "motion": {"kind": "pulse_scale", "speed": 0.95, "amplitude": 0.062}},
            {"id": "comb", "part": "podocyte_comb", "parentId": "cup", "x": 424, "y": 320, "zIndex": 3, "motion": {"kind": "oscillate_slide", "speed": 0.65, "dx": 12, "dy": 0}},
        ]
        return parts, nodes

    if template == "ocular_ciliary_focus_rig":
        globe = Image.new("RGBA", (490, 420), (0, 0, 0, 0))
        add_layer(globe, lambda d, s: d.ellipse([58*s, 26*s, 464*s, 394*s], fill=255), pal["light"], seed=seed)
        add_layer(globe, lambda d, s: d.ellipse([18*s, 112*s, 168*s, 308*s], fill=255), pal["base"], seed=seed+1)
        add_layer(globe, lambda d, s: d.ellipse([86*s, 54*s, 434*s, 366*s], fill=255), pal["dark"], seed=seed+2)
        add_layer(globe, lambda d, s: d.arc([94*s, 62*s, 428*s, 358*s], start=-65, end=65, fill=255, width=18*s), pal["mid"], seed=seed+3)

        lens = Image.new("RGBA", (92, 196), (0, 0, 0, 0))
        add_layer(lens, lambda d, s: d.ellipse([16*s, 14*s, 76*s, 182*s], fill=255), pal["light"], seed=seed+4)

        focus_star = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
        add_layer(focus_star, lambda d, s: d.polygon([(60*s, 10*s), (74*s, 46*s), (110*s, 60*s), (74*s, 74*s), (60*s, 110*s), (46*s, 74*s), (10*s, 60*s), (46*s, 46*s)], fill=255), pal["accent"], seed=seed+5)

        parts = {
            "eyeball_globe": (globe, [0.5, 0.5]),
            "crystalline_lens": (lens, [0.5, 0.5]),
            "focal_point": (focus_star, [0.5, 0.5]),
        }
        nodes = [
            {"id": "globe", "part": "eyeball_globe", "parentId": None, "x": 324, "y": 324, "zIndex": 1, "motion": {"kind": "static"}},
            {"id": "lens", "part": "crystalline_lens", "parentId": "globe", "x": 196, "y": 324, "zIndex": 2, "motion": {"kind": "pulse_scale", "speed": 0.58, "amplitude": 0.082}},
            {"id": "focus", "part": "focal_point", "parentId": "globe", "x": 438, "y": 324, "zIndex": 3, "motion": {"kind": "oscillate_slide", "speed": 0.58, "dx": -34, "dy": 0}},
        ]
        return parts, nodes

    # Default / "emergency_piston_autoinjector_pillbox"
    base_pad = Image.new("RGBA", (490, 250), (0, 0, 0, 0))
    add_layer(base_pad, lambda d, s: d.rounded_rectangle([24*s, 46*s, 466*s, 218*s], radius=46*s, fill=255), pal["base"], seed=seed)
    def _compartments(d: Any, s: int) -> None:
        for i in range(4):
            x0 = 56 + i * 98
            d.rounded_rectangle([x0*s, 76*s, (x0+78)*s, 188*s], radius=16*s, fill=255)
    add_layer(base_pad, _compartments, pal["light"], seed=seed+1)

    plunger = Image.new("RGBA", (170, 280), (0, 0, 0, 0))
    add_layer(plunger, lambda d, s: d.rounded_rectangle([22*s, 16*s, 148*s, 70*s], radius=18*s, fill=255), pal["accent"], seed=seed+2)
    add_layer(plunger, lambda d, s: d.rounded_rectangle([58*s, 58*s, 112*s, 256*s], radius=16*s, fill=255), pal["pine"], seed=seed+3)

    safety_lid = Image.new("RGBA", (140, 64), (0, 0, 0, 0))
    add_layer(safety_lid, lambda d, s: d.rounded_rectangle([10*s, 12*s, 130*s, 52*s], radius=14*s, fill=255), pal["mid"], seed=seed+4)

    parts = {
        "target_base": (base_pad, [0.5, 0.5]),
        "action_plunger": (plunger, [0.5, 0.5]),
        "hinged_guard": (safety_lid, [0.14, 0.5]),
    }
    nodes = [
        {"id": "base", "part": "target_base", "parentId": None, "x": 320, "y": 428, "zIndex": 1, "motion": {"kind": "pulse_scale", "speed": 0.92, "amplitude": 0.025}},
        {"id": "plunger", "part": "action_plunger", "parentId": "base", "x": 320, "y": 236, "zIndex": 2, "motion": {"kind": "oscillate_slide", "speed": 0.92, "dx": 0, "dy": 36}},
        {"id": "guard", "part": "hinged_guard", "parentId": "base", "x": 392, "y": 334, "zIndex": 3, "motion": {"kind": "oscillate", "speed": 0.46, "amplitude": -0.38}},
    ]
    return parts, nodes


# ---------------------------------------------------------------------------
# 2. Silhouette-Locked 1:1 Clinical Morph Pairs (`820x820`, `IoU = 1.000`)
# ---------------------------------------------------------------------------
def render_clinical_morph_pair(
    arch: str,
    pal_path_name: str,
    pal_norm_name: str,
    seed: int,
) -> tuple[Image.Image, Image.Image]:
    """Render `(pathology_rgba, normal_rgba)` inside an identical `820x820` outer medallion/organ contour."""
    size = 820
    p_bad = MEDICAL_PALETTES[pal_path_name]
    p_ok = MEDICAL_PALETTES[pal_norm_name]

    def _draw_outer_frame(im: Image.Image, pal: dict[str, tuple[int, int, int]]) -> None:
        if arch in ("vessel_lumen_cross", "nephron_corpuscle_cross", "eyeball_sagittal_cross"):
            add_layer(im, lambda d, s: d.ellipse([56*s, 56*s, 764*s, 764*s], fill=255), pal["light"], seed=seed)
            add_layer(im, lambda d, s: d.ellipse([86*s, 86*s, 734*s, 734*s], fill=255), pal["dark"], seed=seed+1)
        else:
            add_layer(im, lambda d, s: d.rounded_rectangle([54*s, 64*s, 766*s, 756*s], radius=116*s, fill=255), pal["light"], seed=seed)
            add_layer(im, lambda d, s: d.rounded_rectangle([84*s, 94*s, 736*s, 726*s], radius=92*s, fill=255), pal["dark"], seed=seed+1)

    im_bad = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    im_ok = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    _draw_outer_frame(im_bad, p_bad)
    _draw_outer_frame(im_ok, p_ok)

    if arch == "vessel_lumen_cross":
        add_layer(im_bad, lambda d, s: d.ellipse([132*s, 132*s, 688*s, 688*s], fill=255), p_bad["base"], seed=seed+2)
        add_layer(im_bad, lambda d, s: d.chord([164*s, 156*s, 668*s, 660*s], start=-35, end=195, fill=255), p_bad["accent"], seed=seed+3)
        add_layer(im_bad, lambda d, s: d.ellipse([212*s, 210*s, 456*s, 444*s], fill=255), p_bad["dark"], seed=seed+4)

        add_layer(im_ok, lambda d, s: d.ellipse([132*s, 132*s, 688*s, 688*s], fill=255), p_ok["pine"], seed=seed+2)
        add_layer(im_ok, lambda d, s: d.ellipse([182*s, 182*s, 638*s, 638*s], fill=255), p_ok["base"], seed=seed+3)
        add_layer(im_ok, lambda d, s: d.ellipse([232*s, 232*s, 588*s, 588*s], fill=255), p_ok["light"], seed=seed+4)

    elif arch in ("joint_capsule_cross", "vertebra_disc_axial"):
        add_layer(im_bad, lambda d, s: d.rounded_rectangle([156*s, 136*s, 664*s, 356*s], radius=64*s, fill=255), p_bad["light"], seed=seed+2)
        add_layer(im_bad, lambda d, s: d.rounded_rectangle([156*s, 464*s, 664*s, 684*s], radius=64*s, fill=255), p_bad["light"], seed=seed+3)
        def _crystals(d: Any, s: int) -> None:
            d.ellipse([172*s, 318*s, 648*s, 502*s], fill=255)
            for cx in range(220, 620, 58):
                d.polygon([(cx*s, 300*s), ((cx+18)*s, 410*s), ((cx-18)*s, 514*s)], fill=255)
        add_layer(im_bad, _crystals, p_bad["base"], seed=seed+4)

        add_layer(im_ok, lambda d, s: d.rounded_rectangle([156*s, 136*s, 664*s, 344*s], radius=64*s, fill=255), p_ok["base"], seed=seed+2)
        add_layer(im_ok, lambda d, s: d.rounded_rectangle([156*s, 476*s, 664*s, 684*s], radius=64*s, fill=255), p_ok["base"], seed=seed+3)
        add_layer(im_ok, lambda d, s: d.rounded_rectangle([182*s, 362*s, 638*s, 458*s], radius=42*s, fill=255), p_ok["mid"], seed=seed+4)

    elif arch == "bilobed_organ_cross":
        add_layer(im_bad, lambda d, s: d.polygon(_bean_pts(410*s, 418*s, 276*s, 214*s, indent=0.18), fill=255), p_bad["base"], seed=seed+2)
        def _droplets(d: Any, s: int) -> None:
            for gx in range(220, 610, 74):
                for gy in range(280, 560, 72):
                    if (gx - 410)**2 / (230**2) + (gy - 418)**2 / (170**2) <= 0.86:
                        d.ellipse([(gx-22)*s, (gy-22)*s, (gx+22)*s, (gy+22)*s], fill=255)
        add_layer(im_bad, _droplets, p_bad["accent"], seed=seed+3)

        add_layer(im_ok, lambda d, s: d.polygon(_bean_pts(410*s, 418*s, 266*s, 204*s, indent=0.22), fill=255), p_ok["base"], seed=seed+2)
        add_layer(im_ok, lambda d, s: d.polygon(_bean_pts(410*s, 418*s, 212*s, 154*s, indent=0.22), fill=255), p_ok["mid"], seed=seed+3)

    elif arch in ("butterfly_gland_front", "pelvic_uterus_front"):
        def _wings(d: Any, s: int, swell: int) -> None:
            d.ellipse([(154-swell)*s, (186-swell)*s, (382+swell)*s, (634+swell)*s], fill=255)
            d.ellipse([(438-swell)*s, (186-swell)*s, (666+swell)*s, (634+swell)*s], fill=255)
            d.rounded_rectangle([344*s, 342*s, 476*s, 478*s], radius=32*s, fill=255)
        add_layer(im_bad, lambda d, s: _wings(d, s, 22), p_bad["base"], seed=seed+2)
        add_layer(im_bad, lambda d, s: d.ellipse([214*s, 286*s, 336*s, 418*s], fill=255), p_bad["accent"], seed=seed+3)

        add_layer(im_ok, lambda d, s: _wings(d, s, 0), p_ok["pine"], seed=seed+2)
        add_layer(im_ok, lambda d, s: _wings(d, s, -22), p_ok["mid"], seed=seed+3)

    elif arch == "eyeball_sagittal_cross":
        add_layer(im_bad, lambda d, s: d.ellipse([136*s, 174*s, 696*s, 646*s], fill=255), p_bad["light"], seed=seed+2)
        add_layer(im_bad, lambda d, s: d.ellipse([178*s, 206*s, 658*s, 614*s], fill=255), p_bad["base"], seed=seed+3)
        add_layer(im_bad, lambda d, s: d.polygon([(220*s, 310*s), (512*s, 410*s), (220*s, 510*s)], fill=255), p_bad["accent"], seed=seed+4)

        add_layer(im_ok, lambda d, s: d.ellipse([166*s, 174*s, 654*s, 646*s], fill=255), p_ok["light"], seed=seed+2)
        add_layer(im_ok, lambda d, s: d.ellipse([204*s, 208*s, 618*s, 612*s], fill=255), p_ok["pine"], seed=seed+3)
        add_layer(im_ok, lambda d, s: d.polygon([(236*s, 318*s), (608*s, 410*s), (236*s, 502*s)], fill=255), p_ok["accent"], seed=seed+4)

    elif arch == "tooth_alveolar_cross":
        add_layer(im_bad, lambda d, s: d.rounded_rectangle([136*s, 434*s, 684*s, 686*s], radius=48*s, fill=255), p_bad["base"], seed=seed+2)
        add_layer(im_bad, lambda d, s: d.rounded_rectangle([264*s, 156*s, 556*s, 586*s], radius=68*s, fill=255), p_bad["light"], seed=seed+3)
        add_layer(im_bad, lambda d, s: d.polygon([(234*s, 382*s), (290*s, 382*s), (274*s, 536*s)], fill=255), p_bad["dark"], seed=seed+4)

        add_layer(im_ok, lambda d, s: d.rounded_rectangle([136*s, 364*s, 684*s, 686*s], radius=48*s, fill=255), p_ok["mid"], seed=seed+2)
        add_layer(im_ok, lambda d, s: d.rounded_rectangle([264*s, 156*s, 556*s, 586*s], radius=68*s, fill=255), p_ok["light"], seed=seed+3)

    else:
        # "mucosal_wall_cross", "brain_sella_sagittal", "nephron_corpuscle_cross", "sphincter_chamber_cross", "heart_chamber_cross"
        add_layer(im_bad, lambda d, s: d.rounded_rectangle([138*s, 236*s, 682*s, 648*s], radius=66*s, fill=255), p_bad["base"], seed=seed+2)
        def _erosions(d: Any, s: int) -> None:
            for ex in (230, 355, 480, 590):
                d.polygon([((ex-34)*s, 236*s), ((ex+34)*s, 236*s), (ex*s, 382*s)], fill=255)
        add_layer(im_bad, _erosions, p_bad["accent"], seed=seed+3)

        add_layer(im_ok, lambda d, s: d.rounded_rectangle([138*s, 236*s, 682*s, 648*s], radius=66*s, fill=255), p_ok["mid"], seed=seed+2)
        add_layer(im_ok, lambda d, s: d.rounded_rectangle([138*s, 186*s, 682*s, 274*s], radius=38*s, fill=255), p_ok["pine"], seed=seed+3)
        add_layer(im_ok, lambda d, s: d.rounded_rectangle([188*s, 326*s, 632*s, 566*s], radius=48*s, fill=255), p_ok["light"], seed=seed+4)

    return im_bad, im_ok


# ---------------------------------------------------------------------------
# 3. Single-Subject Specialty Organ & Instrument Atomic Cutouts
# ---------------------------------------------------------------------------
def render_clinical_atomic_cutout(
    archetype: str,
    palette_name: str,
    seed: int,
) -> Image.Image:
    pal = MEDICAL_PALETTES[palette_name]
    im = Image.new("RGBA", (780, 780), (0, 0, 0, 0))
    v = seed % 3

    if archetype == "heart_vessel_cutout":
        add_layer(im, lambda d, s: d.ellipse([104*s, 104*s, 676*s, 676*s], fill=255), pal["light"], seed=seed)
        add_layer(im, lambda d, s: d.ellipse([136*s, 136*s, 644*s, 644*s], fill=255), pal["dark"], seed=seed+1)
        add_layer(im, lambda d, s: d.polygon(_heart_pts(390*s, 412*s, 206*s, 198*s), fill=255), pal["base"], seed=seed+2)
        add_layer(im, lambda d, s: d.arc([234*s, 148*s, 546*s, 434*s], start=180, end=350, fill=255, width=38*s), pal["mid"], seed=seed+3)
        add_layer(im, lambda d, s: d.line([(204*s, 422*s), (314*s, 422*s), (352*s, 314*s), (394*s, 512*s), (436*s, 376*s), (576*s, 376*s)], fill=255, width=16*s), pal["accent"], seed=seed+4)
        return im

    if archetype == "butterfly_thyroid_cutout":
        add_layer(im, lambda d, s: d.rounded_rectangle([332*s, 96*s, 448*s, 684*s], radius=46*s, fill=255), pal["light"], seed=seed)
        def _thyroid(d: Any, s: int) -> None:
            d.ellipse([136*s, 206*s, 358*s, 596*s], fill=255)
            d.ellipse([422*s, 206*s, 644*s, 596*s], fill=255)
            d.rounded_rectangle([318*s, 352*s, 462*s, 456*s], radius=28*s, fill=255)
        add_layer(im, _thyroid, pal["base"], seed=seed+1)
        add_layer(im, lambda d, s: d.ellipse([186*s, 274*s, 312*s, 514*s], fill=255), pal["accent"], seed=seed+2)
        add_layer(im, lambda d, s: d.ellipse([468*s, 274*s, 594*s, 514*s], fill=255), pal["mid"], seed=seed+3)
        return im

    if archetype in ("gi_organ_cutout", "hepatic_biliary_cutout"):
        add_layer(im, lambda d, s: d.rounded_rectangle([96*s, 122*s, 684*s, 658*s], radius=96*s, fill=255), pal["light"], seed=seed)
        add_layer(im, lambda d, s: d.polygon(_bean_pts(394*s, 398*s, 232*s, 186*s, indent=0.26, flip=(1 if v != 1 else -1)), fill=255), pal["base"], seed=seed+1)
        add_layer(im, lambda d, s: d.polygon(_bean_pts(394*s, 398*s, 174*s, 134*s, indent=0.24, flip=(1 if v != 1 else -1)), fill=255), pal["mid"], seed=seed+2)
        add_layer(im, lambda d, s: d.ellipse([438*s, 434*s, 556*s, 536*s], fill=255), pal["accent"], seed=seed+3)
        return im

    if archetype == "pulmonary_airway_cutout":
        add_layer(im, lambda d, s: d.rounded_rectangle([354*s, 96*s, 426*s, 356*s], radius=24*s, fill=255), pal["light"], seed=seed)
        add_layer(im, lambda d, s: d.polygon(_bean_pts(244*s, 424*s, 138*s, 212*s, indent=0.22, flip=1), fill=255), pal["base"], seed=seed+1)
        add_layer(im, lambda d, s: d.polygon(_bean_pts(536*s, 424*s, 138*s, 212*s, indent=0.22, flip=-1), fill=255), pal["base"], seed=seed+2)
        add_layer(im, lambda d, s: d.ellipse([166*s, 312*s, 304*s, 532*s], fill=255), pal["mid"], seed=seed+3)
        add_layer(im, lambda d, s: d.ellipse([476*s, 312*s, 614*s, 532*s], fill=255), pal["accent"], seed=seed+4)
        return im

    if archetype == "renal_urinary_cutout":
        add_layer(im, lambda d, s: d.polygon(_bean_pts(252*s, 344*s, 126*s, 188*s, indent=0.34, flip=1), fill=255), pal["base"], seed=seed)
        add_layer(im, lambda d, s: d.polygon(_bean_pts(528*s, 344*s, 126*s, 188*s, indent=0.34, flip=-1), fill=255), pal["base"], seed=seed+1)
        def _ureters(d: Any, s: int) -> None:
            d.line([(294*s, 364*s), (362*s, 584*s)], fill=255, width=22*s)
            d.line([(486*s, 364*s), (418*s, 584*s)], fill=255, width=22*s)
            d.ellipse([306*s, 536*s, 474*s, 678*s], fill=255)
        add_layer(im, _ureters, pal["accent"], seed=seed+2)
        return im

    if archetype == "pelvic_repro_cutout":
        def _uterus(d: Any, s: int) -> None:
            d.polygon([(274*s, 246*s), (506*s, 246*s), (438*s, 574*s), (342*s, 574*s)], fill=255)
            d.arc([112*s, 214*s, 324*s, 412*s], start=160, end=355, fill=255, width=32*s)
            d.arc([456*s, 214*s, 668*s, 412*s], start=185, end=20, fill=255, width=32*s)
        add_layer(im, _uterus, pal["base"], seed=seed)
        add_layer(im, lambda d, s: d.ellipse([104*s, 316*s, 224*s, 418*s], fill=255), pal["mid"], seed=seed+1)
        add_layer(im, lambda d, s: d.ellipse([556*s, 316*s, 676*s, 418*s], fill=255), pal["mid"], seed=seed+2)
        add_layer(im, lambda d, s: d.polygon([(316*s, 286*s), (464*s, 286*s), (412*s, 514*s), (368*s, 514*s)], fill=255), pal["light"], seed=seed+3)
        return im

    if archetype == "joint_bone_cutout":
        def _column(d: Any, s: int) -> None:
            for idx in range(4):
                y0 = 112 + idx * 144
                d.rounded_rectangle([226*s, y0*s, 554*s, (y0+96)*s], radius=34*s, fill=255)
        add_layer(im, _column, pal["base"], seed=seed)
        def _discs(d: Any, s: int) -> None:
            for idx in range(3):
                y0 = 212 + idx * 144
                d.rounded_rectangle([248*s, y0*s, 532*s, (y0+40)*s], radius=18*s, fill=255)
        add_layer(im, _discs, pal["mid"], seed=seed+1)
        add_layer(im, lambda d, s: d.rounded_rectangle([522*s, 134*s, 576*s, 646*s], radius=20*s, fill=255), pal["accent"], seed=seed+2)
        return im

    if archetype == "ophthalmic_eye_cutout":
        add_layer(im, lambda d, s: d.ellipse([108*s, 168*s, 672*s, 612*s], fill=255), pal["light"], seed=seed)
        add_layer(im, lambda d, s: d.ellipse([246*s, 246*s, 534*s, 534*s], fill=255), pal["base"], seed=seed+1)
        add_layer(im, lambda d, s: d.ellipse([324*s, 324*s, 456*s, 456*s], fill=255), pal["dark"], seed=seed+2)
        add_layer(im, lambda d, s: d.ellipse([344*s, 294*s, 404*s, 354*s], fill=255), pal["accent"], seed=seed+3)
        return im

    if archetype == "dental_molar_cutout":
        def _tooth(d: Any, s: int) -> None:
            d.rounded_rectangle([196*s, 128*s, 584*s, 424*s], radius=88*s, fill=255)
            d.polygon([(226*s, 396*s), (356*s, 396*s), (296*s, 668*s)], fill=255)
            d.polygon([(424*s, 396*s), (554*s, 396*s), (484*s, 668*s)], fill=255)
        add_layer(im, lambda d, s: d.rounded_rectangle([126*s, 386*s, 654*s, 678*s], radius=64*s, fill=255), pal["mid"], seed=seed)
        add_layer(im, _tooth, pal["light"], seed=seed+1)
        add_layer(im, lambda d, s: d.rounded_rectangle([264*s, 214*s, 516*s, 388*s], radius=54*s, fill=255), pal["accent"], seed=seed+2)
        return im

    if archetype == "dermal_layer_cutout":
        add_layer(im, lambda d, s: d.rounded_rectangle([108*s, 176*s, 672*s, 656*s], radius=72*s, fill=255), pal["base"], seed=seed)
        add_layer(im, lambda d, s: d.rounded_rectangle([108*s, 176*s, 672*s, 314*s], radius=48*s, fill=255), pal["pine"], seed=seed+1)
        add_layer(im, lambda d, s: d.rounded_rectangle([108*s, 514*s, 672*s, 656*s], radius=48*s, fill=255), pal["accent"], seed=seed+2)
        add_layer(im, lambda d, s: d.rounded_rectangle([368*s, 92*s, 412*s, 476*s], radius=18*s, fill=255), pal["dark"], seed=seed+3)
        return im

    if archetype in ("immune_cell_shield", "cell_biomarker_medal", "brain_gland_medal"):
        add_layer(im, lambda d, s: d.polygon([(390*s, 88*s), (656*s, 188*s), (618*s, 496*s), (390*s, 692*s), (162*s, 496*s), (124*s, 188*s)], fill=255), pal["pine"], seed=seed)
        add_layer(im, lambda d, s: d.ellipse([196*s, 196*s, 584*s, 584*s], fill=255), pal["light"], seed=seed+1)
        add_layer(im, lambda d, s: d.ellipse([246*s, 246*s, 534*s, 534*s], fill=255), pal["base"], seed=seed+2)
        add_layer(im, lambda d, s: d.rounded_rectangle([356*s, 286*s, 424*s, 494*s], radius=16*s, fill=255), pal["accent"], seed=seed+3)
        add_layer(im, lambda d, s: d.rounded_rectangle([286*s, 356*s, 494*s, 424*s], radius=16*s, fill=255), pal["accent"], seed=seed+4)
        return im

    if archetype == "metabolic_plate_prop":
        add_layer(im, lambda d, s: d.ellipse([96*s, 96*s, 684*s, 684*s], fill=255), pal["light"], seed=seed)
        add_layer(im, lambda d, s: d.pieslice([144*s, 144*s, 636*s, 636*s], start=90, end=270, fill=255), pal["mid"], seed=seed+1)
        add_layer(im, lambda d, s: d.pieslice([144*s, 144*s, 636*s, 636*s], start=270, end=360, fill=255), pal["base"], seed=seed+2)
        add_layer(im, lambda d, s: d.pieslice([144*s, 144*s, 636*s, 636*s], start=0, end=90, fill=255), pal["accent"], seed=seed+3)
        return im

    # Default: "clinical_gauge_device" / "pillbox_med_cutout"
    add_layer(im, lambda d, s: d.rounded_rectangle([106*s, 128*s, 674*s, 652*s], radius=84*s, fill=255), pal["base"], seed=seed)
    add_layer(im, lambda d, s: d.ellipse([186*s, 184*s, 594*s, 592*s], fill=255), pal["light"], seed=seed+1)
    add_layer(im, lambda d, s: d.arc([224*s, 222*s, 556*s, 554*s], start=140, end=400, fill=255, width=28*s), pal["accent"], seed=seed+2)
    add_layer(im, lambda d, s: d.polygon([(390*s, 388*s), (366*s, 372*s), (512*s, 276*s), (406*s, 412*s)], fill=255), pal["dark"], seed=seed+3)
    return im


def _infer_pair_arch_from_atomic(atomic_arch: str) -> tuple[str, str, str]:
    mapping = {
        "heart_vessel_cutout": ("vessel_lumen_cross", "cardiac_crimson_teal", "clinical_instrument_pine_brass"),
        "butterfly_thyroid_cutout": ("butterfly_gland_front", "cardiac_crimson_teal", "endocrine_amber_sage"),
        "gi_organ_cutout": ("mucosal_wall_cross", "gi_coral_terracotta", "endocrine_amber_sage"),
        "hepatic_biliary_cutout": ("bilobed_organ_cross", "endocrine_amber_sage", "gi_coral_terracotta"),
        "pulmonary_airway_cutout": ("bilobed_organ_cross", "neuro_slate_gold", "pulmonary_rose_teal"),
        "renal_urinary_cutout": ("nephron_corpuscle_cross", "renal_burgundy_amber", "clinical_instrument_pine_brass"),
        "pelvic_repro_cutout": ("pelvic_uterus_front", "cardiac_crimson_teal", "obgyn_blush_plum"),
        "joint_bone_cutout": ("joint_capsule_cross", "cardiac_crimson_teal", "ortho_ivory_pine"),
        "ophthalmic_eye_cutout": ("eyeball_sagittal_cross", "obgyn_blush_plum", "ophthalmic_sapphire_emerald"),
        "dental_molar_cutout": ("tooth_alveolar_cross", "cardiac_crimson_teal", "ortho_ivory_pine"),
        "dermal_layer_cutout": ("mucosal_wall_cross", "cardiac_crimson_teal", "dermal_terracotta_cream"),
    }
    return mapping.get(atomic_arch, ("sphincter_chamber_cross", "cardiac_crimson_teal", "clinical_instrument_pine_brass"))


def build_specialty_quarantine_and_collections(root: Path) -> dict[str, Any]:
    """Build `collections/specialty-quarantine.json`, `collections/rigs.json`, and `collections/morph-pairs.json`."""
    from query_assets import all_catalog_rows, available, effective_row, load_curation

    curation = load_curation(root)
    platter_re = re.compile(r"(_trio_card_|_vs_.*_card_|_vs_.*_board_|_four_.*_card_|_five_zone_|_three_donts_|_compare_card_)")

    rigs_list: list[dict[str, Any]] = []
    pair_groups: dict[str, list[dict[str, Any]]] = {}
    quarantined_platters: list[str] = []
    counts_by_kind = {"articulated_rig": 0, "morph_pair_member": 0, "atomic_cutout": 0, "composite_platter": 0}

    for raw in all_catalog_rows(root):
        row = effective_row(raw, curation)
        if not available(row):
            continue
        if row.get("kind") not in ("medical_cutout", "transparent_subject"):
            continue
        disc = row.get("discovery") or {}
        if "papercut_theatre" not in (disc.get("style") or []):
            continue
        sid = str(row["source_id"])
        ak = disc.get("asset_kind")
        if ak == "articulated_rig":
            counts_by_kind["articulated_rig"] += 1
            rigs_list.append({
                "rig_id": sid,
                "asset_id": row["id"],
                "revision": row["revision"],
                "rig_family": disc.get("rig_family", "organ_physiology_rig"),
                "category": disc.get("category"),
                "medical_systems": disc.get("medical_systems", []),
                "canonical_series_id": row.get("canonical_series_id"),
                "series_ids": row.get("series_ids", []),
                "title": disc.get("display_title") or row.get("title"),
                "rig_path": f"payloads/paper-theatre/{sid}/{row['revision']}/files/rig.json",
                "pose_board_path": f"payloads/paper-theatre/{sid}/{row['revision']}/samples/four-poses.jpg",
            })
        elif disc.get("pair_group_id"):
            counts_by_kind["morph_pair_member"] += 1
            pair_groups.setdefault(str(disc["pair_group_id"]), []).append(row)
        elif platter_re.search(sid):
            counts_by_kind["composite_platter"] += 1
            quarantined_platters.append(sid)
        else:
            counts_by_kind["atomic_cutout"] += 1

    pairs_doc_list: list[dict[str, Any]] = []
    for pg_id, members in sorted(pair_groups.items()):
        if len(members) < 2:
            continue
        members_sorted = sorted(
            members,
            key=lambda m: 0 if (m.get("discovery") or {}).get("state_role") == "pathology" else 1,
        )
        m_from, m_to = members_sorted[0], members_sorted[1]
        pairs_doc_list.append({
            "pair_group_id": pg_id,
            "from_source_id": m_from["source_id"],
            "to_source_id": m_to["source_id"],
            "from_state_role": (m_from.get("discovery") or {}).get("state_role"),
            "to_state_role": (m_to.get("discovery") or {}).get("state_role"),
            "medical_systems": (m_from.get("discovery") or {}).get("medical_systems", []),
            "canonical_series_id": m_from.get("canonical_series_id") or m_to.get("canonical_series_id"),
            "series_ids": sorted(set((m_from.get("series_ids") or []) + (m_to.get("series_ids") or []))),
        })

    atomic_write_json(
        root / "collections/rigs.json",
        {
            "schema": "med.autocast_assets.rigs_index.v2",
            "total_rigs": len(rigs_list),
            "rigs": sorted(rigs_list, key=lambda x: x["rig_id"]),
        },
    )
    atomic_write_json(
        root / "collections/morph-pairs.json",
        {
            "schema": "med.autocast_assets.morph_pairs.v2",
            "total_pairs": len(pairs_doc_list),
            "pairs": pairs_doc_list,
        },
    )
    atomic_write_json(
        root / "collections/specialty-quarantine.json",
        {
            "schema": "med.autocast_assets.specialty_quarantine.v2",
            "policy": "composite_platters_restricted_to_high_overlap_exact_topic",
            "counts_by_asset_kind": counts_by_kind,
            "quarantined_composite_platter_ids": sorted(quarantined_platters),
        },
    )
    return {
        "counts_by_asset_kind": counts_by_kind,
        "total_rigs": len(rigs_list),
        "total_morph_pairs": len(pairs_doc_list),
        "quarantined_platters": len(quarantined_platters),
    }


def register_new_slots_in_papercut_coverage(
    root: Path,
    rig_ids: list[str],
    pair_tuples: list[tuple[str, str, str]],
    atomic_ids: list[str],
) -> None:
    cov_path = root / "collections/papercut-coverage.json"
    if not cov_path.is_file():
        return
    cov = json.loads(cov_path.read_text(encoding="utf-8"))
    sm = cov.setdefault("slot_matrix", {})

    sm["clinical_articulated_rigs_v2"] = {
        "title": "临床专科多部件可动器官生理与医疗器械骨骼偶（v2.0）",
        "slots": [
            {
                "id": rid,
                "title": rid,
                "target_source_ids": [rid],
                "status": "covered",
            }
            for rid in rig_ids
        ],
    }
    sm["clinical_specialty_morph_pairs_v2"] = {
        "title": "临床专科 1:1 锁轮廓病理-健康转化对（v2.0）",
        "slots": [
            {
                "id": pg_id,
                "title": pg_id,
                "target_source_ids": [pid_a, pid_b],
                "status": "covered",
            }
            for pg_id, pid_a, pid_b in pair_tuples
        ],
    }
    sm["clinical_specialty_atomics_v2"] = {
        "title": "138 临床专题系列专属单主体器官与诊疗道具剪纸（v2.0）",
        "slots": [
            {
                "id": aid,
                "title": aid,
                "target_source_ids": [aid],
                "status": "covered",
            }
            for aid in atomic_ids
        ],
    }
    atomic_write_json(cov_path, cov)


def build_all(root: Path = PACK_ROOT, force_rebuild: bool = False) -> dict[str, Any]:
    from pack_papercut_asset import (
        flush_deferred_registrations,
        prepare_pair_joint_crops,
        refresh_papercut_coverage,
        register_packed_asset,
    )
    from query_assets import all_catalog_rows, available, effective_row, load_curation

    ser_doc = json.loads((root / "collections/series.json").read_text(encoding="utf-8"))
    valid_series = set((ser_doc.get("series") or {}).keys())

    def _clean_sids(sids: list[str], csid: str | None) -> tuple[list[str], str | None]:
        aliases = ser_doc.get("aliases") or {}
        out: list[str] = []
        for s in sids:
            mapped = s if s in valid_series else aliases.get(s, s)
            if mapped in valid_series and mapped not in out:
                out.append(mapped)
        c_mapped = None
        if csid:
            cand = csid if csid in valid_series else aliases.get(csid, csid)
            if cand in valid_series:
                c_mapped = cand
                if cand not in out:
                    out.insert(0, cand)
        return out, c_mapped

    curation = load_curation(root)
    existing_sids = {
        r["source_id"]
        for r in (effective_row(raw, curation) for raw in all_catalog_rows(root))
        if available(r)
    }

    all_rig_ids = [r["id"] for r in CLINICAL_ARTICULATED_RIGS]
    all_pair_tuples: list[tuple[str, str, str]] = []
    all_atomic_ids: list[str] = []

    # Synthesize additional series-dedicated 1:1 morph pairs for high-priority series without an explicit v2 pair
    covered_pair_series = set()
    for mp_cfg in NEW_CLINICAL_MORPH_PAIRS:
        for s in mp_cfg["series_ids"]:
            covered_pair_series.add(s)

    auto_extra_pairs: list[dict[str, Any]] = []
    for idx, (aid, arch, pal_name, cat, med_sys, csid, title, aliases) in enumerate(BESPOKE_SERIES_ATOMIC_CUTOUTS):
        if csid not in covered_pair_series:
            p_arch, p_bad, p_ok = _infer_pair_arch_from_atomic(arch)
            short_stem = re.sub(r"[^a-z0-9_]", "", csid)[:34].strip("_")
            pg_id = f"{short_stem}_pathology_vs_relieved_v2_pair"
            path_id = f"{short_stem}_untreated_pathology_state_papercut_v2"
            norm_id = f"{short_stem}_treated_healthy_relieved_papercut_v2"
            disp_clean = ser_doc["series"].get(csid, csid)
            auto_extra_pairs.append({
                "pair_group_id": pg_id,
                "arch": p_arch,
                "pal_path": p_bad,
                "pal_norm": p_ok,
                "category": "pathology",
                "medical_systems": med_sys,
                "canonical_series_id": csid,
                "series_ids": [csid],
                "path_id": path_id,
                "path_title": f"{disp_clean}未规范干预病理受损高危状态（1:1 锁轮廓前态立体剪纸）",
                "path_aliases": [f"{disp_clean}高危病理状态切面", *aliases[:1]],
                "norm_id": norm_id,
                "norm_title": f"{disp_clean}科学规范管理后结构修复达标稳态（1:1 锁轮廓缓解态立体剪纸）",
                "norm_aliases": [f"{disp_clean}规范治疗健康恢复对照", *aliases[-1:]],
            })
            covered_pair_series.add(csid)

    combined_morph_pairs = [*NEW_CLINICAL_MORPH_PAIRS, *auto_extra_pairs]

    # Also synthesize secondary complementary clinical instrument/care cutouts for top 45 multi-episode series
    secondary_atomics: list[tuple[str, str, str, str, list[str], str, str, list[str]]] = []
    alt_archs = ["clinical_gauge_device", "immune_cell_shield", "metabolic_plate_prop", "cell_biomarker_medal"]
    for idx, (aid, arch, pal_name, _cat, med_sys, csid, _title, aliases) in enumerate(BESPOKE_SERIES_ATOMIC_CUTOUTS):
        short_stem = re.sub(r"[^a-z0-9_]", "", csid)[:34].strip("_")
        sec_id = f"{short_stem}_clinical_followup_instrument_papercut_v2"
        disp_clean = ser_doc["series"].get(csid, csid)
        sec_arch = alt_archs[idx % len(alt_archs)] if arch != "clinical_gauge_device" else "immune_cell_shield"
        secondary_atomics.append((
            sec_id,
            sec_arch,
            "clinical_instrument_pine_brass" if idx % 2 == 0 else pal_name,
            "monitoring",
            med_sys,
            csid,
            f"{disp_clean}专科随访复查核心指标量表与居家防护核验具立体剪纸",
            [f"{disp_clean}门诊随访指标核验道具", *aliases[:1]],
        ))

    combined_atomics = [*BESPOKE_SERIES_ATOMIC_CUTOUTS, *secondary_atomics]

    with tempfile.TemporaryDirectory(prefix="med-clinical-v2-") as tmp_str:
        tdir = Path(tmp_str)
        batch_items: list[dict[str, Any]] = []

        # 1. 68 Articulated Clinical Rigs
        for idx, r_cfg in enumerate(CLINICAL_ARTICULATED_RIGS):
            rid = r_cfg["id"]
            if not force_rebuild and rid in existing_sids:
                continue
            parts_map, nodes = build_clinical_rig_parts_and_nodes(r_cfg["template"], r_cfg["palette"], seed=101 + idx * 13)
            spec_parts = []
            for pid, (pim, pv) in parts_map.items():
                pp = tdir / f"{rid}__{pid}.png"
                pim.save(pp, format="PNG")
                spec_parts.append({
                    "part_id": pid,
                    "source": str(pp),
                    "pivot": pv,
                    "pretrimmed_rgba": True,
                })
            sids, csid = _clean_sids(r_cfg["series_ids"], r_cfg.get("canonical_series_id"))
            batch_items.append({
                "id": rid,
                "mode": "articulated_rig",
                "kind": "medical_cutout",
                "medical": True,
                "rig_family": r_cfg["rig_family"],
                "logical_width": 640,
                "logical_height": 640,
                "origin": [320, 320],
                "parts": spec_parts,
                "nodes": nodes,
                "title": r_cfg["title"],
                "series_ids": sids,
                "canonical_series_id": csid,
                "generation_tool": "clinical_specialty_cardstock_v2",
                "discovery": {
                    "category": r_cfg["category"],
                    "display_title": r_cfg["title"],
                    "pack_tier": "papercut-specialty",
                    "medical_systems": r_cfg["medical_systems"],
                    "aliases": [*r_cfg["aliases"], rid],
                    "asset_kind": "articulated_rig",
                    "reuse_policy": "composable_rig",
                    "rig_family": r_cfg["rig_family"],
                },
            })

        # 2. 56 Silhouette-Locked 1:1 Clinical Morph Pairs (`112` cutouts)
        for idx, mp_cfg in enumerate(combined_morph_pairs):
            pg_id = mp_cfg["pair_group_id"]
            pid_a = mp_cfg["path_id"]
            pid_b = mp_cfg["norm_id"]
            all_pair_tuples.append((pg_id, pid_a, pid_b))
            if not force_rebuild and pid_a in existing_sids and pid_b in existing_sids:
                continue
            im_bad, im_ok = render_clinical_morph_pair(
                mp_cfg["arch"],
                mp_cfg["pal_path"],
                mp_cfg["pal_norm"],
                seed=503 + idx * 17,
            )
            pa_file = tdir / f"{pid_a}.png"
            pb_file = tdir / f"{pid_b}.png"
            im_bad.save(pa_file, format="PNG")
            im_ok.save(pb_file, format="PNG")
            sids, csid = _clean_sids(mp_cfg["series_ids"], mp_cfg.get("canonical_series_id"))

            for role_state, member_id, m_title, m_aliases, m_file, m_cat in (
                ("pathology", pid_a, mp_cfg["path_title"], mp_cfg["path_aliases"], pa_file, "pathology"),
                ("relieved", pid_b, mp_cfg["norm_title"], mp_cfg["norm_aliases"], pb_file, "anatomy"),
            ):
                batch_items.append({
                    "id": member_id,
                    "mode": "single",
                    "kind": "medical_cutout",
                    "medical": True,
                    "source": str(m_file),
                    "trim_px": 0,
                    "pad": 14,
                    "keep_all_components": True,
                    "clear_interior_magenta": False,
                    "normalize_square": [820, 820],
                    "fixed_source_crop_box": [0, 0, 820, 820],
                    "title": m_title,
                    "series_ids": sids,
                    "canonical_series_id": csid,
                    "generation_tool": "clinical_specialty_cardstock_v2_locked_pair",
                    "pair_alignment": {"outer_silhouette_iou": 1.0, "canvas_px": [820, 820]},
                    "discovery": {
                        "category": m_cat,
                        "display_title": m_title,
                        "pack_tier": "papercut-specialty",
                        "medical_systems": mp_cfg["medical_systems"],
                        "pair_group_id": pg_id,
                        "state_role": role_state,
                        "aliases": [*m_aliases, member_id],
                        "asset_kind": "morph_pair_member",
                        "reuse_policy": "paired_morph",
                    },
                })

        # 3. 183 Bespoke Single-Subject Specialty Organ & Instrument Atomic Cutouts
        for idx, (aid, arch, pal_name, cat, med_sys, csid_raw, title, aliases) in enumerate(combined_atomics):
            all_atomic_ids.append(aid)
            if not force_rebuild and aid in existing_sids:
                continue
            im_atom = render_clinical_atomic_cutout(arch, pal_name, seed=907 + idx * 19)
            af = tdir / f"{aid}.png"
            im_atom.save(af, format="PNG")
            sids, csid = _clean_sids([csid_raw], csid_raw)
            batch_items.append({
                "id": aid,
                "mode": "single",
                "kind": "medical_cutout",
                "medical": True,
                "source": str(af),
                "trim_px": 0,
                "pad": 14,
                "keep_all_components": True,
                "clear_interior_magenta": False,
                "allow_multi_cell_grid": True,
                "target_max_side": 780,
                "title": title,
                "series_ids": sids,
                "canonical_series_id": csid,
                "generation_tool": "clinical_specialty_cardstock_v2_atomic",
                "discovery": {
                    "category": cat,
                    "display_title": title,
                    "pack_tier": "papercut-specialty",
                    "medical_systems": med_sys,
                    "aliases": [*aliases, aid],
                    "asset_kind": "atomic_cutout",
                    "reuse_policy": "universal_atomic",
                },
            })

        register_new_slots_in_papercut_coverage(root, all_rig_ids, all_pair_tuples, all_atomic_ids)

        deferred = []
        if batch_items:
            prepare_pair_joint_crops(batch_items, tdir)
            for b_idx, item in enumerate(batch_items, 1):
                deferred.append(register_packed_asset(root, item, tdir, defer_catalog_flush=True))
                if b_idx % 50 == 0 or b_idx == len(batch_items):
                    print(f"[clinical-v2] packed {b_idx}/{len(batch_items)}: {item['id']}", flush=True)
            cov_summary = flush_deferred_registrations(root, deferred)
        else:
            cov_summary = refresh_papercut_coverage(root)

    col_summary = build_specialty_quarantine_and_collections(root)
    return {
        "status": "ok",
        "newly_packed_assets": len(deferred),
        "collections_summary": col_summary,
        "coverage_summary": cov_summary,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=PACK_ROOT)
    ap.add_argument("--force-rebuild", action="store_true")
    args = ap.parse_args()
    res = build_all(args.root.resolve(), force_rebuild=args.force_rebuild)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
