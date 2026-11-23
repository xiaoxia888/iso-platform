"""Locate an unreferenced tube endpoint only from a proven native pipe axis."""
from collections import defaultdict
import math

from app.domain.geometry import point_key, projection, subtract
from app.services.native_joint_ports import flange_points, opposite_port
from app.services.native_port_geometry import unit
from app.services.plot_symbols import plate_faces
from app.services.port_matching import compatible_symbol


def flange_face_references(row, port, page, symbols, direction, socket_flanges, plates_by_page):
    matches = defaultdict(set)
    if row['kind'] != 'sw':
        return matches
    for part_id in row['component_ids']:
        flange = socket_flanges.get(part_id)
        if flange is None or opposite_port(flange, port) is None:
            continue
        hits = [hit.point for hit in page.hits if hit.reference == flange.reference]
        if len(hits) != 1:
            continue
        if page.number not in plates_by_page:
            plates_by_page[page.number] = plate_faces(page.plot)
        # The other end of the same pipe verifies the displaced flange face.
        points = flange_points(page.plot, plates_by_page[page.number], hits, symbols, direction, hit_radius=25)
        for point in points:
            matches[point].add(flange.reference)
    return matches


def locate_terminals(model, sheets, welds, symbols_by_page, axis_check, *, support_points=(), paper_directions=None):
    pipes = {c.id: c for c in model.components if c.kind == 'pipe' and len(c.ports) == 2}
    socket_flanges = {c.id: c for c in model.components if c.kind == 'flange' and c.skey == 'FLSW' and c.reference}
    pages = {s.number: s for s in sheets}
    plates_by_page = {}
    anchors = defaultdict(list)
    occupied = defaultdict(list)
    for row in welds:
        location = row.get('location')
        if location:
            identity = (location['page'], *point_key((location['x_mm'], location['y_mm'])))
            occupied[identity].append(row['xyz_mm'])
        if (location and row['location_status'] in {'located', 'manual'}
                and not location.get('method', '').startswith('native-terminal-axis-')):
            direction = (paper_directions or {}).get(row['weld_id'])
            anchors[point_key(row['xyz_mm'], 1)].append((row['xyz_mm'], location, direction))
    supports = defaultdict(list)
    for point, location in support_points:
        supports[point_key(point, 1)].append((point, location, None))
    for row in welds:
        if row.get('location') or row['source'] == 'split' or row['kind'] not in {'bw', 'sw'}:
            continue
        if any(candidate.get('method') in {'native-weld-point-HIT', 'explicit-IDF-weld-HIT'}
               for candidate in row.get('location_candidates', [])):
            continue  # A terminal heuristic cannot choose between authoritative native HITs.
        candidates = {}
        for key in row['component_ids']:
            pipe = pipes.get(key)
            if pipe is None or math.dist(*pipe.ports) < .15:
                continue
            for index, port in enumerate(pipe.ports):
                if math.dist(port, row['xyz_mm']) > .15:
                    continue
                opposite = pipe.ports[1-index]
                world_vector = subtract(port, opposite)
                world_axis = unit(world_vector)
                model_axis = unit(projection(world_vector, model.options[41]))
                if model_axis is None or world_axis is None:
                    continue
                opposite_key = point_key(opposite, 1)
                controls = anchors.get(opposite_key) or supports.get(opposite_key, ())
                for xyz, location, paper_direction in controls:
                    if math.dist(xyz, opposite) > .15:
                        continue
                    page = pages.get(location['page'])
                    if page is None:
                        continue
                    start = (location['x_mm'], location['y_mm'])
                    dx, dy = model_axis
                    if paper_direction and sum(a*b for a, b in zip(world_axis, paper_direction[0])) > .995:
                        dx, dy = paper_direction[1]
                    symbols = symbols_by_page[page.number]
                    flange_faces = flange_face_references(row, port, page, symbols, (-dx, -dy),
                                                          socket_flanges, plates_by_page)
                    for symbol in symbols:
                        point = symbol['point']
                        if not compatible_symbol(symbol, row['kind']) and point not in flange_faces:
                            continue
                        identity = (page.number, *point_key(point))
                        if any(math.dist(xyz, row['xyz_mm']) > .15 for xyz in occupied.get(identity, ())):
                            continue
                        vx, vy = subtract(point, start)
                        if vx*dx+vy*dy <= 1 or abs(vx*dy-vy*dx) > .2:
                            continue
                        if not axis_check(page.plot, start, point):
                            continue
                        method = ('native-terminal-axis-support-PLT' if location.get('method') == 'native-support-bar-pair'
                                  else 'native-terminal-axis-IDF-HIT')
                        if point in flange_faces:
                            method = 'native-pipe-axis-flange-face'
                        candidate = candidates.setdefault(identity, {
                            'page': page.number, 'x_mm': point[0], 'y_mm': point[1],
                            'method': method, 'references': set()})
                        candidate['references'].update(filter(None, [pipe.reference, *location.get('references', [])]))
                        candidate['references'].update(flange_faces.get(point, ()))
        if not candidates:
            continue
        choices = [dict(value, references=sorted(value['references'])) for _, value in sorted(candidates.items())]
        row['location_candidates'] = choices
        if len(choices) == 1:
            row['location'], row['location_status'] = choices[0], 'located'
        else:
            row['location'], row['location_status'] = None, 'ambiguous'
            note = '沿已知直管找到多个类型兼容的原生焊口符号，请复核端点归属或人工定位。'
            if note not in row['review_notes']:
                row['review_notes'].append(note)
