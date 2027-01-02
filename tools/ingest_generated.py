#!/usr/bin/env python3
"""Register imagegen cutouts with measured bounds, source receipt and review boundary."""
from __future__ import annotations

import argparse, hashlib, json, re, shutil, subprocess, tempfile
from datetime import datetime, timezone
from pathlib import Path
from _kit import ROOT, atomic_write_json, atomic_write_text, render_tri_background_qa_board, sha256_file

sha = sha256_file


def measure(path: Path) -> dict:
    try: from PIL import Image
    except ImportError as err: raise SystemExit(f"Pillow is required to measure alpha: {err}")
    rgba = Image.open(path).convert("RGBA"); alpha = rgba.getchannel("A"); w, h = rgba.size; px = alpha.load()
    corners = [px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1]]; hist = alpha.histogram(); tot = max(1, w * h)
    box = alpha.point(lambda v: 255 if v >= 25 else 0).getbbox()
    return {"width": w, "height": h, "image_size": [w, h], "corners": corners, "bbox": list(box) if box else None, "visible_bbox_alpha_ge_25": list(box) if box else None, "transparent_ratio": round(hist[0] / tot, 4), "opaque_ratio": round(sum(hist[250:]) / tot, 4), "translucent_ratio": round(sum(hist[25:250]) / tot, 4), "stray_1_10": sum(hist[1:11]), "is_cutout": all(v < 24 for v in corners) and hist[0] > 0, "halo_suspected": sum(hist[25:250]) / tot > 0.06}


def _render_three_bg_bytes(source: Path) -> bytes:
    from PIL import Image
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tf: tmp = Path(tf.name)
    try: render_tri_background_qa_board(source.stem, Image.open(source).convert("RGBA"), sha256_file(source), tmp); return tmp.read_bytes()
    finally: tmp.unlink(missing_ok=True)


