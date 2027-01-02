#!/usr/bin/env python3
"""Own repository-wide media intake, durable objects and the Git growth boundary."""
from __future__ import annotations

import argparse, hashlib, json, os, re, shutil, subprocess, tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from _kit import ROOT, WITHDRAWN_STATUSES, atomic_write_json, read_json, read_jsonl, sha256_file, write_jsonl
from media_store import contained, is_object_published, locked, matches, read, sha, storage
from optimize_media import POLICY, canonical, prepare_asset, rewrite, text_references, write

MEDIA = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".tif", ".tiff", ".avif", ".wav", ".flac", ".mp3", ".m4a", ".ogg", ".mp4", ".mov", ".zip", ".gz", ".7z", ".psd"}
SKIP = {".git", "node_modules", "__pycache__", ".venv", "work", "output", ".playwright-cli", "assets"}
_MAGIC = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"fLaC", b"OggS", b"PK\x03\x04", b"II*\0", b"MM\0*")
state_root = lambda: Path(os.environ.get("MAC_MEDIA_STATE") or Path.home() / ".local/share/mac-media-assets").expanduser().resolve()
local_config = lambda root: read(p).get("libraries", {}).get(str(Path(root).resolve()), {}) if (p := state_root() / "libraries.json").is_file() else {}
object_root = lambda root: Path(local_config(root).get("object_root", state_root() / "media")).expanduser().resolve()
_is_media_head = lambda h: h.startswith(_MAGIC) or (h.startswith(b"RIFF") and h[8:12] in {b"WEBP", b"WAVE"}) or h[4:8] == b"ftyp"


def object_path(root, item):
    if not re.fullmatch("[a-f0-9]{64}", dg := item["sha256"]): raise ValueError("对象哈希无效")
    return object_root(root) / "objects" / dg[:2] / dg


def object_available(root, item):
    if not (p := object_path(root, item)).is_file(): return None
    if not matches(p, item): raise ValueError("持久媒体对象字节不一致：" + item["sha256"])
    return p


def put(root, source, item):
    if not matches(source, item): raise ValueError("入库来源字节不一致：" + str(source))
    tgt = object_path(root, item)
    if tgt.is_file():
        if not matches(tgt, item): raise ValueError("同哈希对象存在不同字节")
        return tgt
    tgt.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=".object-", dir=tgt.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            with source.open("rb") as inc: shutil.copyfileobj(inc, out)
            out.flush()
        except BaseException: tmp.unlink(missing_ok=True); raise
    try:
        if not matches(tmp, item): raise ValueError("对象复制校验失败")
        tmp.chmod(0o444); tmp.replace(tgt)
    finally: tmp.unlink(missing_ok=True)
    return tgt


def legacy_blob_paths(root, ref, *, timeout=30):
    res = subprocess.run(["git", "-C", str(root), "ls-tree", "-rz", ref], capture_output=True, check=True, timeout=timeout)
    return {os.fsdecode(p) for part in res.stdout.split(b"\0") if part for hdr, p in (part.split(b"\t", 1),) if hdr.split()[1] == b"blob"}


def media_file(path):
    if path.suffix.lower() in MEDIA: return True
    with path.open("rb") as fh: return _is_media_head(fh.read(16))


def staged_media(root, name, oid, *, wait_timeout=10):
    if Path(name).suffix.lower() in MEDIA: return True
    proc = subprocess.Popen(["git", "-C", str(root), "cat-file", "blob", oid], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try: head = proc.stdout.read(16)
    finally:
        if proc.stdout is not None: proc.stdout.close()
        proc.terminate()
        try: proc.wait(timeout=wait_timeout)
        except subprocess.TimeoutExpired: proc.kill(); proc.wait(timeout=5)
    return _is_media_head(head)


def repository_files(root):
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP and not d.startswith(".git")]
        for n in fns:
            if (p := Path(dp) / n).is_file(): yield p


