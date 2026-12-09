"""Group shop-welded assemblies and assign their materials and cut pieces."""
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations, pairwise
import math

from app.domain.branches import WALL_KINDS, is_wall_branch
from app.domain.geometry import interpolate, point_key, segment_distance, stable_id
from app.domain.location_state import model_rows
from app.domain.material_takeoff import auxiliary_tube_ids
from app.domain.models import Component, InputError, Point3
from app.services.components.joints import gasket_bolts
from app.services.cut_table import measured_pieces
from app.services.material_pieces import material_inventory
from app.services.material_table import table_for_pipeline
from app.services.weld_details import physical_tubes, tube_boundaries, tube_piece_key

PORT_TOLERANCE = .15
SHOP_FIELD = {'shop': 'S', 'field': 'F'}


@dataclass(frozen=True)
class DetailItem:
    key: str
    part: Component
    ports: tuple[Point3, ...]
    segments: tuple[tuple[Point3, Point3], ...]
    members: frozenset[str]


@dataclass(frozen=True)
class DetailWeld:
    row: dict
    point: Point3

    @property
    def label(self):
        return self.row.get('number') or ''


@dataclass(frozen=True)
class DetailCut:
    key: str
    ends: tuple[Point3, Point3]
    length: int
    cells: dict


@dataclass(frozen=True)
class FabricationDetail:
    sequence: int
    items: tuple[DetailItem, ...]
    welds: tuple[DetailWeld, ...]
    materials: tuple[dict, ...]
    material_tags: dict[str, list[str]]
    cuts: tuple[DetailCut, ...]
    identity: str
    member_ids: frozenset[str]

    @property
    def number(self):
        return alphabetic_number(self.sequence)


def weld_label(row):
    return row.get('number') or '待编号'


def geometry_items(model, welds, inventory):
    auxiliary = auxiliary_tube_ids(model)
    tubes = physical_tubes(model, welds, auxiliary=auxiliary)
    material_keys = {piece.physical_key: piece.key for piece in inventory}
    canonical = {}
    items, by_component, aliases = {}, defaultdict(list), {}

    def add(key, part, ports, segments, members):
        material_key = material_keys.get(key)
        if material_key is not None:
            canonical.setdefault(material_key, key)
            owner = canonical[material_key]
        else:
            owner = key
        aliases[key] = owner
        items.setdefault(owner, DetailItem(owner, part, ports, segments, frozenset(members)))
        for member in members:
            by_component[member].append(items[owner])

    for part in model.components:
        if part.kind in {'weld', 'bolt', 'support'} or part.id in auxiliary or not part.ports:
            continue
        if part.kind != 'pipe' or len(part.ports) != 2:
            add(part.id, part, tuple(part.ports), tuple(part.segments), (part.id,))
            continue
        group = tubes[part.id]
        if group['representative'].id != part.id:
            continue
        # Use the same stock intervals as both existing takeoff tables.
        start, end = group['start'], group['end']
        intervals = list(pairwise(sorted(tube_boundaries(group, welds))))
        stations = [segment_distance(point, start, end)[1] for point in part.ports]
        if stations[0] > stations[1]:
            intervals.reverse()
        for interval in intervals:
            ends = tuple(interpolate(start, end, fraction) for fraction in interval)
            if point_key(ends[0]) != point_key(ends[1]):
                add(tube_piece_key(part, group, interval), part, ends, (ends,), group['members'])
    return items, by_component, aliases


def weld_ends(row, by_component):
    default = tuple(row.get('topology_port_mm') or row['xyz_mm'])
    points = {value['component_id']: tuple(value['xyz_mm']) for value in row.get('connection_ports', ())
              if 'xyz_mm' in value}
    owners = set(row.get('component_ids', ())) | set(row.get('stock_component_ids') or ())
    wall = row['kind'] in WALL_KINDS
    endpoints = {}
    for owner in owners:
        point = points.get(owner, default)
        for item in by_component.get(owner, ()):
            if wall and item.part.kind == 'pipe' and len(item.ports) == 2:
                gap, fraction = segment_distance(point, *item.ports)
                end = interpolate(*item.ports, fraction)
            else:
                end = min(item.ports, key=lambda port: math.dist(point, port))
                gap = math.dist(point, end)
            if gap < PORT_TOLERANCE:
                endpoints[item.key] = end
    return endpoints


