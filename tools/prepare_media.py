#!/usr/bin/env python3
"""Prepare the same lossless revision for intake, project use and full exports."""
from __future__ import annotations

import argparse, json, subprocess
from pathlib import Path
from _kit import load_json
from media_store import ROOT, contained, fetch, select, storage
from optimize_media import POLICY, prepare_asset, rewrite


def prepare(root, identifier, cache=None, *, offline=False, max_bytes=None, runtime_only=False):
    root = Path(root); rows = select(root, [identifier], include_legacy=True)
    row = next((it for it in rows if it["id"] == identifier), None)
    if row is None: raise ValueError("需要精确素材版本 ID")
    if storage(root).get("delivery_policy"): return {"status": "already_prepared", "row": row}
    req = [p for p in row["payload"] if not runtime_only or p.get("role") != "sample"] or row["payload"]
    resolved = fetch(root, rows, cache, offline=offline, max_bytes=max_bytes, runtime_only=runtime_only)["resolved"] if any(not contained(root, p["path"]).is_file() for p in req) else {}
    res = prepare_asset(root, row, cache, resolved, runtime_only=runtime_only)
    if scale := load_json(root / "collections/character-scale.json", {}).get("assets", {}).get(identifier):
        res["human_scale"] = rewrite(scale, {identifier: res["row"]["id"], row["revision"]: res["row"]["revision"], **res["hash_map"]})
    return {"status": "prepared", "policy": POLICY, "source_asset_id": identifier, **res}


def main():
    ap = argparse.ArgumentParser(description=__doc__); ap.add_argument("--root", type=Path, default=ROOT); ap.add_argument("--id", required=True); ap.add_argument("--cache", type=Path)
    ap.add_argument("--offline", action="store_true"); ap.add_argument("--runtime-only", action="store_true"); ap.add_argument("--max-bytes", type=int); a = ap.parse_args()
    try: res = prepare(a.root, a.id, a.cache, offline=a.offline, max_bytes=a.max_bytes, runtime_only=a.runtime_only)
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        print(json.dumps({"status": "diagnostic", "reason": str(err)}, ensure_ascii=False)); raise SystemExit(2)
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__": main()
