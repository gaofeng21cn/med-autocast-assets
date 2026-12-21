"""Tests for Phase A `papercut_theatre` architecture, style isolation, verify gates, and packer."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from query_assets import all_catalog_rows, available, effective_row, load_curation, query, seq
import pack_papercut_asset as packer


class PapercutCatalogArchitectureTests(unittest.TestCase):
    def test_pack_pair_and_chinese_system_queries(self):
        cov_doc = json.loads((ROOT / 'collections/papercut-coverage.json').read_text(encoding='utf-8'))
        coverage = cov_doc['summary']
        self.assertEqual(coverage['total_slots'], 933)
        self.assertEqual(coverage['covered_slots'], 933)
        self.assertEqual(coverage['pending_slots'], 0)
        self.assertEqual(coverage['active_papercut_assets'], 1173)
        core = query(ROOT, pack='papercut')
        self.assertEqual(len(core), coverage['active_papercut_assets'])

        # 100% of active papercut_theatre assets must be enrolled in papercut-coverage.json and have non-empty aliases
        enrolled_sids = {
            sid
            for grp in (cov_doc.get('slot_matrix') or {}).values()
            for slot in grp.get('slots', [])
            for sid in (slot.get('current_source_ids') or [])
        }
        active_sids = {r['source_id'] for r in core}
        self.assertEqual(active_sids - enrolled_sids, set())
        for r in core:
            aliases = (r.get('discovery') or {}).get('aliases') or []
            self.assertTrue(any(isinstance(a, str) and a.strip() for a in aliases), f"missing aliases on {r['id']}")

        # Colloquial vernacular queries must resolve directly to expected papercut_theatre cutouts
        self.assertIn('scalp_alopecia_areata_patch_papercut_v1', {r['source_id'] for r in query(ROOT, text='鬼剃头', style='papercut_theatre')})
        self.assertIn('liver_bile_duct_cholestasis_blocked_papercut_v1', {r['source_id'] for r in query(ROOT, text='黄疸', style='papercut_theatre')})
        self.assertIn('wedge_elevation_pillow_papercut_v1', {r['source_id'] for r in query(ROOT, text='反流枕', style='papercut_theatre')})
        self.assertIn('toenail_onychomycosis_thick_crumbly_papercut_v1', {r['source_id'] for r in query(ROOT, text='灰指甲', style='papercut_theatre')})
        self.assertIn('wisdom_tooth_horizontal_impacted_papercut_v1', {r['source_id'] for r in query(ROOT, text='阻生智齿', style='papercut_theatre')})
        self.assertIn('inner_ear_canal_otolith_dislodged_papercut_v1', {r['source_id'] for r in query(ROOT, text='耳石症', style='papercut_theatre')})
        self.assertIn('standing_lower_limb_blood_pooling_hypoperfusion_papercut_v1', {r['source_id'] for r in query(ROOT, text='眼前发黑', style='papercut_theatre')})
        self.assertIn('foamy_urine_vs_uacr_dual_cup_card_papercut_v1', {r['source_id'] for r in query(ROOT, text='泡沫尿', style='papercut_theatre')})
        self.assertIn('liver_malignant_washin_washout_papercut_v1', {r['source_id'] for r in query(ROOT, text='快进快出', style='papercut_theatre')})
        self.assertIn('tumor_marker_benign_confounders_radar_papercut_v1', {r['source_id'] for r in query(ROOT, text='肿标假阳性', style='papercut_theatre')})

        self.assertIn('cpap_nasal_mask_humidifier_unit_papercut_v1', {r['source_id'] for r in query(ROOT, text='家用呼吸机', style='papercut_theatre')})
        self.assertIn('eyelid_meibomian_gland_inspissated_mgd_papercut_v1', {r['source_id'] for r in query(ROOT, text='睑板腺堵塞', style='papercut_theatre')})
        self.assertIn('facial_danger_triangle_cavernous_vein_map_papercut_v1', {r['source_id'] for r in query(ROOT, text='危险三角区', style='papercut_theatre')})
        self.assertIn('facial_layer_superficial_overfill_migration_papercut_v1', {r['source_id'] for r in query(ROOT, text='馒化', style='papercut_theatre')})

        self.assertIn('periodontal_subgingival_calculus_bone_loss_papercut_v1', {r['source_id'] for r in query(ROOT, text='龈下牙结石', style='papercut_theatre')})
        self.assertIn('tight_cast_compartment_pressure_ischemia_papercut_v1', {r['source_id'] for r in query(ROOT, text='骨筋膜室综合征', style='papercut_theatre')})
        self.assertIn('levonorgestrel_ius_t_frame_uterine_papercut_v1', {r['source_id'] for r in query(ROOT, text='曼月乐环', style='papercut_theatre')})
        self.assertIn('lactating_breast_stromal_edema_compressed_duct_papercut_v1', {r['source_id'] for r in query(ROOT, text='炎性涨奶', style='papercut_theatre')})

        self.assertIn('arterial_high_flow_white_platelet_plug_papercut_v1', {r['source_id'] for r in query(ROOT, text='高流速动脉白血栓', style='papercut_theatre')})
        self.assertIn('kidney_adrenal_aldosteronoma_sodium_retention_papercut_v1', {r['source_id'] for r in query(ROOT, text='原发性醛固酮增多症', style='papercut_theatre')})
        self.assertIn('raynaud_triphasic_white_blue_red_hand_papercut_v1', {r['source_id'] for r in query(ROOT, text='雷诺现象', style='papercut_theatre')})
        self.assertIn('somatization_brain_visceral_pain_amplifier_map_papercut_v1', {r['source_id'] for r in query(ROOT, text='躯体化疼痛放大器', style='papercut_theatre')})

        self.assertIn('fasted_empty_stomach_closed_les_safe_papercut_v1', {r['source_id'] for r in query(ROOT, text='术前空胃安全麻醉基线', style='papercut_theatre')})
        self.assertIn('newborn_golden_vs_acholic_pale_clay_stool_card_papercut_v1', {r['source_id'] for r in query(ROOT, text='胆道闭锁白陶土大便', style='papercut_theatre')})
        self.assertIn('nb_uvb_311nm_follicular_melanocyte_repigmentation_papercut_v1', {r['source_id'] for r in query(ROOT, text='311nm窄谱UVB光疗', style='papercut_theatre')})
        self.assertIn('hape_altitude_pulmonary_edema_pink_froth_alveolus_papercut_v1', {r['source_id'] for r in query(ROOT, text='高原肺水肿', style='papercut_theatre')})

        self.assertIn('marrow_chemo_nadir_neutropenia_fever_papercut_v1', {r['source_id'] for r in query(ROOT, text='粒缺', style='papercut_theatre')})
        self.assertIn('nasogastric_tube_40deg_feeding_flush_papercut_v1', {r['source_id'] for r in query(ROOT, text='鼻胃管40度半卧位', style='papercut_theatre')})
        self.assertIn('indwelling_catheter_below_bladder_bed_papercut_v1', {r['source_id'] for r in query(ROOT, text='集尿袋低于膀胱', style='papercut_theatre')})
        self.assertIn('levothyroxine_4h_calcium_iron_gap_clock_papercut_v1', {r['source_id'] for r in query(ROOT, text='优甲乐', style='papercut_theatre')})
        self.assertIn('lung_pure_ground_glass_nodule_indolent_papercut_v1', {r['source_id'] for r in query(ROOT, text='纯磨玻璃肺结节', style='papercut_theatre')})
        self.assertIn('coronary_expanded_mesh_stent_med_shield_papercut_v1', {r['source_id'] for r in query(ROOT, text='冠脉支架', style='papercut_theatre')})

        self.assertIn('medical_5l_molecular_sieve_oxygen_concentrator_papercut_v1', {r['source_id'] for r in query(ROOT, text='分子筛', style='papercut_theatre')})
        self.assertIn('household_humidifier_coarse_droplet_airway_ban_papercut_v1', {r['source_id'] for r in query(ROOT, text='加湿器', style='papercut_theatre')})
        self.assertIn('gastrectomy_sugary_soup_rapid_dumping_shock_papercut_v1', {r['source_id'] for r in query(ROOT, text='倾倒综合征', style='papercut_theatre')})
        self.assertIn('acral_melanoma_asymmetric_abcde_ulcerated_papercut_v1', {r['source_id'] for r in query(ROOT, text='黑色素瘤', style='papercut_theatre')})
        self.assertIn('broken_mercury_thermometer_four_step_seal_kit_papercut_v1', {r['source_id'] for r in query(ROOT, text='水银体温计', style='papercut_theatre')})
        self.assertIn('kawasaki_five_signs_coronary_10day_ivig_map_papercut_v1', {r['source_id'] for r in query(ROOT, text='川崎病', style='papercut_theatre')})

        for v015_pg in (
            'gastrectomy_dry_wet_vs_dumping_syndrome_pair',
            'oxygen_concentrator_5l_vs_home_bipap_ventilator_pair',
            'medical_nebulizer_micron_mist_vs_humidifier_ban_pair',
            'benign_nevus_vs_acral_melanoma_abcde_pair',
            'hypertrophic_scar_vs_keloid_crab_claw_pair',
            'les_diaphragm_closed_barrier_vs_gerd_reflux_pair',
            'abdomen_subcutaneous_vs_visceral_fat_waist_pair',
            'vertebral_trabeculae_dense_vs_wedge_fracture_pair',
        ):
            pg_rows = query(ROOT, pair_group=v015_pg)
            self.assertEqual([r['discovery']['state_role'] for r in pg_rows], ['normal', 'pathology'])
            for member in pg_rows:
                rec = json.loads((ROOT / member['portable_record']).read_text(encoding='utf-8'))
                self.assertEqual(rec['alpha_measurement']['image_size'], [860, 860])

        for v014_pg in (
            'bone_marrow_nadir_neutropenia_pair',
            'sacral_stage1_pressure_injury_wedge_pair',
            'post_thyroidectomy_neck_hematoma_pair',
            'ovary_controlled_follicle_vs_severe_ohss_pair',
            'cornea_smile_lenticule_vs_icl_vault_pair',
            'pulmonary_ggn_vs_part_solid_spiculated_pair',
            'coronary_plaque_rupture_vs_stent_scaffold_pair',
            'cerebral_ischemic_occlusion_vs_hemorrhage_pair',
        ):
            pg_rows = query(ROOT, pair_group=v014_pg)
            self.assertEqual([r['discovery']['state_role'] for r in pg_rows], ['normal', 'pathology'])
            for member in pg_rows:
                rec = json.loads((ROOT / member['portable_record']).read_text(encoding='utf-8'))
                self.assertEqual(rec['alpha_measurement']['image_size'], [860, 860])

        for n29_n30_pg in (
            'stomach_empty_fasted_vs_full_regurgitation_pair',
            'infant_safe_crib_vs_pillow_hazard_pair',
            'epidermal_turnover_psoriasis_plaque_pair',
            'alveolus_dry_vs_hape_pink_froth_pair',
        ):
            pg_rows = query(ROOT, pair_group=n29_n30_pg)
            self.assertEqual([r['discovery']['state_role'] for r in pg_rows], ['normal', 'pathology'])
            for member in pg_rows:
                rec = json.loads((ROOT / member['portable_record']).read_text(encoding='utf-8'))
                self.assertEqual(rec['alpha_measurement']['image_size'], [860, 860])

        for n27_n28_pg in (
            'arterial_platelet_vs_venous_fibrin_thrombus_pair',
            'kidney_adrenal_aldosteronism_pair',
            'diabetic_ischemic_neuropathic_foot_pair',
            'synaptic_cleft_neurotransmitter_reuptake_pair',
        ):
            pg_rows = query(ROOT, pair_group=n27_n28_pg)
            self.assertEqual([r['discovery']['state_role'] for r in pg_rows], ['normal', 'pathology'])
            for member in pg_rows:
                rec = json.loads((ROOT / member['portable_record']).read_text(encoding='utf-8'))
                self.assertEqual(rec['alpha_measurement']['image_size'], [860, 860])

        for n25_n26_pg in (
            'periodontal_calculus_alveolar_bone_pair',
            'long_bone_fracture_callus_healing_pair',
            'uterine_cavity_endometrial_polyp_pair',
            'lactating_duct_edema_mastitis_pair',
        ):
            pg_rows = query(ROOT, pair_group=n25_n26_pg)
            self.assertEqual([r['discovery']['state_role'] for r in pg_rows], ['normal', 'pathology'])
            for member in pg_rows:
                rec = json.loads((ROOT / member['portable_record']).read_text(encoding='utf-8'))
                self.assertEqual(rec['alpha_measurement']['image_size'], [860, 860])

        for n23_n24_pg in (
            'pharyngeal_airway_osa_collapse_pair',
            'meibomian_gland_mgd_pair',
            'pilosebaceous_acne_comedo_pustule_pair',
            'facial_filler_periosteal_vs_overfill_pair',
        ):
            pg_rows = query(ROOT, pair_group=n23_n24_pg)
            self.assertEqual([r['discovery']['state_role'] for r in pg_rows], ['normal', 'pathology'])
            for member in pg_rows:
                rec = json.loads((ROOT / member['portable_record']).read_text(encoding='utf-8'))
                self.assertEqual(rec['alpha_measurement']['image_size'], [860, 860])

        for n21_n22_pg in (
            'semicircular_canal_otolith_pair',
            'cerebral_perfusion_venus_pooling_pair',
            'renal_cyst_bosniak_pair',
            'liver_contrast_enhancement_pair',
        ):
            pg_rows = query(ROOT, pair_group=n21_n22_pg)
            self.assertEqual([r['discovery']['state_role'] for r in pg_rows], ['normal', 'pathology'])
            for member in pg_rows:
                rec = json.loads((ROOT / member['portable_record']).read_text(encoding='utf-8'))
                self.assertEqual(rec['alpha_measurement']['image_size'], [860, 860])

        # hair_follicle_miniaturization_pair joint crop alignment + superseded historical revision traceability
        follicle_pair = query(ROOT, pair_group='hair_follicle_miniaturization_pair')
        self.assertEqual([r['discovery']['state_role'] for r in follicle_pair], ['normal', 'pathology'])
        for member in follicle_pair:
            rec = json.loads((ROOT / member['portable_record']).read_text(encoding='utf-8'))
            self.assertEqual(rec['alpha_measurement']['image_size'], [860, 860])
        curation = load_curation(ROOT)
        self.assertEqual(curation['paper:hair_follicle_terminal_thick_papercut_v1@03686c98db14795d87c8']['status'], 'superseded')
        self.assertEqual(curation['paper:hair_follicle_miniaturized_thin_papercut_v1@d1047f7d5fb45720e30d']['status'], 'superseded')

        studio = query(ROOT, pack='papercut-studio')
        self.assertTrue(any('shared_audio' in r['discovery']['style'] for r in studio))
        self.assertEqual(query(ROOT, pack='unknown-pack'), [])
        pair = query(ROOT, pair_group='artery_plaque_pair')
        self.assertEqual([r['discovery']['state_role'] for r in pair], ['normal', 'pathology'])
        chinese = query(ROOT, system='高血压')
        english = query(ROOT, system='cardiovascular')
        self.assertTrue({r['id'] for r in chinese} <= {r['id'] for r in english})
        specialty = query(ROOT, pack='specialty:高血压')
        self.assertTrue(specialty)
        self.assertTrue(all('papercut_theatre' in r['discovery']['style'] for r in specialty))
        cli_pair = subprocess.run(
            [sys.executable, str(ROOT / 'tools/query_assets.py'), '--pair-group', 'artery_plaque_pair', '--json'],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual([r['discovery']['state_role'] for r in json.loads(cli_pair.stdout)], ['normal', 'pathology'])
        cli_system = subprocess.run(
            [sys.executable, str(ROOT / 'tools/query_assets.py'), '--system', '高血压', '--json'],
            capture_output=True, text=True, check=True,
        )
        self.assertTrue(json.loads(cli_system.stdout))

    def test_new_papercut_profile_contains_only_papercut_payloads(self):
        from materialize_package import package_paths
        result = subprocess.run(
            [sys.executable, str(ROOT / 'tools/materialize_package.py'), '--help'],
            capture_output=True, text=True, check=True,
        )
        self.assertIn('papercut-studio', result.stdout)
        spec = json.loads((ROOT / 'collections/packs.json').read_text(encoding='utf-8'))
        self.assertIn('specialty:<medical_system_id>', spec['dynamic_rules'])
        bundled = set(json.loads((ROOT / 'catalog/media-storage.json').read_text(encoding='utf-8'))['bundled_source_ids'])
        paths = package_paths(ROOT, 'papercut')
        rows = all_catalog_rows(ROOT)
        bundled_payloads = {part['path'] for row in rows if row['source_id'] in bundled for part in row['payload']}
        self.assertTrue(bundled_payloads.issubset(set(paths)))
        self.assertFalse(any('/paper_collage/' in path for path in paths))

    def test_all_current_puppet_rigs_have_mouth_visemes(self):
        names = [
            'puppet_adult_woman_papercut_v1', 'puppet_adult_man_papercut_v1',
            'puppet_elder_papercut_v1', 'puppet_child_papercut_v1',
            'puppet_pregnant_woman_papercut_v1', 'puppet_clinician_generic_papercut_v1',
            'puppet_toddler_papercut_v1', 'puppet_teen_student_papercut_v1',
            'puppet_elder_mobility_aid_papercut_v1', 'puppet_postpartum_mother_papercut_v1',
        ]
        from media_store import fetch as fetch_media, locate
        puppet_rows = [query(ROOT, asset_id=name)[0] for name in names]
        with tempfile.TemporaryDirectory() as cache:
            fetch_media(ROOT, puppet_rows, cache)
            for name in names:
                row = query(ROOT, asset_id=name)[0]
                rig_part = next(p for p in row['payload'] if p['path'].endswith('/rig.json'))
                rig_path = locate(ROOT, rig_part, cache)
                self.assertIsNotNone(rig_path)
                rig = json.loads(rig_path.read_text(encoding='utf-8'))
                self.assertEqual(set(rig['mouthVisemes']), {'closed', 'softOpen', 'midOpen'})
                self.assertEqual(rig['parts']['head_talk_soft']['pivotX'], rig['parts']['head_neutral']['pivotX'])
                self.assertEqual(rig['parts']['head_talk_soft']['pivotY'], rig['parts']['head_neutral']['pivotY'])

    def test_all_available_assets_map_to_standard_taxonomy_categories_and_explicit_styles(self):
        taxonomy = json.loads((ROOT / "collections/taxonomy.json").read_text(encoding="utf-8"))
        valid_categories = {c["id"] for c in taxonomy["categories"]}
        self.assertEqual(len(valid_categories), 17)
        self.assertEqual(len(query(ROOT, category='mechanism', style='papercut_theatre')), 30)
        self.assertCountEqual(
            [row['source_id'] for row in query(ROOT, category='triage_maps')],
            [
                'abdomen_five_zone_triage_map_papercut_v1',
                'acute_abdomen_five_red_flags_no_painkiller_papercut_v2',
                'acute_abdomen_four_quadrant_no_painkiller_papercut_v21',
                'acute_abdomen_three_donts_shield_papercut_v1',
                'adult_ent_fishbone_no_rice_epistaxis_lean_papercut_v21',
                'aesthetics_three_verifications_hyaluronidase_emergency_papercut_v2',
                'antithrombotic_melena_tarry_stool_peri_dental_papercut_v2',
                'bph_acute_urinary_retention_er_decompression_papercut_v21',
                'carotid_stenosis_50_70_triage_map_papercut_v1',
                'chronic_cough_four_causes_triage_map_papercut_v1',
                'copd_cyanosis_drowsiness_emergency_flag_papercut_v21',
                'cough_8week_cva_uacs_gerd_trio_compass_papercut_v2',
                'dvt_asymmetric_calf_swelling_compression_sock_papercut_v2',
                'emergency_phone_card_papercut_v1',
                'eye_acute_angle_closure_glaucoma_halo_flag_papercut_v21',
                'facial_danger_triangle_cavernous_vein_map_papercut_v1',
                'facial_four_vascular_danger_zones_ophthalmic_map_papercut_v1',
                'first_aid_arterial_direct_pressure_burn_airway_papercut_v21',
                'first_aid_cool_running_water_burn_dissipation_rig_v21',
                'first_aid_rabies_15min_soap_wash_tetanus_papercut_v21',
                'four_imaging_modalities_radiation_scale_papercut_v1',
                'fracture_cast_compartment_5p_finger_wiggle_papercut_v2',
                'gestation_week_20_30_tape_papercut_v1',
                'gyn_ectopic_torsion_emergency_fibroid_map_papercut_v21',
                'heatstroke_30min_ice_bath_foodborne_ors_papercut_v21',
                'heatstroke_golden_30min_cold_immersion_ice_pack_map_papercut_v1',
                'hypertensive_target_organ_vs_cliff_drop_triage_papercut_v1',
                'iga_vasculitis_purpura_intussusception_6m_urine_map_papercut_v1',
                'kawasaki_5day_fever_strawberry_tongue_ivig_papercut_v2',
                'kawasaki_five_signs_coronary_10day_ivig_map_papercut_v1',
                'myopia_sudden_floaters_curtain_emergency_papercut_v21',
                'onco_neutropenic_fever_383_oral_cryo_care_papercut_v2',
                'oral_ulcer_2week_biopsy_impacted_wisdom_tooth_papercut_v2',
                'palpitation_four_triggers_triage_map_papercut_v1',
                'pediatric_red_flag_breathing_hydration_thermometer_papercut_v2',
                'preop_fasting_8642_four_tier_clock_dial_papercut_v1',
                'psa_pretest_avoidance_shield_papercut_v1',
                'psych_crisis_12356_serotonin_toxicity_guard_papercut_v21',
                'rehab_three_step_staircase_papercut_v1',
                'seizure_recovery_side_lying_5min_no_spoon_map_papercut_v1',
                'somatization_brain_visceral_pain_amplifier_map_papercut_v1',
                'stroke_befast_five_signs_and_dysphagia_spoon_map_papercut_v1',
                'stroke_befast_golden_clock_brain_papercut_v2',
                'sudden_deafness_72h_steroid_no_qtip_ear_canal_papercut_v2',
                'syncope_cardiac_exertional_vs_vasovagal_flag_papercut_v21',
                'syncope_leg_cross_counterpressure_return_rig_v21',
                'travel_ors_heatstroke_ice_bath_altitude_papercut_v2',
                'urology_testicular_torsion_6h_hematuria_flag_papercut_v21',
                'vertigo_duration_four_zone_triage_dial_papercut_v1',
                'vertigo_posterior_stroke_hints_red_flag_papercut_v21',
                'vertigo_seconds_bppv_vs_central_stroke_ataxia_papercut_v2',
            ],
        )
        self.assertEqual(len(taxonomy["medical_systems"]), 14)

        discovery = json.loads((ROOT / "collections/discovery.json").read_text(encoding="utf-8"))["assets"]
        for sid, meta in discovery.items():
            self.assertIn(meta.get("category"), valid_categories, f"discovery invalid category for {sid}")
            styles = seq(meta.get("style"))
            self.assertTrue(styles, f"discovery missing style for {sid}")
            self.assertFalse(
                "papercut_theatre" in styles and "paper_collage" in styles,
                f"mixed styles on {sid}",
            )

        curation = load_curation(ROOT)
        avail_rows = [effective_row(r, curation) for r in all_catalog_rows(ROOT) if available(effective_row(r, curation))]
        self.assertGreater(len(avail_rows), 300)
        for row in avail_rows:
            d = row.get("discovery") or {}
            self.assertIn(d.get("category"), valid_categories, f"row invalid category for {row['id']}")
            styles = seq(d.get("style"))
            self.assertTrue(styles, f"row missing style for {row['id']}")
            self.assertFalse("papercut_theatre" in styles and "paper_collage" in styles)

    def test_cli_style_queries_are_strictly_disjoint(self):
        p_res = subprocess.run(
            [sys.executable, str(ROOT / "tools/query_assets.py"), "--style", "papercut_theatre", "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        c_res = subprocess.run(
            [sys.executable, str(ROOT / "tools/query_assets.py"), "--style", "paper_collage", "--json"],
            capture_output=True,
            text=True,
            check=True,
        )
        p_ids = {r["id"] for r in json.loads(p_res.stdout)}
        c_ids = {r["id"] for r in json.loads(c_res.stdout)}
        self.assertTrue(p_ids)
        self.assertTrue(c_ids)
        self.assertEqual(p_ids & c_ids, set())

    def test_preview_engine_catalog_mjs_filters_styles_cleanly(self):
        script = """
        import { STYLE_OPTIONS, PACK_OPTIONS, filterRowsByStyle, matchesSystem, matchesPack } from './tools/preview-engine/catalog.mjs';
        const sample = [
          { id: 'paper:a@1', source_id: 'a', kind: 'transparent_subject', discovery: { style: ['papercut_theatre'], pack_tier: 'papercut-core', medical_systems: ['cardiovascular'] } },
          { id: 'paper:b@1', source_id: 'b', kind: 'image', discovery: { style: ['paper_collage'] } },
          { id: 'paper:c@1', source_id: 'c', kind: 'audio', discovery: { style: ['shared_audio'] } },
        ];
        const out = {
          options: STYLE_OPTIONS.map(o => o.value),
          packs: PACK_OPTIONS.map(o => o.value),
          papercut: filterRowsByStyle(sample, 'papercut_theatre').map(r => r.source_id),
          collage: filterRowsByStyle(sample, 'paper_collage').map(r => r.source_id),
          all: filterRowsByStyle(sample, 'all').map(r => r.source_id),
          system: matchesSystem(sample[0], 'cardiovascular'),
          pack: matchesPack(sample[0], 'papercut-core'),
        };
        console.log(JSON.stringify(out));
        """
        res = subprocess.run(["node", "--input-type=module", "-e", script], cwd=ROOT, capture_output=True, text=True, check=True)
        parsed = json.loads(res.stdout)
        self.assertEqual(parsed["options"], ["all", "papercut_theatre", "paper_collage"])
        self.assertEqual(parsed["packs"], ["all", "papercut-core", "papercut", "legacy-collage"])
        self.assertEqual(parsed["papercut"], ["a"])
        self.assertEqual(parsed["collage"], ["b"])
        self.assertEqual(parsed["all"], ["a", "b", "c"])
        self.assertTrue(parsed["system"])
        self.assertTrue(parsed["pack"])


class PapercutPackAndVerifyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.env = patch.dict(os.environ, {"MAC_MEDIA_STATE": str(self.base / "state")})
        self.env.start()
        self.addCleanup(self.env.stop)

        # Minimal valid opl.package.v2 repo fixture
        for folder in ("catalog", "collections", "contracts", "records", "payloads"):
            (self.repo / folder).mkdir()
        shutil.copy2(ROOT / "opl-package.json", self.repo / "opl-package.json")
        shutil.copy2(ROOT / "opl-package.json", self.repo / "contracts/opl_capability_package_manifest.json")
        for name in ("plugin.json", ".codex-plugin/plugin.json", ".agents/plugins/marketplace.json"):
            dst = self.repo / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text("{}\n", encoding="utf-8")
        shutil.copy2(ROOT / "collections/taxonomy.json", self.repo / "collections/taxonomy.json")
        (self.repo / "collections/series.json").write_text('{"series": {}, "aliases": {}}\n', encoding="utf-8")
        (self.repo / "collections/curation.json").write_text('{"schema": "v1", "assets": {}}\n', encoding="utf-8")
        (self.repo / "collections/discovery.json").write_text('{"schema": "mac_asset_discovery/v1", "assets": {}}\n', encoding="utf-8")
        (self.repo / "collections/character-scale.json").write_text('{"assets": {}}\n', encoding="utf-8")
        (self.repo / "catalog/assets.jsonl").write_text("", encoding="utf-8")
        (self.repo / "catalog/media-storage.json").write_text(
            json.dumps({"profile": "catalog", "bundled_source_ids": []}, indent=2) + "\n",
            encoding="utf-8",
        )
        cov = {
            "schema": "mac_papercut_coverage/v1",
            "style_contract": {"style_id": "papercut_theatre"},
            "slot_matrix": {
                "care_props": {
                    "slots": [
                        {
                            "id": "demo_prop",
                            "target_source_ids": ["demo_box_papercut_v1"],
                            "status": "planned",
                            "current_source_ids": [],
                            "current_asset_ids": [],
                        }
                    ]
                }
            },
            "summary": {"total_slots": 1, "covered_slots": 0, "pending_slots": 1},
        }
        (self.repo / "collections/papercut-coverage.json").write_text(json.dumps(cov, indent=2) + "\n", encoding="utf-8")

    def _make_magenta_cardstock(self, path: Path, color=(24, 85, 73)) -> Path:
        im = Image.new("RGBA", (320, 320), (255, 0, 255, 255))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([70, 60, 250, 260], radius=22, fill=(*color, 255), outline=(252, 247, 250, 255), width=6)
        im.save(path)
        return path

    def test_papercut_profile_export_contains_the_registered_runtime_payload(self):
        from materialize_package import export

        raw_dir = self.base / 'export-raw'
        raw_dir.mkdir()
        source = self._make_magenta_cardstock(raw_dir / 'export.png')
        packer.register_packed_asset(
            self.repo,
            {
                'id': 'demo_box_papercut_v1',
                'title': '测试松绿药盒',
                'mode': 'single',
                'kind': 'transparent_subject',
                'medical': False,
                'source': str(source),
                'medical_systems': ['primary_nutrition'],
                'discovery': {'category': 'care', 'display_title': '测试松绿药盒'},
            },
            raw_dir,
        )
        package = json.loads((self.repo / 'opl-package.json').read_text(encoding='utf-8'))
        icon = package['identity']['icon']
        icon_path = self.repo / icon
        icon_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / icon, icon_path)

        destination = self.base / 'papercut-export'
        export(self.repo, destination, profile='papercut')
        storage = json.loads((destination / 'catalog/media-storage.json').read_text(encoding='utf-8'))
        self.assertEqual(storage['profile'], 'papercut')
        exported_rows = [json.loads(line) for line in (destination / 'catalog/assets.jsonl').read_text().splitlines() if line.strip()]
        demo = next(row for row in exported_rows if row['source_id'] == 'demo_box_papercut_v1')
        for item in demo['payload']:
            self.assertEqual((destination / item['path']).is_file(), item['role'] != 'sample')
        payloads = [path for path in (destination / 'payloads').rglob('*') if path.is_file()]
        self.assertTrue(payloads)
        self.assertFalse(any('paper-collage' in str(path) for path in payloads))

    def test_pack_single_bundle_and_rig_pass_strict_verify_catalog(self):
        raw_dir = self.base / "raw"
        raw_dir.mkdir()
        box_png = self._make_magenta_cardstock(raw_dir / "box.png", (24, 85, 73))
        cap_png = self._make_magenta_cardstock(raw_dir / "cap.png", (200, 81, 60))

        # 1. Reject private author IDs
        with self.assertRaisesRegex(ValueError, "公私隔离红线"):
            packer.register_packed_asset(
                self.repo,
                {"id": "dr_mie_papercut_v1", "title": "禁止", "source": str(box_png), "discovery": {"category": "characters"}},
                raw_dir,
            )

        # 2. Pack single prop + 2-part bundle
        res_single = packer.register_packed_asset(
            self.repo,
            {
                "id": "demo_box_papercut_v1",
                "title": "测试松绿药盒",
                "mode": "single",
                "kind": "transparent_subject",
                "medical": False,
                "source": str(box_png),
                "medical_systems": ["primary_nutrition"],
                "discovery": {"category": "care", "display_title": "测试松绿药盒"},
            },
            raw_dir,
        )
        self.assertEqual(res_single["coverage_summary"]["covered_slots"], 1)

        packer.register_packed_asset(
            self.repo,
            {
                "id": "demo_bottle_papercut_v1",
                "title": "测试分体药瓶",
                "mode": "bundle",
                "kind": "transparent_subject",
                "medical": False,
                "nominal_height_cm": 12.0,
                "parts": [
                    {"part_id": "bottle_body", "label": "瓶身", "source": str(box_png), "medical": False},
                    {"part_id": "bottle_cap", "label": "瓶盖", "source": str(cap_png), "medical": False},
                ],
                "discovery": {"category": "care", "display_title": "测试分体药瓶"},
                "medical_systems": ["primary_nutrition"],
            },
            raw_dir,
        )

        # 3. Pack 2.5-head puppet rig
        atlas_im = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
        d = ImageDraw.Draw(atlas_im)
        part_boxes = {
            "head_neutral": (16, 16, 120, 120),
            "head_blink": (150, 16, 120, 120),
            "head_focus": (284, 16, 120, 120),
            "head_warm": (16, 150, 120, 120),
            "torso": (150, 150, 100, 110),
            "lower_body": (270, 150, 96, 100),
            "arm_far_arm": (380, 150, 48, 100),
            "arm_near_upper": (16, 290, 48, 70),
            "arm_near_forearm_rest": (80, 290, 56, 70),
            "arm_near_forearm_open": (150, 290, 64, 70),
        }
        parts_spec = {}
        for pname, (x, y, w, h) in part_boxes.items():
            d.rounded_rectangle([x + 4, y + 4, x + w - 4, y + h - 4], radius=12, fill=(44, 122, 107, 255))
            parts_spec[pname] = {"x": x, "y": y, "w": w, "h": h, "pivotX": 0.5, "pivotY": 0.85 if "head" in pname else 0.2}
        atlas_png = raw_dir / "atlas.png"
        atlas_im.save(atlas_png)
        rig_json = raw_dir / "rig.json"
        rig_spec = {
            "version": 1,
            "actorId": "puppet_demo_papercut_v1",
            "imageId": "puppet_demo_papercut_v1",
            "logicalWidth": 260,
            "logicalHeight": 300,
            "origin": [130, 290],
            "sourceFacesRight": False,
            "contentBounds": [40, 10, 220, 290],
            "parts": parts_spec,
            "joints": {
                "lowerBody": {"x": 130, "y": 290, "restRot": 0.0},
                "torso": {"x": 130, "y": 210, "restRot": 0.0},
                "head": {"x": 130, "y": 125, "restRot": 0.0},
                "armFarUpper": {"x": 100, "y": 140, "restRot": 0.08},
                "armNearUpper": {"x": 162, "y": 140, "restRot": -0.08},
                "armNearForearm": {"x": 168, "y": 182, "restRot": -0.05},
            },
            "expressions": {
                "neutral": "head_neutral",
                "blink": "head_blink",
                "focus": "head_focus",
                "warm": "head_warm",
            },
            "forearmNearVariants": {
                "rest": "arm_near_forearm_rest",
                "open_palm": "arm_near_forearm_open",
                "point_card": "arm_near_forearm_open",
                "remind": "arm_near_forearm_open",
            },
            "mouthVisemes": {"closed": "head_neutral", "softOpen": "head_talk_soft", "midOpen": "head_talk_open"},
        }
        for name in ("head_talk_soft", "head_talk_open"):
            parts_spec[name] = dict(parts_spec["head_neutral"])
        rig_json.write_text(json.dumps(rig_spec, indent=2) + "\n", encoding="utf-8")
        packer.register_packed_asset(
            self.repo,
            {
                "id": "puppet_demo_papercut_v1",
                "title": "测试 2.5 头身纸偶",
                "mode": "puppet_rig",
                "kind": "transparent_subject",
                "atlas_png": str(atlas_png),
                "rig_json": str(rig_json),
                "nominal_height_cm": 165.0,
                "head_height_ratio": 0.418,
                "discovery": {"category": "characters", "display_title": "测试 2.5 头身纸偶"},
                "medical_systems": ["primary_nutrition"],
            },
            raw_dir,
        )

        # Verify catalog passes cleanly
        verify = subprocess.run(
            [sys.executable, str(ROOT / "tools/verify_catalog.py"), "--root", str(self.repo), "--metadata-only"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        self.assertEqual(json.loads(verify.stdout)["errors"], [])

        # Tamper with bundle medical flag -> verify_catalog must catch it
        bundle_row = next(r for r in all_catalog_rows(self.repo) if r["source_id"] == "demo_bottle_papercut_v1")
        rec_path = self.repo / bundle_row["portable_record"]
        rec = json.loads(rec_path.read_text(encoding="utf-8"))
        del rec["asset_bundle"][0]["medical"]
        rec_path.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
        verify_bad = subprocess.run(
            [sys.executable, str(ROOT / "tools/verify_catalog.py"), "--root", str(self.repo), "--metadata-only"],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(verify_bad.returncode, 0)
        errs = json.loads(verify_bad.stdout)["errors"]
        self.assertTrue(any("papercut_bundle_missing_medical_flag" in e for e in errs), errs)

    def test_sprite_sheet_guard_pair_joint_crop_and_pair_verify_gates(self):
        raw_dir = self.base / "pair-raw"
        raw_dir.mkdir()

        # 1. 2x2 multi-cell sprite sheet must be rejected in mode="single" with keep_all_components=True
        grid_im = Image.new("RGBA", (360, 360), (255, 0, 255, 255))
        gd = ImageDraw.Draw(grid_im)
        for bx in (40, 200):
            for by in (40, 200):
                gd.rounded_rectangle([bx, by, bx + 110, by + 110], radius=14, fill=(24, 85, 73, 255))
        grid_png = raw_dir / "grid2x2.png"
        grid_im.save(grid_png)
        with self.assertRaisesRegex(ValueError, "多宫格分离精灵图"):
            packer.register_packed_asset(
                self.repo,
                {
                    "id": "demo_grid_papercut_v1",
                    "title": "禁止四宫格单道具",
                    "mode": "single",
                    "keep_all_components": True,
                    "source": str(grid_png),
                    "medical_systems": ["primary_nutrition"],
                    "discovery": {"category": "care", "display_title": "禁止四宫格单道具"},
                },
                raw_dir,
            )

        # 2. Joint crop box locks identical outer cardstock bounds even when normal has a tall shaft
        normal_im = Image.new("RGBA", (400, 400), (255, 0, 255, 255))
        nd = ImageDraw.Draw(normal_im)
        nd.rounded_rectangle([80, 140, 320, 350], radius=20, fill=(214, 173, 140, 255))
        nd.rectangle([190, 30, 210, 150], fill=(38, 32, 28, 255))  # tall shaft
        normal_png = raw_dir / "normal_follicle.png"
        normal_im.save(normal_png)

        patho_im = Image.new("RGBA", (400, 400), (255, 0, 255, 255))
        pd = ImageDraw.Draw(patho_im)
        pd.rounded_rectangle([80, 140, 320, 350], radius=20, fill=(214, 173, 140, 255))
        pd.rectangle([196, 115, 204, 150], fill=(95, 84, 76, 255))  # short thin shaft
        patho_png = raw_dir / "patho_follicle.png"
        patho_im.save(patho_png)

        items = [
            {
                "id": "demo_follicle_normal_papercut_v1",
                "title": "测试正常毛囊",
                "mode": "single",
                "medical": True,
                "source": str(normal_png),
                "normalize_square": [420, 360],
                "medical_systems": ["dermatology"],
                "discovery": {
                    "category": "anatomy",
                    "display_title": "测试正常毛囊",
                    "pair_group_id": "demo_follicle_pair",
                    "state_role": "normal",
                    "aliases": ["正常毛囊"],
                },
            },
            {
                "id": "demo_follicle_patho_papercut_v1",
                "title": "测试微小化毛囊",
                "mode": "single",
                "medical": True,
                "source": str(patho_png),
                "normalize_square": [420, 360],
                "medical_systems": ["dermatology"],
                "discovery": {
                    "category": "pathology",
                    "display_title": "测试微小化毛囊",
                    "pair_group_id": "demo_follicle_pair",
                    "state_role": "pathology",
                    "aliases": ["微小化毛囊", "脱发毛囊"],
                },
            },
        ]
        packer.prepare_pair_joint_crops(items, raw_dir)
        self.assertEqual(items[0]["fixed_source_crop_box"], items[1]["fixed_source_crop_box"])

        # Pack only the normal half first -> verify_catalog must catch incomplete pair_group_id
        packer.register_packed_asset(self.repo, items[0], raw_dir)
        verify_half = subprocess.run(
            [sys.executable, str(ROOT / "tools/verify_catalog.py"), "--root", str(self.repo), "--metadata-only"],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(verify_half.returncode, 0)
        half_errs = json.loads(verify_half.stdout)["errors"]
        self.assertTrue(any("papercut_pair_group_incomplete:demo_follicle_pair" in e for e in half_errs), half_errs)

        # Pack the pathology peer -> verify_catalog passes cleanly and outer width bounds align identically
        packer.register_packed_asset(self.repo, items[1], raw_dir)
        verify_full = subprocess.run(
            [sys.executable, str(ROOT / "tools/verify_catalog.py"), "--root", str(self.repo), "--metadata-only"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(verify_full.returncode, 0, verify_full.stdout + verify_full.stderr)
        rows_pair = query(self.repo, pair_group="demo_follicle_pair")
        self.assertEqual(rows_pair[0]["content_bounds"][0], rows_pair[1]["content_bounds"][0])
        self.assertEqual(rows_pair[0]["content_bounds"][2], rows_pair[1]["content_bounds"][2])


if __name__ == "__main__":
    unittest.main()
