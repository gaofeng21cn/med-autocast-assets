#!/usr/bin/env python3
"""Exact-byte media retrieval. Discovery is offline; only fetch writes the cache."""
from __future__ import annotations

import argparse, hashlib, json, os, re, shutil, subprocess, tempfile, time
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from urllib.error import HTTPError
try: from filelock import FileLock as _FileLock  # type: ignore[import-untyped]
except ImportError: _FileLock = None
from _kit import ROOT, atomic_write_json, read_json, sha256_file

read, sha = read_json, sha256_file
cache_root = lambda value=None: Path(value or os.environ.get("MAC_MEDIA_CACHE") or Path.home() / ".cache/mac-media-assets").expanduser().resolve()
storage = lambda root=ROOT: read_json(p) if (p := Path(root) / "catalog/media-storage.json").is_file() else {}
matches = lambda path, item: path.is_file() and path.stat().st_size == item["bytes"] and sha256_file(path) == item["sha256"]
is_object_published = lambda spec, dg: isinstance(spec, dict) and ((dg in (spec.get("published_sha256") or [])) if "published_sha256" in spec else bool(spec.get("published_all_catalog_objects") and re.fullmatch(r"sha256:[a-f0-9]{64}", str(spec.get("manifest_digest") or ""))))


def relative(value):
    p = PurePosixPath(value)
    if not value or p.is_absolute() or ".." in p.parts or "\\" in value or p.as_posix() != value: raise ValueError("媒体路径必须是库内规范相对路径")
    return value


def contained(root, value):
    path = Path(root) / relative(value)
    if not path.resolve().is_relative_to(Path(root).resolve()): raise ValueError("媒体路径越出库或缓存")
    return path


def blob(cache, item):
    dg = item["sha256"]
    if not re.fullmatch("[a-f0-9]{64}", dg) or not isinstance(item["bytes"], int) or item["bytes"] < 0: raise ValueError("无效的媒体字节描述")
    return cache / "blobs" / dg[:2] / dg


def locate(root, item, cache=None, *, verify=True):
    local = contained(root, item["path"])
    if local.is_file():
        if verify and not matches(local, item): raise ValueError("原件字节与所选版本不一致：" + item["path"])
        return local
    if item.get("storage") == "object":
        from repository_media import object_available
        if (stored := object_available(root, item)) is not None: return stored
    ptr = cache_root(cache) / "offline/current.json"
    if ptr.is_file() and (orig := contained(contained(cache_root(cache) / "offline", read(ptr)["directory"]), item["path"])).is_file():
        if verify and not matches(orig, item): raise ValueError("离线安装字节与所选版本不一致：" + item["path"])
        return orig
    if (cached := blob(cache_root(cache), item)).is_file():
        if verify and not matches(cached, item): raise ValueError("缓存字节与所选版本不一致：" + item["path"])
        return cached
    return None


def select(root=ROOT, identifiers=None, *, include_legacy=False, **facets):
    from query_assets import query, seq
    allow = include_legacy or facets.get("pack") == "legacy-collage" or facets.get("style") == "paper_collage"
    is_leg = lambda r: set(seq((r.get("discovery") or {}).get("style"))) == {"paper_collage"}
    if identifiers is None: return [r for r in query(root, **facets) if allow or not is_leg(r)]
    rows = []
    for ident in identifiers:
        if not (found := query(root, asset_id=ident)): raise ValueError("素材不存在或已撤回：" + ident)
        if not allow and any(is_leg(r) for r in found): raise ValueError(f"{ident} 属于旧版 paper_collage，请改用 papercut_theatre 素材或显式添加 --include-legacy")
        rows.extend(found)
    return list({r["id"]: r for r in rows}.values())


def plan(root, rows, cache=None, *, runtime_only=False):
    cache, seen, needed, files = cache_root(cache), {}, {}, []
    for r in rows:
        for it in r.get("payload", []):
            if runtime_only and it.get("role") == "sample": continue
            p = locate(root, it, cache); seen[it["sha256"]] = it
            if p is None: needed[it["sha256"]] = it
            files.append({"asset_id": r["id"], **it, "available": p is not None, "resolved_path": str(p) if p else None})
    return {"schema": "mac_media_plan/v1", "read_only": True, "asset_ids": [r["id"] for r in rows], "files": files, "logical_bytes": sum(x["bytes"] for x in files), "unique_bytes": sum(x["bytes"] for x in seen.values()), "download_bytes": sum(x["bytes"] for x in needed.values()), "cache": str(cache)}


