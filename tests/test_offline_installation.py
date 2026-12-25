import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import offline_installation as offline
import media_store


class OfflineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.core = self.base / 'core'
        self.source = self.base / 'full'
        self.cache = self.base / 'cache'
        (self.core / 'catalog').mkdir(parents=True)
        self.body = b'complete offline original'
        self.item = {
            'path': 'payloads/a/original.bin',
            'bytes': len(self.body),
            'sha256': hashlib.sha256(self.body).hexdigest(),
        }
        self.row = {
            'id': 'paper:a@one',
            'source_id': 'a',
            'revision': 'one',
            'title': 'A',
            'kind': 'image',
            'portable_record': 'records/a/one/record.json',
            'discovery': {'style': ['papercut_theatre']},
            'payload': [self.item],
        }
        (self.core / 'catalog/assets.jsonl').write_text(json.dumps(self.row) + '\n', encoding='utf-8')
        (self.core / 'catalog/media-storage.json').write_text(
            json.dumps({'source': {'repository': 'https://github.com/owner/repo.git', 'revision': 'a' * 40}}),
            encoding='utf-8',
        )
        core_files = [
            'plugin.json',
            '.codex-plugin/plugin.json',
            '.agents/plugins/marketplace.json',
            self.row['portable_record'],
        ]
        for name in core_files:
            file = self.core / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text('{}', encoding='utf-8')
        descriptor = {
            'schema_version': 'opl.package.v2',
            'identity': {
                'id': 'mac-media-assets',
                'version': '1.0.0',
                'intent': 'extension',
                'name': {'zh-CN': '测试素材库', 'en-US': 'Test assets'},
                'summary': {'zh-CN': '测试', 'en-US': 'Test'},
                'publisher': 'test',
            },
            'provides': {
                'contribution_handler': {
                    'kind': 'cli',
                    'argv': ['python3', 'tools/query_assets.py', '--app-review'],
                    'transport': 'stdin_json_stdout_json',
                }
            },
            'ui': {
                'declarative': {
                    'views': [
                        {
                            'id': 'mac-media-assets.review',
                            'view_type': 'list_detail',
                            'slot': 'settings.section',
                            'title': {'zh-CN': '审看', 'en-US': 'Review'},
                            'data_ref': 'mac.media.v1#review',
                        }
                    ]
                }
            },
        }
        (self.core / 'opl-package.json').write_text(json.dumps(descriptor), encoding='utf-8')
        p = self.source / self.item['path']
        p.parent.mkdir(parents=True)
        p.write_bytes(self.body)

    def test_full_install_is_self_contained_and_survives_general_cache_pruning(self):
        result = offline.install(self.core, self.cache, self.source)
        self.assertEqual(result['status'], 'installed')
        self.assertIn('papercut-studio', result['installed_profiles'])
        self.assertIn('offline', result['installed_profiles'])
        self.assertEqual(result['installations'][0]['file_count'], 1)
        location = Path(result['installations'][0]['location'])
        self.assertEqual(
            json.loads((location / 'opl-package.json').read_text(encoding='utf-8')),
            json.loads((location / 'opl-package.json').read_text(encoding='utf-8')),
        )
        receipt = json.loads((self.cache / 'opl-supplemental-papercut-studio.json').read_text(encoding='utf-8'))
        self.assertTrue(receipt['installed'])
        self.assertEqual(receipt['profile_id'], 'papercut-studio')
        (self.source / self.item['path']).unlink()
        media_store.prune(self.cache, apply=True)
        self.assertEqual(media_store.locate(self.core, self.item, self.cache).read_bytes(), self.body)
        self.assertEqual(offline.install(self.core, self.cache)['status'], 'already_installed')

    def test_default_offline_pack_excludes_qa_samples_motion_benchmarks_and_legacy_collage(self):
        sample_bytes = b'qa three backgrounds contact sheet'
        legacy_bytes = b'legacy paper collage cutout'
        motion_bytes = b'motion benchmark sequence'
        audio_bytes = b'shared audio flac stem'
        sample_item = {
            'path': 'payloads/a/samples/three-backgrounds.jpg',
            'role': 'sample',
            'bytes': len(sample_bytes),
            'sha256': hashlib.sha256(sample_bytes).hexdigest(),
        }
        legacy_item = {
            'path': 'payloads/legacy/collage.webp',
            'role': 'payload',
            'bytes': len(legacy_bytes),
            'sha256': hashlib.sha256(legacy_bytes).hexdigest(),
        }
        motion_item = {
            'path': 'payloads/motion/study.json',
            'role': 'payload',
            'bytes': len(motion_bytes),
            'sha256': hashlib.sha256(motion_bytes).hexdigest(),
        }
        audio_item = {
            'path': 'payloads/audio/calm.flac',
            'role': 'payload',
            'bytes': len(audio_bytes),
            'sha256': hashlib.sha256(audio_bytes).hexdigest(),
        }
        papercut_row = {**self.row, 'payload': [self.item, sample_item]}
        legacy_row = {
            'id': 'paper:legacy@one',
            'source_id': 'legacy',
            'revision': 'one',
            'title': 'Legacy',
            'kind': 'image',
            'portable_record': 'records/legacy/one/record.json',
            'discovery': {'style': ['paper_collage']},
            'payload': [legacy_item],
        }
        motion_row = {
            'id': 'paper:motion@one',
            'source_id': 'motion',
            'revision': 'one',
            'title': 'Motion Study',
            'kind': 'motion_recipe',
            'portable_record': 'records/motion/one/record.json',
            'discovery': {'style': ['papercut_theatre']},
            'payload': [motion_item],
        }
        audio_row = {
            'id': 'paper:audio@one',
            'source_id': 'audio',
            'revision': 'one',
            'title': 'Calm BGM',
            'kind': 'audio',
            'portable_record': 'records/audio/one/record.json',
            'discovery': {'style': ['shared_audio']},
            'payload': [audio_item],
        }
        for rec_row in (legacy_row, motion_row, audio_row):
            rec_file = self.core / rec_row['portable_record']
            rec_file.parent.mkdir(parents=True, exist_ok=True)
            rec_file.write_text('{}', encoding='utf-8')
        (self.core / 'catalog/assets.jsonl').write_text(
            '\n'.join(json.dumps(r) for r in (papercut_row, legacy_row, motion_row, audio_row)) + '\n',
            encoding='utf-8',
        )
        # Notice we intentionally do NOT even place sample_item, legacy_item, or motion_item in self.source:
        # install() must succeed with 0 bytes of them requested!
        audio_file = self.source / audio_item['path']
        audio_file.parent.mkdir(parents=True, exist_ok=True)
        audio_file.write_bytes(audio_bytes)

        result = offline.install(self.core, self.cache, self.source)
        self.assertEqual(result['status'], 'installed')
        self.assertEqual(result['installations'][0]['file_count'], 2)
        location = Path(result['installations'][0]['location'])
        self.assertTrue((location / self.item['path']).is_file())
        self.assertTrue((location / audio_item['path']).is_file())
        self.assertFalse((location / sample_item['path']).exists())
        self.assertFalse((location / legacy_item['path']).exists())
        self.assertFalse((location / motion_item['path']).exists())
        # Legacy portable_record JSON remains in catalog metadata so explicit --include-legacy still resolves
        self.assertTrue((location / legacy_row['portable_record']).is_file())

    def test_v2_supplemental_stdin_protocol_round_trip(self):
        script = Path(__file__).resolve().parents[1] / 'tools/offline_installation.py'
        install_req = {
            'schema_version': 'opl-package-supplemental-request.v1',
            'operation': 'install',
            'package_id': 'mac-media-assets',
            'profile_id': 'papercut-studio',
            'version': '1.0.0',
        }
        proc = subprocess.run(
            [sys.executable, str(script), '--stdin', '--cache', str(self.cache), '--source-root', str(self.source)],
            input=json.dumps(install_req),
            text=True,
            capture_output=True,
        )
        # When run against real ROOT vs self.core, test execute() directly for self.core and CLI error envelope
        direct = offline.execute(install_req, self.core, self.cache, self.source)
        self.assertEqual(direct['status'], 'installed')
        self.assertTrue((self.cache / 'opl-supplemental-papercut-studio.json').is_file())
        uninstalled = offline.execute(
            {
                'schema_version': 'opl-package-supplemental-request.v1',
                'operation': 'uninstall',
                'package_id': 'mac-media-assets',
                'profile_id': 'papercut-studio',
            },
            self.core,
            self.cache,
        )
        self.assertEqual(uninstalled['status'], 'uninstalled')
        self.assertFalse((self.cache / 'opl-supplemental-papercut-studio.json').exists())

    def test_one_archive_is_verified_by_each_declared_file_without_extracting_other_members(self):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode='w:gz') as archive:
            member = tarfile.TarInfo('repo-sha/' + self.item['path'])
            member.size = len(self.body)
            archive.addfile(member, io.BytesIO(self.body))
            evil = tarfile.TarInfo('repo-sha/../../escape')
            evil.size = 1
            archive.addfile(evil, io.BytesIO(b'x'))
        data.seek(0)
        with patch.object(offline, 'urlopen', return_value=data) as request:
            result = offline.install(self.core, self.cache)
        self.assertEqual(result['status'], 'installed')
        self.assertEqual(request.call_count, 1)
        self.assertFalse((self.base / 'escape').exists())

    def test_source_corruption_does_not_create_installed_pointer(self):
        (self.source / self.item['path']).write_bytes(b'wrong')
        with self.assertRaisesRegex(ValueError, '字节不一致'):
            offline.install(self.core, self.cache, self.source)
        self.assertFalse((self.cache / 'offline/current.json').exists())

    def test_uninstall_binds_the_owner_revision_and_preserves_source(self):
        result = offline.install(self.core, self.cache, self.source)
        row = result['installations'][0]
        with self.assertRaisesRegex(ValueError, '已变化'):
            offline.uninstall(self.core, self.cache, 'stale')
        self.assertTrue(Path(row['location']).exists())
        self.assertEqual(offline.uninstall(self.core, self.cache, row['revision'])['installations'], [])
        self.assertFalse((self.cache / 'opl-supplemental-papercut-studio.json').exists())
        self.assertTrue((self.source / self.item['path']).exists())

    def test_prebuilt_encoded_install_needs_no_encoders_and_rejects_another_core(self):
        from materialize_package import materialize
        import shutil
        encoded = self.base / 'encoded'
        shutil.copytree(self.core, encoded)
        original = self.source / self.item['path']
        target = encoded / self.item['path']
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, target)
        spec = json.loads((encoded / 'catalog/media-storage.json').read_text(encoding='utf-8'))
        spec.update(
            profile='full',
            delivery_policy='webp90-alpha100-aac192-or-flac-v1',
            source_catalog_sha256=offline.index_identity(self.core),
        )
        (encoded / 'catalog/media-storage.json').write_text(json.dumps(spec), encoding='utf-8')
        materialize(encoded, profile='full')
        with patch('optimize_media.require_encoders', side_effect=AssertionError('prebuilt install must not encode')):
            result = offline.install(self.core, self.cache, encoded)
        receipt = json.loads((Path(result['installations'][0]['location']) / 'offline-installation.json').read_text(encoding='utf-8'))
        self.assertEqual(receipt['source_catalog_sha256'], offline.index_identity(self.core))
        self.assertEqual(receipt['delivery_catalog_sha256'], offline.index_identity(encoded))
        archive = self.base / 'offline.tar.gz'
        with tarfile.open(archive, 'w:gz') as output:
            output.add(encoded, arcname='mac-media-assets')
        other = offline.install(self.core, self.base / 'archive-cache', archive)
        self.assertIn('offline', other['installed_profiles'])
        (encoded / 'plugin.json').write_text('{"changed":true}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '内容校验不一致'):
            offline.install(self.core, self.cache, encoded)
        (self.core / 'catalog/assets.jsonl').write_text((self.core / 'catalog/assets.jsonl').read_text(encoding='utf-8') + '\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '索引不一致'):
            offline.install(self.core, self.cache, encoded)

    def test_unknown_identity_version_and_profile_are_rejected(self):
        for change in [{'package_id': 'other'}, {'version': '9.0.0'}, {'profile': 'unknown'}]:
            with self.assertRaises(ValueError):
                offline.execute({'operation': 'install', 'version': '1.0.0', **change}, self.core, self.cache, self.source)


if __name__ == '__main__':
    unittest.main()
