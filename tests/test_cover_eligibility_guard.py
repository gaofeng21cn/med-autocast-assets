"""Regression tests for `cover_eligible` full-catalog marking and `verify_catalog.py` anti-recurrence gates."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import cover_eligibility as ce  # noqa: E402
from query_assets import all_catalog_rows, available, effective_row, load_curation  # noqa: E402


class CoverEligibilityGuardTests(unittest.TestCase):
    def test_catalog_and_discovery_mark_dark_box_pathology_and_legacy_assets_ineligible(self) -> None:
        disc = json.loads((ROOT / "collections/discovery.json").read_text(encoding="utf-8"))["assets"]
        curation = load_curation(ROOT)
        active_rows = {
            row["source_id"]: row
            for row in all_catalog_rows(ROOT)
            if available(effective_row(row, curation))
        }
        # Every active catalog entry has an explicit boolean cover_eligible matching discovery.json.
        for sid, row in active_rows.items():
            row_ce = (row.get("discovery") or {}).get("cover_eligible")
            self.assertIsInstance(row_ce, bool, f"{sid} missing boolean cover_eligible")
            if sid in disc:
                self.assertEqual(disc[sid].get("cover_eligible"), row_ce, f"{sid} discovery mismatch")

        # Known opaque dark-box, discomfort pathology, defect-denylist, and generic templates must be cover_eligible=False.
        for bad_sid in (
            "urea_breath_test_active_vs_antibody_memory_card_papercut_v1",
            "antithrombotic_melena_tarry_stool_peri_dental_papercut_v2",
            "mcrc_ras_braf_msi_biomarker_mdt_target_papercut_v2",
            "glomerulus_intact_podocyte_clean_filtrate_papercut_v2",
        ):
            self.assertIn(bad_sid, active_rows)
            self.assertFalse(active_rows[bad_sid]["discovery"]["cover_eligible"], bad_sid)
            self.assertFalse(disc[bad_sid]["cover_eligible"], bad_sid)

        # Clean bespoke die-cut heroes remain cover_eligible=True.
        for good_sid in (
            "pcos_amh_follicle_guide_hero_v1",
            "incretin_washout_embryo_calendar_hero_v1",
        ):
            if good_sid in active_rows:
                self.assertTrue(active_rows[good_sid]["discovery"]["cover_eligible"], good_sid)
                self.assertTrue(disc[good_sid]["cover_eligible"], good_sid)

    def test_pixel_inspector_catches_padded_dark_box_and_opaque_corners(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            # 1. Padded dark-box (12px transparent margin around solid dark rectangle)
            dark_p = td_p / "padded_dark.webp"
            im_dark = Image.new("RGBA", (320, 260), (0, 0, 0, 0))
            d = ImageDraw.Draw(im_dark)
            d.rectangle((12, 12, 307, 247), fill=(20, 24, 30, 255))
            d.ellipse((90, 60, 230, 200), fill=(210, 150, 75, 255))
            im_dark.save(dark_p, format="WEBP", lossless=True)
            ok_d, reason_d = ce.inspect_cutout_cover_pixels(dark_p)
            self.assertFalse(ok_d)
            self.assertEqual(reason_d, "opaque_dark_box_frame")

            # 2. Clean die-cut shape
            clean_p = td_p / "clean.webp"
            im_clean = Image.new("RGBA", (320, 320), (0, 0, 0, 0))
            ImageDraw.Draw(im_clean).ellipse((40, 40, 280, 280), fill=(52, 128, 148, 255))
            im_clean.save(clean_p, format="WEBP", lossless=True)
            ok_c, reason_c = ce.inspect_cutout_cover_pixels(clean_p)
            self.assertTrue(ok_c, reason_c)

    def test_verify_catalog_blocks_pathology_or_legacy_asset_flipped_to_cover_eligible(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            mini = Path(td) / "repo"
            mini.mkdir()
            for rel in (
                "opl-package.json",
                "collections/series.json",
                "collections/taxonomy.json",
                "collections/packs.json",
                "collections/curation.json",
                "catalog/media-storage.json",
            ):
                src = ROOT / rel
                if src.is_file():
                    dst = mini / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)

            # Pick a discomfort pathology row and tamper its cover_eligible -> True in both discovery.json and assets.jsonl.
            target_row = next(
                r for r in all_catalog_rows(ROOT)
                if r["source_id"] == "antithrombotic_melena_tarry_stool_peri_dental_papercut_v2"
            )
            rec_rel = target_row["portable_record"]
            (mini / rec_rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rec_rel, mini / rec_rel)

            tampered_row = json.loads(json.dumps(target_row))
            tampered_row["discovery"]["cover_eligible"] = True
            tampered_row["discovery"].pop("cover_ineligible_reason", None)
            (mini / "catalog/assets.jsonl").write_text(
                json.dumps(tampered_row, ensure_ascii=False, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            (mini / "collections/discovery.json").write_text(
                json.dumps(
                    {
                        "schema": "mac_asset_discovery/v1",
                        "assets": {tampered_row["source_id"]: tampered_row["discovery"]},
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )

            proc = subprocess.run(
                [sys.executable, str(ROOT / "tools/verify_catalog.py"), "--root", str(mini), "--metadata-only"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 2, proc.stdout)
            out = json.loads(proc.stdout)
            self.assertTrue(
                any("cover_eligible_metadata_violation:" in e for e in out["errors"]),
                out["errors"],
            )


if __name__ == "__main__":
    unittest.main()
