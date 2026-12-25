#!/usr/bin/env python3
"""Exact-byte media retrieval. Discovery is offline; only fetch writes the cache.

Uses `filelock.FileLock` for cross-platform cache/repository locking and `oras blob fetch`
(matching write-side `oras cp`) as primary GHCR OCI transport with stream fallback.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
import time
from urllib.parse import quote
from urllib.request import urlopen

try:
    from filelock import FileLock as _FileLock  # type: ignore[import-untyped]
except ImportError:
    _FileLock = None

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def relative(value):
    p = PurePosixPath(value)
    if not value or p.is_absolute() or '..' in p.parts or '\\' in value or p.as_posix() != value:
        raise ValueError('媒体路径必须是库内规范相对路径')
    return value


def contained(root, value):
    path = Path(root) / relative(value)
    if not path.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError('媒体路径越出库或缓存')
    return path


def cache_root(value=None):
    return Path(value or os.environ.get('MAC_MEDIA_CACHE') or
                Path.home() / '.cache/mac-media-assets').expanduser().resolve()


def storage(root=ROOT):
    path = Path(root) / 'catalog/media-storage.json'
    return read(path) if path.is_file() else {}


def blob(cache, item):
    digest = item['sha256']
    if not re.fullmatch('[a-f0-9]{64}', digest) or not isinstance(item['bytes'], int) or item['bytes'] < 0:
        raise ValueError('无效的媒体字节描述')
    return cache / 'blobs' / digest[:2] / digest


def matches(path, item):
    return path.is_file() and path.stat().st_size == item['bytes'] and sha(path) == item['sha256']


def is_object_published(source_spec: dict, digest: str) -> bool:
    if not isinstance(source_spec, dict):
        return False
    if 'published_sha256' in source_spec:
        return digest in (source_spec.get('published_sha256') or [])
    return bool(
        source_spec.get('published_all_catalog_objects')
        and re.fullmatch(r'sha256:[a-f0-9]{64}', str(source_spec.get('manifest_digest') or ''))
    )


def locate(root, item, cache=None, *, verify=True):
    """Read-only: never creates a directory, downloads, or rewrites a package."""
    local = contained(root, item['path'])
    if local.is_file():
        if verify and not matches(local, item):
            raise ValueError('原件字节与所选版本不一致：' + item['path'])
        return local
    if item.get('storage') == 'object':
        from repository_media import object_available
        stored = object_available(root, item)
        if stored is not None:
            return stored
    offline_pointer = cache_root(cache) / 'offline/current.json'
    if offline_pointer.is_file():
        offline = read(offline_pointer)
        directory = contained(cache_root(cache) / 'offline', offline['directory'])
        original = contained(directory, item['path'])
        if original.is_file():
            if verify and not matches(original, item):
                raise ValueError('离线安装字节与所选版本不一致：' + item['path'])
            return original
    cached = blob(cache_root(cache), item)
    if cached.is_file():
        if verify and not matches(cached, item):
            raise ValueError('缓存字节与所选版本不一致：' + item['path'])
        return cached
    return None


def select(root=ROOT, identifiers=None, *, include_legacy=False, **facets):
    from query_assets import query, seq

    allow_legacy = (include_legacy or facets.get('pack') == 'legacy-collage'
                    or facets.get('style') == 'paper_collage')

    def is_legacy(row):
        return set(seq((row.get('discovery') or {}).get('style'))) == {'paper_collage'}

    if identifiers is not None:
        rows = []
        for identifier in identifiers:
            found = query(root, asset_id=identifier)
            if not found:
                raise ValueError('素材不存在或已撤回：' + identifier)
            if not allow_legacy and any(is_legacy(row) for row in found):
                raise ValueError(f'{identifier} 属于旧版 paper_collage，请改用 papercut_theatre 素材或显式添加 --include-legacy')
            rows.extend(found)
        return list({row['id']: row for row in rows}.values())
    return [row for row in query(root, **facets) if allow_legacy or not is_legacy(row)]


def plan(root, rows, cache=None, *, runtime_only=False):
    cache = cache_root(cache)
    seen, needed = {}, {}
    files = []
    for row in rows:
        for item in row.get('payload', []):
            if runtime_only and item.get('role') == 'sample':
                continue
            path = locate(root, item, cache)
            seen[item['sha256']] = item
            if path is None:
                needed[item['sha256']] = item
            files.append({'asset_id': row['id'], **item, 'available': path is not None,
                          'resolved_path': str(path) if path else None})
    return {'schema': 'mac_media_plan/v1', 'read_only': True,
            'asset_ids': [row['id'] for row in rows], 'files': files,
            'logical_bytes': sum(x['bytes'] for x in files),
            'unique_bytes': sum(x['bytes'] for x in seen.values()),
            'download_bytes': sum(x['bytes'] for x in needed.values()),
            'cache': str(cache)}


@contextmanager
def locked(cache):
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    lock_file = cache / '.lock'
    if _FileLock is not None:
        with _FileLock(str(lock_file)):
            yield
        return
    import fcntl
    with lock_file.open('a+b') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def source_url(spec, item):
    if item.get('storage') == 'object':
        source = spec.get('object_source', {})
        repository = source.get('repository', '')
        if (not re.fullmatch(r'ghcr\.io/[a-z0-9_.-]+/[a-z0-9_./-]+', repository)
                or not re.fullmatch(r'sha256:[a-f0-9]{64}', source.get('manifest_digest', ''))
                or not is_object_published(source, item['sha256'])):
            raise ValueError('媒体对象尚未通过OCI发布；本地对象可继续使用')
        return 'https://' + repository.split('/', 1)[0] + '/v2/' + repository.split('/', 1)[1] + '/blobs/sha256:' + item['sha256']
    source = spec.get('source', {})
    repo, revision = source.get('repository', ''), source.get('revision', '')
    if not re.fullmatch(r'https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\.git', repo) or not re.fullmatch('[a-f0-9]{40}', revision):
        raise ValueError('媒体来源需要公开仓库与完整不可变提交')
    slug = repo.removeprefix('https://github.com/').removesuffix('.git')
    return 'https://raw.githubusercontent.com/' + slug + '/' + revision + '/' + quote(relative(item['path']), safe='/')


def fetch_object_via_oras(spec, item, destination: Path) -> bool:
    """Fetch OCI blob directly via `oras blob fetch` (matching write-side `oras cp`) when available."""
    source_url(spec, item)  # validate OCI coordinates & publication status first
    if urlopen is not __import__('urllib.request').request.urlopen:
        return False
    oras_bin = shutil.which('oras')
    if not oras_bin:
        return False
    repo = spec['object_source']['repository']
    ref = f"{repo}@sha256:{item['sha256']}"
    cp = subprocess.run(
        [oras_bin, 'blob', 'fetch', ref, '--output', str(destination)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    return cp.returncode == 0 and destination.is_file() and matches(destination, item)


def object_stream(spec, item):
    """Fallback anonymous GHCR stream when `oras` CLI is absent or mocked in unit tests."""
    from urllib.request import Request, build_opener, HTTPRedirectHandler
    from urllib.error import HTTPError
    from urllib.parse import urlencode
    url = source_url(spec, item)
    try:
        return urlopen(url, timeout=30)
    except HTTPError as error:
        if error.code != 401:
            raise
    repository = spec['object_source']['repository'].split('/', 1)[1]
    with urlopen('https://ghcr.io/token?' + urlencode({'service': 'ghcr.io', 'scope': 'repository:' + repository + ':pull'}), timeout=30) as response:
        token = json.load(response)['token']

    class PublicRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
            if redirected is not None:
                redirected.remove_header('Authorization')
            return redirected

    return build_opener(PublicRedirect()).open(Request(url, headers={'Authorization': 'Bearer ' + token}), timeout=30)


def cache_status(cache=None):
    cache = cache_root(cache)
    objects = list((cache / 'blobs').glob('*/*')) if cache.exists() else []
    snapshots = list((cache / 'snapshots').glob('*/receipt.json')) if cache.exists() else []
    offline = None
    pointer = cache / 'offline/current.json'
    if pointer.is_file():
        directory = contained(cache / 'offline', read(pointer)['directory'])
        marker = directory / 'offline-installation.json'
        if marker.is_file():
            receipt = read(marker)
            offline = {'directory': str(directory), 'installed_media_bytes': receipt.get('physical_media_bytes', receipt['size_bytes']),
                       'referenced_media_bytes': receipt['size_bytes'],
                       'file_count': receipt['file_count'], 'prunable': False}
    raw_bytes = sum(p.stat().st_size for p in objects if p.is_file())
    encoding_bytes = sum(p.stat().st_size for p in (cache / 'encodings').rglob('*') if p.is_file())
    return {'root': str(cache), 'bytes': raw_bytes,
            'encoding_cache_bytes': encoding_bytes, 'total_cache_bytes': raw_bytes + encoding_bytes,
            'blobs': len(objects), 'snapshots': len(snapshots),
            'offline_installation': offline,
            'pinned_snapshots': sum(bool(read(p).get('pinned')) for p in snapshots)}


def fetch(root, rows, cache=None, *, offline=False, source_root=None, pin=False, max_bytes=None,
          runtime_only=False):
    root, cache = Path(root).resolve(), cache_root(cache)
    rows = select(root, [row['id'] for row in rows], include_legacy=True) if rows else []
    spec = storage(root)
    with locked(cache):
        pending = plan(root, rows, cache, runtime_only=runtime_only)
        limit = max_bytes if max_bytes is not None else spec.get('cache_limit_bytes', 2 * 1024**3)
        if cache_status(cache)['bytes'] + pending['download_bytes'] > limit:
            raise ValueError('共享缓存预算不足；可先预览 cache-prune 或提高 cache_limit_bytes')
        resolved = {}
        for item in pending['files']:
            found = locate(root, item, cache)
            if found is None:
                target = blob(cache, item)
                target.parent.mkdir(parents=True, exist_ok=True)
                if offline and source_root is None:
                    raise FileNotFoundError('离线缓存缺少所选媒体：' + item['path'])
                with tempfile.NamedTemporaryFile(prefix='.download-', dir=target.parent, delete=False) as output:
                    temporary = Path(output.name)
                try:
                    used_oras = (
                        source_root is None
                        and item.get('storage') == 'object'
                        and fetch_object_via_oras(spec, item, temporary)
                    )
                    if not used_oras:
                        if source_root is not None:
                            source = contained(source_root, item['path'])
                            if not source.is_file() and item.get('storage') == 'object':
                                source = Path(source_root) / 'objects' / item['sha256'][:2] / item['sha256']
                            incoming = source.open('rb')
                        else:
                            incoming = object_stream(spec, item) if item.get('storage') == 'object' else urlopen(source_url(spec, item), timeout=30)
                        with incoming, temporary.open('wb') as out_fh:
                            size = 0
                            while True:
                                block = incoming.read(min(1024 * 1024, item['bytes'] - size + 1))
                                if not block:
                                    break
                                size += len(block)
                                if size > item['bytes']:
                                    raise ValueError('下载超过已登记的文件长度')
                                out_fh.write(block)
                            out_fh.flush()
                            os.fsync(out_fh.fileno())
                    if not matches(temporary, item):
                        raise ValueError('下载字节或哈希与所选精确版本不一致')
                    temporary.chmod(0o444)
                    os.replace(temporary, target)
                finally:
                    temporary.unlink(missing_ok=True)
                found = target
            resolved[item['path']] = found
        snapshot_ids = sorted(pending['asset_ids'])
        if runtime_only:
            snapshot_ids.insert(0, 'runtime-only')
        snapshot_key = hashlib.sha256(json.dumps(snapshot_ids).encode()).hexdigest()
        snapshot = cache / 'snapshots' / snapshot_key
        snapshot.mkdir(parents=True, exist_ok=True)
        for value, original in resolved.items():
            destination = snapshot / relative(value)
            if not destination.parent.resolve().is_relative_to(snapshot.resolve()):
                raise ValueError('缓存快照的父目录越界')
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.is_symlink() and destination.resolve() != original.resolve():
                raise ValueError('缓存快照指向了其他文件')
            if not destination.exists():
                try:
                    destination.symlink_to(os.path.relpath(original, destination.parent))
                except OSError:
                    shutil.copy2(original, destination)
        receipt_path = snapshot / 'receipt.json'
        previous = read(receipt_path) if receipt_path.is_file() else {}
        receipt = {'asset_ids': pending['asset_ids'], 'last_used': time.time(),
                   'pinned': pin or previous.get('pinned', False),
                   'blobs': sorted({item['sha256'] for item in pending['files']
                                    if resolved[item['path']].is_relative_to(cache / 'blobs')})}
        staged_receipt = snapshot / '.receipt.tmp'
        staged_receipt.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n')
        staged_receipt.replace(receipt_path)
        return {**pending, 'read_only': False, 'status': 'available',
                'snapshot': str(snapshot), 'resolved': {k: str(v) for k, v in resolved.items()}}


def prune(cache=None, target_bytes=0, *, apply=False):
    """Remove only unpinned, disposable media cache; project copies are outside it."""
    cache = cache_root(cache)

    def decide():
        receipts = {p.parent: read(p) for p in (cache / 'snapshots').glob('*/receipt.json')}
        objects = {p.name: p for p in (cache / 'blobs').glob('*/*') if p.is_file()}
        sizes = {k: p.stat().st_size for k, p in objects.items()}
        retained = dict(receipts)
        removed = []

        def live():
            return {digest for item in retained.values() for digest in item['blobs']}

        for folder, receipt in sorted(receipts.items(), key=lambda pair: pair[1]['last_used']):
            if sum(sizes.get(k, 0) for k in live()) <= target_bytes:
                break
            if not receipt.get('pinned'):
                removed.append(folder)
                retained.pop(folder)
        dead = [p for digest, p in objects.items() if digest not in live()]
        pinned = {digest for item in retained.values() if item.get('pinned') for digest in item['blobs']}
        encoding_entries = [p for policy in (cache / 'encodings').glob('*') if policy.is_dir()
                            for p in policy.iterdir() if p.is_dir()]
        encoding_sizes = {p: sum(f.stat().st_size for f in p.rglob('*') if f.is_file()) for p in encoding_entries}
        encoding_total = sum(encoding_sizes.values())
        removed_encodings = []
        for directory in sorted(encoding_entries, key=lambda p: p.stat().st_mtime):
            if sum(sizes.get(k, 0) for k in live()) + encoding_total <= target_bytes:
                break
            if directory.name in pinned or (directory.name == 'text' and pinned):
                continue
            removed_encodings.append(directory)
            encoding_total -= encoding_sizes[directory]
        result = {'read_only': not apply, 'removed_snapshots': [str(p) for p in removed],
                  'removed_encodings': [str(p) for p in removed_encodings],
                  'reclaim_encoding_bytes': sum(encoding_sizes[p] for p in removed_encodings),
                  'reclaim_bytes': sum(p.stat().st_size for p in dead) + sum(encoding_sizes[p] for p in removed_encodings),
                  'retained_bytes': sum(sizes.get(k, 0) for k in live()) + encoding_total,
                  'target_bytes': target_bytes, 'pinned_snapshots': sum(bool(v.get('pinned')) for v in retained.values())}
        if apply:
            for folder in removed:
                shutil.rmtree(folder)
            for path in dead:
                path.unlink()
            for directory in removed_encodings:
                shutil.rmtree(directory)
        return result

    if apply:
        with locked(cache):
            return decide()
    return decide()


def audit(root=ROOT):
    from query_assets import all_catalog_rows, query
    rows, current = all_catalog_rows(root), query(root)
    parts = [item for row in rows for item in row['payload']]
    unique = {item['sha256']: item for item in parts}
    suffixes = {}
    for item in parts:
        ext = Path(item['path']).suffix
        suffixes[ext] = suffixes.get(ext, 0) + item['bytes']
    return {'read_only': True, 'registered_versions': len(rows), 'current_candidates': len(current),
            'logical_bytes': sum(x['bytes'] for x in parts),
            'unique_bytes': sum(x['bytes'] for x in unique.values()),
            'current_logical_bytes': sum(x['bytes'] for row in current for x in row['payload']),
            'bytes_by_extension': dict(sorted(suffixes.items(), key=lambda x: -x[1]))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['audit', 'plan', 'fetch', 'cache-status', 'cache-prune'])
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--cache', type=Path)
    parser.add_argument('--id', action='append')
    parser.add_argument('--category')
    parser.add_argument('--style')
    parser.add_argument('--pack')
    parser.add_argument('--system')
    parser.add_argument('--pair-group')
    parser.add_argument('--query')
    parser.add_argument('--include-legacy', action='store_true')
    samples = parser.add_mutually_exclusive_group()
    samples.add_argument('--runtime-only', action='store_true', help='跳过开发审看样张')
    samples.add_argument('--include-samples', action='store_true', help='批量下载时也包含开发审看样张')
    parser.add_argument('--source-root', type=Path)
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--pin', action='store_true')
    parser.add_argument('--max-bytes', type=int)
    parser.add_argument('--target-bytes', type=int, default=0)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    try:
        if args.command == 'audit':
            result = audit(args.root)
        elif args.command == 'cache-status':
            result = cache_status(args.cache)
        elif args.command == 'cache-prune':
            result = prune(args.cache, args.target_bytes, apply=args.apply)
        else:
            if args.command == 'fetch' and not (args.id or args.category or args.query or args.style or args.pack or args.system or args.pair_group):
                parser.error('fetch 需要精确素材、分类或查询条件；不会默认下载全库')
            rows = select(args.root, args.id, include_legacy=args.include_legacy,
                          category=args.category, text=args.query,
                          style=args.style, pack=args.pack, system=args.system,
                          pair_group=args.pair_group)
            runtime_only = args.runtime_only or (not args.id and not args.include_samples)
            result = plan(args.root, rows, args.cache, runtime_only=runtime_only) if args.command == 'plan' else fetch(
                args.root, rows, args.cache, offline=args.offline, source_root=args.source_root,
                pin=args.pin, max_bytes=args.max_bytes, runtime_only=runtime_only)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError) as error:
        print(json.dumps({'status': 'diagnostic', 'error': str(error)}, ensure_ascii=False))
        raise SystemExit(2)


if __name__ == '__main__':
    main()
