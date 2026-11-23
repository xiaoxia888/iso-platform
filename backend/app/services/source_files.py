"""Inspectable per-pipeline source groups, preserving original uploaded bytes."""
from pathlib import Path
import json
import re
import zipfile
from app.domain.models import InputError


def files_for_job(service, job):
    original = {r['name']: r for r in job.get('source_files', [])}
    directory = service.store.directory(job['id'])
    rows = []
    for item in job['inputs']:
        name = item['name']
        if Path(name).name != name or '/' in name or '\\' in name:
            continue
        suffix = Path(name).suffix.lower()
        candidates = [directory/'uploads'/name]
        if suffix != '.idf' and job['mode'] == 'paired' and job.get('bundle_dir'):
            candidates.insert(0, Path(job['bundle_dir'])/name)
        path = next((p for p in candidates if p.is_file()), None)
        if path is None:
            continue
        provenance = original.get(name, {})
        if provenance.get('sha256') != item['sha256']:
            provenance = {}
        rows.append(dict(item, source_path=provenance.get('path', name),
                         page=provenance.get('page'), matching=provenance.get('matching', ''), path=path))
    return rows


def listing(service, key):
    job = service.store.get(key)
    return {'pipeline': job['name'], 'items': [{k: v for k, v in row.items() if k != 'path'}
                                              for row in files_for_job(service, job)]}


def source_file(service, key, name):
    job = service.store.get(key)
    for item in files_for_job(service, job):
        if item['name'] == name:
            return item['path']
    raise InputError('源文件不存在或已被替换。')


def download_name(service, key, name):
    for item in files_for_job(service, service.store.get(key)):
        if item['name'] == name:
            return Path(item['source_path']).name
    raise InputError('源文件不存在或已被替换。')


def source_bundle(service, key):
    with service.store.lock:
        job = service.store.get(key)
        files = files_for_job(service, job)
        folder = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', job['name']).strip(' .')[:120] or 'pipeline'
        target = service.store.directory(key)/'source-bundle.zip'
        with zipfile.ZipFile(target, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            used = set()
            for item in files:
                name = Path(item['source_path']).name
                if name.casefold() in used:name = item['name']
                used.add(name.casefold())
                item['export_name'] = name
                archive.write(item['path'], folder+'/'+name)
            manifest = [{k: v for k, v in item.items() if k != 'path'} for item in files]
            archive.writestr(folder+'/文件对应关系.json', json.dumps(manifest, ensure_ascii=False, indent=2))
        return target
