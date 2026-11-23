"""Authoritative component tables with stable round-trip identities."""
from copy import deepcopy
import csv
import io
import math
from app.domain.models import InputError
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
        header=[v.strip().removeprefix('\ufeff') for v in next(reader)]
        if len(set(header))!=len(header):raise InputError('表头存在重复列。')
        missing={'管线号',NUMBER_COLUMNS[kind]}-set(header)
        if missing:raise InputError('缺少列：'+'、'.join(sorted(missing)))
        result=[]
        for line,values in enumerate(reader,2):
            if not any(v.strip() for v in values):continue
            if len(values)!=len(header):raise InputError(f'第 {line} 行列数与表头不一致。')
            cells=dict(zip(header,(v.strip() for v in values)))
            # The platform's CSV exporter protects literal spreadsheet prefixes.
            cells={k:v[1:] if v.startswith(("'=","'+","'-","'@")) else v for k,v in cells.items()}
            cells['管线号']=pipeline_key(cells['管线号'])
            number=cells[NUMBER_COLUMNS[kind]]
            if not cells['管线号'] or not number or len(number)>80 or any(ord(c)<32 for c in number):raise InputError(f'第 {line} 行管线号或编号无效。')
            result.append({'line':line,'cells':cells,'raw':cells})
            if len(result)>50000:raise InputError('每次最多导入 50,000 行。')
        if not result:raise InputError('表格没有数据行。')
        return result
    except (csv.Error,StopIteration,UnicodeError) as error:
        raise InputError('CSV／TSV 编码或结构无效。') from error


def reconcile_components(job,kind,items):
    candidates=[r for r in job.get('component_objects',[]) if r['object_type']==kind]
    used=set();numbers=set();rows=[]
    for item in items:
        cells=item['cells'];identity=cells.get('匹配标识') or cells.get('对象ID')
        point_text=cells.get('支架坐标') or cells.get('元件坐标')
        point=coordinate(point_text,'元件坐标') if point_text else None
        if identity:matches=[r for r in candidates if r['object_id']==identity]
        elif point:matches=[r for r in candidates if math.dist(r['xyz_mm'],point)<=.15]
        elif cells.get('UCI'):matches=[r for r in candidates if cells['UCI'] in {r.get('target_reference'),r['cells'].get('UCI')}]
        else:
            matches=[r for r in candidates if r['number']==cells[NUMBER_COLUMNS[kind]]]
            if not matches and len(candidates)==1:matches=candidates
        if len(matches)!=1:raise InputError(f'第 {item["line"]} 行无法唯一匹配元件，请保留平台导出的匹配标识或元件坐标。')
        row=deepcopy(matches[0]);number=cells[NUMBER_COLUMNS[kind]]
        if point and math.dist(point,row['xyz_mm'])>.15:raise InputError(f'第 {item["line"]} 行坐标与匹配元件不一致。')
        if row['object_id'] in used or number in numbers:raise InputError(f'第 {item["line"]} 行元件或编号重复。')
        used.add(row['object_id']);numbers.add(number)
        row.pop('manual_number',None)
        row.update(number=number,number_source='imported',enabled=True)
        row['cells'].update({k:v for k,v in cells.items() if k in COLUMNS[kind] and k not in {'页码','管线号','支架坐标'}})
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
            row['cells'].update({k:v for k,v in item['cells'].items() if k not in {'页码','管线号','支架坐标'}})
            row['enabled']=bool(job.get('component_selection',{}).get(row['object_type']))
            refresh_cells(row)
        result.append(row)
    return result
