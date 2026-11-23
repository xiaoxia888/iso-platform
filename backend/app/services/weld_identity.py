"""Recover human fields when improved typing merges old coincident rows."""
from app.domain.geometry import point_key
from app.domain.models import InputError
from app.domain.branches import WALL_KINDS


def previous_weld(previous, point, kind, owners):
    wall = kind in WALL_KINDS
    candidates = [row for row in previous if point_key(row['xyz_mm'],1)==point and
                  ((row.get('connection_role')=='wall-root' or row.get('kind') in WALL_KINDS)==wall) and
                  (set(row.get('component_ids',())) & owners or row.get('kind')==kind)]
    if not candidates: return None
    manual = {row['manual_number'] for row in candidates if row.get('number_source')=='manual'}
    if len(manual)>1:
        raise InputError('同一物理接口存在多个不同的手动焊口编号，请先处理冲突再重新解析。')
    result = dict(min(candidates,key=lambda row:(row.get('number_source')!='manual',row.get('kind')!=kind,row['weld_id'])))
    classifications = [row for row in candidates if row.get('classification_source') in {'manual','external'}]
    if len({row['classification'] for row in classifications})>1:
        raise InputError('同一物理接口存在冲突的预制／安装标记，请先复核再重新解析。')
    if classifications:
        prior=min(classifications,key=lambda row:row.get('classification_source')!='manual')
        result.update(classification=prior['classification'],classification_source=prior['classification_source'])
    locations=[row for row in candidates if row.get('location_status')=='manual']
    if locations:
        if any(row['location']!=locations[0]['location'] for row in locations):
            raise InputError('同一物理接口存在冲突的人工图纸定位，请先复核再重新解析。')
        result.update(location=locations[0]['location'],location_status='manual')
    return result
