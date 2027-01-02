"""Bootstrap `asset_kit.tooling` from `PYTHONPATH`, `.ci-deps`, or sibling `opl-autocast`."""
from __future__ import annotations

import json, sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _rt in (ROOT / ".ci-deps/opl-autocast/runtime", ROOT.parent / "opl-autocast/runtime"):
    if _rt.is_dir() and str(_rt) not in sys.path: sys.path.insert(0, str(_rt))

from asset_kit.tooling import (  # noqa: E402,F401
    KIND_ALIASES, THREE_BG_MAX_BYTES, WITHDRAWN_STATUSES,
    atomic_write_json, atomic_write_text, defringe_cutout_edge, detect_background_mode,
    encode_lossless_webp, evaluate_rig_pose, extract_foreground_rgba, find_alpha_components,
    load_font, measure_alpha, pack_sprite_atlas, render_rig_pose_sheet,
    render_tri_background_qa_board, sha256_file,
)


def read_json(path: Path | str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_json(path: Path | str, default: Any) -> Any:
    try: v = read_json(path); return v if isinstance(v, type(default)) else default
    except (OSError, ValueError): return default


def read_jsonl(path: Path | str) -> list[dict[str, Any]]:
    return [json.loads(ln) for ln in Path(path).read_text(encoding="utf-8").splitlines() if ln.strip()]


def write_jsonl(path: Path | str, rows: list[dict[str, Any]]) -> None:
    atomic_write_text(Path(path), "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows))
