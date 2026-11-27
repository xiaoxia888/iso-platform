"""Read, validate and reconcile weld CSV files without trusting row order."""
from copy import deepcopy
from collections import Counter
import csv
import hashlib
import io
import math
import re
import uuid

from app.domain.geometry import point_key, segment_distance, stable_id
from app.domain.models import ConflictError, InputError
from app.domain.rules import WELD_KINDS, WeldRules
from app.domain.weld_table import FIELDS, MATERIAL_NUMBER_FIELDS, coordinate_text, point_type
from app.parsers.text import decode_text
from app.services.end_welds import build_end_plans
from app.services.storage import timestamp
from app.services.welds import build_welds

NUMERIC = {'公称直径','数量1','数量2'}
COORDINATES = {'元件1坐标','元件2坐标','焊点位置'}
REQUIRED = {'管线号','焊点编号','焊接类型','焊点位置'}
KINDS = set(WELD_KINDS)
CLASSIFICATIONS = {
    **dict.fromkeys(('S', 'SC', 'SD', '预制', 'SHOP'), 'shop'),
    **dict.fromkeys(('F', 'FC', 'FD', '安装', 'FIELD'), 'field'),
    **dict.fromkeys(('', '未分类', 'UNKNOWN'), 'unknown'),
}


def pipeline_key(value):
    return value.strip().lstrip('/').replace('!','/')


def coordinate(value, label='焊点位置'):
    pieces=re.split(r'[,，;；\s]+',value.strip())
    try:
        result=tuple(map(float,pieces))
        if len(result)!=3 or not all(math.isfinite(v) and abs(v)<1e12 for v in result):raise ValueError()
        return result
    except ValueError as error:
        raise InputError(f'{label}需要三个有限数值，例如 100,200,300。') from error


def parse_csv(data):
    try:
        return _parse_csv(data)
    except (csv.Error, UnicodeError) as error:
        raise InputError('焊口表编码或 CSV 结构无效，请检查引号和字段长度。') from error


def _parse_csv(data):
    if not data or len(data)>25*1024*1024:
        raise InputError('焊口表为空或超过 25 MB。')
    text=decode_text(data)
    if not text.strip():raise InputError('焊口表没有内容。')
    delimiter='\t' if '\t' in text.splitlines()[0] and ',' not in text.splitlines()[0] else ','
    reader=csv.reader(io.StringIO(text),delimiter=delimiter,strict=True)
    try:raw_header=next(reader)
    except StopIteration:raise InputError('焊口表缺少表头。')
    duplicates=Counter()
    header=[]
    for name in raw_header:
        name=name.strip().removeprefix('\ufeff')
        name={'焊口编号':'焊点编号','焊口号':'焊点编号','焊点坐标':'焊点位置','寸径':'英制'}.get(name,name)
        if name in {'数量','单位','元件编号'}:
            duplicates[name]+=1;name+=str(duplicates[name])
        header.append(name)
    missing=REQUIRED-set(header)
    if missing:raise InputError('焊口表缺少列：'+'、'.join(sorted(missing)))
    if len(set(header))!=len(header):raise InputError('表头存在无法区分的重复列。')
    rows=[];seen_numbers=set();seen_points=set();extra=False
    for line,values in enumerate(reader,2):
        if not any(v.strip() for v in values):continue
        if len(rows)>=50000:raise InputError('每次最多导入 50,000 条焊口。')
        if len(values)!=len(header):
            if len(header)==32 and len(values)==33:
                extra=True
            else:raise InputError(f'第 {line} 行有 {len(values)} 列，表头为 {len(header)} 列。请检查逗号和引号。')
        raw=dict(zip(header,[v.strip() for v in values]))
        if len(values)>len(header):raw['未命名附加列']=values[-1].strip()
        cells={name:raw.get(name,'') for name in FIELDS}
        cells['管线号']=pipeline_key(cells['管线号'])
        cells['焊接类型']=cells['焊接类型'].lower()
        try:
            if not cells['管线号'] or not cells['焊点编号']:raise InputError('管线号、焊点编号不能为空。')
            if len(cells['焊点编号'])>80 or any(ord(c)<32 for c in cells['焊点编号']):raise InputError('焊点编号过长或含控制字符。')
            if cells['焊接类型'] not in KINDS:raise InputError('焊接类型应为 bw、sw、scw、olet、seton、so、boss、pad 或 tap。')
            xyz=coordinate(cells['焊点位置'])
            cells['焊点位置']=coordinate_text(xyz)
            for name in COORDINATES-{'焊点位置'}:
                if cells[name]:cells[name]=coordinate_text(coordinate(cells[name],name))
            for name in NUMERIC:
                if cells[name]:
                    value=float(cells[name])
                    if not math.isfinite(value) or value<0:raise InputError(f'{name}需要非负有限数值。')
                    cells[name]=value
            for prefix in ('材质','壁厚系列'):
                a,b=cells[prefix+'1'],cells[prefix+'2']
                if not a and isinstance(b,str) and b.count('+')==1:
                    cells[prefix+'1'],cells[prefix+'2']=[v.strip() for v in b.split('+')]
                elif isinstance(a,str) and a.count('+')==1 and not b:
                    cells[prefix+'1'],cells[prefix+'2']=[v.strip() for v in a.split('+')]
            classification=CLASSIFICATIONS.get(cells['焊点类型'].upper())
            if classification is None:raise InputError('焊点类型请填 S（预制）或 F（安装），未分类时留空。')
            cells['焊点类型']=point_type(classification)
            number_key=(cells['管线号'],cells['焊接类型'],cells['焊点编号'])
            point_identity=(cells['管线号'],point_key(xyz,1),cells['焊接类型'])
            if number_key in seen_numbers:raise InputError('同一管线、同一类型的焊点编号重复。')
            if point_identity in seen_points:raise InputError('同一管线、坐标和焊接类型重复，无法唯一匹配。')
            seen_numbers.add(number_key);seen_points.add(point_identity)
            rows.append({'line':line,'cells':cells,'xyz_mm':list(xyz),'classification':classification,'raw':raw})
        except (InputError,ValueError) as error:
            raise InputError(f'焊口表第 {line} 行：{error}') from error
    if not rows:raise InputError('焊口表没有数据行。')
    return {'rows':rows,'pipelines':dict(Counter(row['cells']['管线号'] for row in rows)),
            'count':len(rows),'warnings':['旧表末尾的无表头列作为原始信息保留，不用于自动分配项目。'] if extra else [],
            'sha256':hashlib.sha256(data).hexdigest()}


