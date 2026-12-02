"""Produce a standalone transfer file for a connected fabrication assembly."""
from collections import defaultdict
from copy import deepcopy
from itertools import chain
import math

from app.domain.branches import WALL_KINDS
from app.domain.geometry import interpolate, segment_distance
from app.domain.models import InputError
from app.engines.e3d import text_records
from app.engines.idf_format import order_wall_branches
from app.engines.pipe_cuts import embed_pipe_cuts, geometry_row
from app.parsers.idf import CONTINUATIONS, KINDS, STARTS, parse_idf


COMPONENT_CODES = set(KINDS) | set(STARTS) | CONTINUATIONS
END_RECORDS = {-30, -31, -32, -33}


def raw_records(lines, number):
    index = number - 1
    end = index + 1
    while end < len(lines) and lines[end][:5].strip() == b'-1':
        end += 1
    return lines[index:end]


def prepare_spool_source(data, welds):
    model = parse_idf(data)
    lines = data.removeprefix(b'\xef\xbb\xbf').splitlines()
    positions = list(range(len(lines)))
    ordered, changed = order_wall_branches(lines, model, source_lines=positions)
    previous_ids = {}
    if changed:
        # Insert each stock weld after the source run is in physical order.
        # The edited lines still refer to the same original stock and fittings.
        original_ids = {part.line-1: part.id for part in model.components}
        data = b'\r\n'.join(ordered) + b'\r\n'
        model = parse_idf(data)
        previous_ids = {part.id: original_ids[positions[part.line-1]] for part in model.components}
        edited_ids = {previous: current for current, previous in previous_ids.items()}
        welds = [dict(row, **{key: [edited_ids.get(part, part) for part in row[key]]
                              for key in ('component_ids', 'stock_component_ids') if row.get(key)})
                 for row in welds]
    data, model, _, audit = embed_pipe_cuts(data, model, welds)
    cut_origins = audit.get('_component_origins', {})
    origins = {part.id: previous_ids.get(source, source) for part in model.components
               for source in (cut_origins.get(part.id, part.id),)}
    return data, model, origins


def contains_point(part, point):
    if not part.ports:
        return False
    if part.kind == 'pipe' and len(part.ports) == 2:
        return segment_distance(point, *part.ports)[0] < .15
    return any(math.dist(point, port) < .15 for port in part.ports)


def retained_pipe_parts(part, items):
    start, end = part.ports
    intervals = set()
    for item in items:
        left, right = sorted(segment_distance(point, start, end)[1] for point in item.ports)
        if (right - left) * math.dist(start, end) >= .005:
            intervals.add((left, right))
    return [(interpolate(start, end, left), interpolate(start, end, right)) for left, right in sorted(intervals)]


def selected_geometry(model, detail, origins):
    by_member = defaultdict(list)
    for item in detail.items:
        for member in item.members:
            by_member[member].append(item)
    joint_points = tuple(weld.point for weld in detail.welds)
    ends = tuple(chain.from_iterable(item.ports for item in detail.items))
    axes = [item.ports for item in detail.items if item.part.kind == 'pipe' and len(item.ports) == 2]
    retained = {}
    for part in model.components:
        key = origins.get(part.id, part.id)
        if part.kind == 'weld':
            if any(contains_point(part, point) for point in chain(joint_points, ends)):
                retained[part.id] = None
        elif part.kind == 'support':
            if (any(contains_point(part, point) for point in ends)
                    or any(segment_distance(part.ports[0], *axis)[0] < .15 for axis in axes)):
                retained[part.id] = None
        elif key in detail.member_ids:
            if part.kind != 'pipe' or len(part.ports) != 2:
                retained[part.id] = None
            elif intervals := retained_pipe_parts(part, by_member[key]):
                retained[part.id] = intervals
    return retained


def leading_elbow_weld(model, detail, retained):
    first = next((part for part in model.components if part.id in retained), None)
    if first is None or first.kind != 'elbow' or not first.branch_ports:
        return None
    start = first.run_ports[0]
    if not any(weld.row['classification'] == 'field' and weld.row['kind'] == 'bw'
               and math.dist(weld.point, start) < .15 for weld in detail.welds):
        return None
    # At a standalone branched elbow, ISODRAFT otherwise interprets the
    # inlet locator in the same context as the branch weld.
    return first.line, geometry_row(120, start, start, first.bore, 0, model.origin_mm,
                                    ',      ,       0 ,BW  ,      0     1')


