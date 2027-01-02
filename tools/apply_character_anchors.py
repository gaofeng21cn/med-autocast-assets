#!/usr/bin/env python3
"""Apply reviewed character anchors to immutable package records as new revisions."""
from __future__ import annotations

import argparse, copy, hashlib, json
from pathlib import Path
from _kit import ROOT, atomic_write_json, read_json, read_jsonl, sha256_file, write_jsonl

digest, read, write = sha256_file, read_json, atomic_write_json


def canonical_revision(record: dict) -> str:
    body = {k: v for k, v in record.items() if k not in {"schema", "revision"}}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]


def apply(root: Path = ROOT, check: bool = False) -> dict:
    anchors = read_json(root / "collections/character-anchors.json").get("assets", {})
    rows = read_jsonl(root / "catalog/assets.jsonl"); changed, missing, current = [], [], {}
    for sid, reg in anchors.items():
        cands = [it for it in rows if it.get("source_id") == sid]
        if not cands: missing.append(sid); continue
        matching = [c for c in cands if ((rec := read_json(root / c["portable_record"])).get("registration") or (rec.get("asset") or {}).get("registration") or {}) == reg and canonical_revision(rec) == c["revision"]]
        if matching: current[sid] = matching[-1]["id"]; continue
        row = cands[-1]; record = read_json(root / row["portable_record"]); changed.append(sid)
        if check: continue
        pmap = {}
        for it in record["files"]:
            mapped = next((p for p in row["payload"] if p["path"].endswith("/" + it["path"])), None)
            if not mapped: raise ValueError(f"缺少旧载荷映射: {sid}:{it['path']}")
            old = (root / mapped["path"]).resolve()
            if not old.is_file() or sha256_file(old) != it["sha256"]: raise ValueError(f"旧载荷不可读或哈希不一致: {sid}:{it['path']}")
            pmap[it["path"]] = old
        upd = copy.deepcopy(record); upd.pop("revision", None); upd["registration"] = reg
        if isinstance(upd.get("asset"), dict): upd["asset"]["registration"] = reg
        rev = canonical_revision(upd); upd["revision"] = rev
        dest, dpay = root / "records/paper-theatre" / sid / rev, root / "payloads/paper-theatre" / sid / rev
        if dest.exists(): raise ValueError(f"目标版本已存在: {sid}@{rev}")
        dest.mkdir(parents=True); mpaths = {}
        for it in record["files"]:
            data = pmap[it["path"]].read_bytes()
            for base in (dest, dpay): (base / it["path"]).parent.mkdir(parents=True, exist_ok=True); (base / it["path"]).write_bytes(data)
            mpaths[it["path"]] = (dpay / it["path"]).relative_to(root).as_posix()
        rf = dest / "record.json"; atomic_write_json(rf, upd); nr = copy.deepcopy(row)
        nr.update(id=f"paper:{sid}@{rev}", revision=rev, portable_record=rf.relative_to(root).as_posix(), portable_record_sha256=sha256_file(rf), content_bounds=upd.get("content_bounds"), content_bounds_format=upd.get("content_bounds_format"))
        if isinstance(nr.get("provenance"), dict): nr["provenance"]["record_ref"] = nr["portable_record"]
        for p in nr["payload"]:
            m = next((it for it in record["files"] if p["path"].endswith("/" + it["path"])), None)
            if not m: raise ValueError(f"缺少载荷映射: {sid}:{p['path']}")
            p["path"] = mpaths[m["path"]]
        rows.append(nr); current[sid] = nr["id"]
    if check: return {"status": "passed" if not changed and not missing else "stale", "changed": changed, "missing": missing, "current": current}
    cur_p = root / "collections/curation.json"; cur = read_json(cur_p)
    for r in rows:
        if r.get("source_id") in anchors and canonical_revision(read_json(root / r["portable_record"])) != r["revision"]:
            r["curation"] = cur["assets"][r["id"]] = {"status": "superseded", "reason": "旧锚点修订未按 animation_element/v1 载荷身份计算，无法精确导入；使用覆盖表中的修正版。", "replacement_id": current.get(r["source_id"])}
    atomic_write_json(cur_p, cur); write_jsonl(root / "catalog/assets.jsonl", rows)
    dp = root / "collections/discovery.json"; dd = read_json(dp)
    for r in rows:
        if r["source_id"] in anchors and r.get("discovery"): dd["assets"][r["source_id"]] = r["discovery"]
    atomic_write_json(dp, dd); cp = root / "collections/character-coverage.json"; cov = read_json(cp); by_id = {r["id"]: r["source_id"] for r in rows}
    for role in cov.get("roles", {}).values():
        for pose, aid in role.get("current_assets", {}).items():
            if (sid := by_id.get(aid, aid)) in current: role["current_assets"][pose] = current[sid]
    atomic_write_json(cp, cov)
    return {"status": "updated" if changed else "unchanged", "changed": changed, "missing": missing, "current": current}


def main() -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("--root", type=Path, default=ROOT); ap.add_argument("--check", action="store_true"); a = ap.parse_args()
    res = apply(a.root.resolve(), a.check); print(json.dumps(res, ensure_ascii=False, indent=2)); return 0 if res["status"] in {"updated", "unchanged", "passed"} else 2


if __name__ == "__main__": raise SystemExit(main())
