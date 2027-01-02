#!/usr/bin/env python3
"""Read-only semantic discovery. Curated facets assist progress, never approve a shot."""
from __future__ import annotations

import argparse, json, os, sys
from pathlib import Path
from _kit import KIND_ALIASES, ROOT, WITHDRAWN_STATUSES as WITHDRAWN, load_json, read_jsonl, sha256_file

load = load_json
seq = lambda v: v if isinstance(v, list) else [] if v is None else [v]
mapping = lambda v: v if isinstance(v, dict) else {}
all_catalog_rows = lambda root: read_jsonl(Path(root) / "catalog/assets.jsonl")
available = lambda row: row.get("curation", {}).get("status") not in WITHDRAWN and row.get("review_boundary", {}).get("admission") != "reference_only"
selection = lambda row: {"asset_id": row["id"], "revision": row["revision"], "record_ref": row.get("portable_record"), "record_sha256": row.get("portable_record_sha256"), "app_handoff": {"package_id": "mac-media-assets", "view_id": "mac-media-assets.review", "input": {"asset_id": row["id"], "revision": row["revision"]}}}


def load_curation(root):
    p = Path(root) / "collections/curation.json"
    if not p.exists(): return {}
    val = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(val, dict) or not isinstance(val.get("assets"), dict) or any(not isinstance(it, dict) or not isinstance(it.get("review_boundary", {}), dict) for it in val["assets"].values()): raise ValueError("策展登记缺少 assets 对象或存在无效决定")
    decs, mk = val["assets"], Path(root) / "offline-installation.json"
    if mk.is_file() and (src := (rc := json.loads(mk.read_text())).get("source_library_root")) and Path(src).resolve() != Path(root).resolve():
        origin = Path(src)
        if sha256_file(origin / "catalog/assets.jsonl") != rc.get("source_catalog_sha256"): raise ValueError("离线资料的来源索引已更新，请刷新安装")
        cur, al = load_curation(origin), load(Path(root) / "catalog/delivery-report.json", {}).get("aliases", {})
        for orig, enc in al.items():
            if orig in cur: decs[enc] = {**decs.get(enc, {}), **{k: cur[orig][k] for k in ("status", "reason", "review_boundary") if k in cur[orig]}}
    return decs


def effective_row(row, curation):
    res = dict(row); dec = curation.get(row.get("id"), row.get("curation", {}))
    if dec: res["curation"], res["review_boundary"] = dec, {**row.get("review_boundary", {}), **dec.get("review_boundary", {})}
    if row.get("delivery", {}).get("encoding_review") == "pending":
        b = dict(res.get("review_boundary", {})); b["encoding"] = "pending"; b["static"] = "pending" if row["kind"] not in {"audio", "music_score"} else b.get("static", "not_applicable")
        for f in ("static", "motion", "listening"):
            if b.get(f) not in (None, "not_applicable"): b[f] = "pending"
        res["review_boundary"] = b
    return res


def review(value, root=ROOT, workspace=None):
    if not isinstance(value, dict): raise ValueError("输入必须为对象")
    root = Path(root).resolve()
    if value.get("asset_id"):
        row = next((it for it in query(root, asset_id=value["asset_id"], include_withdrawn=True) if it["id"] == value["asset_id"]), None)
        if row is None: raise ValueError("需要精确素材 ID，不能用来源 ID 替代已选版本")
        if value.get("revision") != row["revision"]: raise ValueError("素材版本与已选记录不一致，请重新读取")
        p = (root / row["portable_record"]).resolve()
        if not p.is_relative_to(root): raise ValueError("素材记录越出已安装包")
        rec = json.loads(p.read_bytes())
        if rec.get("id") != row["source_id"] or rec.get("revision") != row["revision"]: raise ValueError("素材记录身份与目录不一致")
        return {"state": "ready", "data": {"items": [{**selection(row), "id": row["id"], "title": row["display_title"], "artifact_ref": str(p), "artifact_kind": "asset_record", "status": "available" if row["available_for_use"] else "withdrawn", "record": rec, "review_boundary": row.get("review_boundary", {}), "curation": row.get("curation", {}), "maturity": row["maturity"]}], "domain_quality_approved": False}}
    if not value.get("asset_record_path") or not workspace or not Path(workspace).is_absolute(): raise ValueError("选择精确素材和版本，或已登记工作区内的素材记录")
    base = Path(workspace).resolve(); p = (base / value["asset_record_path"]).resolve()
    if not p.is_relative_to(base): raise ValueError("素材记录越出已登记工作区")
    return {"state": "ready", "data": json.loads(p.read_text(encoding="utf-8"))}