def slice_transfer(data, model, detail, origins):
    lines = data.removeprefix(b'\xef\xbb\xbf').splitlines()
    retained = selected_geometry(model, detail, origins)
    leading = leading_elbow_weld(model, detail, retained)
    axes = [item.ports for item in detail.items if item.part.kind == 'pipe' and len(item.ports) == 2]
    by_line = {line: part for part in model.components for line in part.record_lines}
    first_geometry = next(record.line for record in model.records if record.code in COMPONENT_CODES)
    head = model.components[0]
    head_retained = head.id in retained and (
        retained[head.id] is None or retained[head.id][0][0] == head.ports[0])
    output = lines[:10]
    owner_lines = {}
    owner = None
    keep_context = False
    whole_tail = False
    catalogue = False
    name = f'{model.name}-{detail.number}'
    for record in model.records:
        code = record.code
        source = raw_records(lines, record.line)
        if code == -6:
            output.extend(row.encode('gb18030') for row in text_records(-6, name))
        elif code == 149:
            if record.skey == 'FLOW':
                point = tuple(value + base for value, base in zip(record.start, model.origin_mm))
                if any(gap < .15 and 0 < fraction < 1 for gap, fraction in
                       (segment_distance(point, *axis) for axis in axes)):
                    output.extend(source)
        elif code == -73:
            continue
        elif record.line < first_geometry:
            if code not in END_RECORDS or head_retained:
                output.extend(source)
        elif catalogue or code in {-20, 999}:
            catalogue = True
            output.extend(source)
        elif code in COMPONENT_CODES:
            owner = by_line.get(record.line)
            keep_context = bool(owner and owner.id in retained)
            whole_tail = keep_context
            if not keep_context:
                continue
            if leading and record.line == leading[0]:
                output.append(leading[1])
            intervals = retained[owner.id]
            if intervals is None:
                if record.line == owner.line:
                    owner_lines[len(output) + 1] = origins.get(owner.id, owner.id)
                output.extend(source)
            else:
                tail = ',' + record.text.split(',', 1)[1]
                for start, end in intervals:
                    owner_lines[len(output) + 1] = origins.get(owner.id, owner.id)
                    output.append(geometry_row(code, start, end, record.bore, record.material, model.origin_mm, tail))
                whole_tail = intervals[-1][-1] == owner.ports[-1]
        elif keep_context and code != -38:
            if code not in END_RECORDS or whole_tail:
                output.extend(source)
    transfer = b'\r\n'.join(output) + b'\r\n'
    return transfer, owner_lines


def drawing_welds(model, detail, owner_lines):
    """Attach existing weld numbers to the ports of this drawing's model."""
    rows = []
    for weld in detail.welds:
        row = deepcopy(weld.row)
        point = weld.point
        related = set(row.get('component_ids', ())) | set(row.get('stock_component_ids') or ())
        matches = [part for part in model.components if part.kind not in {'gasket', 'bolt', 'support'} and not part.tapping_point
                   and contains_point(part, point)]
        owners = [part for part in matches if owner_lines.get(part.line) in related or part.kind == 'weld'] or matches
        if not owners:
            raise InputError(f'焊口 {weld.label or "待编号"} 在管段 IDF 中缺少连接端口。')
        row.update(xyz_mm=list(point), component_ids=[part.id for part in owners], connection_ports=[
            {'component_id': part.id, 'xyz_mm': list(point)} for part in owners],
            number=weld.label, location=None, location_status='unresolved',
            location_candidates=[], review_notes=[])
        if row.get('topology_port_mm'):
            row['topology_port_mm'] = list(point)
        if row['source'] in {'split', 'imported'} or row.get('stock_ends_mm'):
            # The shared stock-cut writer has already put the weld in the IDF.
            row['source'] = 'explicit'
        if row['kind'] in WALL_KINDS and not any(part.kind == 'pipe' for part in owners):
            # A field termination keeps only the fitting side of this joint.
            row['connection_role'] = 'pipeline-end'
        row.pop('stock_component_ids', None)
        rows.append(row)
    return rows


def detail_transfer(data, model, detail, origins):
    transfer, owners = slice_transfer(data, model, detail, origins)
    parsed = parse_idf(transfer)
    return transfer, parsed, drawing_welds(parsed, detail, owners)
