"""Bootstrap `asset_kit.tooling` with standalone fallback for isolated package installs."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def _has_tooling(candidate: Path) -> bool:
    try:
        return (candidate / "asset_kit" / "tooling.py").is_file()
    except OSError:
        return False


def _bootstrap_asset_kit_runtime(root: Path) -> None:
    env_dir = os.environ.get("OPL_AUTOCAST_RUNTIME_DIR", "").strip()
    if env_dir:
        cand = Path(env_dir).expanduser()
        if _has_tooling(cand):
            cand_s = str(cand)
            if cand_s not in sys.path:
                sys.path.insert(0, cand_s)
            return

    try:
        if importlib.util.find_spec("asset_kit.tooling") is not None:
            return
    except (ImportError, ModuleNotFoundError, ValueError):
        pass

    candidates: list[Path] = [
        root / ".ci-deps" / "opl-autocast" / "runtime",
        root.parent / "opl-autocast" / "runtime",
    ]
    packages_root = root.parent.parent
    sibling = packages_root / "opl-autocast"
    try:
        if sibling.is_dir():
            for child in sorted(sibling.iterdir(), reverse=True):
                if child.is_dir():
                    candidates.append(child / "runtime")
            candidates.append(sibling / "runtime")
    except OSError:
        pass
    candidates.append(root / "tools" / "_vendor")

    for cand in candidates:
        if _has_tooling(cand):
            cand_s = str(cand)
            if cand_s not in sys.path:
                sys.path.insert(0, cand_s)
            break


_bootstrap_asset_kit_runtime(ROOT)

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