def audit(root=ROOT, *, require_published=False):
    root = Path(root).resolve(); pol = storage(root).get("repository_storage")
    if not pol: return {"status": "disabled", "errors": []}
    errors, baseline = [], legacy_blob_paths(root, pol["legacy_git_ref"]) if (root / ".git").exists() else set()
    rows = read_jsonl(root / "catalog/assets.jsonl"); managed = {p["path"] for r in rows for p in r["payload"] if p.get("storage") == "object"}
    raw, core = [], 0
    for p in repository_files(root):
        nm = str(p.relative_to(root))
        if nm in baseline or nm in managed: continue
        if media_file(p): raw.append(nm)
        else: core += p.stat().st_size
    objs = {p["sha256"]: p for r in rows for p in r["payload"] if p.get("storage") == "object"}; osrc = storage(root).get("object_source", {}); miss = []
    for dg, it in objs.items():
        pub = is_object_published(osrc, dg)
        if object_available(root, it) is None and not pub: miss.append(dg)
        if require_published and not pub: errors.append("媒体对象尚未发布：" + dg)
    if require_published and objs and not re.fullmatch(r"sha256:[a-f0-9]{64}", osrc.get("manifest_digest", "")): errors.append("媒体OCI缺少固定manifest digest")
    return {"status": "passed" if not errors else "blocked", "errors": errors, "unprocessed_media": raw, "object_files": len(objs), "object_bytes": sum(x["bytes"] for x in objs.values()), "missing_objects_pending_publication": miss, "core_bytes": sum(p.stat().st_size for p in repository_files(root) if not media_file(p)), "legacy_git_ref": pol.get("legacy_git_ref")}


def row_for_record(library, record_path, record):
    from sync_from_workbench import boundary
    return {"id": f"paper:{record['id']}@{record['revision']}", "source_id": record["id"], "revision": record["revision"], "portable_record": str(record_path.relative_to(library)), "portable_record_sha256": sha256_file(record_path), "kind": record.get("kind", "image"), "title": record.get("title", record["id"]), "payload": [{**p, "path": str(record_path.parent.relative_to(library) / p["path"])} for p in record["files"]], "reuse_scope": record.get("reuse_scope", {}), "review_boundary": boundary(record.get("kind"), record), **{k: record[k] for k in ("content_bounds", "content_bounds_format", "tags", "asset_bundle", "assembly", "discovery") if k in record}, "provenance": {"source_type": record.get("source", {}).get("kind", "registered"), "source_ref": record.get("source", {})}}


def prepare_admission(root, library, record_path, cache=None, *, existing=False, direct=False):
    from sync_from_workbench import public_reusable
    rec = read(record_path)
    if not public_reusable(rec) or (not existing and not direct and rec.get("reuse_scope", {}).get("kind") not in {"general", "topic"}) or (rec.get("status") == "reference_only" and not existing): return None
    decs = read(library / "curation.json").get("assets", {}) if (library / "curation.json").is_file() else {}
    ident = f"paper:{rec['id']}@{rec['revision']}"
    if decs.get(ident, {}).get("status") in WITHDRAWN_STATUSES and not existing: return None
    row = row_for_record(library, record_path, rec)
    if library == root and str(record_path.relative_to(root)).startswith("records/"):
        row = next((r for r in read_jsonl(root / "catalog/assets.jsonl") if r["portable_record"] == str(record_path.relative_to(root))), row)
    res = prepare_asset(library, row, cache, validate_movable=False); der, nrow = res["record"], res["row"]
    for p in nrow["payload"]: p["storage"] = "object"
    for p in rec["files"]:
        sfx = f"/{rec['id']}/{rec['revision']}/{p['path']}"
        put(root, next((contained(library, x["path"]) for x in row["payload"] if x["path"].endswith(sfx)), record_path.parent / p["path"]), p)
    for p in nrow["payload"]: put(root, Path(res["resolved"][p["path"]]), p)
    nrow["repository_storage"] = {"kind": "content_addressed_object", "policy": POLICY, "source_asset_id": ident}
    nrow["_normalization_map"] = {ident: nrow["id"], rec["revision"]: der["revision"], **res["hash_map"], row["portable_record"]: nrow["portable_record"], **{o["path"]: n["path"] for o, n in zip(row["payload"], nrow["payload"])}}
    return nrow, rec, der


