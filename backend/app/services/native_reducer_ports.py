"""Match the two actual faces of a native concentric reducer outline."""
from collections import defaultdict
import math

from app.domain.geometry import interpolate, point_key, projection, subtract
from app.services.native_joint_ports import DIRECT_HIT_METHODS
from app.services.native_port_geometry import outward_axis_evidence, unit
from app.services.plot_symbols import cross
from app.services.port_matching import compatible_symbol


def taper_edges(path):
    if len(path) == 6 and len(set(path)) == 5:
        first = path[1], path[4]
        if math.dist(interpolate(*first, .5), path[0]) <= .15:
            yield first, (path[2], path[3])
    elif len(path) == 5 and len(set(path)) == 4:
        for index in (0, 1):
            first, last = path[index:index+2], path[index+2:index+4]
            directions = [unit(subtract(*edge)) for edge in (first, last)]
            if all(directions) and abs(cross(*directions)) <= .14:
                yield first, last


def mark_on_face(symbol, face, direction, *, quadrilateral):
    point = symbol['point']
    if math.dist(point, face) < .24:
        return True
    # In this outline style the filled mark can be drawn to one side of the
    # face without its bounding-box centre lying on the actual pipe end.
    if not quadrilateral or 'bounds' not in symbol:
        return False
    left, bottom, right, top = symbol['bounds']
    return (left <= face[0] <= right and bottom <= face[1] <= top
            and abs(cross(subtract(point, face), direction)) <= .24
            and math.dist(point, face) <= .85)


def face_pairs(plot, symbols):
    marks = [s for s in symbols if compatible_symbol(s, 'bw')]
    for path in plot.paths:
        if len(path) not in (5, 6) or path[0] != path[-1]:
            continue
        for first_edge, last_edge in taper_edges(path):
            small, large = sorted((math.dist(*first_edge), math.dist(*last_edge)))
            if not .4 <= small < large <= 8 or large < small*1.45:
                continue
            first, last = interpolate(*first_edge, .5), interpolate(*last_edge, .5)
            if not 2 <= math.dist(first, last) <= 15:
                continue
            direction = unit(subtract(last, first))
            if len(path) == 5 and abs(cross(unit(subtract(*first_edge)), direction)) < .65:
                continue
            options = [[s['point'] for s in marks if mark_on_face(s, face, direction, quadrilateral=len(path) == 5)]
                       for face in (first, last)]
            if not all(len(points) == 1 for points in options):
                continue
            if (outward_axis_evidence(plot, first, tuple(-v for v in direction))
                    and outward_axis_evidence(plot, last, direction)):
                yield options[0][0], options[1][0]


def paper_point(location):
    return location['x_mm'], location['y_mm']


def locate_reducer_ports(model, sheets, welds, sheet_indexes):
    by_part = defaultdict(list)
    occupied = defaultdict(set)
    for row in welds:
        for key in row['component_ids']:
            by_part[key].append(row)
        if (location := row.get('location')):
            occupied[location['page'], *point_key(paper_point(location))].add(row['weld_id'])
    outlines = {}
    changed = False
    for part in model.components:
        if part.kind != 'reducer' or part.skey != 'RCBW' or not part.reference or len(part.ports) != 2:
            continue
        by_port = [[r for r in by_part[part.id] if r['kind'] == 'bw' and r['source'] != 'split'
                    and math.dist(r['xyz_mm'], port) < .15]
                   for port in part.ports]
        if any(len(rows) != 1 for rows in by_port):
            continue
        rows = [options[0] for options in by_port]
        if all(row.get('location') for row in rows):
            continue
        direction = unit(projection(subtract(part.ports[1], part.ports[0]), model.options[41]))
        if direction is None:
            continue
        row_ids = {row['weld_id'] for row in rows}
        known = [row['location'] for row in rows if row.get('location')]
        choices = set()
        for sheet in sheets:
            hits, symbols, _, _ = sheet_indexes[sheet.number]
            references = hits.get(part.reference, ())
            if len(references) != 1:
                continue
            if sheet.number not in outlines:
                outlines[sheet.number] = list(face_pairs(sheet.plot, symbols))
            for pair in outlines[sheet.number]:
                a, b = sorted(pair, key=lambda p: sum(u*v for u, v in zip(p, direction)))
                axis = unit(subtract(b, a))
                if sum(u*v for u, v in zip(axis, direction)) < .995:
                    continue
                if any(occupied.get((sheet.number, *point_key(p)), set()) - row_ids for p in (a, b)):
                    continue
                if any(loc['page'] != sheet.number or min(math.dist(p, paper_point(loc)) for p in (a, b)) > .24
                       for loc in known):
                    continue
                room = 28 if known else 6
                if math.dist(interpolate(a, b, .5), references[0].point) <= room:
                    choices.add((sheet.number, a, b))
        if len(choices) != 1:
            continue
        number, *points = next(iter(choices))
        protected = [row['location_status'] == 'manual' or any(c.get('method') in DIRECT_HIT_METHODS
                     for c in row.get('location_candidates', [])) for row in rows]
        if any(locked and (not row.get('location') or math.dist(p, paper_point(row['location'])) > .24)
               for locked, row, p in zip(protected, rows, points)):
            continue
        for locked, row, point in zip(protected, rows, points):
            if locked:
                continue
            if (prior := row.get('location')):
                occupied[prior['page'], *point_key(paper_point(prior))].discard(row['weld_id'])
            location = {'page': number, 'x_mm': point[0], 'y_mm': point[1],
                        'method': 'native-reducer-outline-ports', 'references': [part.reference]}
            row.update(location=location, location_status='located', location_candidates=[location])
            occupied[number, *point_key(point)].add(row['weld_id'])
            changed = True
    return changed
