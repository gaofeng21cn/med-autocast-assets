"""Regression tests for standalone OPL Package Store asset_kit bootstrap."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TestStandaloneBootstrap(unittest.TestCase):
    def test_app_review_and_offline_inspect_without_sibling_or_pythonpath(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            pkg_dir = base / "packages" / "mac-media-assets" / "1.3.1"
            pkg_dir.mkdir(parents=True)
            for name in ("opl-package.json", "catalog", "collections", "schemas", "tools"):
                shutil.copytree(ROOT / name, pkg_dir / name) if (ROOT / name).is_dir() else shutil.copy2(ROOT / name, pkg_dir / name)

            first_row = json.loads((ROOT / "catalog/assets.jsonl").read_text(encoding="utf-8").splitlines()[0])
            rec_rel = first_row["portable_record"]
            rec_dst = pkg_dir / rec_rel
            rec_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rec_rel, rec_dst)

            env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "OPL_AUTOCAST_RUNTIME_DIR")}
            review_req = json.dumps({
                "schema_version": "opl-package-app-contribution-request.v1",
                "package_id": "mac-media-assets",
                "operation": "read",
                "ref": "mac.media.v1#review",
                "input": {
                    "asset_id": first_row["id"],
                    "revision": first_row["revision"],
                },
            })
            cp_rev = subprocess.run(
                [sys.executable, "tools/query_assets.py", "--app-review"],
                cwd=pkg_dir,
                env=env,
                input=review_req,
                capture_output=True,
                text=True,
                check=True,
            )
            rev = json.loads(cp_rev.stdout)
            self.assertTrue(rev["ok"])
            self.assertEqual(rev["result"]["state"], "ready")
            self.assertEqual(rev["result"]["data"]["items"][0]["id"], first_row["id"])

            off_req = json.dumps({
                "schema_version": "opl-package-supplemental-request.v1",
                "package_id": "mac-media-assets",
                "profile_id": "papercut-studio",
                "operation": "inspect",
                "cache_dir": str(base / "cache"),
            })
            cp_off = subprocess.run(
                [sys.executable, "./tools/offline_installation.py", "--stdin"],
                cwd=pkg_dir,
                env=env,
                input=off_req,
                capture_output=True,
                text=True,
                check=True,
            )
            off = json.loads(cp_off.stdout)
            self.assertTrue(off["ok"])
            self.assertEqual(off["result"]["package_id"], "mac-media-assets")

    def test_contract_verifier_allows_additive_upstream_and_blocks_breaking_drift(self) -> None:
        if str(ROOT / "tools") not in sys.path:
            sys.path.insert(0, str(ROOT / "tools"))
        import _kit

        with tempfile.TemporaryDirectory() as td:
            fake_up = Path(td) / "runtime"
            (fake_up / "asset_kit").mkdir(parents=True)
            vendor_src = (ROOT / "tools/_vendor/asset_kit/tooling.py").read_text(encoding="utf-8")

            (fake_up / "asset_kit/tooling.py").write_text(
                vendor_src + "\n\ndef upstream_only_future_helper(flag: bool = True) -> bool:\n    return flag\n",
                encoding="utf-8",
            )
            rep_ok = _kit.verify_runtime_contract(fake_up)
            self.assertTrue(rep_ok["ok"], rep_ok)
            self.assertFalse(rep_ok["byte_identical"])

            broken_src = vendor_src.replace(
                "def atomic_write_text(target: Path, content: str) -> None:",
                "def atomic_write_text(target: Path, content: str, required_encoding: str) -> None:",
            )
            (fake_up / "asset_kit/tooling.py").write_text(broken_src, encoding="utf-8")
            rep_bad = _kit.verify_runtime_contract(fake_up)
            self.assertFalse(rep_bad["ok"])
            self.assertIn("upstream_added_required_param:atomic_write_text:required_encoding", rep_bad["errors"])

        cp_force = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; sys.path.insert(0, 'tools'); import _kit, asset_kit.tooling as t; print(t.__file__)",
            ],
            cwd=ROOT,
            env={**os.environ, "OPL_AUTOCAST_FORCE_VENDOR": "1"},
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("_vendor", cp_force.stdout)


if __name__ == "__main__":
    unittest.main()
