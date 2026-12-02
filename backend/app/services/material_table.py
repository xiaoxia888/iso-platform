"""EP3D-style material totals and a numbered view of the same IDF pieces."""
import re
from typing import Literal

from app.domain.connections import ConnectionResolver, dn_mm
from app.domain.geometry import stable_id
from app.domain.models import InputError
from app.domain.skeys import get_skey_catalogue
from app.services.components.state import job_unit
from app.services.material_pieces import material_inventory

MaterialView = Literal['summary', 'detail']
COLUMNS = ('管线号1', '名称', '公称直径', '英制', '管路等级', '材料编码', '备注（描述）', '数量', '单位', '单元号')
DETAIL_COLUMNS = (*COLUMNS[:6], '元件编号', *COLUMNS[6:])
ITEM_NAMES = {'flange': 'FLAN', 'gasket': 'GASK', 'instrument': 'INST'}
FITTINGS = {'bend', 'elbow', 'tee', 'cross', 'reducer', 'olet', 'cap', 'coupling', 'union'}
CATALOGUE_DN = re.compile(r'(?<![A-Z0-9])DN\s*\d+(?:\s*[X×*]\s*(?:DN\s*)?\d+)*', re.I)


def material_columns(view):
    return DETAIL_COLUMNS if view == 'detail' else COLUMNS


def material_sizes(model, resolver, part, description, inch_sizes):
    if part.kind == 'bolt':
        return '', part.bore or ''
    if part.run_ports and part.branch_ports:
        points = [part.run_ports[0], *part.branch_ports]
    elif part.kind == 'reducer':
        points = part.ports
    else:
        points = []
    sizes = [resolver.port_dn(part, point) for point in points]
    if not sizes or not all(sizes):
        sizes = [dn_mm(part.bore, model.bore_unit)]
    # Purchase dimensions belong to the material code. Connection geometry
    # can describe a smaller continuation or reverse the two reducer ends.
    expected = 2 if part.kind == 'reducer' else 1+len(part.branch_ports) if part.run_ports else 1
    declared = {tuple(map(int, re.findall(r'\d+', match[0]))) for match in CATALOGUE_DN.finditer(description)}
    if part.kind in {'pipe', 'tee', 'cross', 'reducer'} and len(declared) == 1:
        values, = declared
        if len(values) == expected and all(0 < dn <= 2000 for dn in values):
            sizes = values
    if part.kind == 'reducer':
        sizes = sorted(sizes, reverse=True)
    inches = [inch_sizes.get(dn, '') for dn in sizes]
    nominal = sizes[0] if len(sizes) == 1 else 'X'.join(f'{size:g}' for size in sizes)
    return nominal, 'X'.join(inches) if all(inches) else ''


def material_name(part, name, nominal, description):
    if part.kind == 'valve' and name == 'BALLV':
        return 'GATEV'  # EP3D's takeoff category for the standard inline valve.
    if (part.kind == 'tee' and part.skey.upper().endswith('BW')
            and isinstance(nominal, str) and len(set(nominal.split('X'))) > 1):
        return 'LRTEE' if re.search(r'斜三通|\blateral\b', description, re.I) else 'RTEE'
    if part.kind == 'reducer' and re.search(r'偏心|\beccentric\b', description, re.I):
        return 'ERED'
    return name


def table_for_pipeline(model, job, inch_sizes, view, *, pieces=None):
    if pieces is None:
        cuts = (job.get('segmentation') or {}).get('cuts', ())
        pieces = material_inventory(model, job['welds'], cuts=cuts)
    resolver = ConnectionResolver(model)
    catalogue = get_skey_catalogue()
    records = {record.line: record for record in model.records if record.code == 115}
    numbers = job.get('material_piece_numbers', {})
    groups = {}
    seen = set()
    for piece in pieces:
        if piece.key in seen:
            continue
        seen.add(piece.key)
        part = piece.part
        description = model.materials[part.material].get('description', '')
        definition = catalogue.lookup(part.skey, kind=part.kind, description=description)
        name = (definition or {}).get('item') if part.kind not in {'pipe', 'bend', 'bolt'} else ''
        name = name or ITEM_NAMES.get(part.kind, part.kind.upper())
        nominal, inches = material_sizes(model, resolver, part, description, inch_sizes)
        name = material_name(part, name, nominal, description)
        cells = {'管线号1': job['name'], '名称': name, '公称直径': nominal, '英制': inches,
                 '管路等级': part.spec, '材料编码': piece.code, '备注（描述）': description,
                 '单位': piece.unit, '单元号': job_unit(job)}
        if view == 'detail':
            cells['元件编号'] = numbers.get(piece.key, '')
            key = piece.key
        else:
            # Record 115's last section includes the bolt length. A single
            # stock code can cover different bolt lengths and diameters.
            bolt_geometry = records[part.line].text.rsplit(',', 1)[-1].split() if part.line in records else []
            key = stable_id(*cells.values(), bolt_geometry[:1])
        if key not in groups:
            category = 'fitting' if part.kind in FITTINGS and piece.unit == '个' else part.kind
            groups[key] = {'id': stable_id(job['id'], key), 'cells': {**cells, '数量': 0}, 'category': category}
        groups[key]['cells']['数量'] += piece.quantity

    order = {kind: index for index, kind in enumerate(
        ('pipe', 'bend', 'fitting', 'valve', 'instrument', 'misc', 'flange', 'gasket', 'bolt'))}
    for row in sorted(groups.values(), key=lambda row: (
            order.get(row['category'], len(order)), row['cells']['名称'], row['cells']['材料编码'])):
        row.pop('category')
        cells = row['cells']
        if cells['单位'] == '米':
            cells['数量'] = round(cells['数量'] / 1000, 3)
        yield row


def material_table_rows(service, jobs, view):
    inch_sizes = {size['dn']: size['nps'] for size in service.materials.dimensions()}
    for job in jobs:
        try:
            model = service.load_model(job)
        except OSError as error:
            raise InputError(f'管线 {job["name"]} 的 IDF 源文件无法读取。') from error
        yield from table_for_pipeline(model, job, inch_sizes, view)
