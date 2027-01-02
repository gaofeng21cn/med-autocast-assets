"""Bootstrap `asset_kit.tooling` with standalone fallback and contract verification."""
from __future__ import annotations

import argparse
import importlib.util
import inspect
import json
import os
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
VENDOR_RUNTIME_DIR = ROOT / "tools" / "_vendor"
CONSUMED_SYMBOLS: tuple[str, ...] = (
    "KIND_ALIASES",
    "THREE_BG_MAX_BYTES",
    "WITHDRAWN_STATUSES",
    "atomic_write_json",
    "atomic_write_text",
    "defringe_cutout_edge",
    "detect_background_mode",
    "encode_lossless_webp",
    "evaluate_rig_pose",
    "extract_foreground_rgba",
    "find_alpha_components",
    "load_font",
    "measure_alpha",
    "pack_sprite_atlas",
    "render_rig_pose_sheet",
    "render_tri_background_qa_board",
    "sha256_file",
)


def _has_tooling(candidate: Path) -> bool:
    try:
        return (candidate / "asset_kit" / "tooling.py").is_file()
    except OSError:
        return False


def _load_tooling_module_from(runtime_dir: Path, mod_name: str) -> ModuleType:
    target = runtime_dir / "asset_kit" / "tooling.py"
    spec = importlib.util.spec_from_file_location(mod_name, target)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {target}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _bootstrap_asset_kit_runtime(root: Path) -> None:
    vendor_dir = root / "tools" / "_vendor"
    if os.environ.get("OPL_AUTOCAST_FORCE_VENDOR", "").strip().lower() in {"1", "true", "yes"}:
        for key in list(sys.modules):
            if key == "asset_kit" or key.startswith("asset_kit."):
                sys.modules.pop(key, None)
        sys.path[:] = [
            p for p in sys.path
            if not (p and (Path(p) / "asset_kit" / "tooling.py").is_file() and Path(p).resolve() != vendor_dir.resolve())
        ]
        vendor_s = str(vendor_dir)
        if vendor_s not in sys.path:
            sys.path.insert(0, vendor_s)
        return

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
    candidates.append(vendor_dir)

    for cand in candidates:
        if _has_tooling(cand):
            cand_s = str(cand)
            if cand_s not in sys.path:
                sys.path.insert(0, cand_s)
            break


def verify_runtime_contract(upstream_dir: Path | None = None, *, root: Path = ROOT) -> dict[str, Any]:
    """Verify public symbol and call-signature compatibility between bundled `_vendor` and upstream runtime."""
    vendor_dir = root / "tools" / "_vendor"
    errors: list[str] = []
    if not _has_tooling(vendor_dir):
        return {"ok": False, "errors": [f"missing_vendor_tooling:{vendor_dir}"]}

    vendor_mod = _load_tooling_module_from(vendor_dir, "_mac_vendor_asset_kit_tooling")
    for sym in CONSUMED_SYMBOLS:
        if not hasattr(vendor_mod, sym):
            errors.append(f"vendor_missing_symbol:{sym}")

    up_dir = upstream_dir
    if up_dir is None:
        for cand in (root / ".ci-deps" / "opl-autocast" / "runtime", root.parent / "opl-autocast" / "runtime"):
            if _has_tooling(cand):
                up_dir = cand
                break

    byte_identical: bool | None = None
    if up_dir is not None:
        if not _has_tooling(up_dir):
            errors.append(f"missing_upstream_tooling:{up_dir}")
        else:
            up_mod = _load_tooling_module_from(up_dir, "_mac_upstream_asset_kit_tooling")
            v_bytes = (vendor_dir / "asset_kit" / "tooling.py").read_bytes()
            u_bytes = (up_dir / "asset_kit" / "tooling.py").read_bytes()
            byte_identical = v_bytes == u_bytes
            for sym in CONSUMED_SYMBOLS:
                if not hasattr(up_mod, sym):
                    errors.append(f"upstream_missing_symbol:{sym}")
                    continue
                v_attr = getattr(vendor_mod, sym, None)
                u_attr = getattr(up_mod, sym, None)
                if callable(v_attr) and callable(u_attr):
                    v_sig = inspect.signature(v_attr)
                    u_sig = inspect.signature(u_attr)
                    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in u_sig.parameters.values())
                    for pname, v_param in v_sig.parameters.items():
                        if v_param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                            continue
                        u_param = u_sig.parameters.get(pname)
                        if u_param is None:
                            if not has_var_kw:
                                errors.append(f"upstream_signature_missing_param:{sym}:{pname}")
                        elif v_param.default is not inspect.Parameter.empty and u_param.default is inspect.Parameter.empty:
                            errors.append(f"upstream_param_became_required:{sym}:{pname}")
                    for pname, u_param in u_sig.parameters.items():
                        if (
                            u_param.kind not in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
                            and u_param.default is inspect.Parameter.empty
                            and pname not in v_sig.parameters
                        ):
                            errors.append(f"upstream_added_required_param:{sym}:{pname}")

    return {
        "ok": not errors,
        "vendor_contract_version": getattr(vendor_mod, "ASSET_KIT_TOOLING_CONTRACT_VERSION", "legacy"),
        "upstream_checked": up_dir is not None,
        "upstream_dir": str(up_dir) if up_dir is not None else None,
        "byte_identical": byte_identical,
        "consumed_symbols": len(CONSUMED_SYMBOLS),
        "errors": errors,
    }