def direct_record(root, path):
    dg, ext = sha256_file(path), path.suffix.lower(); ident = "direct_" + dg[:20]
    with path.open("rb") as fh: h = fh.read(16)
    ext = ".png" if h.startswith(b"\x89PNG") else ".jpg" if h.startswith(b"\xff\xd8\xff") else ".webp" if h.startswith(b"RIFF") and h[8:12] == b"WEBP" else ".wav" if h.startswith(b"RIFF") and h[8:12] == b"WAVE" else ".flac" if h.startswith(b"fLaC") else ext
    kind = "audio" if ext in {".wav", ".flac", ".mp3", ".m4a", ".ogg"} else "image" if ext in MEDIA - {".wav", ".flac", ".mp3", ".m4a", ".ogg", ".mp4", ".mov", ".zip", ".gz", ".7z", ".psd"} else "component"
    rec = {"schema": "animation_element/v1", "id": ident, "title": path.stem, "kind": kind, "entry": "files/payload" + ext, "reuse_scope": {"kind": "unclassified"}, "source": {"kind": "local_direct_write", "observed_path": str(path.relative_to(root)), "source_sha256": dg}, "status": "pending_review", "usage_notes": "用途待策展；文件格式、原始路径和字节来源已登记。", "review": {"static": "pending", "full_motion": "pending", "current_shot": "pending"}, "files": [{"path": "files/payload" + ext, "role": "payload", "sha256": dg, "bytes": path.stat().st_size}]}
    if kind == "image":
        try:
            from PIL import Image
            with Image.open(path) as im: b = im.convert("RGBA").getchannel("A").getbbox(); rec.update(content_bounds=list(b) if b else None, content_bounds_format="pixel_xyxy_right_bottom_exclusive")
        except (ImportError, OSError): pass
    rec["revision"] = canonical(rec); tgt = root / "entries" / ident / rec["revision"] / "record.json"; atomic_write_json(tgt, rec)
    pay = tgt.parent / rec["entry"]; pay.parent.mkdir(parents=True, exist_ok=True)
    if not pay.exists():
        try: os.link(path, pay)
        except OSError: shutil.copy2(path, pay)
    return tgt


def refresh_views(root, rows):
    for r in rows:
        for p in r["payload"]:
            if p.get("storage") != "object" or (src := object_available(root, p)) is None: continue
            tgt = contained(root, p["path"])
            if tgt.is_file() and matches(tgt, p): continue
            tgt.parent.mkdir(parents=True, exist_ok=True)
            if tgt.exists(): raise ValueError("使用版路径已有不同字节：" + p["path"])
            try: os.link(src, tgt)
            except OSError: shutil.copy2(src, tgt)


