#!/usr/bin/env python3
"""Report character role/pose coverage without treating labels as image evidence."""
from __future__ import annotations

import argparse, json
from pathlib import Path
try: from _kit import ROOT, WITHDRAWN_STATUSES, atomic_write_text, load_json, read_jsonl
except ImportError: from tools._kit import ROOT, WITHDRAWN_STATUSES, atomic_write_text, load_json, read_jsonl

load = load_json


def audit(root: Path = ROOT) -> dict:
    root = Path(root); cov = load_json(root / "collections/character-coverage.json", {})
    by_id = {r.get("id"): r for r in read_jsonl(root / "catalog/assets.jsonl")}
    scales = load_json(root / "collections/character-scale.json", {}).get("assets", {})
    curation = load_json(root / "collections/curation.json", {}).get("assets", {})
    roles, missing, contact_gaps, unavailable, scale_gaps = [], [], [], [], []
    pose_req = {"stand": "feet", "walk": "feet", "stand_explain": "feet", "seated": "seat", "seated_consult": "seat", "reach": "hand", "lying": "body"}
    for rid, role in (cov.get("roles") or {}).items():
        amap, poses = role.get("current_assets") or {}, []
        for pose in role.get("required_poses", []):
            aid = amap.get(pose); asset = by_id.get(aid) if aid else None
            dec = curation.get(aid, asset.get("curation", {}) if asset else {})
            usable = bool(asset) and dec.get("status") not in WITHDRAWN_STATUSES
            if asset and not usable: unavailable.append({"role_id": rid, "pose": pose, "asset_id": aid, "status": dec.get("status"), "reason": dec.get("reason")})
            hscale = scales.get(aid, {}); cal_ok = (hscale.get("calibration") or {}).get("status") == "calibrated"
            if asset and not cal_ok: scale_gaps.append({"role_id": rid, "pose": pose, "asset_id": aid})
            rec = load_json(root / asset.get("portable_record", "__missing__"), {}) if asset else {}
            anchors = (rec.get("registration") or (rec.get("asset") or {}).get("registration") or {}).get("anchors") or {}
            req = ["head"] + ([pose_req[pose]] if pose in pose_req else [])
            miss_a = [n for n in req if n not in anchors and not (n == "hand" and any(k.startswith("hand_") for k in anchors))]
            if asset and miss_a: contact_gaps.append({"role_id": rid, "role": role.get("label", rid), "pose": pose, "asset_id": aid, "missing_anchors": miss_a})
            poses.append({"pose": pose, "label": (cov.get("pose_labels") or {}).get(pose, pose), "asset_id": aid, "source_id": asset.get("source_id") if asset else None, "registered": bool(asset), "reusable_candidate": usable, "curation": dec, "kind": asset.get("kind") if asset else None, "revision": asset.get("revision") if asset else None, "anchors": sorted(anchors), "missing_anchors": miss_a, "human_scale": hscale, "scale_calibrated": cal_ok})
            if not asset: missing.append({"role_id": rid, "role": role.get("label", rid), "pose": pose, "label": (cov.get("pose_labels") or {}).get(pose, pose)})
        roles.append({"role_id": rid, "role": role.get("label", rid), "required_pose_count": len(role.get("required_poses", [])), "registered_pose_count": sum(p["registered"] for p in poses), "available_pose_count": sum(p["reusable_candidate"] for p in poses), "poses": poses})
    return {"schema": "mac_character_coverage_audit/v1", "roles_checked": len(roles), "required_pose_slots": sum(r["required_pose_count"] for r in roles), "registered_pose_slots": sum(r["registered_pose_count"] for r in roles), "available_pose_slots": sum(r["available_pose_count"] for r in roles), "unusable_registered_pose_slots": len(unavailable), "unusable_registered_poses": unavailable, "missing_pose_slots": len(missing), "registered_pose_slots_without_required_anchors": len(contact_gaps), "registered_pose_slots_without_scale_calibration": len(scale_gaps), "scale_calibration_gaps": scale_gaps, "roles": roles, "missing": missing, "contact_anchor_gaps": contact_gaps, "note": "覆盖表只定位素材缺口；姿态和接触仍需查看原件与当前镜头。"}


def main() -> int:
    ap = argparse.ArgumentParser(); ap.add_argument("--root", type=Path, default=ROOT); ap.add_argument("--output", type=Path); a = ap.parse_args()
    txt = json.dumps(audit(a.root.resolve()), ensure_ascii=False, indent=2)
    if a.output: atomic_write_text(a.output, txt + "\n")
    print(txt); return 0


if __name__ == "__main__": raise SystemExit(main())
