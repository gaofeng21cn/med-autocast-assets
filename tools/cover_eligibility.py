#!/usr/bin/env python3
"""Deterministic cover-eligibility scanner and anti-regression validator for `med-autocast-assets`."""
from __future__ import annotations

import argparse, json
from pathlib import Path
from typing import Any
from _kit import ROOT, atomic_write_json, read_json, write_jsonl

GRAPHIC_PATHOLOGY_COVER_TOKENS = (
    "plantar_ulcer", "foot_ulcer", "skin_ulcer", "open_ulcer", "pressure_ulcer", "bedsore", "bed_sore",
    "ulcerated", "keloid", "melena", "tarry_stool", "bloody_stool", "hematochezia", "purulent", "abscess",
    "necrosis", "necrotic", "gangrene", "open_wound", "intracerebral_hematoma", "rupture_intracerebral",
    "pus_", "_pus", "足底溃疡", "溃烂", "褥疮", "压疮", "流脓", "化脓", "脓液", "脓肿", "黑便", "柏油样黑便", "柏油黑便", "便血", "坏疽", "瘢痕疙瘩", "出血创面",
)
MEDICAL_HAZARD_TEXT_TOKENS = (
    "iv_hydration", "iv_bag", "iv_drip", "infusion_bag", "syringe", "hypodermic", "autoinjector",
    "blood_draw_needle", "glp1_pen", "incretin_pen", "injection_pen", "insulin_pen", "prefilled_pen",
    "注射笔", "注射器", "针管", "采血针", "输液袋", "吊瓶", "减重针", "减肥针", "瘦瘦针",
)
MEDICAL_HAZARD_COVER_TOKENS = MEDICAL_HAZARD_TEXT_TOKENS + ("thiamine_bag", "injection", "needle", "针头")
GENERIC_TEMPLATE_SUFFIXES = ("_treated_healthy_relieved_papercut_v2", "_clinical_followup_instrument_papercut_v2", "_untreated_pathology_state_papercut_v2")
GENERIC_TEMPLATE_TOKENS = ("_clinical_followup_instrument_", "_treated_healthy_relieved_", "_untreated_pathology_state_", "generic_clone", "four_limb_cuff_board")
COVER_VISUAL_DEFECT_DENYLIST = frozenset({"mcrc_ras_braf_msi_biomarker_mdt_target_papercut_v2", "glomerulus_intact_podocyte_clean_filtrate_papercut_v2"})
ACCEPTED_COVER_KINDS = frozenset({"medical_cutout", "transparent_subject", "atomic_cutout", "morph_pair_member"})
_seq = lambda v: [str(x) for x in v if str(x).strip()] if isinstance(v, list) else ([str(v)] if v is not None and str(v).strip() else [])


def evaluate_metadata_cover_eligibility(source_id: str, *, kind: str = "", title: str = "", discovery: dict[str, Any] | None = None, tags: list[str] | None = None, has_asset_bundle: bool = False) -> tuple[bool, str]:
    sid = str(source_id or "").strip(); low = sid.lower(); disc = discovery or {}
    styles, meds = _seq(disc.get("style")), _seq(disc.get("medium"))
    ak = str(disc.get("asset_kind") or kind or "").strip(); ek = str(kind or ak or "").strip()
    if not sid: return (False, "missing_source_id")
    if "paper_collage" in styles: return (False, "legacy_paper_collage")
    if "shared_audio" in styles or ek in {"audio", "music_score", "motion_recipe"}: return (False, "non_visual_or_motion_asset")
    if has_asset_bundle or "puppet_rig" in meds or ak == "articulated_rig" or any(t in low for t in ("articulated_rig", "_rig_", "fullbody", "sprite_sheet")) or low.startswith("rig_"): return (False, "multi_part_rig_or_bundle")
    if ek and ek not in ACCEPTED_COVER_KINDS: return (False, f"non_cutout_kind:{ek}")
    if sid in COVER_VISUAL_DEFECT_DENYLIST: return (False, "visual_defect_denylist")
    if any(low.endswith(s) for s in GENERIC_TEMPLATE_SUFFIXES) or any(t in low for t in GENERIC_TEMPLATE_TOKENS): return (False, "mismatched_generic_template")
    if any(t in low for t in MEDICAL_HAZARD_COVER_TOKENS): return (False, "medical_injectable_or_needle_hazard")
    if any(t in low for t in GRAPHIC_PATHOLOGY_COVER_TOKENS): return (False, "uncomfortable_graphic_pathology")
    blob = f"{title} {disc.get('display_title') or ''} {' '.join(_seq(disc.get('aliases')))} {' '.join(str(t) for t in (tags or []))}".lower()
    if any(t in blob for t in MEDICAL_HAZARD_TEXT_TOKENS): return (False, "medical_injectable_or_needle_hazard")
    if any(t in blob for t in GRAPHIC_PATHOLOGY_COVER_TOKENS): return (False, "uncomfortable_graphic_pathology")
    return (True, "ok")


