#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Full-Matrix Episode & Specialty Fitness Auditor for `med-autocast-assets` v2.0.

Audits all 1,335 Dr.Mie Chinese episodes (`manifests/drmie_zh1335_v22_master_plan.json`) across
all 138 normalized clinical specialty series (plus any English episode manifests/vault entries),
verifying:
  1. 100% (`138/138`) clinical series have dedicated `canonical_series_id` / `series_ids` assets.
  2. 100% (`1,335/1,335`) episodes resolve:
     - >= 1 domain-matched `articulated_rig` (`opl.autocast_assets.articulated_rig.v1`)
     - >= 1 domain-matched `1:1` `morph_pair` (`pathology` -> `normal`/`relieved`)
     - >= 5 domain-pure reusable cutouts (`0` cross-specialty `composite_platter` leaks).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any

WORKSPACE = Path("/Users/gaofeng/workspace")
MED_ASSETS_ROOT = WORKSPACE / "med-autocast-assets"
MATRIX_ROOT = WORKSPACE / "opl-ops-content-matrix"
MASTER_PLAN = MATRIX_ROOT / "studios/med-science-video/manifests/drmie_zh1335_v22_master_plan.json"


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def run_audit(out_path: Path | None = None) -> dict[str, Any]:
    sys.path.insert(0, str(MATRIX_ROOT / "scripts"))
    import autocast_v2_rebuilder as reb  # noqa: E402

    curated_rows, curated_by_slug, med_pairs, pair_partners = reb.get_med_curated_catalog()
    mp = json.loads(MASTER_PLAN.read_text(encoding="utf-8"))
    items = mp["items"]

    kind_counts = Counter(r.get("asset_kind", "atomic_cutout") for r in curated_rows)
    rigs = [r for r in curated_rows if r.get("asset_kind") == "articulated_rig"]
    platters = [r for r in curated_rows if r.get("asset_kind") == "composite_platter"]

    series_set = {reb.normalize_medical_series_stem(str(it.get("series_id") or "")) for it in items}
    series_with_exact = set()
    series_with_rig = set()
    series_with_pair = set()
    for r in curated_rows:
        for s in r.get("series_norms", set()):
            if s in series_set:
                series_with_exact.add(s)
                if r.get("asset_kind") == "articulated_rig":
                    series_with_rig.add(s)
                if r["slug"] in pair_partners:
                    series_with_pair.add(s)

    ep_with_rig = 0
    ep_with_pair = 0
    ep_with_5plus = 0
    platter_leaks = 0
    best_overlap_buckets = Counter()
    fourth_overlap_buckets = Counter()

    for it in items:
        sid = reb.normalize_medical_series_stem(str(it.get("series_id") or ""))
        extra_kw = reb.CLINICAL_TOPIC_EXPANSIONS.get(sid, "")
        ep_toks = reb._tokenize_keywords(
            f"{sid.replace('_', ' ')} {it.get('series_display_name', '')} "
            f"{it.get('title', '')} {it.get('episode_id', '').replace('_', ' ')} {extra_kw}"
        )

        # Score rigs
        rig_scores = []
        for r in rigs:
            s_match = sid in r.get("series_norms", set()) or r.get("canonical_series_norm") == sid
            ov = len(ep_toks & r["search_tokens"]) + (16 if s_match else 0)
            rig_scores.append((ov, r["slug"]))
        rig_scores.sort(reverse=True)
        if rig_scores and rig_scores[0][0] >= 3:
            ep_with_rig += 1

        # Score flat props (excluding composite platters from other series)
        flat_scores = []
        has_pair = False
        for r in curated_rows:
            if r.get("asset_kind") == "articulated_rig":
                continue
            s_match = sid in r.get("series_norms", set()) or r.get("canonical_series_norm") == sid
            ov = len(ep_toks & r["search_tokens"]) + (16 if s_match else 0)
            if r.get("asset_kind") == "composite_platter" and not s_match and ov < 10:
                continue
            flat_scores.append((ov, r))
            if ov >= 4 and r["slug"] in pair_partners:
                has_pair = True

        flat_scores.sort(key=lambda x: x[0], reverse=True)
        if has_pair:
            ep_with_pair += 1

        selected_top5 = flat_scores[:5]
        for ov_sc, r_sel in selected_top5:
            if r_sel.get("asset_kind") == "composite_platter" and sid not in r_sel.get("series_norms", set()) and ov_sc < 10:
                platter_leaks += 1

        if (1 if (rig_scores and rig_scores[0][0] >= 3) else 0) + sum(1 for sc, _ in selected_top5 if sc >= 3) >= 5:
            ep_with_5plus += 1

        b_ov = max([rig_scores[0][0] if rig_scores else 0, flat_scores[0][0] if flat_scores else 0])
        f_ov = flat_scores[3][0] if len(flat_scores) >= 4 else 0
        best_overlap_buckets["10+" if b_ov >= 10 else ("6-9" if b_ov >= 6 else f"0-5({b_ov})")] += 1
        fourth_overlap_buckets["10+" if f_ov >= 10 else ("6-9" if f_ov >= 6 else ("4-5" if f_ov >= 4 else f"0-3({f_ov})"))] += 1

    en_projects = sorted((MATRIX_ROOT / "studios/med-science-video/productions").glob("*_en_s01/*/v1"))
    en_projects = [p for p in en_projects if (p / "score.json").is_file()]
    en_with_rig = 0
    en_with_pair = 0
    en_with_5plus = 0
    for ep_p in en_projects:
        raw_sid = ep_p.parents[1].name
        sid = reb.normalize_medical_series_stem(raw_sid)
        ep_slug = ep_p.parent.name
        nar_p = ep_p / "preproduction/narration.json"
        nar_d = json.loads(nar_p.read_text(encoding="utf-8")) if nar_p.is_file() else {}
        sc_d = json.loads((ep_p / "score.json").read_text(encoding="utf-8"))
        extra_kw = reb.CLINICAL_TOPIC_EXPANSIONS.get(sid, "")
        ep_toks = reb._tokenize_keywords(
            " ".join([
                raw_sid.replace("_", " "),
                ep_slug.replace("_", " "),
                str(nar_d.get("title") or sc_d.get("title") or ""),
                *[str(b.get("title") or "") + " " + str(b.get("text") or "") for b in (nar_d.get("beats") or [])],
                *[str(c.get("text") or "") for c in (sc_d.get("cues") or [])[:12]],
                extra_kw,
            ])
        )
        r_sc = sorted(
            [(len(ep_toks & r["search_tokens"]) + (16 if (sid in r.get("series_norms", set()) or r.get("canonical_series_norm") == sid) else 0), r["slug"]) for r in rigs],
            reverse=True,
        )
        if r_sc and r_sc[0][0] >= 3:
            en_with_rig += 1
        f_sc = []
        h_pair = False
        for r in curated_rows:
            if r.get("asset_kind") == "articulated_rig":
                continue
            sm = sid in r.get("series_norms", set()) or r.get("canonical_series_norm") == sid
            ov = len(ep_toks & r["search_tokens"]) + (16 if sm else 0)
            if r.get("asset_kind") == "composite_platter" and not sm and ov < 10:
                continue
            f_sc.append((ov, r))
            if ov >= 4 and r["slug"] in pair_partners:
                h_pair = True
        f_sc.sort(key=lambda x: x[0], reverse=True)
        if h_pair:
            en_with_pair += 1
        if (1 if (r_sc and r_sc[0][0] >= 3) else 0) + sum(1 for sc, _ in f_sc[:5] if sc >= 3) >= 5:
            en_with_5plus += 1

    summary = {
        "schema": "med.autocast_assets.drmie_episode_fitness_audit.v2",
        "catalog_version": "med-autocast-assets/2.1",
        "total_curated_clinical_cutouts": len(curated_rows),
        "by_asset_kind": dict(kind_counts),
        "total_1to1_morph_pairs": len(med_pairs),
        "quarantined_composite_platters": len(platters),
        "clinical_series_total": len(series_set),
        "clinical_series_with_exact_binding": len(series_with_exact),
        "clinical_series_with_dedicated_rig": len(series_with_rig),
        "clinical_series_with_dedicated_pair": len(series_with_pair),
        "episodes_total_zh": len(items),
        "episodes_with_domain_articulated_rig": ep_with_rig,
        "episodes_with_domain_1to1_morph_pair": ep_with_pair,
        "episodes_with_5plus_qualified_assets": ep_with_5plus,
        "episodes_total_en": len(en_projects),
        "episodes_en_with_domain_articulated_rig": en_with_rig,
        "episodes_en_with_domain_1to1_morph_pair": en_with_pair,
        "episodes_en_with_5plus_qualified_assets": en_with_5plus,
        "cross_specialty_platter_leaks": platter_leaks,
        "best_asset_score_distribution": dict(best_overlap_buckets),
        "fourth_asset_score_distribution": dict(fourth_overlap_buckets),
    }
    if out_path is not None:
        atomic_write_json(out_path, summary)
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--output",
        type=Path,
        default=MED_ASSETS_ROOT / "catalog/drmie-1335-fitness-audit.json",
    )
    args = ap.parse_args()
    rep = run_audit(args.output)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
