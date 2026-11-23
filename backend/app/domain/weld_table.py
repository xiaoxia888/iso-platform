"""The agreed public 24-column weld table, independent from internal audit fields."""
import math
import re

FIELDS = ['管线号', '页码', '焊点编号', '公称直径', '焊点外径', '英制', '壁厚系列1', '壁厚系列2',
          '材质1', '材质2', '焊点类型', '焊接类型', '管路等级', '焊接材料1', '焊接材料2', '描述1', '描述2',
          '数量1', '数量2', '单位1', '单位2', '元件1坐标', '元件2坐标', '焊点位置']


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


def table_cells(row):
    result = {name: row.get('details', {}).get(name, '') for name in FIELDS}
    for name in ('元件1坐标', '元件2坐标'):
        result[name] = coordinate_text(result[name])
    result.update({'管线号': row['pipeline'], '页码': (row.get('location') or {}).get('page', ''),
                   '焊点编号': row['number'], '焊点类型': point_type(row['classification']),
                   '焊接类型': row['kind'], '焊点位置': coordinate_text(row['xyz_mm'])})
    return result
