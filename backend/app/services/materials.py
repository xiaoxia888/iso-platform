"""Global canonical materials, native catalogue links and dimension references."""
import uuid

from app.domain.materials import MaterialInput, MaterialResolver, normalize
from app.domain.models import ConflictError, InputError
from app.services.storage import timestamp


SEEDS = [
    ('20', 'CS', ['20#'], []), ('16Mn', 'CS', [], []), ('A105', 'CS', ['A 105', 'ASTM A105'], []),
    ('A105N', 'CS', ['A 105 N'], []), ('A106 Gr.B', 'CS', ['A106 GR B', 'ASTM A106 GR.B', 'A106B'], []),
    ('A53 Gr.A', 'CS', ['ASTM A53 GR.A', 'A53 GR A'], []), ('A53 Gr.B', 'CS', ['ASTM A53 GR.B', 'A53 GR B'], []),
    ('API5L Gr.B', 'CS', ['API5L GR.B', 'API 5L GR B'], []),
    ('304', 'SS', ['SUS304', 'SS304'], []), ('304L', 'SS', ['SUS304L', 'SS304L'], []),
    ('316', 'SS', ['SUS316', 'SS316'], []), ('316L', 'SS', ['SUS316L', 'SS316L'], []),
    ('CS', 'CS', ['CARBON STEEL'], []), ('SS', 'SS', ['STAINLESS STEEL'], []),
]
SIZES = [(6,'1/8',10.3),(8,'1/4',13.7),(10,'3/8',17.1),(15,'1/2',21.3),(20,'3/4',26.7),(25,'1',33.4),
         (32,'1 1/4',42.2),(40,'1 1/2',48.3),(50,'2',60.3),(65,'2 1/2',73),(80,'3',88.9),(100,'4',114.3),
         (125,'5',141.3),(150,'6',168.3),(200,'8',219.1),(250,'10',273),(300,'12',323.8),(350,'14',355.6),
         (400,'16',406.4),(450,'18',457),(500,'20',508),(600,'24',610),(900,'36',914)]


