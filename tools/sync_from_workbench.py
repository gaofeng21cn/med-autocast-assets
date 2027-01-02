#!/usr/bin/env python3
"""Build a unified, content-addressed local projection from the workbench asset libraries."""
from __future__ import annotations

import argparse, json, os, shutil, subprocess
from datetime import datetime, timezone
from pathlib import Path
from _kit import ROOT, WITHDRAWN_STATUSES, atomic_write_json, atomic_write_text, read_json, read_jsonl, sha256_file, write_jsonl
from query_assets import effective_row, load_curation

read, sha = read_json, sha256_file
SERIES_FILE = ROOT / "collections/series.json"
LEGACY_CAT_MAP = {"food": "lifestyle", "scenery": "stage", "environment": "stage", "care_handover": "care", "medical_prop": "monitoring", "props": "lifestyle"}
canonical_series = lambda v, aliases: aliases.get(v, v) if v else None
public_reusable = lambda rec: rec.get("kind") != "brand" and (rec.get("reuse_scope") or {}).get("kind") != "author" and not (rec.get("source") or {}).get("sample_has_brand")


def clone(src: Path, dst: Path) -> str:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        if dst.is_file() and sha256_file(dst) == sha256_file(src): return "existing"
        dst.unlink()
    try: os.link(src, dst); return "hardlink"
    except OSError: shutil.copy2(src, dst); return "copy"


def boundary(kind, record=None):
    rec = record or {}; rv = rec.get("review", {}) or rec.get("visual_review", {}) or {}; mr = rec.get("medical_review")
    return {"admission": rec.get("status", "review_candidate"), "motion": rv.get("full_motion", "pending") if isinstance(rv, dict) else "pending", "medical": mr.get("status", "pending") if isinstance(mr, dict) else (mr or "pending"), "listening": "pending" if kind in ("audio", "music_score") else "not_applicable", "quality_debt": rec.get("quality_debt", [])}