def threaded_connections_for_import(model, imported):
    """Resolve contacts and continuation ports listed in the imported table."""
    boundaries = []
    if model.boundaries:
        declared = [
            {'kind': 'scw', 'source': 'imported', 'number_source': 'imported',
             'number': item['cells']['焊点编号'], 'xyz_mm': item['xyz_mm']}
            for item in imported if item['cells']['焊接类型'] == 'scw'
        ]
        # The planner resolves the physical port even when the continuation
        # reference sits on a drawing-only weld record.
        job = {'id': model.name, 'rules': {'end_weld_mode': 'platform', 'threaded_weld_mode': 'explicit'}}
        plan = build_end_plans([(job, model, declared)])[job['id']]
        boundaries = plan['additions']
    rows, _ = build_welds(model, WeldRules(threaded_weld_mode='ports'), split_plan=[], number=False, boundaries=boundaries)
    return [row for row in rows if row['kind'] == 'scw']


def reconcile(model, generated, imported, previous=(), *, authoritative=False):
    selected=[row for row in imported if pipeline_key(row['cells']['管线号'])==pipeline_key(model.name)]
    if not selected:raise InputError('导入表没有当前管线的数据。')
    rows=[];errors=[];used=set();created=0
    old = {row['weld_id']: row for row in previous}
    threaded_connections = None
    for item in selected:
        cells=item['cells'];xyz=item['xyz_mm'];kind=cells['焊接类型']
        choices=[row for row in generated if row['kind']==kind and math.dist(row['xyz_mm'],xyz)<=.15]
        if kind == 'scw' and not choices:
            # An imported weld is explicit evidence even when the profile omits
            # automatic threaded welds. Its type and coordinates still need a model match.
            if threaded_connections is None:
                threaded_connections = threaded_connections_for_import(model, selected)
            choices = [row for row in threaded_connections if math.dist(row['xyz_mm'], xyz) <= .15]
        if len(choices)>1:
            errors.append(f'第 {item["line"]} 行 {cells["焊点编号"]} 对应多个模型焊口。');continue
        if choices:
            row=deepcopy(choices[0])
            if row['weld_id'] in used:
                errors.append(f'第 {item["line"]} 行重复匹配同一个模型焊口。');continue
            used.add(row['weld_id'])
        else:
            owners=[part for part in model.components if part.kind=='pipe' and len(part.ports)==2 and
                    segment_distance(xyz,*part.ports)[0]<=.15 and 0<segment_distance(xyz,*part.ports)[1]<1]
            if kind!='bw' or not owners:
                errors.append(f'第 {item["line"]} 行 {cells["焊点编号"]} 在模型中没有相符的连接或管内切点。');continue
            part=owners[0];created+=1
            row={'weld_id':stable_id(model.name,point_key(xyz,1),kind),'pipeline':model.name,'xyz_mm':xyz,'kind':kind,'source':'imported',
                 'component_ids':[part.id],'component_refs':[part.reference] if part.reference else [],'bore_raw':part.bore,
                 'bore_unit':model.bore_unit,'source_line':part.line,'review_notes':[],'location':None,'location_status':'unresolved',
                 'location_candidates':[],'sequence':len(rows)+1,'classification_source':'imported'}
        classification=row.get('classification') if row.get('classification_source') in {'manual','external','algorithm'} else item['classification']
        class_source=row.get('classification_source') if row.get('classification_source') in {'manual','external','algorithm'} else 'imported'
        row.update(number=cells['焊点编号'],classification=classification,classification_source=class_source,
                   imported_cells=deepcopy(cells),imported_line=item['line'],number_source='imported')
        prior = old.get(row['weld_id'], {})
        if prior.get('classification_source') in {'manual', 'external','algorithm'}:
            row.update(classification=prior['classification'], classification_source=prior['classification_source'])
            for key in ('prefabrication_rule','prefabrication_segment','prefabrication_trace','prefabrication_owners'):
                if key in prior:row[key]=prior[key]
        if prior.get('number_source') == 'manual':
            row.update(number=prior['manual_number'], manual_number=prior['manual_number'], number_source='manual')
        if prior.get('location_status') == 'manual':
            row.update(location=prior['location'], location_status='manual')
        rows.append(row)
    missing_splits=[row for row in generated if row['source']=='split' and row['weld_id'] not in used]
    if missing_splits and not authoritative:errors.append(f'当前项目分段规则要求的 {len(missing_splits)} 个分段焊口不在导入表中，请补齐或调整项目规则。')
    model_only = [{'number': row['number'], 'kind': row['kind'], 'xyz_mm': row['xyz_mm']}
                  for row in generated if row['weld_id'] not in used]
    return {'rows':rows,'errors':errors,'matched':len(rows)-created,'inserted':created,'model_only':len(model_only),
            'model_only_welds': model_only,
            'count':len(selected)}