def contribution_review(request, root=ROOT, workspace=None):
    if not isinstance(request, dict): raise ValueError("输入必须为对象")
    if request.get("package_id") not in (None, "mac-media-assets"): raise ValueError("素材库身份不一致")
    if not any(k in request for k in ("schema_version", "operation", "ref", "input")): return review(request, root, workspace)
    if request.get("schema_version") not in (None, "opl-package-app-contribution-request.v1"): raise ValueError("不支持的贡献请求版本")
    if request.get("operation", "read") != "read" or request.get("ref") != "mac.media.v1#review": raise ValueError("不支持的素材库贡献视图")
    try: res = review(request.get("input"), root, workspace)
    except (ValueError, OSError, KeyError, TypeError) as exc: res = {"state": "unavailable", "reason": str(exc)}
    return {"schema_version": "opl-package-app-contribution-response.v1", "package_id": "mac-media-assets", "operation": "read", "ref": request["ref"], "ok": True, "result": res}


def maturity(root, row):
    rec = load(root / row.get("portable_record", "__missing__"), {}); rv = rec.get("review") or {}; rb = row.get("review_boundary", {})
    st = rb.get("static", rv.get("static_alpha") or (rec.get("asset") or {}).get("visual_review", {}).get("status"))
    return {"source": "registered", "static": "reviewed" if st in {"checked_on_light_dark_contact_sheet", "checked_on_light_dark_color_composites", "passed"} else "pending", "assembly": "see_collection_samples", "sampled_visual": rb.get("sampled_visual", "pending"), "motion": rb.get("motion", "pending"), "medical": rb.get("medical", "pending"), "listening": rb.get("listening", "pending"), "current_shot": "pending"}


def select_versions(root, rows, *, all_versions=False):
    if all_versions: return rows
    anchors = load(Path(root) / "collections/character-anchors.json", {}).get("assets", {})
    cov_ids = {aid for role in (load(Path(root) / "collections/character-coverage.json", {}).get("roles") or {}).values() for aid in (role.get("current_assets") or {}).values() if aid}
    cur, grp = load_curation(root), {}
    for orig in rows:
        if available(r := effective_row(orig, cur)): grp.setdefault(r.get("source_id"), []).append(r)
    sel = []
    for sid, cands in grp.items():
        if exact := [r for r in cands if r.get("id") in cov_ids]: sel.append(exact[-1]); continue
        w = anchors.get(sid); m = [r for r in cands if ((rec := load(Path(root) / r.get("portable_record", "__missing__"), {})).get("registration") or (rec.get("asset") or {}).get("registration") or {}) == w] if w else []
        sel.append((m or cands)[-1])
    order = {r.get("id"): i for i, r in enumerate(rows)}; return sorted(sel, key=lambda r: order.get(r.get("id"), len(order)))