def reconcile(root=ROOT, *, source_library=None, source_record=None, cache=None):
    root = Path(root).resolve(); pol = storage(root).get("repository_storage")
    if not pol: return {"status": "disabled", "processed": [], "errors": []}
    base = object_root(root); base.mkdir(parents=True, exist_ok=True)
    with locked(base / "repository-writer"):
        rows = read_jsonl(root / "catalog/assets.jsonl"); current = {r["id"]: r for r in rows}; orig_ids = set(current)
        rp = base / "libraries" / hashlib.sha256(str(root).encode()).hexdigest() / "intake.json"; rc = read(rp) if rp.is_file() else {"processed": {}}
        cands, dpaths = [], {}
        for src in ([] if source_record else local_config(root).get("sources", [])):
            lib = Path(src["library"])
            if (lib / "catalog.json").is_file():
                known, back = set(src.get("existing_records", [])), set(src.get("backlog_records", []))
                cands.extend((lib, contained(lib, it["record"])) for it in read(lib / "catalog.json").get("items", []) if it["record"] not in known or it["record"] in back)
        if source_library and source_record: cands.append((Path(source_library).resolve(), Path(source_record).resolve()))
        base_git = legacy_blob_paths(root, pol["legacy_git_ref"]) if (root / ".git").exists() else set()
        if not source_record:
            cands.extend((root, p) for p in (root / "entries").glob("*/*/record.json") if str(p.relative_to(root)) not in base_git)
            cands.extend((root, contained(root, r["portable_record"])) for r in rows if not r.get("repository_storage") and contained(root, r["portable_record"]).is_file() and all(contained(root, p["path"]).is_file() for p in r["payload"]))
            reg = {p["path"] for r in rows for p in r["payload"]}
            for lib, p in cands:
                if lib == root and str(p.relative_to(root)).startswith("entries/"): reg.update(str((p.parent / x["path"]).relative_to(root)) for x in read(p)["files"])
            for p in list(repository_files(root)):
                if (nm := str(p.relative_to(root))) not in base_git and nm not in reg and media_file(p):
                    dr = direct_record(root, p); cands.append((root, dr)); dpaths[str(dr)] = p
        jobs, warns = [], []
        for lib, p in dict.fromkeys(cands):
            if not p.is_relative_to(lib): warns.append("来源记录越界：" + str(p)); continue
            fp = sha256_file(p); prev = rc["processed"].get(str(p))
            if prev and prev["asset_id"] in current:
                if prev["source_record_sha256"] != fp: warns.append("来源记录已改变，保留当前版本：" + str(p))
                continue
            jobs.append((lib, p, fp))
        def _prep(j):
            try: return j, prepare_admission(root, j[0], j[1], cache, existing=j[0] == root, direct=j[0] == root), None
            except (OSError, ValueError, subprocess.SubprocessError) as err: return j, None, str(err)
        with ThreadPoolExecutor(max_workers=4) as ex: prepped = list(ex.map(_prep, jobs))
        proc, aliases, mapping, retired, keep_rows = [], {}, {}, [], set()
        rep_p = root / "catalog/delivery-report.json"; prior = read(rep_p) if rep_p.is_file() else {"policy": POLICY, "aliases": {}}
        for (lib, p, fp), adm, err in prepped:
            if err: warns.append(f"{p}: {err}"); continue
            if adm is None: continue
            row, rec, der = adm; sid = row["repository_storage"]["source_asset_id"]; prev = current.get(row["id"]); done = bool(prev and prev.get("repository_storage")); st = contained(root, row["portable_record"])
            try:
                if done and (prev["portable_record"] != row["portable_record"] or sha256_file(st) != prev["portable_record_sha256"] or read(st) != der or prev["payload"] != row["payload"]): raise ValueError("同一素材版本的登记或载荷不同：" + row["id"])
                if not done or sid != row["id"]: atomic_write_json(base / "masters" / rec["id"] / rec["revision"] / "record.json", rec)
                if not done: atomic_write_json(st, der); row["portable_record_sha256"] = sha256_file(st)
            except (OSError, ValueError) as e: warns.append(f"{p}: {e}"); continue
            rc["processed"][str(p)] = {"source_record_sha256": fp, "asset_id": row["id"]}
            if done:
                if row["id"] in orig_ids: keep_rows.add(row["id"])
                if sid == row["id"] and lib != root: continue
            mapping.update(row.pop("_normalization_map"))
            if not done or sid != row["id"]: current.pop(sid, None); aliases[sid] = row["id"]
            if not done: current[row["id"]] = row; proc.append({"source_asset_id": sid, "asset_id": row["id"]})
            if lib == root:
                orig = next((r for r in rows if r["portable_record"] == str(p.relative_to(root))), None)
                retired.extend(root / x["path"] for x in orig["payload"]) if orig else retired.extend(p.parent / x["path"] for x in read(p)["files"])
                if str(p) in dpaths: raw = dpaths[str(p)]; retired.append(raw); mapping[str(raw.relative_to(root))] = row["payload"][0]["path"]
        prior["aliases"] = {**{o: aliases.get(n, n) for o, n in prior.get("aliases", {}).items()}, **aliases}
        if mapping:
            from query_assets import effective_row, load_curation
            for p in (root / "collections").rglob("*.json"): atomic_write_json(p, rewrite(read(p), mapping))
            cur, nrows = load_curation(root), []
            for o in sorted(current.values(), key=lambda r: r["id"]):
                pj = o if o["id"] in keep_rows else rewrite(o, mapping); pj["payload"], pj["portable_record_sha256"] = o["payload"], o["portable_record_sha256"]
                nrows.append(effective_row(pj, cur))
            for r in nrows:
                if r.get("repository_storage") and r["id"] not in keep_rows:
                    src_id = next((o for o, n in aliases.items() if n == r["id"]), r["repository_storage"]["source_asset_id"]); r["repository_storage"]["source_asset_id"] = src_id
                    if r.get("delivery"): r["delivery"]["source_asset_id"] = src_id
            active = {pt["path"] for r in nrows for pt in r["payload"]}
            for raw in dict.fromkeys(retired):
                if str(raw.relative_to(root)) not in active and raw.is_file(): raw.unlink()
            for f in ("tools", "docs"):
                for p in (root / f).rglob("*"):
                    if p.is_file() and p.suffix in {".json", ".js", ".mjs", ".ts", ".html", ".css", ".md", ".py"} and (upd := text_references(body := p.read_text(), str(p.relative_to(root)), mapping)) != body: p.write_text(upd)
            write_jsonl(root / "catalog/assets.jsonl", nrows); atomic_write_json(rep_p, prior); rows = nrows
        else: rows = list(current.values())
        refresh_views(root, rows); rc.pop("quarantine", None); atomic_write_json(rp, rc)
        chk = {"status": "deferred_to_package_build", "errors": []} if source_record else audit(root)
        return {"status": "completed_with_notes" if warns else "completed", "processed": proc, "errors": chk["errors"], "notes": warns, "object_root": str(base), "repository": chk}


