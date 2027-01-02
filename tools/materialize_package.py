#!/usr/bin/env python3
"""Prepare or check the asset package and its offline export."""
import argparse, hashlib, json, shutil
from pathlib import Path
from _kit import atomic_write_json, load_json, read_json
from media_store import ROOT, contained, read, storage
from query_assets import all_catalog_rows, effective_row, load_curation, select_versions, seq

PACKAGE_MANIFEST, OFFLINE_DIGEST, RUNTIME_PROFILES = "opl-package.json", "contracts/offline-content.json", {"papercut", "papercut-studio"}


def read_package_manifest(root):
    m = read(Path(root) / PACKAGE_MANIFEST)
    if m.get("schema_version") != "opl.package.v2" or m.get("identity", {}).get("id") != "mac-media-assets" or not m["identity"].get("version"):
        raise ValueError("素材包必须使用 opl.package.v2，且包含素材库身份和版本")
    return m


def verify_remote_source(root, rows, spec):
    from media_store import locate, source_url
    rem = {it["path"]: it for r in rows if r["source_id"] not in spec.get("bundled_source_ids", []) for it in r["payload"]}
    for it in [v for v in rem.values() if v.get("storage") == "object"]:
        if locate(root, it) is None: source_url(spec, it)
    non_obj = [v for v in rem.values() if v.get("storage") != "object"]
    if non_obj: source_url(spec, non_obj[0])


def collection_docs_evidence_refs(root):
    refs = set()
    def _walk(node):
        if isinstance(node, dict):
            if isinstance(ref := node.get("evidence_ref"), str) and (rel := ref.split("#", 1)[0]).startswith("docs/"): refs.add(rel)
            for v in node.values(): _walk(v)
        elif isinstance(node, list):
            for v in node: _walk(v)
    if (cdir := root / "collections").is_dir():
        for p in cdir.glob("*.json"): _walk(load_json(p, {}))
    return refs


def package_paths(root=ROOT, profile="catalog", rows=None):
    root = Path(root); bundled = set(storage(root).get("bundled_source_ids", []))
    rows = all_catalog_rows(root) if rows is None else rows
    paths = {PACKAGE_MANIFEST, "plugin.json", ".codex-plugin/plugin.json", ".agents/plugins/marketplace.json", "catalog/assets.jsonl"}
    disc = load_json(root / "collections/discovery.json", {}).get("assets", {}) if (root / "collections/discovery.json").is_file() else {}
    cur = load_curation(root); active = [effective_row(r, cur) for r in select_versions(root, rows)]
    pc_ids = {r["id"] for r in active if "papercut_theatre" in seq(disc.get(r["source_id"], r.get("discovery", {})).get("style"))}
    au_ids = {r["id"] for r in active if "shared_audio" in seq(disc.get(r["source_id"], r.get("discovery", {})).get("style"))}
    bd_ids = {r["id"] for r in active if r["source_id"] in bundled}
    rt_ids = pc_ids | (au_ids if profile == "papercut-studio" else set())
    paths.update(r["portable_record"] for r in rows if profile in {"catalog", "full"} or r["id"] in bd_ids or r["id"] in pc_ids or (profile == "papercut-studio" and r["id"] in au_ids))
    paths.update(p["path"] for r in rows for p in r["payload"] if profile == "full" or (profile == "catalog" and r["source_id"] in bundled) or (profile in RUNTIME_PROFILES and (r["id"] in bd_ids or (r["id"] in rt_ids and p.get("role") != "sample"))))
    if icon := read_json(root / PACKAGE_MANIFEST)["identity"].get("icon"): paths.add(icon.removeprefix("./"))
    ev = collection_docs_evidence_refs(root)
    paths.update(str(p.relative_to(root)) for f in ("skills", "tools", "catalog", "collections", "schemas") for p in (root / f).rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.name != ".DS_Store" and p.suffix != ".pyc")
    paths.update(str(p.relative_to(root)) for p in (root / "docs").rglob("*") if p.is_file() and (p.suffix == ".md" or str(p.relative_to(root)) in ev))
    return sorted(paths)