def overlay_imported_fields(welds):
    for row in welds:
        if not row.get('imported_cells'):continue
        for key,value in row['imported_cells'].items():
            if key in FIELDS and value!='' and key not in {'页码','管线号','焊点编号','焊接类型','焊点类型','焊点位置', *MATERIAL_NUMBER_FIELDS}:
                row['details'][key]=value


class WeldImports:
    def __init__(self,store):self.store=store

    def stage(self,project_id,filename,data):
        if not filename.lower().endswith(('.csv','.tsv')):raise InputError('当前支持 CSV／TSV 焊口表。')
        if self.store.entity('project',project_id).get('deleted_at'):raise InputError('项目已删除，请恢复后再导入焊口表。')
        parsed=parse_csv(data);key=uuid.uuid4().hex
        directory=self.store.root/'weld-imports'/key;directory.mkdir(parents=True)
        (directory/'source.csv').write_bytes(data)
        record=dict(parsed,id=key,project_id=project_id,filename=filename,created_at=timestamp())
        record['base_version']=self.store.entity('meta','import-version:'+project_id,{'revision':0})['revision']
        self.store.put_entity('weld-import',key,record)
        return record

    def commit(self,key,project_id):
        with self.store.lock:
            if self.store.entity('project',project_id).get('deleted_at'):raise InputError('项目已删除，请恢复后再导入焊口表。')
            record=self.store.entity('weld-import',key)
            if record['project_id']!=project_id:raise InputError('导入预览不属于当前项目。')
            version=self.store.entity('meta','import-version:'+project_id,{'revision':0})
            if version.get('import_id')==key:return record
            if record['base_version']!=version['revision']:raise ConflictError('项目焊口表已更新，请重新预览后导入。')
            for pipeline in record['pipelines']:
                entity_id=stable_id(project_id,pipeline)
                self.store.put_entity('project-weld-table',entity_id,{'project_id':project_id,'pipeline':pipeline,'import_id':key,
                                      'rows':[row for row in record['rows'] if row['cells']['管线号']==pipeline]})
            self.store.put_entity('meta','import-version:'+project_id,{'revision':version['revision']+1,'import_id':key})
            return record

    def for_pipeline(self,project_id,pipeline):
        return self.store.entity('project-weld-table',stable_id(project_id,pipeline_key(pipeline)),{})
