#!/usr/bin/env python3
"""Verify the external medical-video asset catalog with `asset_kit.tooling` SHA-256 and parallel workers."""
from __future__ import annotations

import argparse, json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from _kit import read_json, read_jsonl, sha256_file
from apply_character_anchors import canonical_revision
from cover_eligibility import evaluate_metadata_cover_eligibility, inspect_cutout_cover_pixels
from query_assets import available, effective_row, load_curation, seq
try: from jsonschema import Draft202012Validator
except ImportError: Draft202012Validator = None

digest = sha256_file


def _verify_image_alpha(path: Path) -> bool:
    try: from PIL import Image
    except ImportError: return True
    with Image.open(path) as raw:
        alpha = raw.convert("RGBA").getchannel("A"); w, h = alpha.size; px = alpha.load(); hist = alpha.histogram()
        return all(c < 24 for c in (px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1])) and hist[0] > 0 and sum(hist[220:]) > 0


def _verify_payload_task(task: tuple[str, dict, Path, bool, bool, bool]) -> tuple[list[str], list[str]]:
    rid, item, path, is_pc, is_av, check_px = task; errs, drift = [], []
    if sha256_file(path) != item.get("sha256"): drift.append(f"sha256:{item.get('path')}")
    if path.stat().st_size != item.get("bytes"): drift.append(f"bytes:{item.get('path')}")
    if is_pc and is_av and item.get("role") == "payload" and Path(item.get("path", "")).suffix.lower() in {".png", ".webp"}:
        if not _verify_image_alpha(path): errs.append(f"papercut_unusable_alpha:{rid}:{item.get('path')}")
        if check_px and not (res := inspect_cutout_cover_pixels(path))[0]: errs.append(f"cover_eligible_pixel_violation:{rid}:{res[1]}")
    return errs, drift


