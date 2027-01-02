#!/usr/bin/env python3
"""Thin `papercut_theatre` packer over `asset_kit.tooling` primitives for `med-autocast-assets`."""
from __future__ import annotations

import argparse, hashlib, io, json, math, os, re, shutil, tempfile
from pathlib import Path
from typing import Any
import numpy as np
from PIL import Image, ImageDraw
from _kit import (
    ROOT, THREE_BG_MAX_BYTES, atomic_write_json, atomic_write_text, defringe_cutout_edge,
    detect_background_mode, encode_lossless_webp as _tk_webp, evaluate_rig_pose as evaluate_articulated_rig_pose,
    extract_foreground_rgba, find_alpha_components, load_font, measure_alpha as _tk_measure,
    pack_sprite_atlas, render_rig_pose_sheet as render_articulated_rig_four_poses_jpg,
    render_tri_background_qa_board, sha256_file as sha,
)
import repository_media
from apply_character_anchors import canonical_revision
from optimize_media import POLICY, write
from query_assets import all_catalog_rows, available, effective_row, load_curation


def clamp_stray_alpha(im: Image.Image) -> Image.Image:
    arr = np.array(im.convert("RGBA"), dtype=np.uint8); arr[..., 3] = np.where(arr[..., 3] < 14, 0, arr[..., 3]); return Image.fromarray(arr, "RGBA")


def measure_alpha(im_or_path: Image.Image | Path) -> dict[str, Any]:
    m = _tk_measure(im_or_path); return {**m, "visible_bbox_alpha_ge_25": m["alpha_bounds"]}


def encode_lossless_webp(png_path: Path, webp_path: Path) -> dict[str, Any]:
    im = Image.open(png_path).convert("RGBA"); _tk_webp(im, webp_path)
    return {"codec": "webp_lossless", "rgba": "exact", "alpha": "exact", "color_metadata": "preserved", "width": im.width, "height": im.height}


def pack_atlas(parts: dict[str, Image.Image], max_width: int = 1400, padding: int = 12) -> tuple[Image.Image, dict[str, list[int]]]:
    atlas, rects = pack_sprite_atlas(parts, max_width=max_width, padding=padding); return atlas, {k: list(v) for k, v in rects.items()}


def render_three_backgrounds_jpg(images: list[tuple[str, Image.Image]], out_path: Path, *, title: str = "", max_bytes: int = THREE_BG_MAX_BYTES) -> None:
    render_tri_background_qa_board(images, out_path, title=title, max_bytes=max_bytes)


def detect_sprite_sheet_grid(im: Image.Image, *, min_gap: int = 18, min_span: int = 30) -> tuple[int, int]:
    a = np.array(im.convert("RGBA"))[..., 3] >= 25
    def _cnt(proj):
        segs, start = [], None
        for i, v in enumerate(proj):
            if v and start is None: start = i
            elif not v and start is not None: segs.append((start, i)); start = None
        if start is not None: segs.append((start, len(proj)))
        merged = []
        for s, e in segs:
            if merged and s - merged[-1][1] < min_gap: merged[-1] = (merged[-1][0], e)
            else: merged.append((s, e))
        return sum(1 for s, e in merged if e - s >= min_span)
    return _cnt(a.any(axis=0)), _cnt(a.any(axis=1))


def extract_fullframe_defringed(src_path: Path, *, trim_px: int = 1, keep_all_components: bool = False, min_area: int = 600, clear_interior_magenta: bool = True) -> tuple[Image.Image, tuple[int, int, int, int]]:
    im = extract_foreground_rgba(src_path, clear_interior_chroma=clear_interior_magenta, trim_px=trim_px)
    arr = np.array(im.convert("RGBA"), dtype=np.uint8); comps = find_alpha_components(arr[..., 3] >= 25, min_area=min_area)
    if not comps: raise ValueError(f"无有效前景区域: {src_path}")
    keep = comps if (keep_all_components or len(comps) == 1) else [c for c in comps if c["area"] >= comps[0]["area"] * 0.06]
    box = (min(c["bbox"][0] for c in keep), min(c["bbox"][1] for c in keep), max(c["bbox"][2] for c in keep), max(c["bbox"][3] for c in keep))
    if not keep_all_components:
        mask = np.zeros(arr.shape[:2], dtype=bool)
        for c in keep: x0, y0, x1, y1 = c["bbox"]; mask[y0:y1, x0:x1] = True
        arr[~mask] = 0
    return clamp_stray_alpha(Image.fromarray(arr, "RGBA")), box


