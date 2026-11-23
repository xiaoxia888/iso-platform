"""Validate a complete library before applying portable catalogue mappings."""
import json

from pydantic import BaseModel, Field, ValidationError

from app.domain.geometry import stable_id
from app.domain.materials import MaterialInput, normalize
from app.domain.models import InputError


class NativeRecord(BaseModel):
    name: str = Field(min_length=1, max_length=1000)
    ref: str = Field(default='', max_length=300)
    catalogue: str = Field(default='', max_length=1000)
    xtext: str = Field(default='', max_length=10000)
    ytext: str = Field(default='', max_length=10000)
    ztext: str = Field(default='', max_length=10000)
    codes: list[str] = Field(default_factory=list, max_length=100000)
    material_id: str | None = None
    binding_source: str | None = None
    ignored: bool = False
    review_required: bool = False


class DimensionRecord(BaseModel):
    dn: int = Field(gt=0, le=10000)
    nps: str = Field(min_length=1, max_length=30)
    od_mm: float = Field(gt=0, le=20000, allow_inf_nan=False)


def read_library(data):
    if len(data) > 80*1024*1024:
        raise InputError('材质库文件超过 80 MB。')
    try:
        values = json.loads(data.decode('utf-8-sig'))
        if not isinstance(values, dict) or values.get('format') != 'pdms-iso-materials-v1':
            raise InputError('不是本平台导出的全局材质库。')
        materials, ids, names = [], set(), set()
        for row in values['materials']:
            key = row['id']
            payload = MaterialInput.model_validate({k: v for k, v in row.items() if k in MaterialInput.model_fields})
            name = normalize(payload.name).replace(' ', '')
            if not isinstance(key, str) or not key or key in ids or name in names:
                raise InputError('材质库包含重复或无效的材质标识／名称。')
            ids.add(key); names.add(name); materials.append((key, payload))
        native = [NativeRecord.model_validate(row).model_dump() for row in values.get('native', [])]
        native_keys = set()
        for row in native:
            key = (row['catalogue'], row['name'])
            if key in native_keys or (row['material_id'] and row['material_id'] not in ids):
                raise InputError('原生记录重复或引用了不存在的标准材质。')
            if row['binding_source'] not in {None, 'term', 'manual'} or any(not code or len(code) > 1000 for code in row['codes']):
                raise InputError('原生材质的关联来源或元件编码无效。')
            native_keys.add(key)
        dimensions = [DimensionRecord.model_validate(row) for row in values.get('dimensions', [])]
        if len({row.dn for row in dimensions}) != len(dimensions):
            raise InputError('口径规格存在重复的 DN。')
        return materials, native, dimensions
    except (ValueError, UnicodeError, KeyError, TypeError, AttributeError, ValidationError) as error:
        if isinstance(error, InputError):
            raise
        raise InputError('材质库数据不完整或字段格式无效，未导入任何记录。') from error


def import_library(service, data):
    materials, native, dimensions = read_library(data)
    mapping, created, restored = {}, 0, 0
    with service.store.lock:
        existing = {normalize(row['name']).replace(' ', ''): row for row in service.list()}
        for old_id, payload in materials:
            old = existing.get(normalize(payload.name).replace(' ', ''))
            if old:
                mapping[old_id] = old['id']
                # A fresh installation's untouched defaults should accept backed-up classifications.
                if old['revision'] == 1 and old.get('description') == '初始材质规则，可在材质库修改。':
                    service.save(payload.model_copy(update={'revision': old['revision']}), old['id'])
                    restored += 1
            else:
                row = service.save(payload.model_copy(update={'revision': None}))
                mapping[old_id] = row['id']; created += 1
        previous_manual = {row['id'] for row in service.store.entities('native-material') if row.get('binding_source') == 'manual'}
        for row in native:
            row['material_id'] = mapping.get(row.get('material_id'))
        report = service.merge_native(native, {'engine': '全局材质库迁移'}) if native else {'count': 0}
        for row in native:
            key = stable_id(row['catalogue'], row['name'])
            if key not in previous_manual:
                current = service.store.entity('native-material', key)
                current.update({k: row[k] for k in ('material_id', 'binding_source', 'ignored', 'review_required')})
                service.store.put_entity('native-material', key, current)
        for row in dimensions:
            old = service.store.entity('dimension', str(row.dn), {})
            if not old or old.get('source', '').startswith('通用管外径参考值'):
                service.save_dimension(row.dn, row.nps, row.od_mm, old.get('revision'))
        service.bump()
    return {'materials_added': created, 'defaults_restored': restored, 'native': report, 'version': service.version}