def configure(root, library, backlog):
    root, library = Path(root).resolve(), Path(library).resolve(); p = state_root() / "libraries.json"; val = read(p) if p.is_file() else {"libraries": {}}
    src = {"library": str(library), "existing_records": [x["record"] for x in read(library / "catalog.json")["items"]], "backlog_records": [x["library"]["record"] for x in read(Path(backlog))] if backlog else []}
    val["libraries"][str(root)] = {"object_root": str(state_root() / "media"), "sources": [src]}; atomic_write_json(p, val)
    return {"status": "configured", "source_count": len(src["existing_records"]), "backlog_count": len(src["backlog_records"])}


def notify_library(library, records, cache=None):
    library = Path(library).resolve(); p = state_root() / "libraries.json"
    return [reconcile(Path(r), source_library=library, source_record=library / rec, cache=cache) for r, cfg in (read(p).get("libraries", {}).items() if p.is_file() else ()) if any(Path(s["library"]).resolve() == library for s in cfg.get("sources", [])) for rec in records]


def media_layout(root, items, directory):
    directory = Path(directory); blobs = directory / "blobs/sha256"; blobs.mkdir(parents=True, exist_ok=True)
    def _desc(body, mt, title=None):
        dg = hashlib.sha256(body).hexdigest(); tgt = blobs / dg
        if not tgt.exists(): tgt.write_bytes(body)
        return {"mediaType": mt, "digest": "sha256:" + dg, "size": len(body), **({"annotations": {"org.opencontainers.image.title": title}} if title else {})}
    layers = [_desc((json.dumps({"schema": "mac_media_objects/v1", "objects": [{k: p[k] for k in ("sha256", "bytes")} for _, p in sorted(items.items())]}, ensure_ascii=False, sort_keys=True) + "\n").encode(), "application/vnd.onepersonlab.mac-media-index.v1+json", "objects.json")]
    for dg, it in sorted(items.items()):
        src = object_available(root, it) or (loc if (loc := contained(root, it["path"])).is_file() and matches(loc, it) else None)
        if src is None: raise ValueError("发布来源对象缺失")
        if not (tgt := blobs / dg).exists():
            try: os.link(src, tgt)
            except OSError: shutil.copy2(src, tgt)
        layers.append({"mediaType": "application/octet-stream", "digest": "sha256:" + dg, "size": it["bytes"], "annotations": {"org.opencontainers.image.title": dg}})
    ent = _desc((json.dumps({"schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json", "artifactType": "application/vnd.onepersonlab.mac-media.v1", "config": _desc(b"{}", "application/vnd.oci.empty.v1+json"), "layers": layers, "annotations": {"org.opencontainers.image.source": storage(root)["source"]["repository"]}}, sort_keys=True) + "\n").encode(), "application/vnd.oci.image.manifest.v1+json")
    ent["annotations"] = {"org.opencontainers.image.ref.name": "media"}; atomic_write_json(directory / "oci-layout", {"imageLayoutVersion": "1.0.0"}); atomic_write_json(directory / "index.json", {"schemaVersion": 2, "manifests": [ent]}); return ent["digest"]


