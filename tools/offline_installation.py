#!/usr/bin/env python3
"""Own the optional pure papercut-studio offline accelerator pack of this Package."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen
from materialize_package import content_digest, materialize, package_paths, read_package_manifest
from media_store import ROOT, cache_root, contained, locked, matches, read, sha, storage
from query_assets import available, effective_row, load_curation, select_versions, seq

SUPPLEMENTAL_PROFILE_ID = 'papercut-studio'
ACCEPTED_PROFILES = {SUPPLEMENTAL_PROFILE_ID, 'offline'}


def index_identity(root=ROOT):
    return sha(Path(root) / 'catalog/assets.jsonl')


def installation_identity(catalog_digest, core_digest, version, target_profile=SUPPLEMENTAL_PROFILE_ID):
    suffix = '' if target_profile in ACCEPTED_PROFILES else f':{target_profile}'
    return hashlib.sha256((catalog_digest + core_digest + version + suffix).encode()).hexdigest()


def supplemental_receipt_path(cache, profile_id=SUPPLEMENTAL_PROFILE_ID):
    return Path(cache) / f'opl-supplemental-{profile_id}.json'


def _write_supplemental_receipt(cache, receipt, location):
    marker = supplemental_receipt_path(cache, SUPPLEMENTAL_PROFILE_ID)
    payload = {
        'schema_version': 'opl.supplemental_receipt.v1',
        'package_id': 'mac-media-assets',
        'profile_id': SUPPLEMENTAL_PROFILE_ID,
        'version': receipt['version'],
        'installed': True,
        'location': str(location),
        'file_count': receipt['file_count'],
        'installed_bytes': receipt.get('physical_media_bytes', receipt['size_bytes']),
        'catalog_sha256': receipt['catalog_sha256'],
        'core_content_digest': receipt.get('core_content_digest'),
        'updated_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
    }
    tmp = marker.with_name(f'.{marker.name}.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(marker)


def _remove_supplemental_receipt(cache):
    supplemental_receipt_path(cache, SUPPLEMENTAL_PROFILE_ID).unlink(missing_ok=True)


def select_offline_payloads(library, rows, target_profile=SUPPLEMENTAL_PROFILE_ID):
    """Select clean runtime payloads for offline acceleration.

    Default (`papercut-studio` / `offline`) excludes:
    - development QA review contact sheets (`role == 'sample'`),
    - withdrawn or `reference_only` / motion-study benchmark entries,
    - legacy `paper_collage` entries (retained in cloud archive for explicit `--include-legacy` only).
    """
    if target_profile == 'full':
        return {part['path']: part for row in rows for part in row.get('payload', [])}

    discovery = (
        read(library / 'collections/discovery.json').get('assets', {})
        if (library / 'collections/discovery.json').is_file()
        else {}
    )
    curation = load_curation(library)
    active_rows = [effective_row(row, curation) for row in select_versions(library, rows)]

    def row_styles(row):
        meta = discovery.get(row.get('source_id'), row.get('discovery') or {}) or {}
        return set(seq(meta.get('style')))

    has_papercut_taxonomy = any(
        bool(row_styles(row) & {'papercut_theatre', 'shared_audio'})
        for row in active_rows
    )

    wanted = {}
    for row in active_rows:
        if not available(row):
            continue
        if row.get('kind') in {'reference_frame', 'motion_recipe'}:
            continue
        styles = row_styles(row)
        if 'paper_collage' in styles and 'papercut_theatre' not in styles:
            continue
        if has_papercut_taxonomy and not (styles & {'papercut_theatre', 'shared_audio'}):
            continue
        for part in row.get('payload', []):
            if part.get('role') == 'sample':
                continue
            wanted[part['path']] = part
    return wanted


def inspect(root=ROOT, cache=None):
    root, cache = Path(root), cache_root(cache)
    version = read_package_manifest(root)['identity']['version']
    pointer = cache / 'offline/current.json'
    rows = []
    receipt = {}
    location = None
    if pointer.is_file():
        record = read(pointer)
        location = contained(cache / 'offline', record['directory'])
        marker = location / 'offline-installation.json'
        if marker.is_file():
            receipt = read(marker)
            if receipt.get('package_id') == 'mac-media-assets' and receipt.get('catalog_sha256') == record['catalog_sha256']:
                rows = [{
                    'installation_id': 'media:papercut-studio',
                    'profile': receipt.get('target_profile', SUPPLEMENTAL_PROFILE_ID),
                    'kind': 'data_directory',
                    'version': receipt['version'],
                    'mode': 'release',
                    'location': str(location),
                    'active': False,
                    'revision': sha(marker),
                    'supported_actions': ['uninstall'],
                    'catalog_sha256': receipt['catalog_sha256'],
                    'file_count': receipt['file_count'],
                    'size_bytes': receipt.get('physical_media_bytes', receipt['size_bytes']),
                    'delivery_policy': receipt.get('delivery_policy'),
                }]
    current = False
    if rows:
        core_digest = content_digest(root, package_paths(root))
        target_profile = receipt.get('target_profile', SUPPLEMENTAL_PROFILE_ID)
        expected_fp = installation_identity(index_identity(root), core_digest, version, target_profile)
        legacy_fp = installation_identity(index_identity(root), core_digest, version, 'offline')
        current = receipt.get('installation_fingerprint') in {expected_fp, legacy_fp}
        if current and location is not None and not supplemental_receipt_path(cache).is_file():
            try:
                _write_supplemental_receipt(cache, receipt, location)
            except OSError:
                pass
    return {
        'package_id': 'mac-media-assets',
        'version': version,
        'installations': rows,
        'installed_profiles': [SUPPLEMENTAL_PROFILE_ID, 'offline'] if current else [],
        'active_installation_status': 'inactive',
    }


def _copy(source, destination, item, duplicates=None):
    if not matches(source, item):
        raise ValueError('离线来源与登记字节不一致：' + item['path'])
    destination.parent.mkdir(parents=True, exist_ok=True)
    if duplicates is not None and item['sha256'] in duplicates:
        os.link(duplicates[item['sha256']], destination)
    else:
        shutil.copy2(source, destination)
        if duplicates is not None:
            duplicates[item['sha256']] = destination


def install(root=ROOT, cache=None, source_root=None, *, target_profile=SUPPLEMENTAL_PROFILE_ID):
    root, cache = Path(root).resolve(), cache_root(cache)
    source_root = (
        Path(source_root or os.environ['MAC_MEDIA_OFFLINE_SOURCE']).resolve()
        if source_root or os.environ.get('MAC_MEDIA_OFFLINE_SOURCE')
        else None
    )
    if source_root and source_root.is_file():
        with tempfile.TemporaryDirectory(prefix='mac-offline-archive-') as folder:
            with tarfile.open(source_root, 'r:*') as archive:
                members = archive.getmembers()
                if sum(m.size for m in members) > 2 * 1024**3:
                    raise ValueError('离线包解包超出2GiB预算')
                archive.extractall(folder, members=members, filter='data')
            unpacked = Path(folder) / 'mac-media-assets'
            return install(root, cache, unpacked, target_profile=target_profile)
    identity = read_package_manifest(root)['identity']
    catalog_digest = index_identity(root)
    encoded_source = None
    if source_root and storage(source_root).get('delivery_policy'):
        if storage(source_root).get('source_catalog_sha256') != catalog_digest:
            raise ValueError('压缩离线包与所选核心索引不一致')
        delivered = read_package_manifest(source_root)['identity']
        if (delivered['id'], delivered['version']) != (identity['id'], identity['version']):
            raise ValueError('压缩离线包与所选核心身份或版本不一致')
        declared_profile = storage(source_root).get('profile', 'full')
        if not materialize(source_root, check=True, profile=declared_profile):
            raise ValueError('压缩离线包内容校验不一致')
        encoded_source = source_root
    library = encoded_source or root
    if not encoded_source and storage(root).get('offline_media_optimization'):
        from optimize_media import require_encoders
        require_encoders()
    rows = [json.loads(s) for s in (library / 'catalog/assets.jsonl').read_text(encoding='utf-8').splitlines() if s.strip()]
    wanted = select_offline_payloads(library, rows, target_profile=target_profile)
    core_paths = package_paths(root)
    core_digest = content_digest(root, core_paths)
    installation = installation_identity(catalog_digest, core_digest, identity['version'], target_profile)
    with locked(cache):
        before = inspect(root, cache)
        if before['installed_profiles']:
            return {**before, 'status': 'already_installed'}
        offline = cache / 'offline'
        offline.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.install-', dir=offline) as temporary:
            stage = Path(temporary) / 'library'
            stage.mkdir()
            # Copy all lightweight catalog records & tools from the local package (0 B network)
            # so every catalog entry's portable_record remains resolvable.
            base_paths = package_paths(library, 'full' if target_profile == 'full' else 'catalog', rows)
            for name in base_paths:
                if name in wanted:
                    continue
                src_file = contained(library, name)
                if not src_file.is_file():
                    continue
                destination = contained(stage, name)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, destination)
            missing = {}
            duplicates = {}
            for name, item in wanted.items():
                source = contained(library, name)
                if not source.is_file() and item.get('storage') == 'object':
                    from media_store import locate
                    source = locate(library, item, cache) or source
                if not source.is_file() and source_root is not None:
                    source = contained(source_root, name)
                if source.is_file():
                    _copy(source, contained(stage, name), item, duplicates)
                else:
                    missing[name] = item
            object_missing = [name for name, item in missing.items() if item.get('storage') == 'object']
            if object_missing:
                from media_store import object_stream
                for name in object_missing:
                    item = missing[name]
                    destination = contained(stage, name)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with object_stream(storage(root), item) as incoming, destination.open('wb') as output:
                        shutil.copyfileobj(incoming, output, 1024 * 1024)
                    if not matches(destination, item):
                        raise ValueError('媒体对象下载哈希不一致')
                    del missing[name]
            if missing:
                source = storage(root).get('source', {})
                repository, revision = source.get('repository', ''), source.get('revision', '')
                if (not re.fullmatch(r'https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\.git', repository)
                        or not re.fullmatch('[a-f0-9]{40}', revision)):
                    raise ValueError('离线增量包需要完整固定来源提交')
                slug = repository.removeprefix('https://github.com/').removesuffix('.git')
                with urlopen('https://codeload.github.com/' + slug + '/tar.gz/' + revision, timeout=60) as stream:
                    with tarfile.open(fileobj=stream, mode='r|gz') as archive:
                        for member in archive:
                            name = member.name.split('/', 1)[-1]
                            if name not in missing:
                                continue
                            item = missing[name]
                            if not member.isfile() or member.size != item['bytes']:
                                raise ValueError('离线归档成员类型或长度不一致')
                            destination = contained(stage, name)
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            with archive.extractfile(member) as incoming, destination.open('wb') as output:
                                shutil.copyfileobj(incoming, output, 1024 * 1024)
                            if not matches(destination, item):
                                raise ValueError('离线归档成员哈希不一致')
                            del missing[name]
                            if not missing:
                                break
                if missing:
                    raise ValueError('固定来源缺少离线媒体，原安装保留')
            if not encoded_source and storage(root).get('offline_media_optimization'):
                from optimize_media import optimize
                optimize(stage)
                rows = [json.loads(line) for line in (stage / 'catalog/assets.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]
                wanted = select_offline_payloads(stage, rows, target_profile=target_profile)
            effective_profile = 'full' if target_profile == 'full' else SUPPLEMENTAL_PROFILE_ID
            spec = storage(stage)
            spec['profile'] = effective_profile
            (stage / 'catalog/media-storage.json').write_text(json.dumps(spec, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            (stage / 'contracts').mkdir(parents=True, exist_ok=True)
            staged_files = sorted(
                str(p.relative_to(stage))
                for p in stage.rglob('*')
                if p.is_file() and p.name != 'offline-installation.json'
            )
            (stage / 'contracts/offline-content.json').write_text(
                json.dumps({'digest': content_digest(stage, staged_files)}) + '\n',
                encoding='utf-8',
            )
            physical_media_bytes = sum(item['bytes'] for item in {p['sha256']: p for p in wanted.values()}.values())
            receipt = {
                'package_id': 'mac-media-assets',
                'profile': 'offline',
                'target_profile': effective_profile,
                'version': identity['version'],
                'installation_fingerprint': installation,
                'core_content_digest': core_digest,
                'source_catalog_sha256': catalog_digest,
                'delivery_catalog_sha256': index_identity(stage),
                'source_library_root': str(root),
                'delivery_policy': storage(stage).get('delivery_policy'),
                'physical_media_bytes': physical_media_bytes,
                'catalog_sha256': catalog_digest,
                'file_count': len(wanted),
                'size_bytes': sum(x['bytes'] for x in wanted.values()),
                'excludes_samples': target_profile != 'full',
                'excludes_legacy_collage': target_profile != 'full',
                'verification': 'selected_runtime_media_length_and_sha256',
                'medical_review': 'unchanged',
            }
            (stage / 'offline-installation.json').write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            destination = offline / 'versions' / installation
            destination.parent.mkdir(exist_ok=True)
            if destination.exists():
                raise ValueError('同一索引已有离线目录，请先检查其安装记录')
            stage.rename(destination)
            pointer = offline / '.current.tmp'
            pointer.write_text(json.dumps({'directory': 'versions/' + installation, 'catalog_sha256': catalog_digest}) + '\n', encoding='utf-8')
            pointer.replace(offline / 'current.json')
            _write_supplemental_receipt(cache, receipt, destination)
            for previous in before['installations']:
                old = Path(previous['location'])
                if old != destination and old.is_relative_to(offline / 'versions'):
                    shutil.rmtree(old)
        return {**inspect(root, cache), 'status': 'installed'}


def uninstall(root=ROOT, cache=None, expected_revision=None):
    cache = cache_root(cache)
    with locked(cache):
        current = inspect(root, cache)
        if not current['installations']:
            _remove_supplemental_receipt(cache)
            return {**current, 'status': 'already_absent'}
        row = current['installations'][0]
        if expected_revision is not None and expected_revision != row['revision']:
            raise ValueError('离线安装已变化，请刷新后重试')
        location = Path(row['location'])
        if not location.is_relative_to(cache / 'offline/versions'):
            raise ValueError('离线安装目录越界')
        (cache / 'offline/current.json').unlink(missing_ok=True)
        _remove_supplemental_receipt(cache)
        shutil.rmtree(location)
        return {**inspect(root, cache), 'status': 'uninstalled'}


def execute(request, root=ROOT, cache=None, source_root=None):
    cache = cache or request.get('cache_dir')
    source_root = source_root or request.get('source_root')
    if request.get('package_id', 'mac-media-assets') != 'mac-media-assets':
        raise ValueError('素材库身份不一致')
    operation = request.get('operation', 'inspect')
    if operation == 'inspect':
        return inspect(root, cache)
    requested_profile = request.get('profile_id') or request.get('profile', SUPPLEMENTAL_PROFILE_ID)
    if requested_profile not in ACCEPTED_PROFILES | {'full'}:
        raise ValueError('未知的素材安装方式')
    if operation in {'install', 'update'}:
        expected_version = read_package_manifest(root)['identity']['version']
        if request.get('version', expected_version) != expected_version:
            raise ValueError('所选版本已变化')
        target = 'full' if requested_profile == 'full' else SUPPLEMENTAL_PROFILE_ID
        return install(root, cache, source_root, target_profile=target)
    if operation == 'uninstall':
        return uninstall(root, cache, request.get('expected_revision'))
    raise ValueError('不支持的安装动作')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stdin', action='store_true')
    parser.add_argument('--operation', default='inspect')
    parser.add_argument('--profile', default=SUPPLEMENTAL_PROFILE_ID)
    parser.add_argument('--source-root', type=Path)
    parser.add_argument('--cache', type=Path)
    args = parser.parse_args()
    try:
        request = (
            json.load(sys.stdin)
            if args.stdin
            else {
                'operation': args.operation,
                'profile': args.profile,
                'version': read_package_manifest(ROOT)['identity']['version'],
            }
        )
        result = execute(request, cache=args.cache, source_root=args.source_root)
        if request.get('schema_version') == 'opl-package-supplemental-request.v1':
            print(json.dumps({
                'schema_version': 'opl-package-supplemental-response.v1',
                'package_id': 'mac-media-assets',
                'profile_id': request.get('profile_id', SUPPLEMENTAL_PROFILE_ID),
                'operation': request.get('operation', 'inspect'),
                'ok': True,
                'result': result,
            }, ensure_ascii=False))
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, tarfile.TarError, ImportError, subprocess.CalledProcessError) as error:
        if 'request' in locals() and isinstance(request, dict) and request.get('schema_version') == 'opl-package-supplemental-request.v1':
            print(json.dumps({
                'schema_version': 'opl-package-supplemental-response.v1',
                'package_id': 'mac-media-assets',
                'profile_id': request.get('profile_id', SUPPLEMENTAL_PROFILE_ID),
                'operation': request.get('operation', 'inspect'),
                'ok': False,
                'error': {'code': 'SUPPLEMENTAL_OPERATION_FAILED', 'message': str(error)},
            }, ensure_ascii=False))
        else:
            print(json.dumps({'package_id': 'mac-media-assets', 'status': 'diagnostic', 'installations': [], 'error': str(error)}, ensure_ascii=False))
        raise SystemExit(2)
