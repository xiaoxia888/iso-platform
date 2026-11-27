"""Public weld table fields, independent from internal audit fields."""
import math
import re

from app.domain.geometry import point_key

MATERIAL_NUMBER_FIELDS = ('元件编号1', '元件编号2')
FIELDS = ['管线号', '页码', '焊点编号', '公称直径', '焊点外径', '英制', '壁厚系列1', '壁厚系列2',
          '材质1', '材质2', '焊点类型', '焊接类型', '管路等级', '焊接材料1', '焊接材料2', '描述1', '描述2',
          '数量1', '数量2', '单位1', '单位2', '元件编号1', '元件1坐标', '元件编号2', '元件2坐标', '焊点位置']


def coordinate_text(point):
    """Format display/export coordinates without rounding the underlying geometry."""
    if point is None or point == '':
        return ''
    values = re.split(r'[,，;；\s]+', point.strip()) if isinstance(point, str) else point
    try:
        values = [float(value) for value in values]
        if len(values) != 3 or not all(math.isfinite(value) for value in values):
            raise ValueError()
        return ','.join(f'{value:z.2f}' for value in values)
    except (TypeError, ValueError):
        return point if isinstance(point, str) else ''


def point_type(classification):
    return {'shop': 'S', 'field': 'F'}.get(classification, '')


def is_cross_line_supplement(row):
    return row.get('source') == 'boundary' and not (row.get('boundary_evidence') or {}).get('reused')


def confirmed_interface(job_id, record, *, weld_point=None):
    if record.get('status') != 'confirmed':
        return None
    port = record.get('port') or {}
    peer = record.get('peer') or {}
    local_part = record.get('component_id') or port.get('component_id')
    local_point = port.get('xyz_mm') or record.get('xyz_mm') or weld_point
    if not (job_id and local_part and local_point and peer.get('job_id') and peer.get('component_id') and peer.get('xyz_mm')):
        return None
    local = (job_id, local_part, point_key(local_point))
    remote = (peer['job_id'], peer['component_id'], point_key(peer['xyz_mm']))
    return tuple(sorted((local, remote)))


def counted_welds(jobs):
    """Keep the source rows intact and choose one report row per confirmed joint."""
    rows, representatives = [], {}
    for job in jobs:
        job_id = job['id']
        for weld in job['welds']:
            evidence = weld.get('boundary_evidence') or {}
            key = confirmed_interface(job_id, evidence, weld_point=weld['xyz_mm'])
            if key is not None:
                priority = (weld.get('number_source') not in {'manual', 'imported'},
                            weld.get('source') != 'explicit' and not evidence.get('reused'),
                            weld['pipeline'].casefold(), job_id, weld['weld_id'])
                index = len(rows)
                if key not in representatives or priority < representatives[key][0]:
                    representatives[key] = priority, index
            rows.append((job_id, weld, key))
    return [(job_id, weld) for index, (job_id, weld, key) in enumerate(rows)
            if key is None or representatives[key][1] == index]


def local_weld_materials(row):
    """Read old generated rows using local IDF sides, even before a reparse."""
    sides = row.get('sides', [])
    copied = [index for index, side in enumerate(sides, 1) if side.get('job_id') and side.get('pipeline')]
    if not copied:
        return row
    local = [side for index, side in enumerate(sides, 1) if index not in copied]
    details = dict(row.get('details', {}))
    imported = row.get('imported_cells') or {}
    for index in copied:
        details.pop(f'元件编号{index}', None)
        for label in ('壁厚系列', '材质', '焊接材料', '描述', '数量', '单位', '元件'):
            field = f'元件{index}坐标' if label == '元件' else f'{label}{index}'
            if imported.get(field, '') == '':
                details.pop(field, None)
    details['管路等级'] = imported.get('管路等级') or '+'.join(dict.fromkeys(s['spec'] for s in local if s.get('spec')))
    return dict(row, sides=local, details=details)


def table_cells(row):
    row = local_weld_materials(row)
    result = {name: row.get('details', {}).get(name, '') for name in FIELDS}
    for name in ('元件1坐标', '元件2坐标'):
        result[name] = coordinate_text(result[name])
    result.update({'管线号': row['pipeline'], '页码': (row.get('location') or {}).get('page', ''),
                   '焊点编号': row['number'], '焊点类型': point_type(row['classification']),
                   '焊接类型': row['kind'], '焊点位置': coordinate_text(row['xyz_mm'])})
    return result