def query(root=ROOT, *, text=None, kind=None, series=None, scope=None, usable_for=None, author_id=None, include_author_assets=False, category=None, action=None, story_role=None, medium=None, collection=None, maturity_stage=None, layering=None, include_provenance=False, limit=None, character_role=None, pose=None, asset_id=None, all_versions=False, include_withdrawn=False, topic=None, system=None, patient_task=None, style=None, pack=None, pair_group=None, state_role=None):
    root = Path(root); pose = {"伸手": "reach", "接取": "reach", "递接": "reach", "伸手接取": "reach", "行走": "walk", "站立": "stand", "站姿": "stand", "坐姿": "seated", "坐下": "seated", "躺卧": "lying", "躺姿": "lying", "问诊": "seated_consult"}.get(pose, pose)
    aliases = load(root / "collections/series.json", {}).get("aliases", {})
    def _cs(nm):
        seen = set()
        while isinstance(nm, str) and nm in aliases and nm not in seen: seen.add(nm); nm = aliases[nm]
        return nm
    disc, cov, lcs = load(root / "collections/discovery.json", {}).get("assets", {}), load(root / "collections/character-coverage.json", {}), load(root / "collections/layer-contracts.json", {}).get("contracts", {})
    tax_d = load(root / "collections/taxonomy.json", {}); tax, med_sys = tax_d.get("categories", []), tax_d.get("medical_systems", [])
    cscale = load(root / "collections/character-scale.json", {}).get("assets", {})
    cats = {i["id"]: i["label"] for i in tax}; category = {i["label"]: i["id"] for i in tax}.get(category, category)
    sys_al = {str(n).casefold(): i["id"] for i in med_sys for n in (i.get("id"), i.get("label"), *i.get("aliases", [])) if n}
    req_sys = sys_al.get(str(system).casefold(), system) if system else None
    sys_terms = {str(system).casefold(), str(req_sys).casefold()} if system else set()
    if system and (ss := next((i for i in med_sys if i.get("id") == req_sys), None)): sys_terms.update(str(v).casefold() for v in (ss.get("label"), *ss.get("aliases", [])) if v)
    pitems = load(root / "collections/packs.json", {}).get("packs", [])
    pack = {al: i["id"] for i in pitems if isinstance(i, dict) for al in seq(i.get("aliases"))}.get(pack, pack)
    pdef = next((i for i in pitems if isinstance(i, dict) and i.get("id") == pack), None)
    if pack and not pack.startswith("specialty:") and pdef is None: return []
    spec_id = None
    if pack and pack.startswith("specialty:"):
        spec_id = sys_al.get((sn := pack.split(":", 1)[1]).casefold(), sn)
        if spec_id not in {i.get("id") for i in med_sys}: return []
        pack = "specialty"
    members = None
    if collection:
        if not (sel_c := next((i for i in load(root / "collections/assemblies.json", {}).get("assemblies", []) + load(root / "collections/event-kits.json", {}).get("kits", []) if i["id"] == collection), None)): return []
        members = {pt.get("asset_id") or pt["source_id"] for pt in sel_c.get("parts", [])}
    cur = load_curation(root); cat_rows = [effective_row(r, cur) for r in all_catalog_rows(root)]
    rows = select_versions(root, cat_rows, all_versions=all_versions or include_withdrawn or members is not None)
    if asset_id: rows = [r for r in cat_rows if r.get("id") == asset_id] or select_versions(root, [r for r in cat_rows if r.get("source_id") == asset_id], all_versions=False)
    role_aids, req_roles = None, set(); wants_mot = category == "motion" or kind == "motion_recipe" or action is not None
    if character_role or pose:
        role_aids = set()
        for rid, role in (cov.get("roles") or {}).items():
            if character_role and character_role.strip().casefold() not in {str(v).strip().casefold() for v in (rid, role.get("label", ""), *(role.get("aliases") or []))}: continue
            req_roles.add(rid)
            for pid, said in (role.get("current_assets") or {}).items():
                acc = {pid, cov.get("pose_labels", {}).get(pid)} | ({"stand"} if pid == "stand_explain" else {"seated"} if pid == "seated_consult" else set())
                if said and (not pose or pose in acc): role_aids.add(said)
    out, terms, has_ms = [], (text or "").casefold().split(), (root / "catalog/media-storage.json").is_file()
    for orig in rows:
        row, fields = dict(orig), dict(mapping(disc.get(orig.get("source_id"), orig.get("discovery", {}))))
        rmot = wants_mot and row.get("kind") == "motion_recipe" and fields.get("character_role") in req_roles and (not pose or pose in fields.get("poses", []))
        if role_aids is not None and row.get("id") not in role_aids and row.get("source_id") not in role_aids and not rmot: continue
        reuse = row.get("reuse_scope") or {}
        if (reuse.get("kind") == "author" and not include_author_assets and reuse.get("id") != author_id) or (not available(row) and not include_withdrawn) or (kind and row.get("kind") not in KIND_ALIASES.get(kind, {kind})) or (scope and reuse.get("kind") != scope): continue
        src = row.get("provenance", {}).get("source_ref") or {}
        svals = set(row.get("series_ids", [])) | {v for v in (row.get("canonical_series_id"), reuse.get("series_id"), reuse.get("series"), src.get("series_id"), src.get("series")) if v} | set(reuse.get("topics") or [])
        if (series and _cs(series) not in {_cs(v) for v in svals}) or (members is not None and row.get("id") not in members and row.get("source_id") not in members): continue
        if lc := mapping(lcs.get(row.get("source_id"))):
            fields["layer_contract"], fields["layering"] = lc, lc.get("layering")
            if fl := seq(lc.get("movable_layers")) + seq(lc.get("anchors")): fields["actions"] = list(dict.fromkeys(seq(fields.get("actions")) + fl))
        if layering and mapping(lcs.get(row.get("source_id"))).get("layering") != layering: continue
        if fields.get("geometry_revision") and fields["geometry_revision"] != row.get("revision"): fields.pop("visible_bounds", None); fields.pop("original_image_size", None)
        if category and fields.get("category") != category: continue
        if any(d and not any(t in str(v).casefold() for t in (sys_terms if k == "medical_systems" else {str(d).casefold()}) for v in seq(fields.get(k)) + (seq(fields.get("aliases")) if k == "actions" else [])) for d, k in ((action, "actions"), (story_role, "story_roles"), (topic, "topics"), (req_sys, "medical_systems"), (patient_task, "patient_tasks"))): continue
        if medium and medium not in seq(fields.get("medium")): continue
        rstyles = seq(fields.get("style")) or (["shared_audio"] if row.get("kind") in {"audio", "music_score"} else ["paper_collage"])
        if style and style not in rstyles: continue
        if pack:
            tier, raw_st = fields.get("pack_tier"), seq(fields.get("style"))
            if pack == "specialty" and ("papercut_theatre" not in raw_st or (spec_id not in seq(fields.get("medical_systems")) and tier != "papercut-core")): continue
            if pack in {"papercut", "papercut-core", "papercut-studio", "legacy-collage", "shared-audio"} and (not (set(raw_st) & set((pdef or {}).get("styles", []))) or (tier and (at := seq((pdef or {}).get("pack_tiers"))) and tier not in at)): continue
        if (pair_group and pair_group.casefold() not in str(fields.get("pair_group_id", "")).casefold()) or (state_role and fields.get("state_role") != state_role): continue
        rec = load(root / row.get("portable_record", "__missing__"), {})
        prim = "\n".join(map(str, [row.get("title", ""), row.get("source_id", ""), fields.get("display_title", "")] + seq(fields.get("aliases")))).casefold()
        sec = "\n".join(map(str, seq(row.get("tags")) + seq(fields.get("objects")) + seq(fields.get("topics")) + seq(fields.get("medical_systems")) + seq(fields.get("patient_tasks")) + seq(fields.get("mechanisms")) + seq(fields.get("audiences")) + seq(fields.get("story_roles")) + seq(fields.get("actions")) + seq(fields.get("style")) + seq(fields.get("layer_contract", {}).get("movable_layers")) + seq(fields.get("layer_contract", {}).get("anchors")) + [fields.get("layering", ""), cats.get(fields.get("category"), ""), fields.get("usage_notes", ""), rec.get("usage_notes", "")])).casefold()
        score, ok = 0, True
        for t in terms:
            if t in prim: score += 10
            elif t in sec: score += 3
            elif include_provenance and t in json.dumps(row.get("provenance", {}), ensure_ascii=False).casefold(): score += 1
            else: ok = False; break
        if not ok or (usable_for and usable_for.casefold() not in prim + "\n" + sec): continue
        row.update(discovery=fields, registration=rec.get("registration") or (rec.get("asset") or {}).get("registration") or {}, display_title=fields.get("display_title", row["title"]), maturity=maturity(root, row), available_for_use=available(row), selection=selection(row))
        if row.get("id") in cscale: row["human_scale"] = cscale[row["id"]]
        if has_ms:
            from media_store import locate
            pts, miss = [], {}
            for it in row.get("payload", []):
                pt = locate(root, it, verify=False); pts.append({"path": it["path"], "resolved_path": str(pt) if pt else None})
                if pt is None: miss[it["sha256"]] = it["bytes"]
            row["storage"] = {"profile": load(root / "catalog/media-storage.json", {}).get("profile", "catalog"), "files": pts, "download_bytes": sum(miss.values()), "fetch_required": bool(miss)}
        if maturity_stage and row["maturity"].get(maturity_stage) not in {"reviewed", "passed"}: continue
        row["search_match"] = {"score": score, "source": "curated_names_and_use" if not include_provenance else "curated_with_provenance"}; out.append(row)
    ord_m = {"normal": 0, "relieved": 1, "pathology": 2}
    out.sort(key=(lambda r: (str(r.get("discovery", {}).get("pair_group_id", "")).casefold(), ord_m.get(r.get("discovery", {}).get("state_role"), 9), r["source_id"])) if pair_group else (lambda r: (-r["search_match"]["score"], r["display_title"])) if text else (lambda r: r.get("display_title", r.get("title", ""))))
    return out[:limit] if limit is not None else out


