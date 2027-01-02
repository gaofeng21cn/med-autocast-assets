#!/usr/bin/env python3
"""Build a complete compressed library with independent, reconstructable revisions."""
from __future__ import annotations

import argparse, copy, hashlib, json, os, posixpath, shutil, struct, subprocess, tarfile, tempfile, wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from _kit import atomic_write_json, atomic_write_text, read_jsonl, sha256_file, write_jsonl
from media_store import ROOT, cache_root, contained, locked, matches, read, sha

POLICY = "webp-exact-flac-verified-v2"
TEXT = {".json", ".yaml", ".yml", ".html", ".js", ".mjs", ".ts", ".css", ".md", ".py", ".txt", ".svg"}
write = atomic_write_json
run = lambda args: subprocess.run(args, check=True, capture_output=True, timeout=120)
canonical = lambda rec: hashlib.sha256(json.dumps({k: v for k, v in rec.items() if k not in {"schema", "revision"}}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]


def rewrite(val, mapping):
    if isinstance(val, dict): return {mapping.get(k, k): rewrite(v, mapping) for k, v in val.items()}
    return [rewrite(v, mapping) for v in val] if isinstance(val, list) else mapping.get(val, val) if isinstance(val, str) else val


def png_chunks(src):
    body, off, ch = src.read_bytes(), 8, {}
    while off + 12 <= len(body):
        ln, nm = struct.unpack(">I", body[off : off + 4])[0], body[off + 4 : off + 8]
        ch[nm] = body[off + 8 : off + 8 + ln]; off += ln + 12
    return ch


def audio_identity(p):
    d = json.loads(run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=sample_rate,channels", "-of", "json", str(p)]).stdout)
    return d["streams"], run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(p), "-map", "0:a:0", "-c:a", "pcm_s32le", "-f", "hash", "-hash", "sha256", "-"]).stdout


def encode(job, temporary):
    item, src, _lossless, movable = job; dg, ext = item["sha256"], src.suffix.lower(); dst = temporary / (dg + (".webp" if ext == ".png" else ".flac"))
    if not matches(src, item): raise ValueError("压缩来源已变化：" + item["path"])
    if ext == ".png":
        ch = png_chunks(src); w, h = struct.unpack(">II", ch[b"IHDR"][:8])
        if ch[b"IHDR"][8] > 8 or b"acTL" in ch: return dg, src, {"codec": "original", "reason": "bit_depth_or_animation"}
        if (b"gAMA" in ch or b"cHRM" in ch) and b"iCCP" not in ch: return dg, src, {"codec": "original", "reason": "png_color_metadata"}
        run(["cwebp", "-quiet", "-m", "4", "-metadata", "all", "-lossless", "-exact", "-q", "100", str(src), "-o", str(dst)])
        try:
            from PIL import Image
            with Image.open(src) as a, Image.open(dst) as b:
                orig, enc = a.convert("RGBA").tobytes(), b.convert("RGBA").tobytes()
                if a.info.get("icc_profile") != b.info.get("icc_profile"): raise ValueError("颜色配置改变：" + item["path"])
        except ImportError:
            if b"iCCP" in ch: return dg, src, {"codec": "original", "reason": "icc_verification_unavailable"}
            orig, enc = (run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(p), "-f", "rawvideo", "-pix_fmt", "rgba", "-"]).stdout for p in (src, dst))
        if len(orig) != w * h * 4 or orig != enc: raise ValueError("无损图像像素或Alpha改变：" + item["path"])
        if movable and min(orig[3::4]) == 255: raise ValueError("独立运动图层没有透明区域，不能把整图背景压缩后当部件：" + item["path"])
        det = {"codec": "webp_lossless", "rgba": "exact", "alpha": "exact", "color_metadata": "preserved", "width": w, "height": h}
    else:
        try:
            with wave.open(str(src), "rb") as wv:
                if wv.getsampwidth() > 3: return dg, src, {"codec": "original", "reason": "audio_bit_depth"}
        except (wave.Error, EOFError): return dg, src, {"codec": "original", "reason": "non_pcm_audio"}
        run(["flac", "-s", "-8", "-V", "--keep-foreign-metadata", "-o", str(dst), str(src)])
        if audio_identity(src) != audio_identity(dst): raise ValueError("无损音频采样或声道改变：" + item["path"])
        det = {"codec": "flac", "sample_verification": "decoded_pcm_sha256_rate_channels"}
    return (dg, src, {"codec": "original", "reason": "compression_not_smaller"}) if dst.stat().st_size >= item["bytes"] else (dg, dst, det)