@contextmanager
def locked(cache):
    cache = Path(cache); cache.mkdir(parents=True, exist_ok=True); lf = cache / ".lock"
    if _FileLock is not None:
        with _FileLock(str(lf)): yield
        return
    import fcntl
    with lf.open("a+b") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try: yield
        finally: fcntl.flock(fh, fcntl.LOCK_UN)


def source_url(spec, item):
    if item.get("storage") == "object":
        src = spec.get("object_source", {}); repo = src.get("repository", "")
        if not re.fullmatch(r"ghcr\.io/[a-z0-9_.-]+/[a-z0-9_./-]+", repo) or not re.fullmatch(r"sha256:[a-f0-9]{64}", src.get("manifest_digest", "")) or not is_object_published(src, item["sha256"]):
            raise ValueError("媒体对象尚未通过OCI发布；本地对象可继续使用")
        return f"https://{repo.split('/', 1)[0]}/v2/{repo.split('/', 1)[1]}/blobs/sha256:{item['sha256']}"
    src = spec.get("source", {}); repo, rev = src.get("repository", ""), src.get("revision", "")
    if not re.fullmatch(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\.git", repo) or not re.fullmatch("[a-f0-9]{40}", rev):
        raise ValueError("媒体来源需要公开仓库与完整不可变提交")
    return f"https://raw.githubusercontent.com/{repo.removeprefix('https://github.com/').removesuffix('.git')}/{rev}/{quote(relative(item['path']), safe='/')}"


def fetch_object_via_oras(spec, item, dst: Path) -> bool:
    source_url(spec, item)
    if urlopen is not __import__("urllib.request").request.urlopen or not (oras := shutil.which("oras")): return False
    cp = subprocess.run([oras, "blob", "fetch", f"{spec['object_source']['repository']}@sha256:{item['sha256']}", "--output", str(dst)], capture_output=True, text=True, timeout=60)
    return cp.returncode == 0 and dst.is_file() and matches(dst, item)


def object_stream(spec, item):
    url = source_url(spec, item)
    try: return urlopen(url, timeout=30)
    except HTTPError as err:
        if err.code != 401: raise
    repo = spec["object_source"]["repository"].split("/", 1)[1]
    with urlopen("https://ghcr.io/token?" + urlencode({"service": "ghcr.io", "scope": f"repository:{repo}:pull"}), timeout=30) as resp: token = json.load(resp)["token"]
    class _Redir(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            rd = super().redirect_request(req, fp, code, msg, headers, newurl)
            if rd is not None: rd.remove_header("Authorization")
            return rd
    return build_opener(_Redir()).open(Request(url, headers={"Authorization": "Bearer " + token}), timeout=30)


def cache_status(cache=None):
    cache = cache_root(cache); objs = list((cache / "blobs").glob("*/*")) if cache.exists() else []; snaps = list((cache / "snapshots").glob("*/receipt.json")) if cache.exists() else []
    off = None
    if (ptr := cache / "offline/current.json").is_file() and (mk := (d := contained(cache / "offline", read(ptr)["directory"])) / "offline-installation.json").is_file():
        rc = read(mk); off = {"directory": str(d), "installed_media_bytes": rc.get("physical_media_bytes", rc["size_bytes"]), "referenced_media_bytes": rc["size_bytes"], "file_count": rc["file_count"], "prunable": False}
    raw_b = sum(p.stat().st_size for p in objs if p.is_file()); enc_b = sum(p.stat().st_size for p in (cache / "encodings").rglob("*") if p.is_file())
    return {"root": str(cache), "bytes": raw_b, "encoding_cache_bytes": enc_b, "total_cache_bytes": raw_b + enc_b, "blobs": len(objs), "snapshots": len(snaps), "offline_installation": off, "pinned_snapshots": sum(bool(read(p).get("pinned")) for p in snaps)}


def fetch(root, rows, cache=None, *, offline=False, source_root=None, pin=False, max_bytes=None, runtime_only=False):
    root, cache = Path(root).resolve(), cache_root(cache); rows = select(root, [r["id"] for r in rows], include_legacy=True) if rows else []; spec = storage(root)
    with locked(cache):
        pend = plan(root, rows, cache, runtime_only=runtime_only)
        if cache_status(cache)["bytes"] + pend["download_bytes"] > (max_bytes if max_bytes is not None else spec.get("cache_limit_bytes", 2 * 1024**3)): raise ValueError("共享缓存预算不足；可先预览 cache-prune 或提高 cache_limit_bytes")
        res = {}
        for it in pend["files"]:
            if (found := locate(root, it, cache)) is None:
                tgt = blob(cache, it); tgt.parent.mkdir(parents=True, exist_ok=True)
                if offline and source_root is None: raise FileNotFoundError("离线缓存缺少所选媒体：" + it["path"])
                with tempfile.NamedTemporaryFile(prefix=".download-", dir=tgt.parent, delete=False) as tf: tmp = Path(tf.name)
                try:
                    if not (source_root is None and it.get("storage") == "object" and fetch_object_via_oras(spec, it, tmp)):
                        if source_root is not None:
                            src = contained(source_root, it["path"])
                            if not src.is_file() and it.get("storage") == "object": src = Path(source_root) / "objects" / it["sha256"][:2] / it["sha256"]
                            inc = src.open("rb")
                        else: inc = object_stream(spec, it) if it.get("storage") == "object" else urlopen(source_url(spec, it), timeout=30)
                        with inc, tmp.open("wb") as fh:
                            sz = 0
                            while blk := inc.read(min(1 << 20, it["bytes"] - sz + 1)):
                                sz += len(blk)
                                if sz > it["bytes"]: raise ValueError("下载超过已登记的文件长度")
                                fh.write(blk)
                            fh.flush(); os.fsync(fh.fileno())
                    if not matches(tmp, it): raise ValueError("下载字节或哈希与所选精确版本不一致")
                    tmp.chmod(0o444); os.replace(tmp, tgt)
                finally: tmp.unlink(missing_ok=True)
                found = tgt
            res[it["path"]] = found
        sids = (["runtime-only"] if runtime_only else []) + sorted(pend["asset_ids"]); snap = cache / "snapshots" / hashlib.sha256(json.dumps(sids).encode()).hexdigest(); snap.mkdir(parents=True, exist_ok=True)
        for val, orig in res.items():
            dst = snap / relative(val)
            if not dst.parent.resolve().is_relative_to(snap.resolve()): raise ValueError("缓存快照的父目录越界")
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.is_symlink() and dst.resolve() != orig.resolve(): raise ValueError("缓存快照指向了其他文件")
            if not dst.exists():
                try: dst.symlink_to(os.path.relpath(orig, dst.parent))
                except OSError: shutil.copy2(orig, dst)
        rp = snap / "receipt.json"; prev = read(rp) if rp.is_file() else {}
        atomic_write_json(rp, {"asset_ids": pend["asset_ids"], "last_used": time.time(), "pinned": pin or prev.get("pinned", False), "blobs": sorted({it["sha256"] for it in pend["files"] if res[it["path"]].is_relative_to(cache / "blobs")})})
        return {**pend, "read_only": False, "status": "available", "snapshot": str(snap), "resolved": {k: str(v) for k, v in res.items()}}


def prune(cache=None, target_bytes=0, *, apply=False):
    cache = cache_root(cache)
    def _go():
        rcs = {p.parent: read(p) for p in (cache / "snapshots").glob("*/receipt.json")}; objs = {p.name: p for p in (cache / "blobs").glob("*/*") if p.is_file()}
        szs = {k: p.stat().st_size for k, p in objs.items()}; ret = dict(rcs); rem = []
        live = lambda: {d for i in ret.values() for d in i["blobs"]}
        for d, r in sorted(rcs.items(), key=lambda kv: kv[1]["last_used"]):
            if sum(szs.get(k, 0) for k in live()) <= target_bytes: break
            if not r.get("pinned"): rem.append(d); ret.pop(d)
        dead = [p for dg, p in objs.items() if dg not in live()]; pinned = {dg for i in ret.values() if i.get("pinned") for dg in i["blobs"]}
        encs = [p for pol in (cache / "encodings").glob("*") if pol.is_dir() for p in pol.iterdir() if p.is_dir()]
        esz = {p: sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) for p in encs}; etot = sum(esz.values()); rem_e = []
        for d in sorted(encs, key=lambda p: p.stat().st_mtime):
            if sum(szs.get(k, 0) for k in live()) + etot <= target_bytes: break
            if d.name in pinned or (d.name == "text" and pinned): continue
            rem_e.append(d); etot -= esz[d]
        reclaim_enc = sum(esz[p] for p in rem_e)
        result = {"read_only": not apply, "removed_snapshots": [str(p) for p in rem], "removed_encodings": [str(p) for p in rem_e], "reclaim_encoding_bytes": reclaim_enc, "reclaim_bytes": sum(p.stat().st_size for p in dead) + reclaim_enc, "retained_bytes": sum(szs.get(k, 0) for k in live()) + etot, "target_bytes": target_bytes, "pinned_snapshots": sum(bool(v.get("pinned")) for v in ret.values())}
        if apply:
            for d in rem + rem_e: shutil.rmtree(d)
            for p in dead: p.unlink()
        return result
    if apply:
        with locked(cache): return _go()
    return _go()


def audit(root=ROOT):
    from query_assets import all_catalog_rows, query
    rows, cur = all_catalog_rows(root), query(root); parts = [i for r in rows for i in r["payload"]]; uniq = {i["sha256"]: i for i in parts}; sfx: dict[str, int] = {}
    for i in parts: e = Path(i["path"]).suffix; sfx[e] = sfx.get(e, 0) + i["bytes"]
    return {"read_only": True, "registered_versions": len(rows), "current_candidates": len(cur), "logical_bytes": sum(x["bytes"] for x in parts), "unique_bytes": sum(x["bytes"] for x in uniq.values()), "current_logical_bytes": sum(x["bytes"] for r in cur for x in r["payload"]), "bytes_by_extension": dict(sorted(sfx.items(), key=lambda x: -x[1]))}


def main():
    ap = argparse.ArgumentParser(description=__doc__); ap.add_argument("command", choices=["audit", "plan", "fetch", "cache-status", "cache-prune"])
    ap.add_argument("--root", type=Path, default=ROOT); ap.add_argument("--cache", type=Path); ap.add_argument("--id", action="append")
    for k in ("--category", "--style", "--pack", "--system", "--pair-group", "--query"): ap.add_argument(k)
    ap.add_argument("--include-legacy", action="store_true"); grp = ap.add_mutually_exclusive_group(); grp.add_argument("--runtime-only", action="store_true"); grp.add_argument("--include-samples", action="store_true")
    ap.add_argument("--source-root", type=Path); ap.add_argument("--offline", action="store_true"); ap.add_argument("--pin", action="store_true"); ap.add_argument("--max-bytes", type=int); ap.add_argument("--target-bytes", type=int, default=0); ap.add_argument("--apply", action="store_true"); a = ap.parse_args()
    try:
        if a.command == "audit": res = audit(a.root)
        elif a.command == "cache-status": res = cache_status(a.cache)
        elif a.command == "cache-prune": res = prune(a.cache, a.target_bytes, apply=a.apply)
        else:
            if a.command == "fetch" and not any((a.id, a.category, a.query, a.style, a.pack, a.system, a.pair_group)): ap.error("fetch 需要精确素材、分类或查询条件；不会默认下载全库")
            rows = select(a.root, a.id, include_legacy=a.include_legacy, category=a.category, text=a.query, style=a.style, pack=a.pack, system=a.system, pair_group=a.pair_group)
            rt = a.runtime_only or (not a.id and not a.include_samples)
            res = plan(a.root, rows, a.cache, runtime_only=rt) if a.command == "plan" else fetch(a.root, rows, a.cache, offline=a.offline, source_root=a.source_root, pin=a.pin, max_bytes=a.max_bytes, runtime_only=rt)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError) as err: print(json.dumps({"status": "diagnostic", "error": str(err)}, ensure_ascii=False)); raise SystemExit(2)


if __name__ == "__main__": main()