def end_key(item, point):
    return item, point_key(point, 1)


def collect_welds(welds, items, by_component, ports):
    stops, shop_links, marks = set(), [], defaultdict(list)
    for row in welds:
        ends = weld_ends(row, by_component)
        ends = {key: point for key, point in ends.items() if not items[key].part.tapping_point}
        if not ends:
            raise InputError(f'焊口 {weld_label(row)} 缺少可确认的 IDF 元件端口。')
        if row['kind'] in WALL_KINDS:
            fittings = [key for key in ends if is_wall_branch(items[key].part)]
            if len(fittings) != 1:
                raise InputError(f'焊口 {weld_label(row)} 的支管根部归属不明确。')
            fitting, = fittings
            pairs = [(fitting, key) for key in ends if key != fitting]
        else:
            if len(ends) == 1:
                key, point = next(iter(ends.items()))
                peers = {other: end for other, end in ports[point_key(point, 1)].items()
                         if other != key and items[other].part.kind not in {'gasket', 'support'}
                         and not items[other].part.tapping_point}
                if row.get('connection_role') != 'pipeline-end':
                    ends.update(peers)
            if len(ends) > 2:
                raise InputError(f'焊口 {weld_label(row)} 对应多个 IDF 端口，详图归属需复核。')
            pairs = combinations(ends, 2)
        if row['classification'] == 'field':
            stops.update(frozenset((end_key(a, ends[a]), end_key(b, ends[b]))) for a, b in pairs)
        else:
            shop_links.extend((a, b) for a, b in pairs if all(items[key].part.kind != 'gasket' for key in (a, b)))
        for key, point in ends.items():
            marks[key].append(DetailWeld(row, point))
    return stops, shop_links, marks


def joined_items(items, ports, stops, shop_links):
    graph = defaultdict(set)
    for a, b in shop_links:
        graph[a].add(b)
        graph[b].add(a)
    for point, keys in ports.items():
        # A zero-thickness gasket can share both flange face coordinates.
        if any(items[key].part.kind == 'gasket' for key in keys):
            continue
        physical = [key for key in keys if not items[key].part.tapping_point]
        for marker in keys.keys() - set(physical):
            tube = 'LSTU_' + items[marker].part.reference
            owners = [key for key in physical if items[key].part.kind == 'pipe' and items[key].part.reference == tube]
            if len(owners) == 1:
                owner, = owners
                graph[marker].add(owner)
                graph[owner].add(marker)
        for a, b in combinations(physical, 2):
            if frozenset(((a, point), (b, point))) not in stops:
                graph[a].add(b)
                graph[b].add(a)
    grouped = set()
    order = {key: index for index, key in enumerate(items)}
    for key in items:
        if key in grouped:
            continue
        group, stack = set(), [key]
        while stack:
            current = stack.pop()
            if current not in group:
                group.add(current)
                stack.extend(graph[current] - group)
        grouped.update(group)
        yield [items[key] for key in sorted(group, key=order.__getitem__)]


def fastener_owners(model, aliases):
    owners = {bolt.id: aliases.get(gasket) for gasket, bolts in gasket_bolts(model).items() for bolt in bolts}
    previous = None
    for part in model.components:
        # A marker on the gasket face may be written before the bolt record.
        if part.kind == 'support' and previous and previous.kind == 'gasket' and any(
                math.dist(a, b) < PORT_TOLERANCE for a in part.ports for b in previous.ports):
            continue
        if part.kind != 'bolt':
            previous = part
        elif part.id not in owners and previous and (previous.kind in {'gasket', 'flange'} or previous.skey.upper().endswith('FL')):
            # An exposed flanged valve or instrument may carry its own IDF 115 without a 110.
            owners[part.id] = aliases.get(previous.id)
    return owners


