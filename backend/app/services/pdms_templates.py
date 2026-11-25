"""Platform-owned ISODRAFT options referenced by shared drawing profiles."""
from base64 import b64encode, b64decode
from collections import Counter
import uuid

from app.domain.models import ConflictError, InputError
from app.engines.iso_options import isolated_options, valid_option_name
from app.services.storage import timestamp


KIND = 'pdms-template'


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
