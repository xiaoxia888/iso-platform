"""Explain imported PDMS records and query their catalogue without loading code arrays."""
import json

from app.services.paging import page_query, search_value


PIPING = "UPPER(COALESCE(json_extract(n.payload,'$.catalogue'),'')) LIKE '%PDMSPIPE%'"
PENDING = "(COALESCE(json_extract(n.payload,'$.material_id'),'')='' OR json_extract(n.payload,'$.review_required')=1) AND COALESCE(json_extract(n.payload,'$.ignored'),0)=0"


def record_explanation(row):
    if row.get('ignored'):
        return 'excluded', '已设为不参与原生材质识别；原始记录仍保留。'
    if row.get('review_required'):
        return 'review', '同步后的原生描述发生变化，请核对原有关联后确认。'
    if row.get('material_id'):
        if not row.get('material_enabled', True):
            return 'disabled', '关联的标准材质已停用，请重新维护。'
        if not row.get('group'):
            return 'unclassified', '已识别标准材质，尚未设置 CS／SS 分组。'
        return 'matched', '已关联标准材质，按其 CS／SS 分组执行分段。'
    text = row.get('xtext', '').upper()
    if any(word in text for word in ('GALVANI', 'ELECTOZINC', 'ELECTROZINC', 'POWDER COAT')):
        return 'needs_rule', '描述包含镀层／表面处理信息，尚未确定标准材质牌号。'
    if text.strip() in {'', 'UNSET', 'STANDARD MATERIAL', 'WELD', 'WELDING'}:
        return 'needs_rule', '这是通用或焊接占位描述，未提供明确的材质牌号。'
    if any(word in text for word in ('POLYMER', 'PLASTIC', 'COPPER', 'BRONZE', 'MONEL', 'ALUMIN', 'CU-NI')):
        return 'needs_rule', '描述含聚合物、有色金属或其他合金，不能直接按 CS／SS 判定。'
    return 'needs_rule', '现有标准材质／术语尚未覆盖这段描述；补充一次规则即可匹配同类记录。'


def native_page(service, search='', unmapped=False, page=1, limit=10, scope='all', state='all'):
    where, parameters = ["n.kind='native-material'"], []
    if scope == 'piping':where.append(PIPING)
    elif scope == 'other':where.append('NOT ('+PIPING+')')
    if unmapped:where.append('('+PENDING+')')
    elif state == 'needs_rule':
        where.append("COALESCE(json_extract(n.payload,'$.ignored'),0)=0 AND (("+PENDING+") OR json_extract(m.payload,'$.group') IS NULL OR json_extract(m.payload,'$.enabled')=0)")
    elif state == 'matched':
        where.append("json_extract(n.payload,'$.material_id') IS NOT NULL AND COALESCE(json_extract(n.payload,'$.ignored'),0)=0 AND COALESCE(json_extract(n.payload,'$.review_required'),0)=0")
    elif state == 'excluded':where.append("json_extract(n.payload,'$.ignored')=1")
    if search.strip():
        fields = ['name','xtext','ytext','ztext','catalogue']
        where.append('('+' OR '.join("json_extract(n.payload,'$."+key+"') LIKE ? ESCAPE '\\'" for key in fields)+')')
        parameters.extend([search_value(search)]*len(fields))
    source = "entities n LEFT JOIN entities m ON m.kind='material' AND m.id=json_extract(n.payload,'$.material_id') WHERE "+' AND '.join(where)
    result = page_query(service.store, source, parameters, page=page, limit=limit,
        columns="json_remove(n.payload,'$.codes') AS payload, COALESCE(json_array_length(n.payload,'$.codes'),0) AS code_count, json_extract(m.payload,'$.name') AS material_name, json_extract(m.payload,'$.group') AS material_group, json_extract(m.payload,'$.enabled') AS material_enabled",
        order="LOWER(json_extract(n.payload,'$.catalogue')),LOWER(json_extract(n.payload,'$.name')),n.id")
    items = []
    for value in result['items']:
        row = dict(json.loads(value['payload']), code_count=value['code_count'], material_name=value['material_name'] or '',
                   group=value['material_group'], material_enabled=bool(value['material_enabled']) if value['material_enabled'] is not None else True)
        row['scope'] = 'piping' if 'PDMSPIPE' in row.get('catalogue','').upper() else 'other'
        row['recognition'], row['explanation'] = record_explanation(row)
        items.append(row)
    with service.store.connection() as database:
        stats = database.execute("SELECT COUNT(*) AS all_count, SUM(CASE WHEN "+PIPING+" THEN 1 ELSE 0 END) AS piping_count, SUM(CASE WHEN "+PENDING+" THEN 1 ELSE 0 END) AS pending_count FROM entities n WHERE n.kind='native-material'").fetchone()
        scoped = database.execute("SELECT COUNT(*) FROM entities n WHERE n.kind='native-material' AND ("+PENDING+")"+(' AND '+PIPING if scope=='piping' else ' AND NOT ('+PIPING+')' if scope=='other' else '')).fetchone()[0]
    result.update(items=items, total=stats['all_count'], unmapped=stats['pending_count'] or 0,
                  scoped_pending=scoped, scope=scope, counts={'all':stats['all_count'],'piping':stats['piping_count'] or 0,'other':stats['all_count']-(stats['piping_count'] or 0)}, version=service.version)
    return result