def main():
    ap = argparse.ArgumentParser()
    for nm in ("query", "kind", "series", "scope", "usable-for", "author-id", "category", "action", "story-role", "medium", "style", "collection", "maturity", "layering", "character-role", "pose", "id", "topic", "system", "patient-task", "pack", "pair-group", "state-role"): ap.add_argument("--" + nm)
    ap.add_argument("--limit", type=int)
    for f in ("--include-provenance", "--include-author-assets", "--include-reference", "--all-versions", "--include-withdrawn", "--json", "--app-review"): ap.add_argument(f, action="store_true")
    a = ap.parse_args()
    if a.app_review:
        try: res = contribution_review(json.load(sys.stdin), workspace=os.environ.get("OPL_PROFILE_WORKSPACE"))
        except (ValueError, OSError, KeyError, TypeError, json.JSONDecodeError) as exc: res = {"schema_version": "opl-package-app-contribution-response.v1", "package_id": "mac-media-assets", "operation": "read", "ref": "mac.media.v1#review", "ok": True, "result": {"state": "unavailable", "reason": str(exc)}}
        print(json.dumps(res, ensure_ascii=False)); return
    rows = query(text=a.query, kind=a.kind, series=a.series, scope=a.scope, usable_for=a.usable_for, author_id=a.author_id, include_author_assets=a.include_author_assets, category=a.category, action=a.action, story_role=a.story_role, medium=a.medium, collection=a.collection, maturity_stage=a.maturity, layering=a.layering, include_provenance=a.include_provenance, limit=a.limit, character_role=a.character_role, pose=a.pose, asset_id=a.id, all_versions=a.all_versions, include_withdrawn=a.include_withdrawn, topic=a.topic, system=a.system, patient_task=a.patient_task, style=a.style, pack=a.pack, pair_group=a.pair_group, state_role=a.state_role)
    print(json.dumps(rows, ensure_ascii=False, indent=2) if a.json else "\n".join(["id\tcategory\ttitle\tmedium\tlayering\tcurrent_shot"] + ["\t".join([r["id"], r["discovery"].get("category", "待策展"), r["display_title"], ", ".join(map(str, seq(r["discovery"].get("medium")))), r["discovery"].get("layering", ""), r["maturity"]["current_shot"]]) for r in rows]))


if __name__ == "__main__": main()