def encode_cached(item, src, movable=False, cache=None):
    if not matches(src, item): raise ValueError("压缩来源已变化：" + item["path"])
    d = cache_root(cache) / "encodings" / POLICY / item["sha256"]
    with locked(d):
        if (rp := d / "receipt.json").is_file():
            rc = read(rp); res = src if rc["detail"].get("codec") == "original" else contained(d, rc["output"]["path"])
            if res != src and not matches(res, rc["output"]): raise ValueError("无损使用版缓存字节已变化：" + item["path"])
            if movable and rc["detail"].get("alpha_min") == 255: raise ValueError("独立运动图层没有透明区域：" + item["path"])
            return res, rc["detail"]
        require_encoders()
        with tempfile.TemporaryDirectory(prefix=".encode-", dir=d) as td:
            _, out, det = encode((item, src, True, movable), Path(td))
            if src.suffix.lower() == ".png":
                try:
                    from PIL import Image
                    with Image.open(src) as im: det["alpha_min"] = im.convert("RGBA").getchannel("A").getextrema()[0]
                except ImportError: det["alpha_min"] = min(run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(src), "-f", "rawvideo", "-pix_fmt", "rgba", "-"]).stdout[3::4])
                if movable and det["alpha_min"] == 255: raise ValueError("独立运动图层没有透明区域：" + item["path"])
            desc, res = None, src
            if out != src: res = d / out.name; out.replace(res); res.chmod(0o444); desc = {"path": res.name, "sha256": sha256_file(res), "bytes": res.stat().st_size}
            atomic_write_json(rp, {"output": desc, "detail": det}); return res, det


def prepare_asset(root, row, cache=None, resolved=None, *, validate_movable=True, runtime_only=False):
    root, resolved = Path(root), resolved or {}; rp = contained(root, row["portable_record"])
    if row.get("portable_record_sha256") and sha256_file(rp) != row["portable_record_sha256"]: raise ValueError("资产原记录字节已变化")
    rec = read(rp)
    if rec["id"] != row["source_id"] or rec["revision"] != row["revision"]: raise ValueError("资产原记录身份不一致")
    mp, srcs, dets, hashes = {}, {}, [], {}; cat = row.get("discovery", {}).get("category")
    mov_p = {p.get("path") for p in (rec.get("asset_bundle") or [rec.get("asset") or {"path": rec.get("entry")}])} if row["kind"] in {"image", "transparent_subject", "medical_cutout"} and cat not in {"stage", "environment"} else set()
    for part in rec["files"]:
        sfx = f"/{row['source_id']}/{row['revision']}/{part['path']}"; pays = [p for p in row["payload"] if p["path"].endswith(sfx)]
        if len(pays) != 1 or pays[0]["sha256"] != part["sha256"] or pays[0]["bytes"] != part["bytes"]: raise ValueError("缺少精确载荷映射：" + part["path"])
        src = Path(resolved[pays[0]["path"]]) if pays[0]["path"] in resolved else contained(root, pays[0]["path"])
        if runtime_only and part.get("role") == "sample" and not src.is_file() and Path(part["path"]).suffix.lower() not in ({".png", ".wav"} | TEXT): mp[part["path"]], srcs[part["path"]] = part["path"], None; continue
        if not matches(src, part): raise ValueError("素材源文件字节已变化：" + part["path"])
        out, det = src, {"codec": "original"}
        if part.get("role") != "evidence" and Path(part["path"]).suffix.lower() in {".png", ".wav"}:
            mov = validate_movable and (part["path"] in mov_p or (row["kind"] == "motion_recipe" and part["path"].startswith(("assets/", "original/files/"))))
            if src.suffix.lower() != Path(part["path"]).suffix.lower():
                with tempfile.TemporaryDirectory(prefix="mac-encode-input-") as td:
                    nm = Path(td) / Path(part["path"]).name
                    try: os.link(src, nm)
                    except OSError: shutil.copy2(src, nm)
                    out, det = encode_cached(part, nm, mov, cache); out = src if out == nm else out
            else: out, det = encode_cached(part, src, mov, cache)
        tgt = str(Path(part["path"]).with_suffix(out.suffix)) if out != src else part["path"]; mp[part["path"]], srcs[part["path"]] = tgt, out
        if out != src: dets.append({"path": part["path"], "encoded_path": tgt, "source_sha256": part["sha256"], **det}); hashes[part["sha256"]] = sha256_file(out)
    nrec = rewrite(copy.deepcopy(rec), {**mp, **hashes})
    if "source" in rec: nrec["source"] = copy.deepcopy(rec["source"])
    files, rout = [], {}
    for part in rec["files"]:
        src, tgt = srcs[part["path"]], mp[part["path"]]
        if src is None: files.append({"path": tgt, "role": "sample", "sha256": part["sha256"], "bytes": part["bytes"]}); continue
        if Path(part["path"]).suffix.lower() in TEXT and part.get("role") != "evidence":
            body = src.read_text(); upd = (json.dumps(rewrite(json.loads(body), {**mp, **hashes}), ensure_ascii=False, indent=2) + "\n") if Path(part["path"]).suffix.lower() == ".json" else text_references(body, part["path"], {**mp, **hashes})
            if upd != body and (Path(part["path"]).suffix.lower() != ".json" or json.loads(upd) != json.loads(body)):
                dg = hashlib.sha256(upd.encode()).hexdigest(); td = cache_root(cache) / "encodings" / POLICY / "text"
                with locked(td):
                    src = td / (dg + Path(part["path"]).suffix)
                    if not src.exists(): atomic_write_text(src, upd); src.chmod(0o444)
                    if sha256_file(src) != dg: raise ValueError("使用版代码缓存字节已变化")
        dsc = {"path": tgt, "role": part.get("role", "payload"), "sha256": sha256_file(src), "bytes": src.stat().st_size}
        files.append(dsc); rout[tgt] = str(src)
        if dsc["sha256"] != part["sha256"]: hashes[part["sha256"]] = dsc["sha256"]
    nrec["files"] = files
    for owner in (nrec, nrec.get("asset") or {}, *nrec.get("asset_bundle", [])):
        if owner.get("human_scale"): owner["human_scale"] = rewrite(owner["human_scale"], hashes)
    if files != rec["files"]: nrec["delivery"] = {"policy": POLICY, "source_asset_id": row["id"], "source_record_sha256": row["portable_record_sha256"], "encodings": dets}; nrec["revision"] = canonical(nrec)
    nid, pfx = f"paper:{row['source_id']}@{nrec['revision']}", f"payloads/paper-theatre/{row['source_id']}/{nrec['revision']}"
    res = {**row, "id": nid, "revision": nrec["revision"], "portable_record": f"records/paper-theatre/{row['source_id']}/{nrec['revision']}/record.json", "portable_record_sha256": hashlib.sha256((json.dumps(nrec, ensure_ascii=False, indent=2) + "\n").encode()).hexdigest(), "payload": [{**p, "path": f"{pfx}/{p['path']}"} for p in files]}
    if files != rec["files"]: res["delivery"] = {"policy": POLICY, "source_asset_id": row["id"], "encoding_review": "lossless_verified"}
    return {"row": res, "record": nrec, "resolved": {f"{pfx}/{p}": s for p, s in rout.items()}, "path_map": mp, "hash_map": hashes}


