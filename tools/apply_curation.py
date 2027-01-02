#!/usr/bin/env python3
"""Project exact-version curation into the catalog for existing consumers."""
import argparse, json
from pathlib import Path
from _kit import write_jsonl
from query_assets import ROOT, all_catalog_rows, effective_row, load_curation


def apply(root=ROOT, check=False):
    root = Path(root); decisions = load_curation(root); rows = all_catalog_rows(root)
    projected = [effective_row(row, decisions) for row in rows]
    changed = [row["id"] for row, upd in zip(rows, projected) if row != upd]
    if changed and not check: write_jsonl(root / "catalog/assets.jsonl", projected)
    return changed


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__); ap.add_argument("--root", type=Path, default=ROOT); ap.add_argument("--check", action="store_true"); a = ap.parse_args()
    changed = apply(a.root, a.check)
    print(json.dumps({"status": "stale" if changed and a.check else "updated" if changed else "unchanged", "changed": changed}, ensure_ascii=False))
    raise SystemExit(2 if changed and a.check else 0)