def partition_details(model, job, inch_sizes):
    welds = model_rows(job['welds'])
    if not welds:
        raise InputError('没有可用于划分详图的焊口。')
    unclassified = sum(row.get('classification') not in SHOP_FIELD for row in welds)
    if unclassified:
        raise InputError(f'还有 {unclassified} 个焊口待划分，请先执行「划分 S/F 口」。')
    cuts = (job.get('segmentation') or {}).get('cuts', ())
    if {row['weld_id'] for row in cuts} - {row['weld_id'] for row in welds}:
        raise InputError('分段焊口尚未同步到焊口表，请重新解析并划分 S/F 口。')
    inventory = list(material_inventory(model, welds, cuts=cuts))
    items, by_component, aliases = geometry_items(model, [*welds, *cuts], inventory)
    ports = defaultdict(dict)
    for item in items.values():
        for point in item.ports:
            ports[point_key(point, 1)][item.key] = point
    stops, shop_links, marks = collect_welds(welds, items, by_component, ports)

    bolt_owners = fastener_owners(model, aliases)
    pieces_by_item = defaultdict(list)
    seen = set()
    for piece in inventory:
        if piece.key in seen:
            continue
        seen.add(piece.key)
        owner = aliases.get(piece.physical_key) or bolt_owners.get(piece.part.id)
        if owner is None:
            raise InputError(f'IDF 第 {piece.part.line} 行材料 {piece.code} 缺少可确认的详图归属。')
        pieces_by_item[owner].append(piece)

    # Construct material rows once so the drawing IDs and workbook values agree.
    material_rows = {row['id']: row['cells']
                     for row in table_for_pipeline(model, job, inch_sizes, 'detail', pieces=inventory)}
    measured = {piece.key: (dn, remark) for piece, dn, remark in measured_pieces(model, job, pieces=inventory)}
    weld_order = {row['weld_id']: index for index, row in enumerate(welds)}
    qualified = {key for a, b in shop_links if pieces_by_item[a] and pieces_by_item[b] for key in (a, b)}
    table = job.get('fabrication_numbers', {}).copy()
    next_number = max(table.values(), default=0) + 1
    for group in joined_items(items, ports, stops, shop_links):
        if not qualified.intersection(item.key for item in group):
            continue
        identity = stable_id(*sorted(item_identity(model, item) for item in group))
        if identity not in table:
            table[identity] = next_number
            next_number += 1
        material_tags, rows, cut_rows = defaultdict(list), [], []
        joint_marks = {}
        for item in group:
            for weld in marks[item.key]:
                joint_marks.setdefault(weld.row['weld_id'], weld)
            for piece in pieces_by_item[item.key]:
                tag = f'M{len(rows)+1}'
                material_tags[item.key].append(tag)
                rows.append({'材料项': tag, **material_rows[stable_id(job['id'], piece.key)]})
                if piece.key in measured:
                    dn, remark = measured[piece.key]
                    length = round(piece.quantity)
                    cells = {'件号': f'C{len(cut_rows)+1}', '切割长度(mm)': length, 'DN(mm)': dn,
                             '备注': remark, '材料项': tag}
                    cut_rows.append(DetailCut(item.key, piece.ends_mm, length, cells))
        joints = sorted(joint_marks.values(), key=lambda weld: weld_order[weld.row['weld_id']])
        group_keys = {item.key for item in group}
        members = {key for item in group for key in item.members}
        members.update(part_id for part_id, owner in bolt_owners.items() if owner in group_keys)
        yield FabricationDetail(table[identity], tuple(group), tuple(joints), tuple(rows), dict(material_tags), tuple(cut_rows),
                                identity, frozenset(members))


def item_identity(model, item):
    part = item.part
    stock = model.materials.get(part.material, {})
    geometry = sorted(tuple(sorted(point_key(point) for point in segment)) for segment in item.segments)
    return stable_id(part.kind, part.skey, part.bore, part.spec, stock.get('code', ''), geometry)


def alphabetic_number(number):
    letters = []
    while number:
        number, digit = divmod(number - 1, 26)
        letters.append(chr(ord('A') + digit))
    return ''.join(reversed(letters))
