"""Authoritative component tables with stable round-trip identities."""
from copy import deepcopy
import csv
import io
import math
from app.domain.models import InputError
from app.domain.geometry import stable_id
from app.parsers.text import decode_text
from app.services.weld_imports import coordinate,pipeline_key
from .tables import COLUMNS,NUMBER_COLUMNS,refresh_cells


def parse_table(data,kind):
    if not data or len(data)>25*1024*1024:raise InputError('表格为空或超过 25 MB。')
    text=decode_text(data)
    if not text.strip():raise InputError('表格没有内容。')
    delimiter='\t' if '\t' in text.splitlines()[0] and ',' not in text.splitlines()[0] else ','
    try:
        reader=csv.reader(io.StringIO(text),delimiter=delimiter,strict=True)
        aliases = {'编号': NUMBER_COLUMNS[kind], '阀门编号': '阀门号', '法兰号': '法兰编号', '支架号': '支架编号'}
        header = [aliases.get(name, name) for name in (v.strip().removeprefix('\ufeff') for v in next(reader))]
        if len(set(header))!=len(header):raise InputError('表头存在重复列。')
        missing={'管线号',NUMBER_COLUMNS[kind]}-set(header)
        if missing:raise InputError('缺少列：'+'、'.join(sorted(missing)))
        result=[]
        for line,values in enumerate(reader,2):
            if not any(v.strip() for v in values):continue
            if len(values)>len(header):raise InputError(f'第 {line} 行列数与表头不一致。')
            cells=dict(zip(header,(v.strip() for v in values)))
            # The platform's CSV exporter protects literal spreadsheet prefixes.
            cells={k:v[1:] if v.startswith(("'=","'+","'-","'@")) else v for k,v in cells.items()}
            cells['管线号']=pipeline_key(cells.get('管线号', ''))
            number=cells.get(NUMBER_COLUMNS[kind], '')
            if not cells['管线号'] or not number or len(number)>80 or any(ord(c)<32 for c in number):raise InputError(f'第 {line} 行管线号或编号无效。')
            result.append({'line':line,'cells':cells,'raw':cells})
            if len(result)>50000:raise InputError('每次最多导入 50,000 行。')
        if not result:raise InputError('表格没有数据行。')
        return result
    except (csv.Error,StopIteration,UnicodeError) as error:
        raise InputError('CSV／TSV 编码或结构无效。') from error


def imported_object(job, kind, number, unit_no):
    cells = dict.fromkeys(COLUMNS[kind], '')
    cells.update(单元号=unit_no, 管线号=job['name'])
    return {'object_id': stable_id(job['name'], 'imported-object', kind, number), 'object_type': kind,
            'kind': '', 'xyz_mm': None, 'source_line': 0, 'target_component_id': '', 'target_reference': '',
            'component_ids': [], 'members': [], 'location': None, 'location_status': 'unresolved',
            'location_candidates': [], 'review_notes': [], 'cells': cells}


def reconcile_components(job, kind, items, candidates, *, unit_no=''):
    candidates = {row['object_id']: row for row in candidates if row['object_type'] == kind}
    current = [row for row in job.get('component_objects', []) if row['object_type'] == kind]
    pending = {row['object_id']: row for row in current if row['xyz_mm'] is None}
    by_id = candidates | pending
    used=set();numbers=set();rows=[]
    for item in items:
        cells=item['cells'];identity=cells.get('匹配标识') or cells.get('对象ID')
        point_text=cells.get('支架坐标') or cells.get('元件坐标')
        point=coordinate(point_text,'元件坐标') if point_text else None
        number = cells[NUMBER_COLUMNS[kind]]
        if identity:
            matches = [by_id[identity]] if identity in by_id else []
        elif point:
            matches = [row for row in candidates.values() if math.dist(row['xyz_mm'], point) <= .15]
        elif cells.get('UCI'):
            matches = [row for row in by_id.values()
                       if cells['UCI'] in {row.get('target_reference'), row['cells'].get('UCI')}]
        else:
            matches = [by_id[row['object_id']] for row in current if row['number'] == number and row['object_id'] in by_id]
        if (identity or point) and len(matches) != 1:
            raise InputError(f'第 {item["line"]} 行提供的匹配标识或坐标无法唯一对应元件。')
        row = deepcopy(matches[0]) if len(matches) == 1 else imported_object(job, kind, number, unit_no)
        if point and (row['xyz_mm'] is None or math.dist(point,row['xyz_mm'])>.15):
            raise InputError(f'第 {item["line"]} 行坐标与匹配元件不一致。')
        if row['object_id'] in used or number in numbers:raise InputError(f'第 {item["line"]} 行元件或编号重复。')
        used.add(row['object_id']);numbers.add(number)
        row.pop('manual_number',None)
        row.update(number=number,number_source='imported',enabled=True,sequence=len(rows)+1)
        row['cells'].update({k:v for k,v in cells.items()
                             if v != '' and k in COLUMNS[kind] and k not in {'页码','管线号','支架坐标'}})
        refresh_cells(row);rows.append(row)
    return rows


def apply_overrides(job,rows):
    overrides=job.get('component_table_overrides',{})
    index={kind:{r['object_id']:r for r in value['rows']} for kind,value in overrides.items()}
    previous={r['object_id']:r for r in job.get('component_objects',[])}
    result=[]
    for row in rows:
        override=overrides.get(row['object_type'])
        if override is not None:
            item=index[row['object_type']].get(row['object_id'])
            if item is None:continue
            old=previous.get(row['object_id'],{})
            manual=old.get('number_source')=='manual' and old.get('manual_number')
            row.update(number=old['manual_number'] if manual else item['number'],number_source='manual' if manual else 'imported')
            if manual:row['manual_number']=old['manual_number']
            row['cells'].update({k:v for k,v in item['cells'].items() if v != '' and k not in {'页码','管线号','支架坐标'}})
            row['enabled']=bool(job.get('component_selection',{}).get(row['object_type']))
            row['sequence'] = item['sequence']
            refresh_cells(row)
        result.append(row)
    for kind, items in index.items():
        for item in items.values():
            if item['xyz_mm'] is not None:
                continue
            row = deepcopy(item)
            old = previous.get(item['object_id'], {})
            if old.get('number_source') == 'manual':
                row.update(number=old['manual_number'], manual_number=old['manual_number'], number_source='manual')
            if old.get('location_status') == 'manual':
                row.update(location=deepcopy(old['location']), location_status='manual')
            else:
                row.update(location=None, location_status='unresolved', location_candidates=[])
            row['enabled'] = bool(job.get('component_selection', {}).get(kind))
            result.append(refresh_cells(row))
    return result