def ingest(root: Path, spec: Path, cache=None) -> dict:
    val = json.loads(spec.read_text(encoding="utf-8")); results, rejected = [], []
    from optimize_media import prepare_asset
    for it in val.get("assets", [val]):
        src = Path(it["source"]).expanduser(); src = (src if src.is_absolute() else spec.parent / src).resolve(); aid = it["id"]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", aid): rejected.append({"id": aid, "reason": "invalid asset id"}); continue
        if not src.is_file(): rejected.append({"id": aid, "reason": f"missing source {src}"}); continue
        m = measure(src)
        if not m["bbox"]: rejected.append({"id": aid, "reason": "no visible content", "measurement": m}); continue
        kind, disc = it.get("kind", "transparent_subject"), dict(it.get("discovery") or {})
        st = [disc["style"]] if isinstance(disc.get("style"), str) else list(disc.get("style") or [])
        is_pc = ("papercut_theatre" in st) or it.get("style") == "papercut_theatre"
        if is_pc:
            disc["style"] = ["papercut_theatre"]
            if not disc.get("category"): rejected.append({"id": aid, "reason": "papercut_theatre requires explicit discovery.category"}); continue
        if (kind in {"transparent_subject", "medical_cutout"} or is_pc) and not m["is_cutout"]: rejected.append({"id": aid, "reason": "corners are opaque; baked background cannot be a movable layer", "measurement": m}); continue
        if m["halo_suspected"] and it.get("allow_halo") is not True: rejected.append({"id": aid, "reason": "translucent halo above threshold", "measurement": m}); continue
        if is_pc and it.get("asset_bundle"):
            if not all(isinstance(p.get("medical"), bool) for p in it["asset_bundle"]): rejected.append({"id": aid, "reason": "papercut asset_bundle parts require explicit boolean medical flag"}); continue
            if not isinstance(it.get("human_scale"), dict) or (it["human_scale"].get("calibration") or {}).get("status") != "calibrated": rejected.append({"id": aid, "reason": "papercut asset_bundle requires calibrated human_scale"}); continue
        reg_at = it.get("registered_at") or datetime.fromtimestamp(src.stat().st_mtime, timezone.utc).isoformat()
        rtxt = json.dumps({"tool": it.get("tool", "built_in_imagegen"), "prompt": it.get("prompt", ""), "source_path": str(src), "measured": m, "registered_at": reg_at}, ensure_ascii=False, indent=2) + "\n"
        desc = [{"path": "files/payload.png", "role": "payload", "sha256": sha256_file(src), "bytes": src.stat().st_size}, {"path": "evidence/generation-receipt.json", "role": "evidence", "sha256": hashlib.sha256(rtxt.encode()).hexdigest(), "bytes": len(rtxt.encode())}]
        tb = _render_three_bg_bytes(src) if is_pc else None
        if tb is not None: desc.append({"path": "samples/three-backgrounds.jpg", "role": "sample", "sha256": hashlib.sha256(tb).hexdigest(), "bytes": len(tb)})
        is_med = bool(it.get("medical", kind == "medical_cutout" or disc.get("category") in {"anatomy", "pathology", "physiology"}))
        meta = {"id": aid, "title": it["title"], "kind": kind, "tags": it.get("tags", []), "discovery": disc, "entry": "files/payload.png", "reuse_scope": {"kind": it.get("reuse_scope", "general")}, "status": "pending_review", "usage_notes": it.get("usage_notes", ""), "source": {"kind": "imagegen", "generation": it.get("tool", "built_in_imagegen"), "plan_id": aid, "prompt": it.get("prompt", "")}, "content_bounds": m["bbox"], "content_bounds_format": "pixel_xyxy_right_bottom_exclusive", **({"registration": it["registration"]} if it.get("registration") else {}), **({"asset": {"asset_id": aid, "path": "files/payload.png", "medical": is_med, "requires_alpha": True}} if is_pc else {}), **({"asset_bundle": it["asset_bundle"]} if it.get("asset_bundle") else {}), **({"human_scale": it["human_scale"]} if it.get("human_scale") else {}), "alpha_measurement": m, "quality_debt": it.get("quality_debt", ["static_candidate_only", "continuous_motion_pending"]), "medical_review": it.get("medical_review", {"status": "pending"} if is_med else ("pending" if it.get("category") == "anatomy" else "not_applicable")), "review": {"static_alpha": "checked_on_light_dark_color_composites" if is_pc else "measured_on_ingest", "full_motion": "pending", **({"current_shot": "pending"} if is_pc else {})}}
        body = {**meta, "files": desc}; rev = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]; rdir = root / "entries" / aid / rev
        (rdir / "files").mkdir(parents=True, exist_ok=True); shutil.copy2(src, rdir / "files/payload.png"); atomic_write_text(rdir / "evidence/generation-receipt.json", rtxt)
        if tb is not None: (rdir / "samples").mkdir(parents=True, exist_ok=True); (rdir / "samples/three-backgrounds.jpg").write_bytes(tb)
        rp = rdir / "record.json"; atomic_write_json(rp, {"schema": "animation_element/v1", **body, "revision": rev}); rel = str(rp.relative_to(root))
        cp = root / "catalog.json"; cat = json.loads(cp.read_text(encoding="utf-8")) if cp.exists() else {"schema": "animation_element_library/v1", "items": []}
        if not any(r.get("record") == rel for r in cat["items"]): cat["items"].append({"id": aid, "revision": rev, "record": rel}); atomic_write_json(cp, cat)
        row = {"id": f"paper:{aid}@{rev}", "source_id": aid, "revision": rev, "kind": kind, "discovery": disc, "portable_record": rel, "portable_record_sha256": sha256_file(rp), "payload": [{**p, "path": str(rdir.relative_to(root) / p["path"])} for p in desc]}
        try: deliv = {"status": "prepared", "asset_id": prepare_asset(root, row, cache)["row"]["id"], "source_preserved": True}
        except (OSError, ValueError, subprocess.SubprocessError) as err: deliv = {"status": "diagnostic", "reason": str(err), "source_preserved": True}
        results.append({"id": aid, "revision": rev, "record": rel, "bounds": m["bbox"], "is_cutout": m["is_cutout"], "delivery": deliv})
    from repository_media import notify_library, reconcile
    ing = notify_library(root, [r["record"] for r in results], cache)
    if (root / ".git").exists(): ing.append(reconcile(root, cache=cache))
    return {"schema": "mac_generated_ingest/v1", "registered": results, "rejected": rejected, "repository_ingestion": ing}


def main() -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--spec", type=Path, required=True); ap.add_argument("--root", type=Path, default=ROOT); ap.add_argument("--cache", type=Path); a = ap.parse_args()
    print(json.dumps(ingest(a.root.resolve(), a.spec.resolve(), a.cache), ensure_ascii=False, indent=2))


if __name__ == "__main__": main()
