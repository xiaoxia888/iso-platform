"""Match a displaced branch body through a connected native tube."""
from collections import defaultdict
import math

from app.domain.branches import is_wall_branch, WALL_KINDS
from app.domain.geometry import point_key, projection, subtract
from app.services.native_joint_ports import DIRECT_HIT_METHODS, opposite_port
from app.services.native_port_geometry import unit, wall_contours
from app.services.plot_symbols import cross


def tube_links(model, row, pipes, anchors):
    point = row['xyz_mm']
    for key in row['component_ids']:
        if key not in pipes or (other := opposite_port(pipes[key], point)) is None:
            continue
        direction = unit(projection(subtract(point, other), model.options[41]))
        if direction:
            for peer in anchors.get(point_key(other, 1), ()):
                if math.dist(peer['xyz_mm'], other) < .15:
                    yield direction, peer['location']


def trace_tube(plot, location, endpoint, direction, axis_check):
    start = location['x_mm'], location['y_mm']
    offset = subtract(endpoint, start)
    return (sum(a*b for a, b in zip(offset, direction)) > 1
            and abs(cross(offset, direction)) <= .24 and axis_check(plot, start, endpoint))


def locate_wall_ports_from_tubes(model, sheets, welds, symbols_by_page, axis_check, *, blocked=(), support_points=()):
    pipes = {part.id: part for part in model.components if part.kind == 'pipe'}
    anchors = defaultdict(list)
    occupied = defaultdict(list)
    by_part = defaultdict(list)
    for row in welds:
        if row['source'] == 'split':
            continue
        for key in row['component_ids']:
            by_part[key].append(row)
        if (location := row.get('location')):
            anchors[point_key(row['xyz_mm'], 1)].append(row)
            occupied[location['page'], *point_key((location['x_mm'], location['y_mm']))].append(row['xyz_mm'])
    colocated_supports = {}
    for xyz, location in support_points:
        anchors[point_key(xyz, 1)].append({'xyz_mm': xyz, 'location': location})
        if location['method'] == 'native-support-shared-callouts':
            colocated_supports[point_key(xyz)] = location
    proposed = defaultdict(dict)
    for part in model.components:
        if not part.reference or not part.segments or len(part.branch_ports) != 1 or not is_wall_branch(part):
            continue
        root, tip = part.segments[0][1], part.branch_ports[0]
        ports = []
        for row in by_part[part.id]:
            if row['kind'] in WALL_KINDS and math.dist(row['xyz_mm'], root) < .15:
                ports.append((row, 0))
            elif math.dist(row['xyz_mm'], tip) < .15:
                ports.append((row, 1))
        pending = [(row, index) for row, index in ports if not row.get('location') and row['weld_id'] not in blocked
                   and not any(c.get('method') in DIRECT_HIT_METHODS for c in row.get('location_candidates', []))]
        if not pending:
            continue
        shared = colocated_supports.get(point_key(root))
        links = [(index, direction, location) for row, index in ports
                 for direction, location in tube_links(model, row, pipes, anchors)]
        if not links and not shared:
            continue
        matched = set()
        for sheet in sheets:
            if sum(h.reference == part.reference for h in sheet.hits) != 1:
                continue
            controls = [(i, direction, loc) for i, direction, loc in links if loc['page'] == sheet.number]
            same_page = shared and shared['page'] == sheet.number
            if not controls and not same_page:
                continue
            for left, right, *_ in wall_contours(part, model, sheet, symbols_by_page[sheet.number]):
                points = left, right
                if any((loc := row.get('location')) and (loc['page'] != sheet.number
                        or math.dist((loc['x_mm'], loc['y_mm']), points[i]) > .28) for row, i in ports):
                    continue
                if any(math.dist(xyz, row['xyz_mm']) > .15 for row, i in pending
                       for xyz in occupied.get((sheet.number, *point_key(points[i])), ())):
                    continue
                if shared:
                    confirmed = same_page and math.dist((shared['x_mm'], shared['y_mm']), left) < .2
                else:
                    confirmed = all(trace_tube(sheet.plot, loc, points[i], axis, axis_check) for i, axis, loc in controls)
                if confirmed:
                    matched.add((sheet.number, points))
        if len(matched) != 1:
            continue
        number, points = next(iter(matched))
        for row, index in pending:
            point = points[index]
            proposed[row['weld_id']][number, *point_key(point)] = {
                'page': number, 'x_mm': point[0], 'y_mm': point[1],
                'method': 'native-wall-connected-tube', 'references': [part.reference],
            }
    changed = False
    for row in welds:
        choices = list(proposed.get(row['weld_id'], {}).values())
        if len(choices) == 1:
            row.update(location=choices[0], location_status='located', location_candidates=choices)
            changed = True
    return changed