def sync_vendor_from_upstream(upstream_dir: Path | None = None, *, root: Path = ROOT) -> dict[str, Any]:
    up_dir = upstream_dir
    if up_dir is None:
        for cand in (root / ".ci-deps" / "opl-autocast" / "runtime", root.parent / "opl-autocast" / "runtime"):
            if _has_tooling(cand):
                up_dir = cand
                break
    if up_dir is None or not _has_tooling(up_dir):
        raise FileNotFoundError("Upstream opl-autocast/runtime/asset_kit/tooling.py not found")
    src = up_dir / "asset_kit" / "tooling.py"
    dst = root / "tools" / "_vendor" / "asset_kit" / "tooling.py"
    up_mod = _load_tooling_module_from(up_dir, "_mac_sync_check_tooling")
    missing = [s for s in CONSUMED_SYMBOLS if not hasattr(up_mod, s)]
    if missing:
        raise RuntimeError(f"Refusing to sync incompatible upstream tooling; missing: {missing}")
    up_mod.atomic_write_text(dst, src.read_text(encoding="utf-8"))
    return {"ok": True, "synced_from": str(src), "target": str(dst), "sha256": up_mod.sha256_file(dst)}


def _activate_vendor_only(root: Path) -> None:
    vendor_dir = root / "tools" / "_vendor"
    for key in list(sys.modules):
        if key == "asset_kit" or key.startswith("asset_kit."):
            sys.modules.pop(key, None)
    sys.path[:] = [
        p for p in sys.path
        if not (p and (Path(p) / "asset_kit" / "tooling.py").is_file() and Path(p).resolve() != vendor_dir.resolve())
    ]
    vendor_s = str(vendor_dir)
    if vendor_s not in sys.path:
        sys.path.insert(0, vendor_s)


_bootstrap_asset_kit_runtime(ROOT)

try:
    from asset_kit.tooling import (  # noqa: E402,F401
        KIND_ALIASES, THREE_BG_MAX_BYTES, WITHDRAWN_STATUSES,
        atomic_write_json, atomic_write_text, defringe_cutout_edge, detect_background_mode,
        encode_lossless_webp, evaluate_rig_pose, extract_foreground_rgba, find_alpha_components,
        load_font, measure_alpha, pack_sprite_atlas, render_rig_pose_sheet,
        render_tri_background_qa_board, sha256_file,
    )
except ImportError:
    _activate_vendor_only(ROOT)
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
    try:
        v = read_json(path)
        return v if isinstance(v, type(default)) else default
    except (OSError, ValueError):
        return default


def read_jsonl(path: Path | str) -> list[dict[str, Any]]:
    return [json.loads(ln) for ln in Path(path).read_text(encoding="utf-8").splitlines() if ln.strip()]


def write_jsonl(path: Path | str, rows: list[dict[str, Any]]) -> None:
    atomic_write_text(Path(path), "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows))


def _cli() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--verify-contract", action="store_true", help="Verify vendor vs upstream asset_kit.tooling API compatibility")
    ap.add_argument("--sync-vendor", action="store_true", help="Atomically sync tools/_vendor/asset_kit/tooling.py from upstream")
    ap.add_argument("--upstream", type=Path, help="Optional path to upstream opl-autocast/runtime directory")
    args = ap.parse_args()
    if args.sync_vendor:
        print(json.dumps(sync_vendor_from_upstream(args.upstream), ensure_ascii=False))
        return 0
    rep = verify_runtime_contract(args.upstream)
    print(json.dumps(rep, ensure_ascii=False))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(_cli())