def main() -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1]); ap.add_argument("--metadata-only", action="store_true"); ap.add_argument("--workers", type=int, default=8); args = ap.parse_args()
    root = args.root.resolve(); pkg = read_json(root / "opl-package.json"); views = pkg.get("ui", {}).get("declarative", {}).get("views", [])
    errors: list[str] = []
    if pkg.get("schema_version") != "opl.package.v2" or pkg.get("identity", {}).get("id") != "mac-media-assets" or not pkg.get("identity", {}).get("version") or pkg.get("provides", {}).get("contribution_handler", {}) != {"kind": "cli", "argv": ["python3", "tools/query_assets.py", "--app-review"], "transport": "stdin_json_stdout_json"} or not isinstance(views, list) or len(views) != 1 or (views[0].get("id"), views[0].get("view_type"), views[0].get("slot"), views[0].get("data_ref")) != ("mac-media-assets.review", "list_detail", "settings.section", "mac.media.v1#review"): errors.append("v2_contribution_not_package_bound")
    if (root / "contracts/opl_capability_package_manifest.json").exists(): errors.append("deprecated_duplicate_capability_manifest_present")
    if (root / "app-contribution-adapter.json").exists(): errors.append("deprecated_contribution_adapter_present")
    pc_val = None
    if (ps := root / "schemas/papercut-record.schema.json").is_file() and Draft202012Validator is not None:
        sd = read_json(ps); Draft202012Validator.check_schema(sd); pc_val = Draft202012Validator(sd)
    rows = read_jsonl(root / "catalog/assets.jsonl"); known = read_json(root / "collections/series.json")
    series_ids = set(known.get("series", {})) | set(known.get("aliases", {}))
    tax = read_json(root / "collections/taxonomy.json") if (root / "collections/taxonomy.json").is_file() else None
    valid_cats = {i["id"] for i in tax.get("categories", [])} if tax else None; valid_sys = {i["id"] for i in tax.get("medical_systems", [])} if tax else set()
    valid_tiers = set(tax.get("pack_tiers", {})) if tax else set()
    if (pp := root / "collections/packs.json").is_file():
        pd = read_json(pp); pitems = pd.get("packs", []); pnames = [i.get("id") for i in pitems if isinstance(i, dict)] + [al for i in pitems if isinstance(i, dict) and isinstance(i.get("aliases", []), list) for al in i.get("aliases", [])]
        bad = any(not isinstance(i, dict) or not isinstance(i.get("id"), str) or not isinstance(i.get("label"), str) or not isinstance(i.get("styles", []), list) or not isinstance(i.get("aliases", []), list) or any(s not in {"papercut_theatre", "paper_collage", "shared_audio"} for s in i.get("styles", [])) or any(not isinstance(al, str) for al in i.get("aliases", [])) for i in pitems)
        if pd.get("schema") != "mac_media_packs/v1" or bad or len(pnames) != len(set(pnames)) or not {"catalog", "papercut-core", "papercut", "papercut-studio", "shared-audio", "legacy-collage"}.issubset({i.get("id") for i in pitems if isinstance(i, dict)}) or "specialty:<medical_system_id>" not in pd.get("dynamic_rules", {}): errors.append("packs_definition_invalid")
    disc_assets = read_json(root / "collections/discovery.json").get("assets", {}) if (root / "collections/discovery.json").is_file() else {}
    if valid_cats is not None and disc_assets:
        for sid, dm in disc_assets.items():
            if (dm or {}).get("category") not in valid_cats: errors.append(f"discovery_invalid_category:{sid}:{(dm or {}).get('category')}")
            ds = seq((dm or {}).get("style"))
            if not ds: errors.append(f"discovery_missing_style:{sid}")
            elif "papercut_theatre" in ds and "paper_collage" in ds: errors.append(f"discovery_mixed_visual_styles:{sid}")
    from media_store import locate, source_url, storage
    spec, curation = storage(root), load_curation(root); drifted, ids, src_revs, payloads, remote, hist_inv, tasks = [], set(), {}, 0, 0, 0, []
    for row in rows:
        rid, eff = row.get("id"), effective_row(row, curation)
        if row != eff: errors.append(f"stale_curation_projection:{rid}")
        is_av = available(eff)
        if (ev := row.get("curation", {}).get("evidence_ref")) and not (root / ev.split("#")[0]).is_file(): errors.append(f"missing_curation_evidence:{rid}")
        if row.get("kind") == "brand" or (row.get("reuse_scope") or {}).get("kind") == "author": errors.append(f"private_author_asset:{rid}")
        if not rid or rid in ids: errors.append(f"duplicate_or_missing_id:{rid}")
        ids.add(rid)
        if row.get("source_id") and row.get("revision"): src_revs.setdefault(row["source_id"], set()).add(row["revision"])
        rdisc, edisc = row.get("discovery") or {}, disc_assets.get(row.get("source_id"), row.get("discovery") or {}) or {}
        rst, est = seq(rdisc.get("style")), seq(edisc.get("style"))
        if valid_cats is not None and is_av:
            cat = edisc.get("category")
            if cat not in valid_cats: errors.append(f"invalid_or_missing_category:{rid}:{cat}")
            if rdisc.get("category") not in valid_cats: errors.append(f"catalog_row_invalid_category:{rid}:{rdisc.get('category')}")
            elif rdisc["category"] != cat: errors.append(f"catalog_discovery_category_mismatch:{rid}:{rdisc['category']}!={cat}")
            if not est or not rst: errors.append(f"missing_explicit_style:{rid}")
            elif ("papercut_theatre" in est and "paper_collage" in est) or ("papercut_theatre" in rst and "paper_collage" in rst): errors.append(f"mixed_visual_styles:{rid}")
        if is_av:
            ece, rce = edisc.get("cover_eligible"), rdisc.get("cover_eligible")
            if ece is not None and not isinstance(ece, bool): errors.append(f"invalid_cover_eligible_type:{rid}:{ece!r}")
            if rce is not None and not isinstance(rce, bool): errors.append(f"catalog_row_invalid_cover_eligible_type:{rid}:{rce!r}")
            if row.get("source_id") in disc_assets and rce != ece: errors.append(f"catalog_discovery_cover_eligible_mismatch:{rid}:{rce}!={ece}")
            if ece is not False and not (ok_m := evaluate_metadata_cover_eligibility(str(row.get("source_id") or ""), kind=str(row.get("kind") or ""), title=str(row.get("title") or ""), discovery=edisc, tags=list(row.get("tags") or []), has_asset_bundle=bool(row.get("asset_bundle"))))[0]: errors.append(f"cover_eligible_metadata_violation:{rid}:{ok_m[1]}")
        is_pc = "papercut_theatre" in est or "papercut_theatre" in rst or "_papercut_" in str(row.get("source_id") or "") or str(row.get("source_id") or "").endswith("_papercut")
        rec = None
        if row.get("portable_record"):
            rp = (root / row["portable_record"]).resolve()
            if not rp.is_relative_to(root) or not rp.is_file(): errors.append(f"missing_or_outside_record:{rid}")
            else:
                rec = read_json(rp)
                if rec.get("id") != row.get("source_id") or rec.get("revision") != row.get("revision"): errors.append(f"record_identity:{rid}")
                if sha256_file(rp) != row.get("portable_record_sha256"): drifted.append(f"record_sha256:{rid}")
                if canonical_revision(rec) != row.get("revision"):
                    if row.get("curation", {}).get("status") == "superseded": hist_inv += 1
                    else: errors.append(f"record_revision:{rid}")
                for orig in rec.get("files", []):
                    mp = [i for i in row.get("payload", []) if i["path"].endswith(f"/{row['source_id']}/{row['revision']}/{orig['path']}")]
                    if len(mp) != 1 or mp[0]["sha256"] != orig["sha256"] or mp[0]["bytes"] != orig["bytes"]: errors.append(f"record_payload_mapping:{rid}:{orig['path']}")
                fset = {i["path"] for i in rec.get("files", [])}
                errors.extend(f"missing_bundle_part:{rid}:{pt.get('asset_id')}" for pt in rec.get("asset_bundle", []) if pt.get("path") not in fset)
        if is_pc and is_av:
            if rdisc.get("pack_tier") not in valid_tiers: errors.append(f"papercut_pack_tier_invalid:{rid}")
            syss = rdisc.get("medical_systems")
            if not isinstance(syss, list) or not syss or any(s not in valid_sys for s in syss): errors.append(f"papercut_medical_systems_invalid:{rid}")
            if rdisc.get("pair_group_id") and rdisc.get("state_role") not in {"normal", "relieved", "pathology"}: errors.append(f"papercut_pair_state_role_invalid:{rid}")
            if "papercut_theatre" not in rst or "paper_collage" in rst: errors.append(f"papercut_row_style_invalid:{rid}")
            if rec is not None:
                if pc_val: errors.extend(f"papercut_schema_invalid:{rid}:{ve.message}" for ve in pc_val.iter_errors(rec))
                rs = seq((rec.get("discovery") or {}).get("style"))
                if "papercut_theatre" not in rs or "paper_collage" in rs: errors.append(f"papercut_record_style_invalid:{rid}")
                rf = {f.get("path"): f for f in rec.get("files", [])}
                if "samples/three-backgrounds.jpg" not in rf: errors.append(f"papercut_missing_three_backgrounds:{rid}")
                elif not (0 < rf["samples/three-backgrounds.jpg"].get("bytes", 0) <= 305 * 1024): errors.append(f"papercut_three_backgrounds_oversize:{rid}:{rf['samples/three-backgrounds.jpg'].get('bytes', 0)}")
                if not isinstance(am := rec.get("alpha_measurement"), dict) or float(am.get("transparent_ratio", 0.0)) <= 0.02: errors.append(f"papercut_missing_or_opaque_alpha_measurement:{rid}")
                if not isinstance(rec.get("asset"), dict) or not isinstance(rec["asset"].get("medical"), bool): errors.append(f"papercut_missing_medical_flag:{rid}:asset")
                bparts = rec.get("asset_bundle") or []; errors.extend(f"papercut_bundle_missing_medical_flag:{rid}:{bp.get('asset_id')}" for bp in bparts if not isinstance(bp.get("medical"), bool))
                if bparts:
                    hs, cal = rec.get("human_scale"), (rec.get("human_scale") or {}).get("calibration") if isinstance(rec.get("human_scale"), dict) else None
                    fshas = {f.get("sha256") for f in rec.get("files", [])}; src_sha = (hs or {}).get("source_sha256") or (cal or {}).get("source_sha256")
                    if not isinstance(hs, dict) or not isinstance(hs.get("nominal_height_cm"), (int, float)) or hs["nominal_height_cm"] <= 0 or not isinstance(cal, dict) or cal.get("status") != "calibrated" or src_sha not in fshas: errors.append(f"papercut_bundle_uncalibrated_human_scale:{rid}")
                    has_rig = any(bp.get("role") == "rig" or str(bp.get("path", "")).endswith("rig.json") for bp in bparts)
                    if has_rig or (rec.get("source") or {}).get("kind") == "papercut_rig_pack" or "puppet_rig" in seq((rec.get("discovery") or {}).get("medium")):
                        if not (has_rig and any(bp.get("role") == "atlas" or str(bp.get("path", "")).lower().endswith((".webp", ".png")) for bp in bparts)): errors.append(f"papercut_rig_incomplete_bundle:{rid}")
                        if not any(p.startswith("samples/assembly") and p.endswith(".jpg") for p in rf): errors.append(f"papercut_rig_missing_assembly_sample:{rid}")
                        if rp_part := next((bp for bp in bparts if bp.get("role") == "rig" or str(bp.get("path", "")).endswith("rig.json")), None):
                            rpay = next((it for it in row.get("payload", []) if it["path"].endswith("/" + rp_part["path"])), None)
                            if (rfile := locate(root, rpay, verify=False) if rpay else None) and rfile.is_file():
                                rj = read_json(rfile)
                                if not {"version", "actorId", "imageId", "logicalWidth", "logicalHeight", "origin", "parts", "joints", "expressions", "forearmNearVariants"}.issubset(rj.keys()) or not isinstance(rj.get("sourceFacesRight"), bool): errors.append(f"papercut_rig_spec_invalid:{rid}")
                                if (mv := rj.get("mouthVisemes")) is None: errors.append(f"papercut_rig_mouth_visemes_missing:{rid}")
                                elif any(mv.get(k) not in rj.get("parts", {}) for k in ("closed", "softOpen", "midOpen")): errors.append(f"papercut_rig_mouth_visemes_invalid:{rid}")
        for it in row.get("payload", []):
            payloads += 1; p = (root / it.get("path", "")).resolve()
            if not p.is_relative_to(root): errors.append(f"payload_outside_root:{rid}"); continue
            if it.get("storage") == "object" and (res := locate(root, it)) is not None: p = res
            if not p.is_file():
                if args.metadata_only and row["source_id"] not in spec.get("bundled_source_ids", []):
                    try:
                        if not (it.get("storage") == "object" and not spec.get("object_source")): source_url(spec, it)
                        remote += 1
                    except (ValueError, KeyError): errors.append(f"missing_without_pinned_source:{it.get('path')}")
                else: errors.append(f"missing:{it.get('path')}")
                continue
            tasks.append((rid, it, p, is_pc, is_av, edisc.get("cover_eligible") is not False))
        errors.extend(f"unknown_series:{sid}:{rid}" for sid in row.get("series_ids", []) if sid not in series_ids)
    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 16))) as ex:
        for te, td in ex.map(_verify_payload_task, tasks): errors.extend(te); drifted.extend(td)
    if (rdir := root / "records").is_dir(): errors.extend(f"orphan_record_file:{f.relative_to(root)}" for f in sorted(rdir.rglob("*")) if f.is_file() and f.name != "record.json")
    if (sp := root / "collections/character-scale.json").is_file():
        for ident, val in (read_json(sp).get("assets") or {}).items():
            if not isinstance(val.get("nominal_height_cm"), (int, float)) or val["nominal_height_cm"] <= 0: errors.append(f"character_scale_invalid:{ident}")
            if not (row := next((i for i in rows if i["id"] == ident), None)) or val.get("source_asset_id") != ident: errors.append(f"character_scale_identity:{ident}")
            elif val.get("source_sha256") not in {pt["sha256"] for pt in row["payload"]}: errors.append(f"character_scale_payload:{ident}")
    anchors = read_json(root / "collections/character-anchors.json").get("assets", {}) if (root / "collections/character-anchors.json").is_file() else {}
    for sid, reg in anchors.items():
        if len([r for r in rows if r.get("source_id") == sid and (root / r.get("portable_record", "")).is_file() and ((rc := read_json(root / r["portable_record"])).get("registration") or (rc.get("asset") or {}).get("registration") or {}) == reg and canonical_revision(rc) == r.get("revision")]) != 1: errors.append(f"character_anchor_revision:{sid}")
    if (cp := root / "collections/character-coverage.json").is_file():
        for rid_c, role in (read_json(cp).get("roles") or {}).items():
            for pose, aid in (role.get("current_assets") or {}).items():
                if aid and aid not in ids: errors.append(f"character_coverage_asset:{rid_c}:{pose}:{aid}")
                elif aid:
                    r = next(x for x in rows if x["id"] == aid)
                    if r.get("curation", {}).get("status") in {"superseded", "needs_rebuild"}: errors.append(f"character_coverage_withdrawn:{rid_c}:{pose}:{aid}")
                    if (w := anchors.get(r.get("source_id"))) and ((rc := read_json(root / r["portable_record"])).get("registration") or (rc.get("asset") or {}).get("registration") or {}) != w: errors.append(f"character_coverage_stale_anchors:{rid_c}:{pose}:{aid}")
    active_by_src = {r["source_id"]: r for r in rows if available(effective_row(r, curation))}
    if (mc := root / "collections/medical-coverage.json").is_file():
        errors.extend(f"medical_coverage_source:{sc['id']}:{sid}" for sc in read_json(mc).get("scenarios", []) for sid in sc.get("existing_source_ids", []) if sid not in active_by_src)
    if (pcp := root / "collections/papercut-coverage.json").is_file():
        pcov = read_json(pcp); tot = cov = 0
        if pcov.get("schema") != "mac_papercut_coverage/v1" or (pcov.get("style_contract") or {}).get("style_id") != "papercut_theatre": errors.append("papercut_coverage_schema_invalid")
        for gid, grp in (pcov.get("slot_matrix") or {}).items():
            for sl in grp.get("slots", []):
                tot += 1; csids, caids = sl.get("current_source_ids") or [], sl.get("current_asset_ids") or []
                if sl.get("status") == "covered":
                    cov += 1
                    if not csids or len(csids) != len(sl.get("target_source_ids") or []): errors.append(f"papercut_coverage_incomplete_slot:{gid}:{sl.get('id')}")
                errors.extend(f"papercut_coverage_missing_source:{gid}:{sl.get('id')}:{sid}" for sid in csids if not (mr := active_by_src.get(sid)) or "papercut_theatre" not in seq((mr.get("discovery") or {}).get("style")))
                errors.extend(f"papercut_coverage_missing_asset:{gid}:{sl.get('id')}:{aid}" for aid in caids if aid not in ids)
        sm = pcov.get("summary") or {}
        if sm.get("total_slots") != tot or sm.get("covered_slots") != cov: errors.append(f"papercut_coverage_summary_stale:{sm.get('covered_slots')}/{sm.get('total_slots')}!={cov}/{tot}")
        ap_cnt = sum("papercut_theatre" in seq((r.get("discovery") or {}).get("style")) for r in active_by_src.values())
        if sm.get("active_papercut_assets") is not None and sm.get("active_papercut_assets") != ap_cnt: errors.append(f"papercut_coverage_active_count_stale:{sm.get('active_papercut_assets')}!={ap_cnt}")
    pgs: dict[str, list[dict]] = {}
    for mr in active_by_src.values():
        if "papercut_theatre" not in seq((md := mr.get("discovery") or {}).get("style")): continue
        if not isinstance(al := md.get("aliases"), list) or not any(isinstance(a, str) and a.strip() for a in al): errors.append(f"papercut_missing_aliases:{mr.get('id')}")
        if pg := md.get("pair_group_id"): pgs.setdefault(str(pg), []).append(mr)
    for pg, mems in sorted(pgs.items()):
        roles = {(m.get("discovery") or {}).get("state_role") for m in mems}
        if len(mems) < 2 or "pathology" not in roles or not ({"normal", "relieved"} & roles): errors.append(f"papercut_pair_group_incomplete:{pg}:{sorted(str(x) for x in roles)}")
        csz = {(int(s[0]), int(s[1])) for m in mems if m.get("portable_record") and (root / m["portable_record"]).is_file() and isinstance(s := (read_json(root / m["portable_record"]).get("alpha_measurement") or {}).get("image_size"), list) and len(s) == 2}
        if len(csz) > 1: errors.append(f"papercut_pair_group_canvas_size_mismatch:{pg}:{sorted(csz)}")
    for fn, fld in (("assemblies.json", "assemblies"), ("event-kits.json", "kits")):
        if not (src := root / "collections" / fn).is_file(): continue
        for col in read_json(src).get(fld, []):
            for pt in col.get("parts", []):
                if pt.get("asset_id") not in ids: errors.append(f"collection_resource:{fn}:{pt.get('asset_id')}")
                else:
                    mem = next(r for r in rows if r["id"] == pt["asset_id"])
                    if not available(effective_row(mem, curation)): errors.append(f"collection_withdrawn:{fn}:{col['id']}:{mem['id']}")
                    if pt.get("revision") != mem["revision"] or pt.get("source_id") != mem["source_id"]: errors.append(f"collection_identity:{fn}:{col['id']}:{mem['id']}")
            if (pv := col.get("preview_asset_id")) and pv not in {pt.get("asset_id") for pt in col.get("parts", [])}: errors.append(f"collection_preview_not_member:{fn}:{col['id']}")
    print(json.dumps({"schema": "medical_video_asset_verify/v1", "status": "passed" if not errors else "diagnostic", "assets": len(rows), "asset_identities": len(src_revs), "registered_versions": len(rows), "reference_versions": 0, "payload_files": payloads, "remote_payloads_not_verified": remote, "verification_scope": "metadata_and_local_payloads" if args.metadata_only else "all_payloads", "historical_invalid_revisions_excluded": hist_inv, "errors": errors, "drifted_files": drifted, "note": "仅证明登记、载荷和哈希一致；不证明艺术、连续动作、听感、医学或发布质量"}, ensure_ascii=False, indent=2))
    return 0 if not errors else 2


if __name__ == "__main__": raise SystemExit(main())
