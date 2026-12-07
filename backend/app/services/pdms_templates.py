"""Platform-owned ISODRAFT options referenced by shared drawing profiles."""
from base64 import b64decode
from collections import Counter
from hashlib import sha256
import json
import logging
from pathlib import Path
import re
import uuid

from app.domain.models import ConflictError, InputError
from app.engines.iso_options import isolated_options, read_option_file, valid_option_name
from app.services.storage import timestamp


KIND = 'pdms-template'
logger = logging.getLogger(__name__)


def source_options_path(store, project_id, digest):
    return store.root / 'pdms-source' / project_id / 'options' / (digest + '.met')


def is_synced_idf(job):
    origin = job.get('source_origin') or {}
    return origin.get('kind') == 'pdms' and origin.get('format') == 'idf'


def drawing_credentials(service, job, *, project=None):
    origin = job.get('source_origin') or {}
    if origin.get('kind') == 'pdms':
        settings, password = service.settings.credentials(origin)
        settings['install'] = settings['install'] or origin.get('engine_install', '')
        return settings, password
    project = project if project is not None else service.projects.get(job['project_id'], include_deleted=True)
    return service.settings.credentials(project.get('pdms_source'))


def synchronized_options(store, job):
    origin = job['source_origin']
    digest = origin.get('options_sha256', '')
    if re.fullmatch(r'[0-9a-f]{64}', digest):
        snapshot = source_options_path(store, job['project_id'], digest)
        original = Path(origin.get('options_file') or '')
        candidates = (snapshot, original) if original.is_absolute() else (snapshot,)
        for path in candidates:
            if path.is_file():
                data = read_option_file(path)
                if sha256(data).hexdigest() == digest:
                    return data
    raise InputError('找不到与本次同步一致的 PDMS 出图配置，请重新同步管线。')


def template_record(store, key):
    record = store.entity(KIND, key, {})
    if not record:
        raise InputError('找不到平台出图模板，请重新选择。')
    return record


def _template_path(root, record):
    if not re.fullmatch(r'[0-9a-f]{32}', record['id']) or not valid_option_name(record['name']):
        raise InputError('平台出图模板记录无效。')
    suffix = Path(record['name']).suffix.casefold()
    return root / 'pdms-templates' / (record['id'] + suffix)


def template_content(root, record):
    path = _template_path(root, record)
    if 'data' in record and not path.is_file():
        return b64decode(record['data'])
    try:
        return read_option_file(path)
    except InputError as error:
        raise InputError(f'无法读取平台出图模板「{record["name"]}」，请重新上传同名文件。') from error


def read_template(store, key):
    with store.lock:
        record = template_record(store, key)
        return record['name'], template_content(store.root, record)


def _replace_file(path, data):
    staged = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(data)
        staged.replace(path)
    except OSError as error:
        raise InputError('无法保存平台出图模板，请检查工作区的写入权限。') from error
    finally:
        staged.unlink(missing_ok=True)


def _records(database):
    return [json.loads(row['payload']) for row in database.execute(
        'SELECT payload FROM entities WHERE kind=?', (KIND,))]


def migrate_template_files(store):
    with store.lock, store.connection() as database:
        database.execute('BEGIN IMMEDIATE')
        for record in _records(database):
            if 'data' not in record:
                continue
            path = _template_path(store.root, record)
            if not path.is_file():
                _replace_file(path, b64decode(record['data']))
            del record['data']
            record.pop('size', None)
            store.write_entity(database, KIND, record['id'], record)


def _profile_references(store):
    return Counter(row.get('pdms_template_id') for row in store.entities('drawing-profile'))


def template_public(root, record, count):
    try:
        size = _template_path(root, record).stat().st_size
    except OSError:
        size = record.get('size', 0)
    return {**{key: record[key] for key in ('id', 'name', 'created_at')},
            'size': size, 'profile_count': count}


def list_templates(store):
    with store.lock:
        references = _profile_references(store)
        records = sorted(store.entities(KIND), key=lambda row: row['name'].casefold())
        return [template_public(store.root, row, references[row['id']]) for row in records]


def upload_template(store, name, data):
    if not valid_option_name(name):
        raise InputError('请选择 ISODRAFT .met 或 .imp 选项文件。')
    isolated_options(data)
    with store.lock:
        with store.connection() as database:
            database.execute('BEGIN IMMEDIATE')
            existing = next((row for row in _records(database) if row['name'].casefold() == name.casefold()), None)
            record = existing or {'id': uuid.uuid4().hex, 'name': name, 'created_at': timestamp()}
            key = record['id']
            if existing is None:
                store.write_entity(database, KIND, key, record)
            _replace_file(_template_path(store.root, record), data)
        return {**template_public(store.root, record, _profile_references(store)[key]),
                'replaced': existing is not None}


def delete_template(store, key):
    with store.lock:
        with store.connection() as database:
            database.execute('BEGIN IMMEDIATE')
            record = template_record(store, key)
            if _profile_references(store)[key]:
                raise ConflictError('此模板已被出图配置引用，请先在配置中更换模板。')
            database.execute('DELETE FROM entities WHERE kind=? AND id=?', (KIND, key))
        try:
            _template_path(store.root, record).unlink(missing_ok=True)
        except OSError:
            logger.warning('Unable to remove deleted PDMS template file %s', key, exc_info=True)
    return {'deleted': True}