def text_references(body, relative, mapping):
    parent = posixpath.dirname(relative); pairs = {}
    for old, new in mapping.items():
        if old != new: pairs[old] = new; pairs[posixpath.relpath(old, parent or ".")] = posixpath.relpath(new, parent or ".")
    for old, new in sorted(pairs.items(), key=lambda p: -len(p[0])):
        for q in ('"', "'", "`"): body = body.replace(q + old + q, q + new + q)
        body = body.replace(f"url({old})", f"url({new})")
    return body


def optimize(root=ROOT, jobs=4, cache=None):
    root = Path(root).resolve()
    if (root / ".git").exists(): raise ValueError("压缩只写独立导出目录，不重写源码原件")
    rows, orig_cat, spec = read_jsonl(root / "catalog/assets.jsonl"), sha256_file(root / "catalog/assets.jsonl"), read(root / "catalog/media-storage.json")
    ex_al = read(root / "catalog/delivery-report.json").get("aliases", {}) if (root / "catalog/delivery-report.json").is_file() else {}
    if spec.get("delivery_policy") == POLICY: return read(root / "catalog/delivery-report.json")
    parts = {p["path"]: p for r in rows for p in r["payload"]}; id_m, rev_m, p_m, h_m, nrows, enc_f = {}, {}, {}, {}, [], {}
    with tempfile.TemporaryDirectory(prefix=".delivery-", dir=root.parent) as td:
        temp = Path(td)
        with ThreadPoolExecutor(max_workers=jobs) as ex: prepped = list(ex.map(lambda r: prepare_asset(root, r, cache), rows))
        for r, v in zip(rows, prepped):
            nr, rs = v["record"], v["row"]; atomic_write_json(root / rs["portable_record"], nr); rs["portable_record_sha256"] = sha256_file(root / rs["portable_record"])
            for p in rs["payload"]: t = temp / p["path"]; t.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(v["resolved"][p["path"]], t)
            nrows.append(rs); id_m[r["id"]], rev_m[r["revision"]], p_m[r["portable_record"]] = rs["id"], rs["revision"], rs["portable_record"]
            opfx, npfx = f"payloads/paper-theatre/{r['source_id']}/{r['revision']}/", f"payloads/paper-theatre/{r['source_id']}/{rs['revision']}/"
            for o in r["payload"]: p_m[o["path"]] = npfx + v["path_map"][o["path"].removeprefix(opfx)]
            h_m.update(v["hash_map"]); enc_f.update({d["source_sha256"]: d for d in nr.get("delivery", {}).get("encodings", [])})
        shutil.rmtree(root / "payloads"); (temp / "payloads").rename(root / "payloads")
    mp = {**id_m, **rev_m, **p_m, **h_m}; rmp = {**mp, **{"../../" + o: "../../" + n for o, n in p_m.items()}}
    for p in (root / "collections").rglob("*.json"): atomic_write_json(p, rewrite(read(p), mp))
    for p in (root / "tools").rglob("*"):
        if p.is_file() and p.suffix in TEXT:
            if p.suffix == ".json": atomic_write_json(p, rewrite(read(p), rmp))
            else: p.write_text(text_references(p.read_text(), str(p.relative_to(root)), p_m))
    nrows = rewrite(nrows, mp)
    for o, rs in zip(rows, nrows):
        if "delivery" in rs: rs["delivery"]["source_asset_id"] = o["id"]
    from query_assets import effective_row, load_curation
    cur = load_curation(root); nrows = [effective_row(r, cur) for r in nrows]; write_jsonl(root / "catalog/assets.jsonl", nrows)
    keep = {r["portable_record"] for r in nrows}
    for p in (root / "records").rglob("*"):
        if p.is_file() and str(p.relative_to(root)) not in keep: p.unlink()
    phys, log = {}, 0
    for r in nrows:
        for p in r["payload"]:
            f = contained(root, p["path"]); log += p["bytes"]
            if p["sha256"] in phys: f.unlink(); os.link(phys[p["sha256"]], f)
            else: phys[p["sha256"]] = f
            f.chmod(0o444)
    spec.update(profile="full", delivery_policy=POLICY, source_catalog_sha256=orig_cat); atomic_write_json(root / "catalog/media-storage.json", spec)
    rep = {"policy": POLICY, "source_catalog_sha256": orig_cat, "original_media_bytes": sum(p["bytes"] for p in parts.values()), "installed_media_bytes": sum(p.stat().st_size for p in phys.values()), "referenced_media_bytes": log, "duplicate_content_eliminated_bytes": log - sum(p.stat().st_size for p in phys.values()), "registered_versions": len(nrows), "encoded_unique_files": len(enc_f), "codecs": {c: sum(i["codec"] == c for i in enc_f.values()) for c in sorted({i["codec"] for i in enc_f.values()})}, "semantic_review": "current_shot_required", "aliases": {**{o: id_m.get(c, c) for o, c in ex_al.items()}, **id_m}}
    atomic_write_json(root / "catalog/delivery-report.json", rep)
    from materialize_package import materialize; materialize(root, profile="full"); return rep


def require_encoders():
    if miss := [n for n in ("cwebp", "ffmpeg", "ffprobe", "flac") if not shutil.which(n)]: raise ValueError(f"从原件构建压缩包需要 {', '.join(miss)}；可直接安装已预构建的完整版，无需本机转码")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__); ap.add_argument("--root", type=Path, default=ROOT); ap.add_argument("--export", type=Path, required=True); ap.add_argument("--jobs", type=int, default=4); ap.add_argument("--archive", type=Path); ap.add_argument("--cache", type=Path); a = ap.parse_args()
    from materialize_package import export; export(a.root, a.export, "full", cache=a.cache); res = optimize(a.export, max(1, min(a.jobs, 8)), a.cache)
    if a.archive:
        if a.archive.exists(): raise ValueError("压缩包目标已存在，保留现有文件")
        with tarfile.open(a.archive, "w:gz", compresslevel=6) as tf: tf.add(a.export, arcname="mac-media-assets")
        res = {**res, "archive": str(a.archive), "archive_bytes": a.archive.stat().st_size, "archive_sha256": sha256_file(a.archive)}
    print(json.dumps(res, ensure_ascii=False, indent=2))
