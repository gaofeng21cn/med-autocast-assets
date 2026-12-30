#!/usr/bin/env python3
"""Deterministic cover-eligibility scanner and anti-regression validator for `med-autocast-assets`.

Marks opaque dark-box / unmatted rectangular cards, uncomfortable graphic pathology & restricted
injectable/IV hazards, articulated/puppet rigs, shared audio, generic template clones, and legacy
`paper_collage` assets as `cover_eligible: false` in `collections/discovery.json` and
`catalog/assets.jsonl` without mutating immutable content-addressed `record.json` files.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

GRAPHIC_PATHOLOGY_COVER_TOKENS: tuple[str, ...] = (
    "plantar_ulcer",
    "foot_ulcer",
    "skin_ulcer",
    "open_ulcer",
    "pressure_ulcer",
    "bedsore",
    "bed_sore",
    "ulcerated",
    "keloid",
    "melena",
    "tarry_stool",
    "bloody_stool",
    "hematochezia",
    "purulent",
    "abscess",
    "necrosis",
    "necrotic",
    "gangrene",
    "open_wound",
    "intracerebral_hematoma",
    "rupture_intracerebral",
    "pus_",
    "_pus",
    "足底溃疡",
    "溃烂",
    "褥疮",
    "压疮",
    "流脓",
    "化脓",
    "脓液",
    "脓肿",
    "黑便",
    "柏油样黑便",
    "柏油黑便",
    "便血",
    "坏疽",
    "瘢痕疙瘩",
    "出血创面",
)

MEDICAL_HAZARD_COVER_TOKENS: tuple[str, ...] = (
    "iv_hydration",
    "iv_bag",
    "iv_drip",
    "infusion_bag",
    "thiamine_bag",
    "syringe",
    "hypodermic",
    "injection",
    "autoinjector",
    "needle",
    "blood_draw_needle",
    "glp1_pen",
    "incretin_pen",
    "injection_pen",
    "insulin_pen",
    "prefilled_pen",
    "注射笔",
    "注射器",
    "针管",
    "针头",
    "采血针",
    "输液袋",
    "吊瓶",
    "减重针",
    "减肥针",
    "瘦瘦针",
)

GENERIC_TEMPLATE_SUFFIXES: tuple[str, ...] = (
    "_treated_healthy_relieved_papercut_v2",
    "_clinical_followup_instrument_papercut_v2",
    "_untreated_pathology_state_papercut_v2",
)

GENERIC_TEMPLATE_TOKENS: tuple[str, ...] = (
    "_clinical_followup_instrument_",
    "_treated_healthy_relieved_",
    "_untreated_pathology_state_",
    "generic_clone",
    "four_limb_cuff_board",
)

COVER_VISUAL_DEFECT_DENYLIST: frozenset[str] = frozenset({
    "mcrc_ras_braf_msi_biomarker_mdt_target_papercut_v2",
    "glomerulus_intact_podocyte_clean_filtrate_papercut_v2",
})

ACCEPTED_COVER_KINDS: frozenset[str] = frozenset({
    "medical_cutout",
    "transparent_subject",
    "atomic_cutout",
    "morph_pair_member",
})


def _seq(val: Any) -> list[str]:
    if isinstance(val, list):
        return [str(x) for x in val if str(x).strip()]
    if val is None:
        return []
    return [str(val)] if str(val).strip() else []


def evaluate_metadata_cover_eligibility(
    source_id: str,
    *,
    kind: str = "",
    title: str = "",
    discovery: dict[str, Any] | None = None,
    tags: list[str] | None = None,
    has_asset_bundle: bool = False,
) -> tuple[bool, str]:
    """Pure metadata cover-eligibility check (usable offline and in `--metadata-only` CI)."""
    sid = str(source_id or "").strip()
    sid_low = sid.lower()
    disc = discovery or {}
    styles = _seq(disc.get("style"))
    mediums = _seq(disc.get("medium"))
    asset_kind = str(disc.get("asset_kind") or kind or "").strip()
    eff_kind = str(kind or asset_kind or "").strip()

    if not sid:
        return (False, "missing_source_id")
    if "paper_collage" in styles:
        return (False, "legacy_paper_collage")
    if "shared_audio" in styles or eff_kind in {"audio", "music_score", "motion_recipe"}:
        return (False, "non_visual_or_motion_asset")
    if (
        has_asset_bundle
        or "puppet_rig" in mediums
        or asset_kind == "articulated_rig"
        or "articulated_rig" in sid_low
        or "_rig_" in sid_low
        or sid_low.startswith("rig_")
        or "fullbody" in sid_low
        or "sprite_sheet" in sid_low
    ):
        return (False, "multi_part_rig_or_bundle")
    if eff_kind and eff_kind not in ACCEPTED_COVER_KINDS:
        return (False, f"non_cutout_kind:{eff_kind}")
    if sid in COVER_VISUAL_DEFECT_DENYLIST:
        return (False, "visual_defect_denylist")
    if any(sid_low.endswith(sfx) for sfx in GENERIC_TEMPLATE_SUFFIXES) or any(tok in sid_low for tok in GENERIC_TEMPLATE_TOKENS):
        return (False, "mismatched_generic_template")

    if any(tok in sid_low for tok in MEDICAL_HAZARD_COVER_TOKENS):
        return (False, "medical_injectable_or_needle_hazard")
    if any(tok in sid_low for tok in GRAPHIC_PATHOLOGY_COVER_TOKENS):
        return (False, "uncomfortable_graphic_pathology")

    disp_title = str(disc.get("display_title") or "")
    aliases_txt = " ".join(_seq(disc.get("aliases")))
    tags_txt = " ".join(str(t) for t in (tags or []))
    text_blob = f"{title} {disp_title} {aliases_txt} {tags_txt}".lower()

    if any(
        tok in text_blob
        for tok in (
            "iv_hydration", "iv_bag", "iv_drip", "infusion_bag", "syringe", "hypodermic",
            "autoinjector", "blood_draw_needle", "glp1_pen", "incretin_pen", "injection_pen",
            "insulin_pen", "prefilled_pen", "注射笔", "注射器", "针管", "采血针", "输液袋", "吊瓶",
            "减重针", "减肥针", "瘦瘦针",
        )
    ):
        return (False, "medical_injectable_or_needle_hazard")
    if any(tok in text_blob for tok in GRAPHIC_PATHOLOGY_COVER_TOKENS):
        return (False, "uncomfortable_graphic_pathology")

    return (True, "ok")


def inspect_cutout_cover_pixels(
    path: Path | str,
    *,
    max_corner_alpha: int = 16,
    min_transparent_ratio: float = 0.04,
) -> tuple[bool, str]:
    """Inspect RGBA payload bytes for opaque 4-corners or padded unmatted dark-box / solid rectangular cards."""
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return (True, "pillow_or_numpy_unavailable")

    p = Path(path)
    if not p.is_file():
        return (True, "payload_not_cached_locally")
    with Image.open(p) as raw:
        arr = np.asarray(raw.convert("RGBA"))
    h, w, _ = arr.shape
    if h < 8 or w < 8:
        return (False, "cutout_too_small")
    a = arr[..., 3]
    corners = [int(a[0, 0]), int(a[0, w - 1]), int(a[h - 1, 0]), int(a[h - 1, w - 1])]
    if any(c > max_corner_alpha for c in corners):
        return (False, "opaque_image_corners")
    trans_ratio = float((a < 16).mean())
    ys, xs = np.nonzero(a >= 25)
    if len(ys) == 0:
        return (False, "empty_foreground_alpha")
    if trans_ratio < min_transparent_ratio:
        return (False, "insufficient_transparency")

    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    sub = arr[y0:y1, x0:x1]
    sub_a = sub[..., 3]
    bh, bw, _ = sub.shape
    if bh >= 32 and bw >= 32:
        fill_ratio = float((sub_a >= 220).mean())
        k = max(3, min(16, bh // 16, bw // 16))
        bbox_corners = [
            float((sub_a[:k, :k] >= 200).mean()),
            float((sub_a[:k, -k:] >= 200).mean()),
            float((sub_a[-k:, :k] >= 200).mean()),
            float((sub_a[-k:, -k:] >= 200).mean()),
        ]
        s = max(2, min(10, bh // 20, bw // 20))
        strips = [sub[:s, :, :], sub[-s:, :, :], sub[:, :s, :], sub[:, -s:, :]]
        strip_op = [float((st_arr[..., 3] >= 200).mean()) for st_arr in strips]
        strip_dark: list[float] = []
        for st_arr in strips:
            m = st_arr[..., 3] >= 180
            if np.any(m):
                rgb = st_arr[m][:, :3].astype(np.float32)
                lum = 0.299 * rgb[:, 0] + 0.587 * rgb[:, 1] + 0.114 * rgb[:, 2]
                strip_dark.append(float((lum < 68.0).mean()))
            else:
                strip_dark.append(0.0)
        is_dark_box = (
            (
                fill_ratio >= 0.90
                and sum(1 for c in bbox_corners if c >= 0.75) >= 3
                and sum(1 for o in strip_op if o >= 0.80) >= 3
                and sum(1 for d in strip_dark if d >= 0.45) >= 2
            )
            or (
                sum(1 for o, d in zip(strip_op, strip_dark) if o >= 0.85 and d >= 0.60) >= 3
                and sum(1 for c in bbox_corners if c >= 0.65) >= 3
            )
        )
        if is_dark_box:
            return (False, "opaque_dark_box_frame")
        is_solid_rect = (
            fill_ratio >= 0.975
            and all(c >= 0.90 for c in bbox_corners)
            and all(o >= 0.92 for o in strip_op)
        )
        if is_solid_rect:
            return (False, "unmatted_rectangular_box")

    return (True, "ok")


def _cutout_dhash(path: Path) -> int | None:
    try:
        from PIL import Image
    except ImportError:
        return None
    if not path.is_file():
        return None
    try:
        with Image.open(path) as raw:
            rgba = raw.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (128, 128, 128, 255))
            flat = Image.alpha_composite(bg, rgba).convert("L").resize((9, 8), Image.Resampling.LANCZOS)
            px = list(flat.get_flattened_data() if hasattr(flat, "get_flattened_data") else flat.getdata())
        bits = 0
        for r in range(8):
            base = r * 9
            for c in range(8):
                bits = (bits << 1) | (1 if px[base + c] < px[base + c + 1] else 0)
        return bits
    except Exception:
        return None


def scan_and_mark_catalog(root: Path, *, apply: bool = False) -> dict[str, Any]:
    """Scan all catalog rows & discovery metadata, computing and optionally persisting `cover_eligible`."""
    from media_store import locate
    from optimize_media import write
    from query_assets import all_catalog_rows, available, effective_row, load_curation

    root = root.resolve()
    rows = all_catalog_rows(root)
    curation = load_curation(root)
    disc_path = root / "collections/discovery.json"
    disc_doc = json.loads(disc_path.read_text(encoding="utf-8"))
    disc_assets = disc_doc.setdefault("assets", {})

    # First pass: compute dHash clusters across active visual cutouts to catch unmarked generic clone shields (>=4).
    dhash_by_sid: dict[str, int] = {}
    dhash_counts: dict[int, int] = {}
    resolved_payload_by_row_id: dict[str, Path] = {}
    for row in rows:
        rid = row["id"]
        for item in row.get("payload", []):
            if item.get("role") == "payload" and str(item.get("path", "")).lower().endswith((".webp", ".png")):
                p = locate(root, item, verify=False)
                if p is not None and p.is_file():
                    resolved_payload_by_row_id[rid] = p
                    break
        eff = effective_row(row, curation)
        if not available(eff):
            continue
        sid = row["source_id"]
        p_act = resolved_payload_by_row_id.get(rid)
        if p_act is not None:
            dh = _cutout_dhash(p_act)
            if dh is not None:
                dhash_by_sid[sid] = dh
                dhash_counts[dh] = dhash_counts.get(dh, 0) + 1

    fuzzy_counts: dict[int, int] = {}
    uniq_dhs = list(dhash_counts.items())
    for dh_a, _ in uniq_dhs:
        fuzzy_counts[dh_a] = sum(cnt_b for dh_b, cnt_b in uniq_dhs if (dh_a ^ dh_b).bit_count() <= 4)

    decision_by_sid: dict[str, tuple[bool, str]] = {}
    reason_counts: dict[str, int] = {}

    # Evaluate active rows first (authoritative current revision per source_id)
    for row in rows:
        eff = effective_row(row, curation)
        sid = row["source_id"]
        rid = row["id"]
        merged_disc = dict(disc_assets.get(sid) or row.get("discovery") or {})
        ok_meta, reason_meta = evaluate_metadata_cover_eligibility(
            sid,
            kind=str(row.get("kind") or ""),
            title=str(row.get("title") or ""),
            discovery=merged_disc,
            tags=list(row.get("tags") or []),
            has_asset_bundle=bool(row.get("asset_bundle")),
        )
        ok_final, reason_final = ok_meta, reason_meta
        if ok_final:
            p_img = resolved_payload_by_row_id.get(rid)
            if p_img is not None:
                ok_px, reason_px = inspect_cutout_cover_pixels(p_img)
                if not ok_px:
                    ok_final, reason_final = False, reason_px
        if ok_final:
            dh_v = dhash_by_sid.get(sid)
            if dh_v is not None and fuzzy_counts.get(dh_v, 0) >= 4:
                ok_final, reason_final = False, "generic_template_dhash_cluster"

        # Active rows win over withdrawn historical revisions for discovery.json[source_id]
        if available(eff) or sid not in decision_by_sid:
            decision_by_sid[sid] = (ok_final, reason_final)

    eligible_active = 0
    ineligible_active = 0
    updated_rows: list[dict[str, Any]] = []
    for row in rows:
        sid = row["source_id"]
        ok_s, reason_s = decision_by_sid.get(sid, (False, "unclassified"))
        eff = effective_row(row, curation)
        if available(eff):
            if ok_s:
                eligible_active += 1
            else:
                ineligible_active += 1
                reason_counts[reason_s] = reason_counts.get(reason_s, 0) + 1

        new_row = dict(row)
        r_disc = dict(new_row.get("discovery") or {})
        r_disc["cover_eligible"] = bool(ok_s)
        if ok_s:
            r_disc.pop("cover_ineligible_reason", None)
        else:
            r_disc["cover_ineligible_reason"] = reason_s
        new_row["discovery"] = r_disc
        # Keep effective curation projection intact so verify_catalog stale_curation_projection stays clean!
        new_row = effective_row(new_row, curation)
        updated_rows.append(new_row)

        if sid in disc_assets and isinstance(disc_assets[sid], dict):
            d_ent = dict(disc_assets[sid])
            d_ent["cover_eligible"] = bool(ok_s)
            if ok_s:
                d_ent.pop("cover_ineligible_reason", None)
            else:
                d_ent["cover_ineligible_reason"] = reason_s
            disc_assets[sid] = d_ent

    if apply:
        write(disc_path, disc_doc)
        updated_rows.sort(key=lambda r: r["id"])
        jsonl_path = root / "catalog/assets.jsonl"
        tmp_jsonl = jsonl_path.with_name(f".{jsonl_path.name}.tmp.{os.getpid()}")
        try:
            with tmp_jsonl.open("w", encoding="utf-8") as fh:
                for r in updated_rows:
                    fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_jsonl, jsonl_path)
        finally:
            tmp_jsonl.unlink(missing_ok=True)

    return {
        "applied": bool(apply),
        "total_rows": len(rows),
        "eligible_active": eligible_active,
        "ineligible_active": ineligible_active,
        "ineligible_reasons": dict(sorted(reason_counts.items(), key=lambda kv: (-kv[1], kv[0]))),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--apply", action="store_true", help="Write cover_eligible flags to discovery.json & assets.jsonl")
    args = ap.parse_args()
    summary = scan_and_mark_catalog(args.root, apply=args.apply)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