def paper_rows(workspace: Path, out: Path, cache=None, preparation=None, selected_ids=None):
    root = workspace / "assets/paper-theatre"; cat = read_json(root / "catalog.json"); rows = []
    excl = read_json(out / "collections/exclusions.json").get("items", {}) if (out / "collections/exclusions.json").is_file() else {}
    asmt = read_json(root / "curation.json").get("assets", {}) if (root / "curation.json").is_file() else {}
    from optimize_media import prepare_asset
    for it in cat.get("items", []):
        rp = root / it["record"]; rec = read_json(rp); rev = rec.get("revision", it.get("revision", "unknown")); eid = f"paper:{rec['id']}@{rev}"
        if selected_ids and rec["id"] not in selected_ids and eid not in selected_ids: continue
        if not public_reusable(rec) or eid in excl or asmt.get(eid, {}).get("status") in WITHDRAWN_STATUSES or rec.get("status") == "reference_only": continue
        payload = []
        for f in rec.get("files", []):
            if not (src := rp.parent / f["path"]).is_file(): continue
            rel = Path("payloads/paper-theatre") / rec["id"] / rev / f["path"]; clone(src, out / rel)
            payload.append({"path": str(rel), "role": f.get("role", "payload"), "sha256": f.get("sha256") or sha256_file(src), "bytes": f.get("bytes", src.stat().st_size)})
        rrel = Path("records/paper-theatre") / rec["id"] / rev / "record.json"; atomic_write_json(out / rrel, rec); src_m = rec.get("source", {})
        row = {"id": eid, "portable_record": str(rrel), "portable_record_sha256": sha256_file(out / rrel), "source_id": rec["id"], "revision": rec.get("revision", it.get("revision")), "kind": rec.get("kind", "image"), "title": rec.get("title", rec["id"]), "payload": payload, "provenance": {"source_type": (src_m.get("original_manifest") or {}).get("source_type", src_m.get("kind", "workbench_registered")), "source_ref": src_m, "record_ref": str(rp.relative_to(workspace))}, "review_boundary": boundary(rec.get("kind"), rec), "reuse_scope": rec.get("reuse_scope", {"kind": "unclassified"}), "content_bounds": rec.get("content_bounds"), "content_bounds_format": rec.get("content_bounds_format"), "tags": rec.get("tags", []), "usage": rec.get("usage", []), "asset_bundle": rec.get("asset_bundle", []), "assembly": rec.get("assembly"), "discovery": rec.get("discovery", {})}
        try: deliv = {"source_asset_id": eid, "status": "prepared", "asset_id": prepare_asset(out, row, cache)["row"]["id"]}
        except (OSError, ValueError, subprocess.SubprocessError) as err: deliv = {"source_asset_id": eid, "status": "diagnostic", "reason": str(err), "source_preserved": True}
        if preparation is not None: preparation.append(deliv)
        rows.append(row)
    return rows


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--workspace", type=Path, required=True); ap.add_argument("--root", type=Path, default=ROOT); ap.add_argument("--cache", type=Path); ap.add_argument("--id", dest="selected_ids", action="append", default=[]); a = ap.parse_args()
    ws, out = a.workspace.resolve(), a.root.resolve(); out.mkdir(parents=True, exist_ok=True); existing = {r["id"]: r for r in (read_jsonl(out / "catalog/assets.jsonl") if (out / "catalog/assets.jsonl").is_file() else [])}
    prep: list[dict] = []; inc = paper_rows(ws, out, a.cache, prep, set(a.selected_ids) if a.selected_ids else None); existing.update({r["id"]: r for r in inc})
    rows, cur = list(existing.values()), load_curation(out)
    excl = read_json(out / "collections/exclusions.json").get("items", {}) if (out / "collections/exclusions.json").is_file() else {}
    vcats = {c["id"] for c in read_json(out / "collections/taxonomy.json").get("categories", [])} if (out / "collections/taxonomy.json").is_file() else set()
    def _norm(r, d):
        d = dict(d or {}); cat, kind, sid = d.get("category"), r.get("kind", ""), str(r.get("source_id") or "")
        if vcats and cat not in vcats: d["category"] = LEGACY_CAT_MAP.get(cat) or ("stage" if kind in {"environment", "environment_plate"} else "sfx" if kind == "audio" else "bgm" if kind == "music_score" else "motion" if kind == "motion_recipe" else "anatomy" if kind == "medical_cutout" else "characters" if sid.startswith("character_") or "sit_pose" in sid else "lifestyle")
        st = [d["style"]] if isinstance(d.get("style"), str) else list(d.get("style") or [])
        d["style"] = st or (["papercut_theatre"] if "_papercut_" in sid or sid.endswith("_papercut") else ["shared_audio"] if kind in {"audio", "music_score"} else ["paper_collage"]); return d
    for r in rows:
        if r["id"] in cur:
            r.update(effective_row(r, cur))
            if cur[r["id"]].get("display_title"): r["title"] = cur[r["id"]]["display_title"]
    dp = out / "collections/discovery.json"; dcfg = read_json(dp) if dp.is_file() else {"schema": "mac_asset_discovery/v1", "assets": {}}; disc = dcfg.setdefault("assets", {})
    for r in inc:
        if r.get("discovery") and r.get("source_id") not in disc: disc[r["source_id"]] = _norm(r, r["discovery"])
    if disc: atomic_write_json(dp, dcfg)
    aliases = read_json(SERIES_FILE).get("aliases", {}) if SERIES_FILE.is_file() else {}
    for r in rows:
        if r.get("source_id") in disc: r["discovery"] = _norm(r, disc[r["source_id"]])
        elif r.get("discovery"): r["discovery"] = _norm(r, r["discovery"])
        sc, src = r.get("reuse_scope") or {}, (r.get("provenance") or {}).get("source_ref") or {}
        cands = list(dict.fromkeys(v for v in (sc.get("series_id"), sc.get("series"), src.get("series_id"), src.get("series")) if v))
        r["series_ids"], r["canonical_series_id"] = cands, next((canonical_series(v, aliases) for v in cands if canonical_series(v, aliases)), None)
    active = sorted((r for r in rows if public_reusable({**r, "source": (r.get("provenance") or {}).get("source_ref") or {}}) and r.get("id") not in excl and (r.get("review_boundary") or {}).get("admission") != "reference_only" and (r.get("curation") or {}).get("status") not in WITHDRAWN_STATUSES), key=lambda x: x["id"])
    write_jsonl(out / "catalog/assets.jsonl", active); (out / "catalog/reference-assets.jsonl").unlink(missing_ok=True)
    by_k: dict[str, int] = {}; by_s: dict[str, int] = {}
    for x in active:
        by_k[x["kind"]] = by_k.get(x["kind"], 0) + 1
        if k := x.get("canonical_series_id"): by_s[k] = by_s.get(k, 0) + 1
    summary = {"schema": "medical_video_asset_sync/v1", "generated_at": datetime.now(timezone.utc).isoformat(), "workspace": str(ws), "asset_count": len({x["source_id"] for x in active}), "reference_count": 0, "registered_versions": len(active), "by_kind": by_k, "by_series": by_s, "payload_files": sum(len(x["payload"]) for x in active), "repo": str(out), "delivery_preparation": {"prepared": sum(p["status"] == "prepared" for p in prep), "diagnostics": [p for p in prep if p["status"] != "prepared"]}}
    atomic_write_json(out / "catalog/sync-readback.json", summary); atomic_write_text(out / "catalog/README.md", "# 统一资产登记\n\n`assets.jsonl` 登记当前可复用元素，每行一个精确资产版本。真实载荷路径相对于仓库根；来源、许可、部件用途与当前审查范围随记录保管。\n")
    if (out / "opl-package.json").is_file():
        from materialize_package import materialize; materialize(out)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__": main()