def inspect_cutout_cover_pixels(path: Path | str, *, max_corner_alpha: int = 16, min_transparent_ratio: float = 0.04) -> tuple[bool, str]:
    try: import numpy as np; from PIL import Image
    except ImportError: return (True, "pillow_or_numpy_unavailable")
    if not (p := Path(path)).is_file(): return (True, "payload_not_cached_locally")
    with Image.open(p) as raw: arr = np.asarray(raw.convert("RGBA"))
    h, w, _ = arr.shape
    if h < 8 or w < 8: return (False, "cutout_too_small")
    a = arr[..., 3]
    if any(int(c) > max_corner_alpha for c in (a[0, 0], a[0, w - 1], a[h - 1, 0], a[h - 1, w - 1])): return (False, "opaque_image_corners")
    ys, xs = np.nonzero(a >= 25)
    if not len(ys): return (False, "empty_foreground_alpha")
    if float((a < 16).mean()) < min_transparent_ratio: return (False, "insufficient_transparency")
    sub = arr[int(ys.min()) : int(ys.max()) + 1, int(xs.min()) : int(xs.max()) + 1]; sa = sub[..., 3]; bh, bw, _ = sub.shape
    if bh >= 32 and bw >= 32:
        fill = float((sa >= 220).mean()); k = max(3, min(16, bh // 16, bw // 16)); s = max(2, min(10, bh // 20, bw // 20))
        bc = [float((sa[:k, :k] >= 200).mean()), float((sa[:k, -k:] >= 200).mean()), float((sa[-k:, :k] >= 200).mean()), float((sa[-k:, -k:] >= 200).mean())]
        strips = (sub[:s, :, :], sub[-s:, :, :], sub[:, :s, :], sub[:, -s:, :])
        so = [float((st[..., 3] >= 200).mean()) for st in strips]
        sd = [float(((0.299 * rgb[:, 0] + 0.587 * rgb[:, 1] + 0.114 * rgb[:, 2]) < 68.0).mean()) if np.any(m := st[..., 3] >= 180) and (rgb := st[m][:, :3].astype(np.float32)).size else 0.0 for st in strips]
        if (fill >= 0.90 and sum(c >= 0.75 for c in bc) >= 3 and sum(o >= 0.80 for o in so) >= 3 and sum(d >= 0.45 for d in sd) >= 2) or (sum(o >= 0.85 and d >= 0.60 for o, d in zip(so, sd)) >= 3 and sum(c >= 0.65 for c in bc) >= 3): return (False, "opaque_dark_box_frame")
        if fill >= 0.975 and all(c >= 0.90 for c in bc) and all(o >= 0.92 for o in so): return (False, "unmatted_rectangular_box")
    return (True, "ok")


def _cutout_dhash(path: Path) -> int | None:
    try: from PIL import Image
    except ImportError: return None
    if not path.is_file(): return None
    try:
        with Image.open(path) as raw:
            rgba = raw.convert("RGBA"); flat = Image.alpha_composite(Image.new("RGBA", rgba.size, (128, 128, 128, 255)), rgba).convert("L").resize((9, 8), Image.Resampling.LANCZOS)
            px = list(flat.get_flattened_data() if hasattr(flat, "get_flattened_data") else flat.getdata())
        bits = 0
        for r in range(8):
            for c in range(8): bits = (bits << 1) | (1 if px[r * 9 + c] < px[r * 9 + c + 1] else 0)
        return bits
    except Exception: return None


def scan_and_mark_catalog(root: Path, *, apply: bool = False) -> dict[str, Any]:
    from media_store import locate
    from query_assets import all_catalog_rows, available, effective_row, load_curation
    root = root.resolve(); rows = all_catalog_rows(root); cur = load_curation(root); dp = root / "collections/discovery.json"
    ddoc = read_json(dp); da = ddoc.setdefault("assets", {}); dh_sid, dh_cnt, rpay = {}, {}, {}
    for r in rows:
        for it in r.get("payload", []):
            if it.get("role") == "payload" and str(it.get("path", "")).lower().endswith((".webp", ".png")) and (p := locate(root, it, verify=False)) and p.is_file(): rpay[r["id"]] = p; break
        if available(effective_row(r, cur)) and (p := rpay.get(r["id"])) and (dh := _cutout_dhash(p)) is not None: dh_sid[r["source_id"]] = dh; dh_cnt[dh] = dh_cnt.get(dh, 0) + 1
    uniq = list(dh_cnt.items()); fuzzy = {a: sum(cb for b, cb in uniq if (a ^ b).bit_count() <= 4) for a, _ in uniq}; dec: dict[str, tuple[bool, str]] = {}
    for r in rows:
        sid, rid = r["source_id"], r["id"]; ok, rsn = evaluate_metadata_cover_eligibility(sid, kind=str(r.get("kind") or ""), title=str(r.get("title") or ""), discovery=dict(da.get(sid) or r.get("discovery") or {}), tags=list(r.get("tags") or []), has_asset_bundle=bool(r.get("asset_bundle")))
        if ok and (p := rpay.get(rid)): ok, rsn = inspect_cutout_cover_pixels(p)
        if ok and (dh := dh_sid.get(sid)) is not None and fuzzy.get(dh, 0) >= 4: ok, rsn = False, "generic_template_dhash_cluster"
        if available(effective_row(r, cur)) or sid not in dec: dec[sid] = (ok, rsn)
    elig = inelig = 0; reasons: dict[str, int] = {}; upd = []
    def _set_flag(d: dict, ok: bool, rsn: str) -> dict:
        out = {**d, "cover_eligible": bool(ok)}
        if ok: out.pop("cover_ineligible_reason", None)
        else: out["cover_ineligible_reason"] = rsn
        return out
    for r in rows:
        sid = r["source_id"]; ok_s, rsn_s = dec.get(sid, (False, "unclassified"))
        if available(effective_row(r, cur)):
            if ok_s: elig += 1
            else: inelig += 1; reasons[rsn_s] = reasons.get(rsn_s, 0) + 1
        upd.append(effective_row({**r, "discovery": _set_flag(r.get("discovery") or {}, ok_s, rsn_s)}, cur))
        if isinstance(da.get(sid), dict): da[sid] = _set_flag(da[sid], ok_s, rsn_s)
    if apply: atomic_write_json(dp, ddoc); write_jsonl(root / "catalog/assets.jsonl", sorted(upd, key=lambda r: r["id"]))
    return {"applied": bool(apply), "total_rows": len(rows), "eligible_active": elig, "ineligible_active": inelig, "ineligible_reasons": dict(sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0])))}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__); ap.add_argument("--root", type=Path, default=ROOT); ap.add_argument("--apply", action="store_true"); a = ap.parse_args()
    print(json.dumps(scan_and_mark_catalog(a.root, apply=a.apply), ensure_ascii=False, indent=2)); return 0


if __name__ == "__main__": raise SystemExit(main())