def content_digest(root, paths):
    h = hashlib.sha256()
    for name in paths:
        enc = name.encode("utf-8")
        with contained(root, name).open("rb") as fh:
            h.update(len(enc).to_bytes(8, "big")); h.update(enc); h.update(fh.seek(0, 2).to_bytes(8, "big")); fh.seek(0)
            for b in iter(lambda: fh.read(1 << 20), b""): h.update(b)
    return "sha256:" + h.hexdigest()


def materialize(root=ROOT, check=False, profile="catalog"):
    root = Path(root); read_package_manifest(root)
    if profile == "catalog" and (root / ".git").exists():
        from repository_media import audit, reconcile
        res = audit(root) if check else reconcile(root)
        if res.get("errors"):
            if check: return False
            raise ValueError("仓库媒体处理未完成：" + "; ".join(res["errors"]))
    rows = all_catalog_rows(root); paths = package_paths(root, profile, rows)
    if profile == "catalog": verify_remote_source(root, rows, storage(root))
    if miss := [n for n in paths if not contained(root, n).is_file()]:
        if check: return False
        raise ValueError("包缺少文件：" + ", ".join(miss))
    dp = root / OFFLINE_DIGEST
    if check: return profile not in {"full", "papercut", "papercut-studio"} or (dp.is_file() and read(dp) == {"digest": content_digest(root, paths)})
    if profile in {"full", "papercut", "papercut-studio"}: atomic_write_json(dp, {"digest": content_digest(root, paths)})
    return True


def export(root, destination, profile="catalog", cache=None):
    dst = destination.resolve()
    if dst.exists() or dst.is_relative_to(root.resolve()): raise ValueError("导出目标须是库外尚不存在的目录")
    if (root / ".git").exists(): materialize(root)
    rows = all_catalog_rows(root); paths = package_paths(root, profile, rows); parts = {p["path"]: p for r in rows for p in r["payload"]}
    from media_store import fetch as fetch_media, locate
    miss_rows = [r for r in rows if r["portable_record"] in paths and any(p["path"] in paths and not (root / p["path"]).is_file() and locate(root, p, cache) is None for p in r["payload"])]
    if miss_rows:
        bundled = set(storage(root).get("bundled_source_ids", []))
        rt = [r for r in miss_rows if profile in RUNTIME_PROFILES and r["source_id"] not in bundled]; rt_ids = {r["id"] for r in rt}
        if rt: fetch_media(root, rt, cache, runtime_only=True)
        if comp := [r for r in miss_rows if r["id"] not in rt_ids]: fetch_media(root, comp, cache)
    paths.extend(o for o in ("README.md", "README.en.md", "LICENSE", "NOTICE") if (root / o).is_file())
    for val in paths:
        t = contained(dst, val); t.parent.mkdir(parents=True, exist_ok=True); src = contained(root, val)
        if not src.is_file():
            src = locate(root, parts[val], cache) if val in parts else None
            if src is None: raise ValueError("导出缺少已登记媒体：" + val)
        shutil.copy2(src, t)
    if profile in {"full", "papercut", "papercut-studio"}:
        spec = storage(dst); spec["profile"] = profile; atomic_write_json(dst / "catalog/media-storage.json", spec); materialize(dst, profile=profile)
        if profile == "full" and spec.get("offline_media_optimization") and not spec.get("delivery_policy"):
            from optimize_media import optimize; optimize(dst, cache=cache)
    else: materialize(dst, profile=profile)
    actual = [p for p in dst.rglob("*") if p.is_file()]; uniq = {(p.stat().st_dev, p.stat().st_ino): p for p in actual}
    return {"directory": str(dst), "files": len(actual), "bytes": sum(p.stat().st_size for p in uniq.values()), "referenced_file_bytes": sum(p.stat().st_size for p in actual)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--check", action="store_true"); ap.add_argument("--profile", choices=["catalog", "papercut", "papercut-studio", "full"], default="catalog"); ap.add_argument("--export", type=Path); a = ap.parse_args()
    if a.profile in {"full", "papercut", "papercut-studio"} and not a.export: ap.error("离线素材包使用 --profile papercut|papercut-studio|full --export <新目录>")
    ok = materialize(check=a.check) if a.profile == "catalog" else True; res = {"status": "passed" if ok else "stale", "creative_approval": False, "profile": a.profile}
    if a.export and ok: res["export"] = export(ROOT, a.export, a.profile)
    print(json.dumps(res)); raise SystemExit(0 if ok else 2)
