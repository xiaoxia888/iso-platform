"""Platform-owned ISODRAFT options referenced by shared drawing profiles."""
from base64 import b64encode, b64decode
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re
import uuid

from app.domain.models import ConflictError, InputError
from app.engines.iso_options import isolated_options, read_option_file, valid_option_name
from app.services.storage import timestamp


KIND = 'pdms-template'


def source_options_path(store, project_id, digest):
    return store.root / 'pdms-source' / project_id / 'options' / (digest + '.met')


def is_synced_idf(job):
    origin = job.get('source_origin') or {}
    return origin.get('kind') == 'pdms' and origin.get('format') == 'idf'


def synchronized_settings(settings, job):
    origin = job['source_origin']
    return dict(settings, project=origin['project'], mdb=origin['mdb'], user=origin['user'],
                install=origin.get('engine_install') or settings['install'])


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


def template_content(record):
    return b64decode(record['data'])


def template_public(record, count=0):
    return {**{key: record[key] for key in ('id', 'name', 'size', 'created_at')},
            'profile_count': count}


def list_templates(store):
    references = Counter(row.get('pdms_template_id') for row in store.entities('drawing-profile'))
    records = sorted(store.entities(KIND), key=lambda row: row['name'].casefold())
    return [template_public(row, references[row['id']]) for row in records]


def upload_template(store, name, data):
    if not valid_option_name(name):
        raise InputError('请选择 ISODRAFT .met 或 .imp 选项文件。')
    isolated_options(data)
    with store.lock:
        if any(row['name'].casefold() == name.casefold() for row in store.entities(KIND)):
            raise ConflictError('已有同名模板，请为新文件使用另一个名称。')
        key = uuid.uuid4().hex
        record = {'id': key, 'name': name, 'size': len(data), 'created_at': timestamp(),
                  'data': b64encode(data).decode('ascii')}
        return template_public(store.put_entity(KIND, key, record))


def delete_template(store, key):
    with store.lock:
        template_record(store, key)
        if any(row.get('pdms_template_id') == key for row in store.entities('drawing-profile')):
            raise ConflictError('此模板已被出图配置引用，请先在配置中更换模板。')
        with store.connection() as database:
            database.execute('DELETE FROM entities WHERE kind=? AND id=?', (KIND, key))
    return {'deleted': True}