def publish(root, framework):
    root = Path(root).resolve(); res = reconcile(root)
    if res["errors"]: raise ValueError("媒体对象尚未完整保存：" + "; ".join(res["errors"]))
    spec = storage(root); items = {p["sha256"]: p for r in read_jsonl(root / "catalog/assets.jsonl") for p in r["payload"] if p.get("storage") == "object"}
    if not items: return {"status": "no_new_objects"}
    repo = spec["repository_storage"]["object_repository"]
    if not re.fullmatch(r"ghcr\.io/[a-z0-9_.-]+/[a-z0-9_./-]+", repo): raise ValueError("媒体OCI仓库格式无效")
    with tempfile.TemporaryDirectory(prefix="mac-media-publication-") as td:
        mf = media_layout(root, items, Path(td) / "layout"); ref = f"{repo}:media-{mf.removeprefix('sha256:')[:24]}"
        ver = ["node", str(Path(framework) / "scripts/oci-publication-preflight.mjs"), "--ref", ref, "--artifact-type", "application/vnd.onepersonlab.mac-media.v1", "--source-url", spec["source"]["repository"], "--verify-only", "--digest-only", "--expected-digest", mf]
        if (bef := subprocess.run(ver, capture_output=True, text=True, timeout=120)).returncode:
            if "OCI artifact is not authenticated readable at " not in bef.stderr: raise ValueError("OCI现状核对失败；未重试写入")
            if (psh := subprocess.run(["oras", "cp", "--concurrency", "16", "--from-oci-layout", f"{Path(td)}/layout:media", ref], capture_output=True, text=True, timeout=900)).returncode: raise ValueError("OCI媒体推送失败：" + (psh.stderr.strip() or psh.stdout.strip()))
            subprocess.run(ver, capture_output=True, text=True, check=True, timeout=120)
        subprocess.run([*ver, "--anonymous"], capture_output=True, text=True, check=True, timeout=120)
    spec["object_source"] = {"repository": repo, "manifest_digest": mf, "published_all_catalog_objects": True, "published_object_count": len(items)}; atomic_write_json(root / "catalog/media-storage.json", spec)
    return {"status": "published", "object_count": len(items), "manifest_digest": mf}


def main():
    ap = argparse.ArgumentParser(description=__doc__); ap.add_argument("command", choices=["reconcile", "audit", "configure", "publish"]); ap.add_argument("--root", type=Path, default=ROOT)
    for k in ("--source-library", "--source-record", "--backlog", "--cache", "--framework"): ap.add_argument(k, type=Path)
    ap.add_argument("--require-published", action="store_true"); a = ap.parse_args()
    try:
        res = reconcile(a.root, source_library=a.source_library, source_record=a.source_record, cache=a.cache) if a.command == "reconcile" else configure(a.root, a.source_library, a.backlog) if a.command == "configure" else publish(a.root, a.framework or os.environ.get("OPL_FRAMEWORK_ROOT", "../one-person-lab")) if a.command == "publish" else audit(a.root, require_published=a.require_published)
        print(json.dumps(res, ensure_ascii=False, indent=2)); raise SystemExit(2 if res.get("errors") else 0)
    except (OSError, ValueError, subprocess.SubprocessError) as err: print(json.dumps({"status": "blocked", "errors": [str(err)]}, ensure_ascii=False)); raise SystemExit(2)


if __name__ == "__main__": main()
