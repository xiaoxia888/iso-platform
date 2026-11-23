"""Cross-check port glyphs whose PLT style differs from their IDF connection type."""
from collections import defaultdict
import math

from app.domain.geometry import interpolate, point_key, projection, subtract
from app.services.native_port_geometry import outward_axis_evidence, unit
from app.services.plot_symbols import cross, plate_faces


DIRECT_HIT_METHODS = {'native-weld-point-HIT', 'explicit-IDF-weld-HIT'}


def opposite_port(part, point):
    if len(part.ports) != 2:
        return None
    distances = [math.dist(port, point) for port in part.ports]
    if min(distances) < .15 < max(distances):
        return part.ports[distances.index(max(distances))]
    return None


def flange_points(plot, plates, hits, symbols, direction, *, hit_radius=2.5):
    """A filled dot is valid on the socket face of a referenced flange."""
    filled = [symbol['point'] for symbol in symbols if symbol['kind'] == 'native-filled-butt-symbol']
    for plate in plates:
        if abs(sum(a*b for a, b in zip(plate['axis'], direction))) < .965:
            continue
        middle = interpolate(*plate['faces'], .5)
        if not any(math.dist(hit, middle) < hit_radius for hit in hits):
            continue
        # The source weld lies on the pipe side; the other plate face seals
        # against the gasket or flange and must not receive its label.
        outer = max(plate['faces'], key=lambda point: sum(a*b for a, b in zip(point, direction)))
        for point in filled:
            if math.dist(point, outer) < .32 and outward_axis_evidence(plot, point, direction):
                yield point


def threaded_points(weld, part_rows, opposite, hits, symbols, page, direction):
    """Recognize a short fitting that places its HIT on an explicit SC port."""
    peers = [row for row in part_rows if row is not weld and row['kind'] in {'sw', 'tap'}
             and math.dist(row['xyz_mm'], opposite) < .15 and row.get('location')
             and row['location']['page'] == page and row['location_status'] == 'located']
    if len(peers) != 1:
        return
    anchor = (peers[0]['location']['x_mm'], peers[0]['location']['y_mm'])
    socket_points = [symbol['point'] for symbol in symbols if 'socket-symbol' in symbol['kind']]
    if not any(math.dist(anchor, point) < .18 for point in socket_points):
        return
    for point in socket_points:
        delta = subtract(point, anchor)
        along = sum(a*b for a, b in zip(delta, direction))
        if 1 < along < 8 and abs(cross(delta, direction)) < .28 and any(math.dist(point, hit) < .22 for hit in hits):
            yield point


def locate_port_variants(model, sheets, welds, sheet_indexes, *, blocked=()):
    parts = {part.id: part for part in model.components}
    part_rows = defaultdict(list)
    for weld in welds:
        for key in weld['component_ids']:
            part_rows[key].append(weld)
    plates_by_page = {}
    for weld in welds:
        if weld.get('location') or weld['weld_id'] in blocked or weld['source'] == 'split':
            continue
        if any(p.get('method') in DIRECT_HIT_METHODS for p in weld.get('location_candidates', [])):
            continue
        choices = {}
        for key in weld['component_ids']:
            part = parts[key]
            socket_flange = weld['kind'] == 'sw' and part.kind == 'flange' and part.skey == 'FLSW'
            threaded_fitting = weld['kind'] == 'scw' and weld['source'] == 'explicit' and part.kind == 'misc'
            if not part.reference or not (socket_flange or threaded_fitting):
                continue
            opposite = opposite_port(part, weld['xyz_mm'])
            if opposite is None:
                continue
            direction = unit(projection(subtract(weld['xyz_mm'], opposite), model.options[41]))
            if direction is None:
                continue
            for sheet in sheets:
                hits, symbols, offset, _ = sheet_indexes[sheet.number]
                anchors = [tuple(a+b for a, b in zip(hit.point, offset)) for hit in hits.get(part.reference, [])]
                if not anchors:
                    continue
                if socket_flange:
                    if sheet.number not in plates_by_page:
                        plates_by_page[sheet.number] = plate_faces(sheet.plot)
                    points = flange_points(sheet.plot, plates_by_page[sheet.number], anchors, symbols, direction)
                    method = 'native-socket-flange-port'
                else:
                    points = threaded_points(weld, part_rows[key], opposite, anchors, symbols, sheet.number, direction)
                    method = 'native-threaded-fitting-port'
                for point in points:
                    choices[(sheet.number, *point_key(point))] = {
                        'page': sheet.number, 'x_mm': point[0], 'y_mm': point[1],
                        'method': method, 'references': [part.reference],
                    }
        if choices:
            candidates = list(choices.values())
            weld.update(location_candidates=candidates,
                        location=candidates[0] if len(candidates) == 1 else None,
                        location_status='located' if len(candidates) == 1 else 'ambiguous')