class Materials:
    def __init__(self, store):
        self.store, self.cached = store, None
        if store.read_only:
            return
        if not store.entity('meta', 'materials-seed-v1', {}).get('done'):
            for name, group, aliases, patterns in SEEDS:
                if not any(normalize(row['name']) == normalize(name) for row in self.list()):
                    self.save(MaterialInput(name=name, group=group, aliases=aliases, patterns=patterns, description='初始材质规则，可在材质库修改。'))
            for dn, nps, od in SIZES:
                store.put_entity('dimension', str(dn), {'dn': dn, 'nps': nps, 'od_mm': od, 'source': '通用管外径参考值；请按采用的规格校核', 'revision': 1})
            store.put_entity('meta', 'materials-seed-v1', {'done': True})
        if store.entity('meta', 'material-match-protocol', {}).get('version') != 2:
            store.put_entity('meta', 'material-match-protocol', {'version':2})
            self.bump()

    @property
    def version(self):
        return self.store.entity('meta', 'materials-version', {'revision': 0})['revision']

    def bump(self):
        value = self.version+1
        self.store.put_entity('meta', 'materials-version', {'revision': value})
        self.cached = None
        return value

    def list(self):
        return sorted(self.store.entities('material'), key=lambda row: normalize(row['name']))

    def save(self, payload, key=None):
        with self.store.lock:
            old = self.store.entity('material', key) if key else {}
            if old and payload.revision != old['revision']:
                raise ConflictError('材质已变化，请刷新后再保存。')
            if any(row['id'] != key and normalize(row['name']).replace(' ', '') == normalize(payload.name).replace(' ', '') for row in self.list()):
                raise InputError('该标准材质已存在，请在原记录上维护别名。')
            row = payload.model_dump(exclude={'revision'})
            row.update(id=key or uuid.uuid4().hex, revision=old.get('revision', 0)+1, updated_at=timestamp())
            self.store.put_entity('material', row['id'], row)
            self.relink_native()
            self.bump()
            return row

    def relink_native(self):
        resolver = MaterialResolver(self.list())
        for row in self.store.entities('native-material'):
            if row.get('binding_source')=='manual' or row.get('ignored'):continue
            result=resolver.resolve(row.get('xtext',''))
            material_id=result.get('material_id')
            if material_id != row.get('material_id'):
                row.update(material_id=material_id,binding_source='term' if material_id else None)
                self.store.put_entity('native-material',row['id'],row)

    def resolver(self):
        version = self.version
        if self.cached is None or self.cached.version != version:
            self.cached = MaterialResolver(self.list(), self.store.entities('native-material'), version)
        return self.cached

    def native_list(self, search='', unmapped=False, page=1, limit=10, scope='all', state='all'):
        from app.services.native_materials import native_page
        return native_page(self, search, unmapped, page, limit, scope, state)

    def bind(self, ids, material_id=None, ignored=False):
        if not ids or len(ids) > 500:
            raise InputError('每次请选择 1～500 条原生记录。')
        with self.store.lock:
            if material_id:
                self.store.entity('material', material_id)
            rows = [self.store.entity('native-material', key) for key in ids]
            for row in rows:
                row.update(material_id=material_id, ignored=ignored, binding_source='manual', review_required=False, updated_at=timestamp())
                self.store.put_entity('native-material', row['id'], row)
            self.bump()
        return {'updated': len(rows), 'version': self.version}

    def merge_native(self, records, source):
        if not records:
            raise InputError('PDMS 未导出材质记录，未更新材质库。')
        from app.domain.geometry import stable_id
        with self.store.lock:
            resolver = MaterialResolver(self.list())
            added = updated = 0
            for record in records:
                key = stable_id(record.get('catalogue', ''), record['name'])
                old = self.store.entity('native-material', key, {})
                row = dict(record, id=key, source=source, updated_at=timestamp())
                row.update(material_id=old.get('material_id'), binding_source=old.get('binding_source'), ignored=old.get('ignored', False))
                changed = bool(old) and any(normalize(old.get(k)) != normalize(record.get(k)) for k in ('xtext','ytext','ztext'))
                row['review_required'] = old.get('review_required', False) or (changed and old.get('binding_source') == 'manual' and not old.get('ignored'))
                if old.get('binding_source') != 'manual':
                    resolution = resolver.resolve(record.get('xtext', ''))
                    row.update(material_id=resolution.get('material_id'), binding_source='term' if resolution.get('material_id') else None)
                self.store.put_entity('native-material', key, row)
                added += not bool(old)
                updated += bool(old)
            version = self.bump()
            report = {'count': len(records), 'added': added, 'updated': updated, 'source': source, 'version': version, 'completed_at': timestamp()}
            self.store.put_entity('meta', 'last-catalogue-sync', report)
            return report

    def dimensions(self):
        return sorted(self.store.entities('dimension'), key=lambda row: row['dn'])

    def save_dimension(self, dn, nps, od_mm, revision=None):
        if not 0 < dn <= 10000 or not 0 < od_mm <= 20000 or not nps.strip() or len(nps) > 30:
            raise InputError('请填写有效的公称直径、英制和外径。')
        with self.store.lock:
            old = self.store.entity('dimension', str(dn), {})
            if old and revision != old['revision']:
                raise ConflictError('口径规格已变化，请刷新后再保存。')
            row = {'dn': dn, 'nps': nps.strip(), 'od_mm': od_mm, 'source': '全局口径规格表', 'revision': old.get('revision', 0)+1}
            self.store.put_entity('dimension', str(dn), row)
            self.bump()
            return row

    def pipe_issues(self, model):
        issues = []
        checked = set()
        for component in model.components:
            if component.kind != 'pipe' or component.material in checked:
                continue
            checked.add(component.material)
            item = model.materials.get(component.material, {})
            result = self.resolver().resolve(item.get('description',''), item.get('code',''), item.get('native_ref',''))
            if result['status'] != 'matched':
                label = {'unknown': '未识别材质', 'ambiguous': '匹配到多个材质', 'unclassified': '材质尚未维护 CS／SS',
                         'disabled': '关联的标准材质已停用', 'review': 'PDMS 原生描述发生变化，请复核关联'}[result['status']]
                issues.append({'code': item.get('code',''), 'description': item.get('description',''), 'reason': label, **result})
        return issues
