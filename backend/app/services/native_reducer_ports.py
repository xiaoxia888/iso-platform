"""Match the two actual faces of a native concentric reducer outline."""
from collections import defaultdict
import math

from app.domain.geometry import interpolate, point_key, projection, subtract
from app.services.native_joint_ports import DIRECT_HIT_METHODS
from app.services.native_port_geometry import outward_axis_evidence, unit
from app.services.port_matching import compatible_symbol


def face_pairs(plot, symbols):
    marks = [s['point'] for s in symbols if compatible_symbol(s, 'bw')]
    for path in plot.paths:
        if len(path) != 6 or path[0] != path[-1] or len(set(path)) != 5:
            continue
        sizes = math.dist(path[1], path[4]), math.dist(path[2], path[3])
        large, small = max(sizes), min(sizes)
        if not .4 <= small < large <= 8 or large < small*1.45:
            continue
        first = interpolate(path[1], path[4], .5)
        last = interpolate(path[2], path[3], .5)
        if math.dist(first, path[0]) > .15 or not 2 <= math.dist(first, last) <= 15:
            continue
        direction = unit(subtract(last, first))
        opposite = tuple(-v for v in direction)
        pairs = [[p for p in marks if math.dist(p, face) < .24] for face in (first, last)]
        if not all(len(options) == 1 for options in pairs):
            continue
        first_mark, last_mark = pairs[0][0], pairs[1][0]
        if (outward_axis_evidence(plot, first_mark, opposite)
                and outward_axis_evidence(plot, last_mark, direction)):
            yield first_mark, last_mark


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
