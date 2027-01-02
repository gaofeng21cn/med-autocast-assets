#!/usr/bin/env python3
"""Own the optional pure papercut-studio offline accelerator pack of this Package."""
from __future__ import annotations

import argparse, hashlib, json, os, re, shutil, subprocess, sys, tarfile, tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen
from _kit import atomic_write_json, load_json, read_jsonl, sha256_file, write_jsonl
from materialize_package import content_digest, materialize, package_paths, read_package_manifest
from media_store import ROOT, cache_root, contained, locked, matches, read, sha, storage
from query_assets import available, effective_row, load_curation, select_versions, seq

SUPPLEMENTAL_PROFILE_ID = "papercut-studio"
ACCEPTED_PROFILES = {SUPPLEMENTAL_PROFILE_ID, "offline"}
index_identity = lambda root=ROOT: sha256_file(Path(root) / "catalog/assets.jsonl")
installation_identity = lambda cat_d, core_d, ver, prof=SUPPLEMENTAL_PROFILE_ID: hashlib.sha256((cat_d + core_d + ver + ("" if prof in ACCEPTED_PROFILES else f":{prof}")).encode()).hexdigest()
supplemental_receipt_path = lambda cache, prof=SUPPLEMENTAL_PROFILE_ID: Path(cache) / f"opl-supplemental-{prof}.json"
_remove_supplemental_receipt = lambda cache: supplemental_receipt_path(cache, SUPPLEMENTAL_PROFILE_ID).unlink(missing_ok=True)


