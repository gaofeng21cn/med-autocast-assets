#!/usr/bin/env python3
"""Verify the external medical-video asset catalog without changing it."""
from __future__ import annotations
import argparse, hashlib, json
from pathlib import Path
from apply_character_anchors import canonical_revision
from cover_eligibility import evaluate_metadata_cover_eligibility, inspect_cutout_cover_pixels
from query_assets import load_curation, effective_row, available, seq
try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _verify_image_alpha(path: Path) -> bool:
    try:
        from PIL import Image
    except ImportError:
        return True
    with Image.open(path) as raw:
        rgba = raw.convert("RGBA")
        w, h = rgba.size
        alpha = rgba.getchannel("A")
        px = alpha.load()
        corners = [px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1]]
        hist = alpha.histogram()
        transparent = hist[0]
        opaque = sum(hist[220:])
        return all(c < 24 for c in corners) and transparent > 0 and opaque > 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument('--metadata-only', action='store_true', help='校验轻量安装的登记与已缓存字节；未获取媒体保留缺项计数')
    args = ap.parse_args()
    root = args.root.resolve()
    package = json.loads((root / "opl-package.json").read_text(encoding="utf-8"))
    handler = package.get("provides", {}).get("contribution_handler", {})
    views = package.get("ui", {}).get("declarative", {}).get("views", [])
    package_errors = []
    if not isinstance(views, list):
        views = []
    if (
        package.get("schema_version") != "opl.package.v2"
        or package.get("identity", {}).get("id") != "mac-media-assets"
        or not package.get("identity", {}).get("version")
        or handler != {"kind": "cli", "argv": ["python3", "tools/query_assets.py", "--app-review"],
                       "transport": "stdin_json_stdout_json"}
        or len(views) != 1
        or views[0].get("id") != "mac-media-assets.review"
        or views[0].get("view_type") != "list_detail"
        or views[0].get("slot") != "settings.section"
        or views[0].get("data_ref") != "mac.media.v1#review"
    ):
        package_errors.append("v2_contribution_not_package_bound")
    if (root / "contracts/opl_capability_package_manifest.json").exists():
        package_errors.append("deprecated_duplicate_capability_manifest_present")
    papercut_schema_p = root / "schemas/papercut-record.schema.json"
    papercut_validator = None
    if papercut_schema_p.is_file() and Draft202012Validator is not None:
        s_doc = json.loads(papercut_schema_p.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(s_doc)
        papercut_validator = Draft202012Validator(s_doc)
    if (root / "app-contribution-adapter.json").exists():
        package_errors.append("deprecated_contribution_adapter_present")
    catalog = root / "catalog/assets.jsonl"
    collections = root / "collections/series.json"
    rows = [json.loads(line) for line in catalog.read_text(encoding="utf-8").splitlines() if line.strip()]
    known = json.loads(collections.read_text(encoding="utf-8"))
    series_ids = set(known.get("series", {})) | set(known.get("aliases", {}))

    taxonomy_path = root / "collections/taxonomy.json"
    valid_categories = None
    if taxonomy_path.is_file():
        taxonomy_data = json.loads(taxonomy_path.read_text(encoding="utf-8"))
        valid_categories = {item["id"] for item in taxonomy_data.get("categories", [])}
        valid_medical_systems = {item["id"] for item in taxonomy_data.get("medical_systems", [])}
    else:
        valid_medical_systems = set()

    packs_path = root / "collections/packs.json"
    if packs_path.is_file():
        packs_data = json.loads(packs_path.read_text(encoding="utf-8"))
        pack_items = packs_data.get("packs", [])
        pack_ids = [item.get("id") for item in pack_items if isinstance(item, dict)]
        pack_names = list(pack_ids)
        for item in pack_items:
            if isinstance(item, dict) and isinstance(item.get("aliases", []), list):
                pack_names.extend(item.get("aliases", []))
        valid_styles = {"papercut_theatre", "paper_collage", "shared_audio"}
        malformed_pack = False
        for item in pack_items:
            if not isinstance(item, dict):
                malformed_pack = True
                continue
            styles, aliases = item.get("styles", []), item.get("aliases", [])
            if (not isinstance(item.get("id"), str) or not isinstance(item.get("label"), str)
                    or not isinstance(styles, list) or not isinstance(aliases, list)
                    or any(style not in valid_styles for style in styles)
                    or any(not isinstance(alias, str) for alias in aliases)):
                malformed_pack = True
        if (packs_data.get("schema") != "mac_media_packs/v1" or malformed_pack
                or len(pack_names) != len(set(pack_names))
                or not {"catalog", "papercut-core", "papercut", "papercut-studio", "shared-audio", "legacy-collage"}.issubset(set(pack_ids))
                or "specialty:<medical_system_id>" not in packs_data.get("dynamic_rules", {})):
            package_errors.append("packs_definition_invalid")

    discovery_path = root / "collections/discovery.json"
    discovery_assets = {}
    if discovery_path.is_file():
        discovery_assets = json.loads(discovery_path.read_text(encoding="utf-8")).get("assets", {})

    errors: list[str] = package_errors
    if valid_categories is not None and discovery_assets:
        for sid, d_meta in discovery_assets.items():
            d_cat = (d_meta or {}).get("category")
            if d_cat not in valid_categories:
                errors.append(f"discovery_invalid_category:{sid}:{d_cat}")
            d_styles = seq((d_meta or {}).get("style"))
            if not d_styles:
                errors.append(f"discovery_missing_style:{sid}")
            elif "papercut_theatre" in d_styles and "paper_collage" in d_styles:
                errors.append(f"discovery_mixed_visual_styles:{sid}")

    drifted_files: list[str] = []
    ids: set[str] = set()
    source_revisions: dict[str, set[str]] = {}
    payloads = 0
    remote_payloads = 0
    from media_store import storage, source_url, locate
    storage_spec = storage(root)
    historical_invalid_revisions = 0
    curation = load_curation(root)

    for row in rows:
        rid = row.get("id")
        eff_row = effective_row(row, curation)
        if row != eff_row:
            errors.append(f"stale_curation_projection:{rid}")
        is_avail = available(eff_row)
        evidence = row.get('curation', {}).get('evidence_ref')
        if evidence and not (root / evidence.split('#')[0]).is_file():
            errors.append(f"missing_curation_evidence:{rid}")
        if row.get("kind") == "brand" or (row.get("reuse_scope") or {}).get("kind") == "author":
            errors.append(f"private_author_asset:{rid}")
        if not rid or rid in ids:
            errors.append(f"duplicate_or_missing_id:{rid}")
        ids.add(rid)
        if row.get('source_id') and row.get('revision'):
            source_revisions.setdefault(row['source_id'], set()).add(row['revision'])

        row_disc = row.get("discovery") or {}
        eff_disc = discovery_assets.get(row.get("source_id"), row_disc) or {}
        row_styles = seq(row_disc.get("style"))
        eff_styles = seq(eff_disc.get("style"))

        if valid_categories is not None and is_avail:
            cat = eff_disc.get("category")
            if cat not in valid_categories:
                errors.append(f"invalid_or_missing_category:{rid}:{cat}")
            if row_disc.get("category") not in valid_categories:
                errors.append(f"catalog_row_invalid_category:{rid}:{row_disc.get('category')}")
            elif row_disc["category"] != cat:
                errors.append(f"catalog_discovery_category_mismatch:{rid}:{row_disc['category']}!={cat}")
            if not eff_styles or not row_styles:
                errors.append(f"missing_explicit_style:{rid}")
            elif ("papercut_theatre" in eff_styles and "paper_collage" in eff_styles) or (
                "papercut_theatre" in row_styles and "paper_collage" in row_styles
            ):
                errors.append(f"mixed_visual_styles:{rid}")

        if is_avail:
            eff_ce = eff_disc.get("cover_eligible")
            row_ce = row_disc.get("cover_eligible")
            if eff_ce is not None and not isinstance(eff_ce, bool):
                errors.append(f"invalid_cover_eligible_type:{rid}:{eff_ce!r}")
            if row_ce is not None and not isinstance(row_ce, bool):
                errors.append(f"catalog_row_invalid_cover_eligible_type:{rid}:{row_ce!r}")
            if row.get("source_id") in discovery_assets and row_ce != eff_ce:
                errors.append(f"catalog_discovery_cover_eligible_mismatch:{rid}:{row_ce}!={eff_ce}")
            if eff_ce is not False:
                meta_ok, meta_reason = evaluate_metadata_cover_eligibility(
                    str(row.get("source_id") or ""),
                    kind=str(row.get("kind") or ""),
                    title=str(row.get("title") or ""),
                    discovery=eff_disc,
                    tags=list(row.get("tags") or []),
                    has_asset_bundle=bool(row.get("asset_bundle")),
                )
                if not meta_ok:
                    errors.append(f"cover_eligible_metadata_violation:{rid}:{meta_reason}")

        is_papercut = (
            "papercut_theatre" in eff_styles
            or "papercut_theatre" in row_styles
            or "_papercut_" in str(row.get("source_id") or "")
            or str(row.get("source_id") or "").endswith("_papercut")
        )

        record = None
        if row.get('portable_record'):
            record_path = (root / row['portable_record']).resolve()
            if not record_path.is_relative_to(root) or not record_path.is_file():
                errors.append(f"missing_or_outside_record:{rid}")
            else:
                record = json.loads(record_path.read_text(encoding="utf-8"))
                if record.get('id') != row.get('source_id') or record.get('revision') != row.get('revision'):
                    errors.append(f"record_identity:{rid}")
                if digest(record_path) != row.get('portable_record_sha256'):
                    drifted_files.append(f"record_sha256:{rid}")
                if canonical_revision(record) != row.get('revision'):
                    if row.get('curation', {}).get('status') == 'superseded':
                        historical_invalid_revisions += 1
                    else:
                        errors.append(f"record_revision:{rid}")
                for original in record.get('files', []):
                    suffix = '/' + row['source_id'] + '/' + row['revision'] + '/' + original['path']
                    mapped = [item for item in row.get('payload', []) if item['path'].endswith(suffix)]
                    if len(mapped) != 1 or mapped[0]['sha256'] != original['sha256'] or mapped[0]['bytes'] != original['bytes']:
                        errors.append(f"record_payload_mapping:{rid}:{original['path']}")
                paths = {item['path'] for item in record.get('files', [])}
                for part in record.get('asset_bundle', []):
                    if part.get('path') not in paths:
                        errors.append(f"missing_bundle_part:{rid}:{part.get('asset_id')}")

        if is_papercut and is_avail:
            valid_pack_tiers = set(taxonomy_data.get("pack_tiers", {})) if taxonomy_path.is_file() else set()
            if row_disc.get("pack_tier") not in valid_pack_tiers:
                errors.append(f"papercut_pack_tier_invalid:{rid}")
            systems = row_disc.get("medical_systems")
            if not isinstance(systems, list) or not systems or any(item not in valid_medical_systems for item in systems):
                errors.append(f"papercut_medical_systems_invalid:{rid}")
            if row_disc.get("pair_group_id") and row_disc.get("state_role") not in {"normal", "relieved", "pathology"}:
                errors.append(f"papercut_pair_state_role_invalid:{rid}")
            if "papercut_theatre" not in row_styles or "paper_collage" in row_styles:
                errors.append(f"papercut_row_style_invalid:{rid}")
            if record is not None:
                if papercut_validator is not None:
                    for verr in papercut_validator.iter_errors(record):
                        errors.append(f"papercut_schema_invalid:{rid}:{verr.message}")
                rec_styles = seq((record.get("discovery") or {}).get("style"))
                if "papercut_theatre" not in rec_styles or "paper_collage" in rec_styles:
                    errors.append(f"papercut_record_style_invalid:{rid}")
                rec_files = {f.get("path"): f for f in record.get("files", [])}
                if "samples/three-backgrounds.jpg" not in rec_files:
                    errors.append(f"papercut_missing_three_backgrounds:{rid}")
                else:
                    tb_bytes = rec_files["samples/three-backgrounds.jpg"].get("bytes", 0)
                    if tb_bytes <= 0 or tb_bytes > 305 * 1024:
                        errors.append(f"papercut_three_backgrounds_oversize:{rid}:{tb_bytes}")
                alpha_m = record.get("alpha_measurement")
                if not isinstance(alpha_m, dict) or float(alpha_m.get("transparent_ratio", 0.0)) <= 0.02:
                    errors.append(f"papercut_missing_or_opaque_alpha_measurement:{rid}")
                asset_meta = record.get("asset")
                if not isinstance(asset_meta, dict) or not isinstance(asset_meta.get("medical"), bool):
                    errors.append(f"papercut_missing_medical_flag:{rid}:asset")
                bundle_parts = record.get("asset_bundle") or []
                for bpart in bundle_parts:
                    if not isinstance(bpart.get("medical"), bool):
                        errors.append(f"papercut_bundle_missing_medical_flag:{rid}:{bpart.get('asset_id')}")
                if bundle_parts:
                    hs = record.get("human_scale")
                    cal = (hs or {}).get("calibration") if isinstance(hs, dict) else None
                    file_shas = {f.get("sha256") for f in record.get("files", [])}
                    src_sha = (hs or {}).get("source_sha256") or (cal or {}).get("source_sha256")
                    if (
                        not isinstance(hs, dict)
                        or not isinstance(hs.get("nominal_height_cm"), (int, float))
                        or hs["nominal_height_cm"] <= 0
                        or not isinstance(cal, dict)
                        or cal.get("status") != "calibrated"
                        or src_sha not in file_shas
                    ):
                        errors.append(f"papercut_bundle_uncalibrated_human_scale:{rid}")
                    has_rig = any(
                        bp.get("role") == "rig" or str(bp.get("path", "")).endswith("rig.json")
                        for bp in bundle_parts
                    )
                    is_rig = (
                        has_rig
                        or (record.get("source") or {}).get("kind") == "papercut_rig_pack"
                        or "puppet_rig" in seq((record.get("discovery") or {}).get("medium"))
                    )
                    if is_rig:
                        has_atlas = any(
                            bp.get("role") == "atlas" or str(bp.get("path", "")).lower().endswith((".webp", ".png"))
                            for bp in bundle_parts
                        )
                        if not (has_rig and has_atlas):
                            errors.append(f"papercut_rig_incomplete_bundle:{rid}")
                        if not any(p.startswith("samples/assembly") and p.endswith(".jpg") for p in rec_files):
                            errors.append(f"papercut_rig_missing_assembly_sample:{rid}")
                        rig_part = next(
                            (bp for bp in bundle_parts if bp.get("role") == "rig" or str(bp.get("path", "")).endswith("rig.json")),
                            None,
                        )
                        if rig_part is not None:
                            rig_payload = next(
                                (it for it in row.get("payload", []) if it["path"].endswith("/" + rig_part["path"])),
                                None,
                            )
                            rig_file = locate(root, rig_payload, verify=False) if rig_payload else None
                            if rig_file is not None and rig_file.is_file():
                                rig_json = json.loads(rig_file.read_text(encoding="utf-8"))
                                req_rig_keys = {
                                    "version", "actorId", "imageId", "logicalWidth", "logicalHeight",
                                    "origin", "parts", "joints", "expressions", "forearmNearVariants",
                                }
                                if not req_rig_keys.issubset(rig_json.keys()) or not isinstance(rig_json.get("sourceFacesRight"), bool):
                                    errors.append(f"papercut_rig_spec_invalid:{rid}")
                                if rig_json.get("mouthVisemes") is None:
                                    errors.append(f"papercut_rig_mouth_visemes_missing:{rid}")
                                else:
                                    mouth = rig_json.get("mouthVisemes") or {}
                                    if any(mouth.get(key) not in rig_json.get("parts", {}) for key in ("closed", "softOpen", "midOpen")):
                                        errors.append(f"papercut_rig_mouth_visemes_invalid:{rid}")

        for item in row.get("payload", []):
            payloads += 1
            path = (root / item.get("path", "")).resolve()
            if not path.is_relative_to(root):
                errors.append(f"payload_outside_root:{rid}")
                continue
            if item.get('storage') == 'object':
                resolved = locate(root, item)
                if resolved is not None:
                    path = resolved
            if not path.is_file():
                if args.metadata_only and row['source_id'] not in storage_spec.get('bundled_source_ids', []):
                    try:
                        if item.get('storage') == 'object' and not storage_spec.get('object_source'):
                            remote_payloads += 1
                            continue
                        source_url(storage_spec, item)
                        remote_payloads += 1
                    except (ValueError, KeyError):
                        errors.append(f"missing_without_pinned_source:{item.get('path')}")
                else:
                    errors.append(f"missing:{item.get('path')}")
                continue
            actual = digest(path)
            if actual != item.get("sha256"):
                drifted_files.append(f"sha256:{item.get('path')}")
            if path.stat().st_size != item.get("bytes"):
                drifted_files.append(f"bytes:{item.get('path')}")
            if (
                is_papercut
                and is_avail
                and item.get("role") == "payload"
                and Path(item.get("path", "")).suffix.lower() in {".png", ".webp"}
            ):
                if not _verify_image_alpha(path):
                    errors.append(f"papercut_unusable_alpha:{rid}:{item.get('path')}")
                if eff_disc.get("cover_eligible") is not False:
                    px_ok, px_reason = inspect_cutout_cover_pixels(path)
                    if not px_ok:
                        errors.append(f"cover_eligible_pixel_violation:{rid}:{px_reason}")
        for sid in row.get("series_ids", []):
            if sid not in series_ids:
                errors.append(f"unknown_series:{sid}:{rid}")
    records_dir = root / "records"
    if records_dir.is_dir():
        for rec_file in sorted(records_dir.rglob("*")):
            if rec_file.is_file() and rec_file.name != "record.json":
                errors.append(f"orphan_record_file:{rec_file.relative_to(root)}")
    anchors_path = root / "collections/character-anchors.json"
    coverage_path = root / "collections/character-coverage.json"
    scale_path = root / "collections/character-scale.json"
    if scale_path.is_file():
        scale = json.loads(scale_path.read_text(encoding="utf-8"))
        scale_assets = scale.get("assets") or {}
        for identifier, value in scale_assets.items():
            if not isinstance(value.get("nominal_height_cm"), (int, float)) or value["nominal_height_cm"] <= 0:
                errors.append(f"character_scale_invalid:{identifier}")
            row = next((item for item in rows if item['id'] == identifier), None)
            if not row or value.get('source_asset_id') != identifier:
                errors.append(f"character_scale_identity:{identifier}")
            elif value.get('source_sha256') not in {part['sha256'] for part in row['payload']}:
                errors.append(f"character_scale_payload:{identifier}")
    if anchors_path.is_file():
        anchors = json.loads(anchors_path.read_text(encoding="utf-8")).get("assets", {})
        for source_id, registration in anchors.items():
            matches = []
            for row in rows:
                if row.get("source_id") != source_id:
                    continue
                record_path = root / row.get("portable_record", "")
                if not record_path.is_file():
                    continue
                record = json.loads(record_path.read_text(encoding="utf-8"))
                recorded = record.get("registration") or (record.get("asset") or {}).get("registration") or {}
                if recorded == registration and canonical_revision(record) == row.get("revision"):
                    matches.append(row)
            if len(matches) != 1:
                errors.append(f"character_anchor_revision:{source_id}:{len(matches)}")
    if coverage_path.is_file():
        coverage = json.loads(coverage_path.read_text(encoding="utf-8"))
        for role_id, role in (coverage.get("roles") or {}).items():
            for pose, asset_id in (role.get("current_assets") or {}).items():
                if asset_id and asset_id not in ids:
                    errors.append(f"character_coverage_asset:{role_id}:{pose}:{asset_id}")
                elif asset_id:
                    row = next(row for row in rows if row["id"] == asset_id)
                    if row.get('curation', {}).get('status') in {'superseded', 'needs_rebuild'}:
                        errors.append(f"character_coverage_withdrawn:{role_id}:{pose}:{asset_id}")
                    wanted = anchors.get(row.get('source_id')) if anchors_path.is_file() else None
                    record = json.loads((root / row['portable_record']).read_text(encoding='utf-8'))
                    recorded = record.get('registration') or (record.get('asset') or {}).get('registration') or {}
                    if wanted and recorded != wanted:
                        errors.append(f"character_coverage_stale_anchors:{role_id}:{pose}:{asset_id}")
    # Optional collections guard resource identity, not creative field completion.
    medical_coverage = root / 'collections/medical-coverage.json'
    active_rows_by_source = {
        row['source_id']: row for row in rows if available(effective_row(row, curation))
    }
    if medical_coverage.is_file():
        current_sources = set(active_rows_by_source)
        for scenario in json.loads(medical_coverage.read_text(encoding="utf-8")).get('scenarios', []):
            for source_id in scenario.get('existing_source_ids', []):
                if source_id not in current_sources:
                    errors.append(f"medical_coverage_source:{scenario['id']}:{source_id}")
    papercut_coverage_path = root / "collections/papercut-coverage.json"
    if papercut_coverage_path.is_file():
        pcov = json.loads(papercut_coverage_path.read_text(encoding="utf-8"))
        if pcov.get("schema") != "mac_papercut_coverage/v1" or (pcov.get("style_contract") or {}).get("style_id") != "papercut_theatre":
            errors.append("papercut_coverage_schema_invalid")
        counted_total = 0
        counted_covered = 0
        for group_id, group in (pcov.get("slot_matrix") or {}).items():
            for slot in group.get("slots", []):
                counted_total += 1
                st = slot.get("status")
                cur_sids = slot.get("current_source_ids") or []
                cur_aids = slot.get("current_asset_ids") or []
                if st == "covered":
                    counted_covered += 1
                    if not cur_sids or len(cur_sids) != len(slot.get("target_source_ids") or []):
                        errors.append(f"papercut_coverage_incomplete_slot:{group_id}:{slot.get('id')}")
                for sid in cur_sids:
                    matched_row = active_rows_by_source.get(sid)
                    if not matched_row or "papercut_theatre" not in seq((matched_row.get("discovery") or {}).get("style")):
                        errors.append(f"papercut_coverage_missing_source:{group_id}:{slot.get('id')}:{sid}")
                for aid in cur_aids:
                    if aid not in ids:
                        errors.append(f"papercut_coverage_missing_asset:{group_id}:{slot.get('id')}:{aid}")
        summary = pcov.get("summary") or {}
        if summary.get("total_slots") != counted_total or summary.get("covered_slots") != counted_covered:
            errors.append(f"papercut_coverage_summary_stale:{summary.get('covered_slots')}/{summary.get('total_slots')}!={counted_covered}/{counted_total}")
        active_papercut_sids = {
            sid for sid, mrow in active_rows_by_source.items()
            if "papercut_theatre" in seq((mrow.get("discovery") or {}).get("style"))
        }
        if summary.get("active_papercut_assets") is not None and summary.get("active_papercut_assets") != len(active_papercut_sids):
            errors.append(f"papercut_coverage_active_count_stale:{summary.get('active_papercut_assets')}!={len(active_papercut_sids)}")

    # Verify active papercut_theatre pair_group_id closure, identical canvas size, and non-empty aliases
    papercut_pair_groups: dict[str, list[dict]] = {}
    for sid, mrow in active_rows_by_source.items():
        mdisc = mrow.get("discovery") or {}
        if "papercut_theatre" not in seq(mdisc.get("style")):
            continue
        aliases_list = mdisc.get("aliases")
        if not isinstance(aliases_list, list) or not any(isinstance(a, str) and a.strip() for a in aliases_list):
            errors.append(f"papercut_missing_aliases:{mrow.get('id')}")
        pg_id = mdisc.get("pair_group_id")
        if pg_id:
            papercut_pair_groups.setdefault(str(pg_id), []).append(mrow)
    for pg_id, members in sorted(papercut_pair_groups.items()):
        roles = {(m.get("discovery") or {}).get("state_role") for m in members}
        if len(members) < 2 or "pathology" not in roles or not ({"normal", "relieved"} & roles):
            errors.append(f"papercut_pair_group_incomplete:{pg_id}:{sorted(str(x) for x in roles)}")
        canvas_sizes: set[tuple[int, int]] = set()
        for m in members:
            rec_rel = m.get("portable_record")
            if rec_rel and (root / rec_rel).is_file():
                rec_obj = json.loads((root / rec_rel).read_text(encoding="utf-8"))
                img_sz = (rec_obj.get("alpha_measurement") or {}).get("image_size")
                if isinstance(img_sz, list) and len(img_sz) == 2:
                    canvas_sizes.add((int(img_sz[0]), int(img_sz[1])))
        if len(canvas_sizes) > 1:
            errors.append(f"papercut_pair_group_canvas_size_mismatch:{pg_id}:{sorted(canvas_sizes)}")
    for filename, field in [('assemblies.json', 'assemblies'), ('event-kits.json', 'kits')]:
        source = root / 'collections' / filename
        if not source.is_file():
            continue
        for collection in json.loads(source.read_text(encoding="utf-8")).get(field, []):
            for part in collection.get('parts', []):
                if part.get('asset_id') not in ids:
                    errors.append(f"collection_resource:{filename}:{part.get('asset_id')}")
                else:
                    member = next(row for row in rows if row['id'] == part['asset_id'])
                    if not available(effective_row(member, curation)):
                        errors.append(f"collection_withdrawn:{filename}:{collection['id']}:{member['id']}")
                    if part.get('revision') != member['revision'] or part.get('source_id') != member['source_id']:
                        errors.append(f"collection_identity:{filename}:{collection['id']}:{member['id']}")
            preview = collection.get('preview_asset_id')
            if preview and preview not in {part.get('asset_id') for part in collection.get('parts', [])}:
                errors.append(f"collection_preview_not_member:{filename}:{collection['id']}")
    result = {
        "schema": "medical_video_asset_verify/v1",
        "status": "passed" if not errors else "diagnostic",
        "assets": len(rows), "asset_identities": len(source_revisions),
        "registered_versions": len(rows), "reference_versions": 0, "payload_files": payloads,
        'remote_payloads_not_verified': remote_payloads,
        'verification_scope': 'metadata_and_local_payloads' if args.metadata_only else 'all_payloads',
        "historical_invalid_revisions_excluded": historical_invalid_revisions,
        "errors": errors,
        "drifted_files": drifted_files,
        "note": "仅证明登记、载荷和哈希一致；不证明艺术、连续动作、听感、医学或发布质量",
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not errors else 2


if __name__ == "__main__":
    raise SystemExit(main())