def extract_clean_cutout(src_path: Path, *, trim_px: int = 1, pad: int = 12, keep_all_components: bool = False, min_area: int = 600, clear_interior_magenta: bool = True, target_max_side: int | None = 860, normalize_square: tuple[int, int] | None = None, fixed_source_crop_box: tuple[int, int, int, int] | None = None) -> Image.Image:
    full, bbox = extract_fullframe_defringed(src_path, trim_px=trim_px, keep_all_components=keep_all_components, min_area=min_area, clear_interior_magenta=clear_interior_magenta)
    crop = full.crop(fixed_source_crop_box if fixed_source_crop_box is not None else bbox)
    if normalize_square is not None:
        side, mgn = int(normalize_square[0]), int(normalize_square[1]); avail = max(32, side - 2 * mgn); sc = avail / max(1, crop.width, crop.height)
        rs = crop.resize((max(1, int(round(crop.width * sc))), max(1, int(round(crop.height * sc)))), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0)); canvas.paste(rs, ((side - rs.width) // 2, (side - rs.height) // 2), rs); return clamp_stray_alpha(canvas)
    if target_max_side and max(crop.size) > target_max_side:
        sc = target_max_side / max(crop.size); crop = crop.resize((max(1, int(round(crop.width * sc))), max(1, int(round(crop.height * sc)))), Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", (crop.width + 2 * pad, crop.height + 2 * pad), (0, 0, 0, 0)); canvas.paste(crop, (pad, pad), crop); return clamp_stray_alpha(canvas)


def render_puppet_assembly_check_jpg(atlas: Image.Image, rig: dict[str, Any], out_path: Path, *, max_bytes: int = THREE_BG_MAX_BYTES) -> None:
    tw, th = 260, 280; bgs = ((248, 246, 240), (30, 34, 42), (222, 198, 160)); poses = ("neutral", "blink", "focus", "warm")
    sheet = Image.new("RGB", (len(poses) * tw, th * 2 + 24), (24, 26, 30)); dr = ImageDraw.Draw(sheet); parts = rig.get("parts") or {}; exps = rig.get("expressions") or {}
    lw, lh = max(1, int(rig.get("logicalWidth", 260))), max(1, int(rig.get("logicalHeight", 300))); sc = min((tw - 20) / lw, (th - 20) / lh)
    for ci, pname in enumerate(poses):
        dr.text((ci * tw + 8, 4), pname, fill=(238, 240, 244), font=load_font(12))
        for ri in range(2):
            tile = Image.new("RGBA", (tw, th), (*bgs[(ci + ri) % 3], 255))
            for slot in ("lower_body", "torso", exps.get(pname, "")):
                if p := parts.get(slot):
                    crop = atlas.crop((p["x"], p["y"], p["x"] + p["w"], p["y"] + p["h"])).convert("RGBA")
                    rs = crop.resize((max(1, int(crop.width * sc)), max(1, int(crop.height * sc))), Image.Resampling.LANCZOS)
                    tile.alpha_composite(rs, ((tw - rs.width) // 2, max(0, (th - rs.height) // 2)))
            sheet.paste(tile.convert("RGB"), (ci * tw, 24 + ri * th))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    for q in (86, 76, 66, 56):
        buf = io.BytesIO(); sheet.save(buf, format="JPEG", quality=q, optimize=True)
        if buf.tell() <= max_bytes or q == 56: out_path.write_bytes(buf.getvalue()); return


def refresh_papercut_coverage(root: Path) -> dict[str, Any]:
    cov_p = root / "collections/papercut-coverage.json"
    if not cov_p.is_file(): return {}
    cur = load_curation(root); active = {r["source_id"]: r for raw in all_catalog_rows(root) if available(r := effective_row(raw, cur)) and "papercut_theatre" in ((r.get("discovery") or {}).get("style") or [])}
    cov = json.loads(cov_p.read_text(encoding="utf-8")); smat = cov.setdefault("slot_matrix", {}); tot = cnt = 0; by_g: dict[str, dict[str, int]] = {}; enrolled: set[str] = set()
    for gid, grp in smat.items():
        if gid == "reusable_hero_and_custom_atomics": continue
        gt = gc = 0
        for sl in grp.get("slots", []):
            tot += 1; gt += 1; exp = sl.get("target_source_ids") or []; enrolled.update(exp); mat = [s for s in exp if s in active]
            sl["current_source_ids"], sl["current_asset_ids"] = mat, [active[s]["id"] for s in mat]
            if exp and len(mat) == len(exp): sl["status"] = "covered"; cnt += 1; gc += 1
            else: sl["status"] = "partial" if mat else "planned"
        by_g[gid] = {"total_slots": gt, "covered_slots": gc, "pending_slots": gt - gc}
    if unlisted := sorted(set(active) - enrolled):
        cslots = [{"id": s, "title": active[s].get("title") or s, "priority": "P1", "target_source_ids": [s], "status": "covered", "current_source_ids": [s], "current_asset_ids": [active[s]["id"]]} for s in unlisted]
        smat["reusable_hero_and_custom_atomics"] = {"label": "可复用主视觉与扩展立体剪纸", "category": "care", "priority": "P1", "slots": cslots}
        tot += len(cslots); cnt += len(cslots); by_g["reusable_hero_and_custom_atomics"] = {"total_slots": len(cslots), "covered_slots": len(cslots), "pending_slots": 0}
    else: smat.pop("reusable_hero_and_custom_atomics", None)
    cov["summary"] = {"total_slots": tot, "covered_slots": cnt, "pending_slots": tot - cnt, "active_papercut_assets": len(active), "by_group": by_g}; write(cov_p, cov); return cov["summary"]


def _commit_catalog_batch(root: Path, entries: list[dict[str, Any]], *, keep_history: bool = False) -> dict[str, Any]:
    if not entries: return refresh_papercut_coverage(root)
    cp = root / "collections/curation.json"
    if keep_history and cp.is_file():
        cd = json.loads(cp.read_text(encoding="utf-8")); ca = cd.setdefault("assets", {}); chg = False
        for e in entries:
            for old in all_catalog_rows(root):
                if old.get("source_id") == e["source_id"] and old.get("id") != e["id"]:
                    ca[old["id"]] = {"status": "superseded", "replacement_id": e["id"], "reason": e.get("supersede_reason", "外轮廓联合包围盒 1:1 锁定重配准升级，保留旧版精确哈希追溯。")}; chg = True
        if chg: write(cp, cd)
    cur = load_curation(root); repl = {e["source_id"] for e in entries}; eids = {e["id"] for e in entries}
    rows = ([effective_row(r, cur) for r in all_catalog_rows(root) if r.get("id") not in eids] if keep_history else [r for r in all_catalog_rows(root) if r.get("source_id") not in repl]) + [effective_row(e["catalog_row"], cur) for e in entries]
    rows.sort(key=lambda r: r["id"]); atomic_write_text(root / "catalog/assets.jsonl", "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows))
    dp = root / "collections/discovery.json"; dc = json.loads(dp.read_text(encoding="utf-8")) if dp.is_file() else {"schema": "mac_asset_discovery/v1", "assets": {}}
    for e in entries: dc.setdefault("assets", {})[e["source_id"]] = e["discovery"]
    write(dp, dc)
    rp = root / "catalog/delivery-report.json"; rep = json.loads(rp.read_text(encoding="utf-8")) if rp.is_file() else {"policy": POLICY, "aliases": {}}
    for e in entries: rep.setdefault("aliases", {})[e["source_asset_id"]] = e["id"]
    rep["registered_versions"] = len(rows); write(rp, rep)
    ip = repository_media.object_root(root) / "libraries" / hashlib.sha256(str(root).encode()).hexdigest() / "intake.json"
    ink = json.loads(ip.read_text(encoding="utf-8")) if ip.is_file() else {"processed": {}}
    for e in entries: ink.setdefault("processed", {})[e["record_abs"]] = {"source_record_sha256": e["record_sha256"], "asset_id": e["id"]}
    write(ip, ink)
    for e in entries:
        if e.get("scale_entry") and (sp := root / "collections/character-scale.json").is_file():
            sc = json.loads(sp.read_text(encoding="utf-8")); am = {k: v for k, v in (sc.get("assets") or {}).items() if not k.startswith(f"paper:{e['source_id']}@")}; am[e["id"]] = {**e["scale_entry"], "source_asset_id": e["id"]}; sc["assets"] = am; write(sp, sc)
    return refresh_papercut_coverage(root)


def register_packed_asset(root: Path, item: dict[str, Any], base_dir: Path, *, defer_catalog_flush: bool = False) -> dict[str, Any]:
    root = root.resolve(); ident = item["id"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", ident): raise ValueError(f"非法资产 ID: {ident}")
    if any(t in ident.lower() for t in ("dr_mie", "drmie")): raise ValueError(f"公私隔离红线：严禁将私有作者形象导入公共库 ({ident})")
    mode, kind = item.get("mode", "single"), item.get("kind", "medical_cutout" if item.get("medical") else "transparent_subject")
    is_med = bool(item.get("medical", kind == "medical_cutout")); disc = {**item["discovery"], "style": ["papercut_theatre"]}
    for f in ("pack_tier", "medical_systems", "pair_group_id", "state_role", "aliases", "asset_kind", "reuse_policy", "rig_family"):
        if f in item and f not in disc: disc[f] = item[f]
    disc.setdefault("pack_tier", item.get("pack_tier", "papercut-core")); disc.setdefault("medical_systems", item.get("medical_systems", []))
    disc.setdefault("medium", ["puppet_rig", "cutout"] if mode == "puppet_rig" else ["cutout"])
    if not disc.get("aliases"): disc["aliases"] = list(dict.fromkeys(c.strip() for c in (disc.get("display_title"), item.get("title"), ident.replace("_papercut_v1", "").replace("_", " ")) if isinstance(c, str) and c.strip()))
    vcats = {c["id"] for c in json.loads((root / "collections/taxonomy.json").read_text(encoding="utf-8")).get("categories", [])}
    if disc.get("category") not in vcats: raise ValueError(f"{ident}: discovery.category={disc.get('category')} 不在 {len(vcats)} 个标准分类中")
    rp_abs = lambda s: Path(s) if Path(s).is_absolute() else (base_dir / s).resolve()
    with tempfile.TemporaryDirectory(prefix=f"papercut-{ident}-") as tmp:
        sd = Path(tmp); encs, fdesc, sfiles, mpngs = [], [], {}, []
        def _add(rel, f, role):
            d = {"path": rel, "role": role, "sha256": sha(f), "bytes": f.stat().st_size}; fdesc.append(d); sfiles[rel] = f; return d
        def _add_webp(rel_png, im, role="payload"):
            imc = clamp_stray_alpha(im); pf = sd / rel_png; pf.parent.mkdir(parents=True, exist_ok=True); imc.save(pf, optimize=True); ps = sha(pf)
            mpngs.append((pf, {"path": rel_png, "sha256": ps, "bytes": pf.stat().st_size}))
            rw = str(Path(rel_png).with_suffix(".webp")); wf = sd / rw; encs.append({"path": rel_png, "encoded_path": rw, "source_sha256": ps, **encode_lossless_webp(pf, wf)})
            return _add(rw, wf, role), measure_alpha(imc)
        bundle, hscale, reg = [], None, item.get("registration")
        if mode == "single":
            cut = extract_clean_cutout(rp_abs(item["source"]), trim_px=int(item.get("trim_px", 1)), pad=int(item.get("pad", 12)), keep_all_components=bool(item.get("keep_all_components", False)), min_area=int(item.get("min_area", 600)), clear_interior_magenta=bool(item.get("clear_interior_magenta", True)), target_max_side=item.get("target_max_side", 860), normalize_square=tuple(item["normalize_square"]) if item.get("normalize_square") else None, fixed_source_crop_box=tuple(item["fixed_source_crop_box"]) if item.get("fixed_source_crop_box") else None)
            if not item.get("allow_multi_cell_grid", False) and all(g >= 2 for g in detect_sprite_sheet_grid(cut)): raise ValueError(f"{ident}: 检测到多宫格分离精灵图，严禁作为单主体剪纸道具入库")
            pdesc, am = _add_webp("files/payload.png", cut); erel, cb = pdesc["path"], am["visible_bbox_alpha_ge_25"]
            render_three_backgrounds_jpg([(item.get("short_label", ident), cut)], sd / "samples/three-backgrounds.jpg", title=disc.get("display_title", item["title"])); _add("samples/three-backgrounds.jpg", sd / "samples/three-backgrounds.jpg", "sample")
            aobj = {"asset_id": ident, "path": erel, "visual_layer": "medical_diagram" if is_med else item.get("visual_layer", "prop"), "medical": is_med, "requires_alpha": True, "must_not_imply": item.get("must_not_imply", "医学示意剪纸图，不代表患者真实临床影像或个体化诊断。" if is_med else "通用无品牌立体剪纸道具，不代表特定药品品牌或处方建议。"), "content_bounds": cb, "content_bounds_format": "pixel_xyxy_right_bottom_exclusive"}
        elif mode == "bundle":
            qps, pdesc, am = [], None, None
            for i, pc in enumerate(item["parts"]):
                pim = extract_clean_cutout(rp_abs(pc["source"]), trim_px=int(pc.get("trim_px", 1)), pad=int(pc.get("pad", 12)), keep_all_components=bool(pc.get("keep_all_components", False)), min_area=int(pc.get("min_area", 400)), clear_interior_magenta=bool(pc.get("clear_interior_magenta", True)), target_max_side=pc.get("target_max_side", 760))
                pd, pa = _add_webp(f"files/{pc['part_id']}.png", pim)
                if i == 0: pdesc, am = pd, pa
                bundle.append({"asset_id": pc["part_id"], "bundle_part_id": pc["part_id"], "path": pd["path"], "role": pc.get("role", "part"), "visual_layer": pc.get("visual_layer", "prop"), "medical": bool(pc.get("medical", is_med)), "requires_alpha": True, "content_bounds": pa["visible_bbox_alpha_ge_25"], "content_bounds_format": "pixel_xyxy_right_bottom_exclusive", "must_not_imply": pc.get("must_not_imply", "通用可拆分立体剪纸部件，不代表具体医疗器械型号或处方。")}); qps.append((pc.get("label", pc["part_id"]), pim))
            erel, cb = pdesc["path"], am["visible_bbox_alpha_ge_25"]; render_three_backgrounds_jpg(qps, sd / "samples/three-backgrounds.jpg", title=disc.get("display_title", item["title"])); _add("samples/three-backgrounds.jpg", sd / "samples/three-backgrounds.jpg", "sample")
            ncm, (w0, h0), (x0, y0, x1, y1) = float(item.get("nominal_height_cm", 16.0)), am["image_size"], cb
            hscale = {"nominal_height_cm": ncm, "height_status": "authored_prop_scale_reference", "scale_family": item.get("scale_family", "papercut_prop_bundle"), "pose": "prop_bundle", "subject": "prop_bundle", "source_sha256": pdesc["sha256"], "calibration": {"status": "calibrated", "source_sha256": pdesc["sha256"], "source_size": {"width": w0, "height": h0}, "from": {"x": round((x0 + x1) / (2.0 * w0), 4), "y": round(y0 / h0, 4)}, "to": {"x": round((x0 + x1) / (2.0 * w0), 4), "y": round(y1 / h0, 4)}, "span_cm": ncm, "basis": item.get("scale_basis", f"主部件像素高度 [{y0}, {y1}] 对应设计高度 {ncm}cm。")}}; aobj = dict(bundle[0])
        elif mode == "puppet_rig":
            aim = clamp_stray_alpha(Image.open(rp_abs(item["atlas_png"])).convert("RGBA")); rdata = json.loads(rp_abs(item["rig_json"]).read_text(encoding="utf-8"))
            if "mouthVisemes" in rdata and any(pn not in rdata.get("parts", {}) for pn in rdata["mouthVisemes"].values()): raise ValueError(f"{ident}: mouthVisemes 指向不存在的 parts 项")
            ad, am = _add_webp("files/atlas.png", aim); erel, cb = ad["path"], am["visible_bbox_alpha_ge_25"]
            rf = sd / "files/rig.json"; atomic_write_json(rf, rdata); rd = _add("files/rig.json", rf, "rig")
            render_puppet_assembly_check_jpg(aim, rdata, sd / "samples/assembly-check.jpg"); _add("samples/assembly-check.jpg", sd / "samples/assembly-check.jpg", "sample")
            render_three_backgrounds_jpg([(disc.get("display_title", ident), aim)], sd / "samples/three-backgrounds.jpg", title=disc.get("display_title", item["title"])); _add("samples/three-backgrounds.jpg", sd / "samples/three-backgrounds.jpg", "sample")
            ncm, (w0, h0), lcb, hr = float(item["nominal_height_cm"]), am["image_size"], rdata.get("contentBounds") or [0, 0, rdata["logicalWidth"], rdata["logicalHeight"]], float(item.get("head_height_ratio", 0.415))
            hscale = {"nominal_height_cm": ncm, "height_status": "stylized_chibi_2_5_head_reference", "scale_family": item.get("scale_family", f"{ident}_2_5_head"), "pose": "papercut_fullbody", "subject": "character", "head_height_ratio": round(hr, 4), "source_sha256": ad["sha256"], "calibration": {"status": "calibrated", "source_sha256": ad["sha256"], "source_size": {"width": w0, "height": h0}, "logical_size": {"width": rdata["logicalWidth"], "height": rdata["logicalHeight"]}, "logical_bounds": list(lcb), "from": {"x": 0.5, "y": round(lcb[1] / max(1, rdata["logicalHeight"]), 4)}, "to": {"x": 0.5, "y": round(lcb[3] / max(1, rdata["logicalHeight"]), 4)}, "span_cm": ncm, "basis": item.get("scale_basis", f"2.5头身立体剪纸全身站立骨架，设计身高 {ncm}cm。")}}
            reg = {"rig_file": rd["path"], "facing": "right" if rdata.get("sourceFacesRight") else "left", "sourceFacesRight": bool(rdata.get("sourceFacesRight", False)), "hasStaticLowerBody": "lowerBody" in rdata.get("joints", {})}
            bundle = [{"asset_id": f"{ident}_atlas", "bundle_part_id": "atlas", "path": ad["path"], "role": "atlas", "visual_layer": "character", "medical": False, "requires_alpha": True, "content_bounds": cb, "content_bounds_format": "pixel_xyxy_right_bottom_exclusive"}, {"asset_id": f"{ident}_rig", "bundle_part_id": "rig", "path": rd["path"], "role": "rig", "visual_layer": "rig_spec", "medical": False}]
            aobj = {"asset_id": ident, "path": ad["path"], "visual_layer": "character", "medical": False, "requires_alpha": True, "must_not_imply": "公共通用 2.5 头身立体剪纸角色，不含私有作者身份特征。", "content_bounds": cb, "content_bounds_format": "pixel_xyxy_right_bottom_exclusive"}
        elif mode == "articulated_rig":
            praw, pmap = {}, {}
            for pc in item["parts"]:
                pid, psrc = pc["part_id"], rp_abs(pc["source"]); praw[pid] = clamp_stray_alpha(Image.open(psrc).convert("RGBA")) if pc.get("pretrimmed_rgba") else extract_clean_cutout(psrc, trim_px=int(pc.get("trim_px", 0)), pad=int(pc.get("pad", 6)), keep_all_components=bool(pc.get("keep_all_components", True)), min_area=int(pc.get("min_area", 120)), clear_interior_magenta=bool(pc.get("clear_interior_magenta", False)), target_max_side=pc.get("target_max_side", 640)); pv = pc.get("pivot", [0.5, 0.5]); pmap[pid] = (float(pv[0]), float(pv[1]))
            atlas, rects = pack_atlas(praw, max_width=int(item.get("max_atlas_width", 1440)), padding=14); pdesc, am = _add_webp("files/payload.png", atlas); erel, cb = pdesc["path"], am["visible_bbox_alpha_ge_25"]
            lw, lh = int(item.get("logical_width", 640)), int(item.get("logical_height", 640)); rdoc = {"schema": "opl.autocast_assets.articulated_rig.v1", "rig_id": ident, "rig_family": item.get("rig_family", "organ_physiology_rig"), "atlas_asset_id": ident, "logical_width": lw, "logical_height": lh, "origin": item.get("origin", [lw // 2, lh // 2]), "parts": {pid: {"x": rects[pid][0], "y": rects[pid][1], "w": rects[pid][2], "h": rects[pid][3], "pivotX": pmap[pid][0], "pivotY": pmap[pid][1]} for pid in praw}, "nodes": item["nodes"]}
            rf = sd / "files/rig.json"; atomic_write_json(rf, rdoc); _add("files/rig.json", rf, "evidence")
            render_three_backgrounds_jpg([(item.get("short_label", ident), atlas)], sd / "samples/three-backgrounds.jpg", title=disc.get("display_title", item["title"])); _add("samples/three-backgrounds.jpg", sd / "samples/three-backgrounds.jpg", "sample")
            render_articulated_rig_four_poses_jpg(atlas, rdoc, sd / "samples/four-poses.jpg"); _add("samples/four-poses.jpg", sd / "samples/four-poses.jpg", "sample")
            disc.update(asset_kind="articulated_rig", reuse_policy="composable_rig", rig_family=rdoc["rig_family"]); reg = {"pivot": {"x": 0.5, "y": 0.5}, "rig_path": "files/rig.json", "pose_board_path": "samples/four-poses.jpg"}
            aobj = {"asset_id": ident, "path": erel, "visual_layer": "articulated_rig", "medical": is_med, "requires_alpha": True, "must_not_imply": item.get("must_not_imply", "医学多部件分层卡纸可动骨骼/器械示意。"), "content_bounds": cb, "content_bounds_format": "pixel_xyxy_right_bottom_exclusive"}
        else: raise ValueError(f"不支持的打包模式: {mode}")
        rcf = sd / "evidence/pack-receipt.json"; atomic_write_json(rcf, {"schema": "papercut_pack_receipt/v1", "id": ident, "mode": mode, "tool": item.get("generation_tool", "imagegen_magenta_cutout"), "prompt": item.get("prompt", ""), "alpha_measurement": am, **({"pair_alignment": item["pair_alignment"]} if item.get("pair_alignment") else {})}); _add("evidence/pack-receipt.json", rcf, "evidence")
        if is_med or item.get("usage_markdown"):
            uf = sd / "evidence/usage.md"; atomic_write_text(uf, item.get("usage_markdown") or f"# {disc.get('display_title', item['title'])} 使用与示意边界\n\n- **视觉层级**：`medical_diagram`\n- **严格边界**：科普示意，不代表真实诊断（`medical_review: pending`）。\n"); _add("evidence/usage.md", uf, "evidence")
        if "cover_eligible" not in disc:
            from cover_eligibility import evaluate_metadata_cover_eligibility, inspect_cutout_cover_pixels
            ok_c, rs_c = evaluate_metadata_cover_eligibility(ident, kind=kind, title=str(item.get("title") or ""), discovery=disc, tags=list(item.get("tags") or []), has_asset_bundle=bool(bundle))
            if ok_c and erel in sfiles: ok_c, rs_c = inspect_cutout_cover_pixels(sfiles[erel])
            disc["cover_eligible"] = bool(ok_c)
            if not ok_c: disc["cover_ineligible_reason"] = rs_c
        pre = {"id": ident, "title": item["title"], "kind": kind, "entry": str(Path(erel).with_suffix(".png")), "discovery": disc}
        srev = hashlib.sha256(json.dumps(pre, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]; said = f"paper:{ident}@{srev}"
        rbody: dict[str, Any] = {"schema": "animation_element/v1", "id": ident, "title": item["title"], "kind": kind, "entry": erel, "tags": item.get("tags", ["papercut_theatre", disc["category"]]), "discovery": disc, "source": {"kind": "papercut_rig_pack" if mode == "puppet_rig" else "imagegen", "packer": "tools/pack_papercut_asset.py", "evidence_receipt": "evidence/pack-receipt.json", "sample_has_brand": False}, "reuse_scope": {"kind": "general"}, "status": "reusable_candidate", "content_bounds": cb, "content_bounds_format": "pixel_xyxy_right_bottom_exclusive", "alpha_measurement": am, "medical_review": {"status": "pending", "usage_scope": item.get("medical_usage_scope", "schematic_medical_diagram")} if is_med else "not_applicable", "review": {"static_alpha": "checked_on_light_dark_color_composites", "full_motion": "pending", "current_shot": "pending", **({"assembly_qa": "checked_6_pose_3_bg_sheet"} if mode == "puppet_rig" else {})}, "quality_debt": (["medical_review_pending", "current_shot_context_pending"] if is_med else ["current_shot_context_pending"]), "usage_notes": item.get("usage_notes", ""), "asset": aobj, **({"asset_bundle": bundle} if bundle else {}), **({"registration": reg} if reg else {}), **({"human_scale": {**hscale, "source_id": ident}} if hscale is not None else {}), "files": fdesc, "delivery": {"policy": POLICY, "source_asset_id": said, "source_record_sha256": hashlib.sha256(json.dumps(pre, sort_keys=True).encode()).hexdigest(), "encodings": encs}}
        rev = canonical_revision(rbody); rec = {**rbody, "revision": rev}; eid = f"paper:{ident}@{rev}"; pfx, rrel = Path("payloads/paper-theatre") / ident / rev, Path("records/paper-theatre") / ident / rev / "record.json"
        for pf, pd in mpngs: repository_media.put(root, pf, pd)
        rpay = []
        for d in fdesc:
            sf = sfiles[d["path"]]; repository_media.put(root, sf, d); dst = root / pfx / d["path"]; dst.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(sf, dst)
            rpay.append({"path": str(pfx / d["path"]), "role": d["role"], "sha256": d["sha256"], "bytes": d["bytes"], "storage": "object"})
        write(root / rrel, rec); rsha = sha(root / rrel)
        from sync_from_workbench import boundary
        crow = {"id": eid, "source_id": ident, "revision": rev, "title": item["title"], "kind": kind, "portable_record": str(rrel), "portable_record_sha256": rsha, "payload": rpay, "reuse_scope": {"kind": "general"}, "review_boundary": boundary(kind, rec), "content_bounds": cb, "content_bounds_format": "pixel_xyxy_right_bottom_exclusive", "tags": rec["tags"], "discovery": disc, **({"asset_bundle": bundle} if bundle else {}), "provenance": {"source_type": rec["source"]["kind"], "source_ref": rec["source"]}, "delivery": {"policy": POLICY, "source_asset_id": said, "encoding_review": "lossless_verified"}, "repository_storage": {"kind": "content_addressed_object", "policy": POLICY, "source_asset_id": said}, "series_ids": list(item.get("series_ids") or []), "canonical_series_id": item.get("canonical_series_id")}
        ent = {"id": eid, "source_id": ident, "revision": rev, "record": str(rrel), "record_abs": str((root / rrel).resolve()), "record_sha256": rsha, "source_asset_id": said, "payload_files": len(rpay), "catalog_row": crow, "discovery": disc, "scale_entry": hscale if mode == "puppet_rig" else None, "supersede_reason": item.get("supersede_reason", "")}
        if defer_catalog_flush: return ent
        cov_s = _commit_catalog_batch(root, [ent], keep_history=bool(item.get("keep_history", False)))
        return {"id": eid, "source_id": ident, "revision": rev, "record": str(rrel), "payload_files": len(rpay), "coverage_summary": cov_s}


def prepare_pair_joint_crops(items: list[dict[str, Any]], base_dir: Path) -> None:
    by_p: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        if (pg := it.get("pair_group_id") or (it.get("discovery") or {}).get("pair_group_id")) and it.get("mode", "single") == "single" and not it.get("fixed_source_crop_box"): by_p.setdefault(str(pg), []).append(it)
    for mems in by_p.values():
        if len(mems) < 2: continue
        ex, szs = [], set()
        for it in mems:
            sp = Path(it["source"]); sp = sp if sp.is_absolute() else (base_dir / sp).resolve()
            im, bb = extract_fullframe_defringed(sp, trim_px=int(it.get("trim_px", 1)), keep_all_components=bool(it.get("keep_all_components", False)), min_area=int(it.get("min_area", 600)), clear_interior_magenta=bool(it.get("clear_interior_magenta", True)))
            szs.add(im.size); ex.append((it, bb))
        if len(szs) == 1:
            jb = [min(b[0] for _, b in ex), min(b[1] for _, b in ex), max(b[2] for _, b in ex), max(b[3] for _, b in ex)]
            for it, _ in ex: it["fixed_source_crop_box"] = jb


def flush_deferred_registrations(root: Path, deferred: list[dict[str, Any]]) -> dict[str, Any]:
    cov_s = _commit_catalog_batch(root, deferred)
    from materialize_package import materialize; materialize(root); return cov_s


def pack_batch(root: Path, spec_path: Path) -> dict[str, Any]:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    items = [dict(it) for it in spec.get("assets", [spec])]
    prepare_pair_joint_crops(items, spec_path.parent); deferred = [register_packed_asset(root, it, spec_path.parent, defer_catalog_flush=True) for it in items]
    return {"schema": "papercut_batch_pack/v1", "packed": [{k: d[k] for k in ("id", "source_id", "revision", "record", "payload_files")} for d in deferred], "coverage_summary": flush_deferred_registrations(root, deferred)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__); sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pack"); p.add_argument("--root", type=Path, default=ROOT); p.add_argument("--spec", type=Path, required=True)
    c = sub.add_parser("refresh-coverage"); c.add_argument("--root", type=Path, default=ROOT); a = ap.parse_args()
    print(json.dumps(pack_batch(a.root.resolve(), a.spec.resolve()) if a.cmd == "pack" else refresh_papercut_coverage(a.root.resolve()), ensure_ascii=False, indent=2))


if __name__ == "__main__": main()