def _write_supplemental_receipt(cache, receipt, location):
    atomic_write_json(supplemental_receipt_path(cache, SUPPLEMENTAL_PROFILE_ID), {"schema_version": "opl.supplemental_receipt.v1", "package_id": "mac-media-assets", "profile_id": SUPPLEMENTAL_PROFILE_ID, "version": receipt["version"], "installed": True, "location": str(location), "file_count": receipt["file_count"], "installed_bytes": receipt.get("physical_media_bytes", receipt["size_bytes"]), "catalog_sha256": receipt["catalog_sha256"], "core_content_digest": receipt.get("core_content_digest"), "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})


def select_offline_payloads(library, rows, target_profile=SUPPLEMENTAL_PROFILE_ID):
    if target_profile == "full": return {p["path"]: p for r in rows for p in r.get("payload", [])}
    disc = load_json(library / "collections/discovery.json", {}).get("assets", {}) if (library / "collections/discovery.json").is_file() else {}
    cur = load_curation(library); active = [effective_row(r, cur) for r in select_versions(library, rows)]
    rstyles = lambda r: set(seq((disc.get(r.get("source_id"), r.get("discovery") or {}) or {}).get("style")))
    has_tax = any(bool(rstyles(r) & {"papercut_theatre", "shared_audio"}) for r in active); wanted = {}
    for r in active:
        st = rstyles(r)
        if not available(r) or r.get("kind") in {"reference_frame", "motion_recipe"} or ("paper_collage" in st and "papercut_theatre" not in st) or (has_tax and not (st & {"papercut_theatre", "shared_audio"})): continue
        for p in r.get("payload", []):
            if p.get("role") != "sample": wanted[p["path"]] = p
    return wanted


def inspect(root=ROOT, cache=None):
    root, cache = Path(root), cache_root(cache); ver = read_package_manifest(root)["identity"]["version"]; ptr = cache / "offline/current.json"
    rows, rec, loc = [], {}, None
    if ptr.is_file():
        rptr = read(ptr); loc = contained(cache / "offline", rptr["directory"]); mk = loc / "offline-installation.json"
        if mk.is_file() and (rec := read(mk)).get("package_id") == "mac-media-assets" and rec.get("catalog_sha256") == rptr["catalog_sha256"]:
            rows = [{"installation_id": "media:papercut-studio", "profile": rec.get("target_profile", SUPPLEMENTAL_PROFILE_ID), "kind": "data_directory", "version": rec["version"], "mode": "release", "location": str(loc), "active": False, "revision": sha(mk), "supported_actions": ["uninstall"], "catalog_sha256": rec["catalog_sha256"], "file_count": rec["file_count"], "size_bytes": rec.get("physical_media_bytes", rec["size_bytes"]), "delivery_policy": rec.get("delivery_policy")}]
    cur = False
    if rows:
        cd, idx = content_digest(root, package_paths(root)), index_identity(root)
        cur = rec.get("installation_fingerprint") in {installation_identity(idx, cd, ver, rec.get("target_profile", SUPPLEMENTAL_PROFILE_ID)), installation_identity(idx, cd, ver, "offline")}
        if cur and loc is not None and not supplemental_receipt_path(cache).is_file():
            try: _write_supplemental_receipt(cache, rec, loc)
            except OSError: pass
    return {"package_id": "mac-media-assets", "version": ver, "installations": rows, "installed_profiles": [SUPPLEMENTAL_PROFILE_ID, "offline"] if cur else [], "active_installation_status": "inactive"}


def _copy(src, dst, item, dups=None):
    if not matches(src, item): raise ValueError("离线来源与登记字节不一致：" + item["path"])
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dups is not None and item["sha256"] in dups: os.link(dups[item["sha256"]], dst)
    else:
        shutil.copy2(src, dst)
        if dups is not None: dups[item["sha256"]] = dst


def install(root=ROOT, cache=None, source_root=None, *, target_profile=SUPPLEMENTAL_PROFILE_ID):
    root, cache = Path(root).resolve(), cache_root(cache)
    source_root = Path(source_root or os.environ["MAC_MEDIA_OFFLINE_SOURCE"]).resolve() if source_root or os.environ.get("MAC_MEDIA_OFFLINE_SOURCE") else None
    if source_root and source_root.is_file():
        with tempfile.TemporaryDirectory(prefix="mac-offline-archive-") as fd:
            with tarfile.open(source_root, "r:*") as tf:
                ms = tf.getmembers()
                if sum(m.size for m in ms) > 2 * 1024**3: raise ValueError("离线包解包超出2GiB预算")
                tf.extractall(fd, members=ms, filter="data")
            return install(root, cache, Path(fd) / "mac-media-assets", target_profile=target_profile)
    ident = read_package_manifest(root)["identity"]; cat_d = index_identity(root); enc_src = None
    if source_root and storage(source_root).get("delivery_policy"):
        if storage(source_root).get("source_catalog_sha256") != cat_d: raise ValueError("压缩离线包与所选核心索引不一致")
        dlv = read_package_manifest(source_root)["identity"]
        if (dlv["id"], dlv["version"]) != (ident["id"], ident["version"]): raise ValueError("压缩离线包与所选核心身份或版本不一致")
        if not materialize(source_root, check=True, profile=storage(source_root).get("profile", "full")): raise ValueError("压缩离线包内容校验不一致")
        enc_src = source_root
    lib = enc_src or root
    if not enc_src and storage(root).get("offline_media_optimization"):
        from optimize_media import require_encoders; require_encoders()
    rows = read_jsonl(lib / "catalog/assets.jsonl"); wanted = select_offline_payloads(lib, rows, target_profile)
    core_d = content_digest(root, package_paths(root)); inst_id = installation_identity(cat_d, core_d, ident["version"], target_profile)
    with locked(cache):
        if (before := inspect(root, cache))["installed_profiles"]: return {**before, "status": "already_installed"}
        off = cache / "offline"; off.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".install-", dir=off) as td:
            st = Path(td) / "library"; st.mkdir()
            for name in package_paths(lib, "full" if target_profile == "full" else "catalog", rows):
                if name not in wanted and (sf := contained(lib, name)).is_file():
                    dst = contained(st, name); dst.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(sf, dst)
            miss, dups = {}, {}
            for name, it in wanted.items():
                src = contained(lib, name)
                if not src.is_file() and it.get("storage") == "object":
                    from media_store import locate; src = locate(lib, it, cache) or src
                if not src.is_file() and source_root is not None: src = contained(source_root, name)
                if src.is_file(): _copy(src, contained(st, name), it, dups)
                else: miss[name] = it
            for name in [n for n, i in miss.items() if i.get("storage") == "object"]:
                from media_store import object_stream
                it, dst = miss.pop(name), contained(st, name); dst.parent.mkdir(parents=True, exist_ok=True)
                with object_stream(storage(root), it) as inc, dst.open("wb") as out: shutil.copyfileobj(inc, out, 1 << 20)
                if not matches(dst, it): raise ValueError("媒体对象下载哈希不一致")
            if miss:
                src_m = storage(root).get("source", {}); repo, rev = src_m.get("repository", ""), src_m.get("revision", "")
                if not re.fullmatch(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\.git", repo) or not re.fullmatch("[a-f0-9]{40}", rev): raise ValueError("离线增量包需要完整固定来源提交")
                with urlopen(f"https://codeload.github.com/{repo.removeprefix('https://github.com/').removesuffix('.git')}/tar.gz/{rev}", timeout=60) as sm, tarfile.open(fileobj=sm, mode="r|gz") as tf:
                    for m in tf:
                        nm = m.name.split("/", 1)[-1]
                        if nm not in miss: continue
                        it = miss.pop(nm)
                        if not m.isfile() or m.size != it["bytes"]: raise ValueError("离线归档成员类型或长度不一致")
                        dst = contained(st, nm); dst.parent.mkdir(parents=True, exist_ok=True)
                        with tf.extractfile(m) as inc, dst.open("wb") as out: shutil.copyfileobj(inc, out, 1 << 20)
                        if not matches(dst, it): raise ValueError("离线归档成员哈希不一致")
                        if not miss: break
                if miss: raise ValueError("固定来源缺少离线媒体，原安装保留")
            if not enc_src and storage(root).get("offline_media_optimization"):
                from optimize_media import optimize; optimize(st)
                wanted = select_offline_payloads(st, read_jsonl(st / "catalog/assets.jsonl"), target_profile)
            eff_p = "full" if target_profile == "full" else SUPPLEMENTAL_PROFILE_ID
            spec = storage(st); spec["profile"] = eff_p; atomic_write_json(st / "catalog/media-storage.json", spec)
            atomic_write_json(st / "contracts/offline-content.json", {"digest": content_digest(st, sorted(str(p.relative_to(st)) for p in st.rglob("*") if p.is_file() and p.name != "offline-installation.json"))})
            rec = {"package_id": "mac-media-assets", "profile": "offline", "target_profile": eff_p, "version": ident["version"], "installation_fingerprint": inst_id, "core_content_digest": core_d, "source_catalog_sha256": cat_d, "delivery_catalog_sha256": index_identity(st), "source_library_root": str(root), "delivery_policy": storage(st).get("delivery_policy"), "physical_media_bytes": sum(i["bytes"] for i in {p["sha256"]: p for p in wanted.values()}.values()), "catalog_sha256": cat_d, "file_count": len(wanted), "size_bytes": sum(x["bytes"] for x in wanted.values()), "excludes_samples": target_profile != "full", "excludes_legacy_collage": target_profile != "full", "verification": "selected_runtime_media_length_and_sha256", "medical_review": "unchanged"}
            atomic_write_json(st / "offline-installation.json", rec); dst_d = off / "versions" / inst_id; dst_d.parent.mkdir(exist_ok=True)
            if dst_d.exists(): raise ValueError("同一索引已有离线目录，请先检查其安装记录")
            st.rename(dst_d); atomic_write_json(off / "current.json", {"directory": f"versions/{inst_id}", "catalog_sha256": cat_d}); _write_supplemental_receipt(cache, rec, dst_d)
            for prev in before["installations"]:
                if (old := Path(prev["location"])) != dst_d and old.is_relative_to(off / "versions"): shutil.rmtree(old)
        return {**inspect(root, cache), "status": "installed"}


def uninstall(root=ROOT, cache=None, expected_revision=None):
    cache = cache_root(cache)
    with locked(cache):
        if not (cur := inspect(root, cache))["installations"]: _remove_supplemental_receipt(cache); return {**cur, "status": "already_absent"}
        row = cur["installations"][0]
        if expected_revision is not None and expected_revision != row["revision"]: raise ValueError("离线安装已变化，请刷新后重试")
        if not (loc := Path(row["location"])).is_relative_to(cache / "offline/versions"): raise ValueError("离线安装目录越界")
        (cache / "offline/current.json").unlink(missing_ok=True); _remove_supplemental_receipt(cache); shutil.rmtree(loc); return {**inspect(root, cache), "status": "uninstalled"}


def execute(req, root=ROOT, cache=None, source_root=None):
    cache, source_root = cache or req.get("cache_dir"), source_root or req.get("source_root")
    if req.get("package_id", "mac-media-assets") != "mac-media-assets": raise ValueError("素材库身份不一致")
    if (op := req.get("operation", "inspect")) == "inspect": return inspect(root, cache)
    if (rp := req.get("profile_id") or req.get("profile", SUPPLEMENTAL_PROFILE_ID)) not in ACCEPTED_PROFILES | {"full"}: raise ValueError("未知的素材安装方式")
    if op in {"install", "update"}:
        ev = read_package_manifest(root)["identity"]["version"]
        if req.get("version", ev) != ev: raise ValueError("所选版本已变化")
        return install(root, cache, source_root, target_profile="full" if rp == "full" else SUPPLEMENTAL_PROFILE_ID)
    if op == "uninstall": return uninstall(root, cache, req.get("expected_revision"))
    raise ValueError("不支持的安装动作")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__); ap.add_argument("--stdin", action="store_true"); ap.add_argument("--operation", default="inspect"); ap.add_argument("--profile", default=SUPPLEMENTAL_PROFILE_ID); ap.add_argument("--source-root", type=Path); ap.add_argument("--cache", type=Path); a = ap.parse_args(); req = None
    try:
        req = json.load(sys.stdin) if a.stdin else {"operation": a.operation, "profile": a.profile, "version": read_package_manifest(ROOT)["identity"]["version"]}
        res = execute(req, cache=a.cache, source_root=a.source_root)
        print(json.dumps({"schema_version": "opl-package-supplemental-response.v1", "package_id": "mac-media-assets", "profile_id": req.get("profile_id", SUPPLEMENTAL_PROFILE_ID), "operation": req.get("operation", "inspect"), "ok": True, "result": res} if req.get("schema_version") == "opl-package-supplemental-request.v1" else res, ensure_ascii=False, indent=None if req.get("schema_version") else 2))
    except (OSError, ValueError, KeyError, tarfile.TarError, ImportError, subprocess.CalledProcessError) as err:
        print(json.dumps({"schema_version": "opl-package-supplemental-response.v1", "package_id": "mac-media-assets", "profile_id": req.get("profile_id", SUPPLEMENTAL_PROFILE_ID), "operation": req.get("operation", "inspect"), "ok": False, "error": {"code": "SUPPLEMENTAL_OPERATION_FAILED", "message": str(err)}} if isinstance(req, dict) and req.get("schema_version") == "opl-package-supplemental-request.v1" else {"package_id": "mac-media-assets", "status": "diagnostic", "installations": [], "error": str(err)}, ensure_ascii=False)); raise SystemExit(2)
