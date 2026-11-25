"""Verify fitting ports using the strokes forming the original PLT body."""
from collections import defaultdict
from itertools import combinations
import math

from app.domain.geometry import interpolate, point_key, projection, segment_distance, subtract
from app.services.native_joint_ports import DIRECT_HIT_METHODS
from app.services.native_port_geometry import axis_coverage, axis_intervals, unit
from app.services.plot_symbols import cross, has_dashed_butt_outline
from app.services.port_matching import compatible_symbol


def dot(a, b):
    return a[0]*b[0] + a[1]*b[1]


class FittingStrokes:
    """Index closed plotting strokes used by elbows and short port stems."""

    def __init__(self, plot):
        self.plot = plot
        self.stems = []
        self.bends = []
        for path in plot.paths:
            if len(path) < 8 or path[0] != path[-1]:
                continue
            xs, ys = zip(*path)
            left, right, bottom, top = min(xs), max(xs), min(ys), max(ys)
            size = math.hypot(right-left, top-bottom)
            if 1.5 <= size <= 20:
                self.stems.append((path, left, right, bottom, top))
            if len(path) >= 18 and 1.2 <= size <= 25:
                self.bends.append(path)
        self.stem_cache = {}
        self.measured_stems = {}

    def inward_ends(self, point, direction):
        key = point, direction
        if key in self.stem_cache:
            return self.stem_cache[key]
        ends = set()
        for path, left, right, bottom, top in self.stems:
            if not left-.32 <= point[0] <= right+.32 or not bottom-.32 <= point[1] <= top+.32:
                continue
            vectors = [subtract(vertex, point) for vertex in path]
            lateral = [cross(v, direction) for v in vectors]
            if max(map(abs, lateral)) > .48 or max(lateral)-min(lateral) < .12:
                continue
            axial = [dot(v, direction) for v in vectors]
            if not -.3 <= max(axial) <= .3 or not -15 <= min(axial) <= -1.4:
                continue
            distance = min(axial)
            ends.add(point_key(tuple(value+distance*delta for value, delta in zip(point, direction))))
        self.stem_cache[key] = ends
        return ends

    def connects_bend(self, first, second):
        if math.dist(first, second) < 1:
            return False
        for path in self.bends:
            if math.dist(path[0], first) <= .38:
                opposite = second
            elif math.dist(path[0], second) <= .38:
                opposite = first
            else:
                continue
            if not any(math.dist(point, opposite) <= .38 for point in path):
                continue
            if max(segment_distance(p, first, second)[0] for p in path) > .42:
                return True
        return False

    def port_stems(self, point):
        """Read a stroke's actual direction when the plate uses a schematic angle."""
        if point in self.measured_stems:
            return self.measured_stems[point]
        ends = set()
        for path, left, right, bottom, top in self.stems:
            if not left-.32 <= point[0] <= right+.32 or not bottom-.32 <= point[1] <= top+.32:
                continue
            far = max(path, key=lambda p: math.dist(point, p))
            direction = unit(subtract(point, far))
            if not direction:
                continue
            offsets = [subtract(p, point) for p in path]
            axial = [dot(offset, direction) for offset in offsets]
            length = -min(axial)
            if not 1.4 <= length <= 20 or max(axial) > .3:
                continue
            normal = (-direction[1], direction[0])
            outer = [dot(v, normal) for v, t in zip(offsets, axial) if t > -length/2]
            inner = [dot(v, normal) for v, t in zip(offsets, axial) if t <= -length/2]
            if not outer or not inner or max(map(abs, outer)) > .55 or max(inner)-min(inner) > .9:
                continue
            if max(outer)-min(outer) < .12 or max(inner)-min(inner) < .12:
                continue
            center = (min(inner)+max(inner))/2
            end = tuple(p-length*d+center*n for p, d, n in zip(point, direction, normal))
            ends.add(point_key(end))
        result = [(end, unit(subtract(point, end))) for end in sorted(ends)]
        self.measured_stems[point] = result
        return result

    def joins_to_center(self, point, center, direction):
        length = math.dist(point, center)
        if not any(math.dist(end, center) < .55 for end in self.inward_ends(point, direction)):
            return False
        intervals = axis_intervals(self.plot, center, direction, 0, length, .35)
        return axis_coverage(intervals, 0, length) >= length*.86


def bend_corner(first, second, a, b, *, symmetric=True):
    denominator = cross(a, b)
    if abs(denominator) < .24:
        return None
    delta = subtract(second, first)
    length_a = -cross(delta, b)/denominator
    length_b = cross(a, delta)/denominator
    if 2 < length_a < 23 and 2 < length_b < 23 and (not symmetric or abs(length_a-length_b) < 1.5):
        return tuple(value-length_a*v for value, v in zip(first, a))
    return None


def elbow_ports(directions, choices, hit, strokes, *, radius=20):
    a, b = directions
    for first in choices[0]:
        inner_first = strokes.inward_ends(first, a)
        if not inner_first:
            continue
        for second in choices[1]:
            corner = bend_corner(first, second, a, b)
            if corner is None or math.dist(corner, hit) > radius:
                continue
            if any(strokes.connects_bend(left, right) for left in inner_first
                   for right in strokes.inward_ends(second, b)):
                yield first, second


def schematic_elbow_ports(directions, choices, hit, strokes, known):
    # On an isometric sheet two distinct 3D arms can project onto the same ray.
    # In that case only an already verified port can disambiguate their order.
    overlapping = dot(*directions) > .995
    if overlapping and not any(known):
        return
    thresholds = tuple(.76 if overlapping and not location else .99 for location in known)
    stems = [[(point, end, axis) for point in options for end, axis in strokes.port_stems(point)
              if axis and dot(axis, direction) > threshold]
             for options, direction, threshold in zip(choices, directions, thresholds)]
    for first, inner_a, a in stems[0]:
        for second, inner_b, b in stems[1]:
            corner = bend_corner(first, second, a, b, symmetric=not overlapping)
            if corner is None or math.dist(corner, hit) > 9:
                continue
            if strokes.connects_bend(inner_a, inner_b):
                yield (first, second), (a, b) if overlapping else None


def tee_ports(directions, choices, hit, strokes):
    run_a, run_b, branch = directions
    if dot(run_a, run_b) > -.995 or abs(cross(run_a, branch)) < .24:
        return
    for first in choices[0]:
        for second in choices[1]:
            delta = subtract(first, second)
            half = dot(delta, run_a)/2
            if not 2 < half < 20 or abs(cross(delta, run_a)) > .24:
                continue
            center = interpolate(first, second, .5)
            if math.dist(center, hit) > 16:
                continue
            if not strokes.joins_to_center(first, center, run_a) or not strokes.joins_to_center(second, center, run_b):
                continue
            for tip in choices[2]:
                branch_delta = subtract(tip, center)
                if not 2 < dot(branch_delta, branch) < 20 or abs(cross(branch_delta, branch)) > .24:
                    continue
                if strokes.joins_to_center(tip, center, branch):
                    yield first, second, tip


def tee_geometry_ports(part, center):
    # Travel order can arrive at a tee through its side branch. Use the unique
    # straight pair for matching its paper contour, independent of traversal.
    if len(part.ports) != 3:
        return ()
    directions = [unit(subtract(port, center)) for port in part.ports]
    straight = [(a, b) for a, b in combinations(range(3), 2)
                if directions[a] and directions[b] and sum(x*y for x, y in zip(directions[a], directions[b])) < -.995]
    if len(straight) != 1:
        return ()
    a, b = straight[0]
    return [part.ports[index] for index in (a, b, 3-a-b)]


def dashed_tee_run(directions, choices, hit, strokes, known):
    fixed = 0 if known[0] else 1
    direction = directions[fixed]
    if len(choices[fixed]) != 1:
        return
    point = choices[fixed][0]
    offset = subtract(point, hit)
    if not 2 < dot(offset, direction) < 20 or abs(cross(offset, direction)) > .16:
        return
    opposite = point_key(tuple(2*c-p for c, p in zip(hit, point)))
    if (strokes.joins_to_center(point, hit, direction)
            and strokes.joins_to_center(opposite, hit, directions[1-fixed])
            and has_dashed_butt_outline(strokes.plot, opposite)):
        yield (point, opposite) if fixed == 0 else (opposite, point)


def locate_joined_fitting_ports(model, sheets, welds, sheet_indexes, axis_check):
    """Use both HITs on a straight fitting-to-fitting joint rendered at a schematic angle."""
    parts = {part.id: part for part in model.components}
    for row in welds:
        if row.get('location') or row['kind'] != 'bw' or row['source'] != 'connection':
            continue
        if any(candidate.get('method') in DIRECT_HIT_METHODS for candidate in row['location_candidates']):
            continue
        joined = [parts[key] for key in row['component_ids']]
        if len(joined) != 2 or any(part.kind not in {'tee', 'cross'} or not part.reference or not part.segments
                                  for part in joined):
            continue
        a, b = joined
        if a.reference == b.reference:
            continue
        centers = [part.segments[0][1] for part in joined]
        gap, fraction = segment_distance(row['xyz_mm'], *centers)
        if gap > .15 or not 0 < fraction < 1:
            continue
        choices = {}
        for sheet in sheets:
            hits, symbols, offset, verified = sheet_indexes[sheet.number]
            first, second = hits.get(a.reference, []), hits.get(b.reference, [])
            if not verified or len(first) != 1 or len(second) != 1:
                continue
            start, end = [tuple(p+d for p, d in zip(values[0].point, offset)) for values in (first, second)]
            if not axis_check(sheet.plot, start, end):
                continue
            for symbol in symbols:
                if not compatible_symbol(symbol, row['kind']):
                    continue
                point = symbol['point']
                gap, fraction = segment_distance(point, start, end)
                if gap > .18 or not 0 < fraction < 1 or min(math.dist(point, start), math.dist(point, end)) < 1:
                    continue
                choices[sheet.number, *point_key(point)] = {
                    'page': sheet.number, 'x_mm': point[0], 'y_mm': point[1],
                    'method': 'native-joined-fitting-axis', 'references': [a.reference, b.reference],
                }
        if len(choices) == 1:
            location = next(iter(choices.values()))
            row.update(location=location, location_status='located', location_candidates=[location])


def locate_fitting_ports(model, sheets, welds, sheet_indexes, *, blocked=(), overlapping_only=False):
    by_part = defaultdict(list)
    occupied = defaultdict(list)
    for row in welds:
        for part_id in row['component_ids']:
            by_part[part_id].append(row)
        if (location := row.get('location')):
            occupied[location['page'], *point_key((location['x_mm'], location['y_mm']))].append(row['xyz_mm'])
    strokes_by_page = {}
    proposals = defaultdict(dict)
    paper_directions = {}
    for part in model.components:
        if not part.reference or not part.segments:
            continue
        center = part.segments[0][1]
        if part.kind in {'elbow', 'bend'} and len(part.ports) == 2:
            ports, match = part.ports, elbow_ports
        elif part.kind == 'tee' and (ports := tee_geometry_ports(part, center)):
            match = tee_ports
        else:
            continue
        by_port = [[r for r in by_part[part.id] if r['source'] != 'split' and math.dist(r['xyz_mm'], port) < .15]
                   for port in ports]
        if match is tee_ports and not by_port[2] and all(len(members) == 1 for members in by_port[:2]):
            run_rows = [members[0] for members in by_port[:2]]
            missing = [row for row in run_rows if not row.get('location')]
            if (len(missing) == 1 and missing[0]['kind'] == 'bw' and missing[0]['source'] == 'explicit'
                    and abs(math.dist(ports[0], center)-math.dist(ports[1], center)) <= .15):
                ports, by_port, match = ports[:2], by_port[:2], dashed_tee_run
        if any(len(rows) != 1 for rows in by_port):
            continue
        rows = [members[0] for members in by_port]
        if all(row.get('location') for row in rows):
            continue
        known_locations = [row.get('location') for row in rows]
        elbow_radius = 28 if any(loc and loc.get('method') == 'native-reducer-outline-ports' for loc in known_locations) else 20
        if any(row['weld_id'] in blocked or (not row.get('location') and any(
                c.get('method') in DIRECT_HIT_METHODS for c in row.get('location_candidates', []))) for row in rows):
            continue
        directions = [unit(projection(subtract(port, center), model.options[41])) for port in ports]
        if any(direction is None for direction in directions):
            continue
        if overlapping_only and (match is not elbow_ports or dot(*directions) <= .995):
            continue
        bodies = {}
        alternatives = defaultdict(set)
        for sheet in sheets:
            hits, symbols, _, _ = sheet_indexes[sheet.number]
            anchors = hits.get(part.reference, ())
            if len(anchors) != 1:
                continue
            hit = anchors[0].point
            choices = []
            for row in rows:
                known = row.get('location')
                options = []
                for symbol in symbols:
                    p = symbol['point']
                    # Some native plots draw socket elbows with the same filled glyph as butt welds.
                    # Only accept it here, where both arms must join the same verified curve.
                    socket_dot = match is elbow_ports and row['kind'] == 'sw' and symbol['kind'] == 'native-filled-butt-symbol'
                    if math.dist(p, hit) > 41 or not (socket_dot or compatible_symbol(symbol, row['kind'])):
                        continue
                    if known and (known['page'] != sheet.number or math.dist(p, (known['x_mm'], known['y_mm'])) > .2):
                        continue
                    if any(math.dist(row['xyz_mm'], xyz) > .15 for xyz in occupied.get((sheet.number, *point_key(p)), ())):
                        continue
                    options.append(p)
                choices.append(options)
            if match is not dashed_tee_run and not all(choices):
                continue
            if sheet.number not in strokes_by_page:
                strokes_by_page[sheet.number] = FittingStrokes(sheet.plot)
            strokes = strokes_by_page[sheet.number]
            if match is dashed_tee_run:
                candidates = dashed_tee_run(directions, choices, hit, strokes, known_locations)
            elif match is elbow_ports:
                candidates = elbow_ports(directions, choices, hit, strokes, radius=elbow_radius)
            else:
                candidates = tee_ports(directions, choices, hit, strokes)
            for points in candidates:
                if any(math.dist(xyz, row['xyz_mm']) > .15 for row, point in zip(rows, points)
                       for xyz in occupied.get((sheet.number, *point_key(point)), ())):
                    continue
                bodies[(sheet.number, points)] = None
            if match is elbow_ports:
                for points, axes in schematic_elbow_ports(directions, choices, hit, strokes, known_locations):
                    alternatives[(sheet.number, points)].add(axes)
            if len(bodies) > 1:
                break
        if not bodies:
            bodies = {key: next(iter(axes)) if len(axes) == 1 else None for key, axes in alternatives.items()}
        if len(bodies) != 1:
            continue
        (page, points), axes = next(iter(bodies.items()))
        for index, (row, point) in enumerate(zip(rows, points)):
            if not row.get('location'):
                identity = (page, *point_key(point))
                proposals[row['weld_id']][identity] = {
                    'page': page, 'x_mm': point[0], 'y_mm': point[1],
                    'method': 'native-dashed-tee-run' if match is dashed_tee_run else 'native-fitting-stroke-ports',
                    'references': [part.reference],
                }
                if axes:
                    paper_directions[row['weld_id'], identity] = (unit(subtract(ports[index], center)), axes[index])
    port_directions = {}
    for row in welds:
        choices = list(proposals.get(row['weld_id'], {}).values())
        if len(choices) == 1:
            location = choices[0]
            row.update(location=location, location_status='located', location_candidates=choices)
            key = row['weld_id'], (location['page'], *point_key((location['x_mm'], location['y_mm'])))
            if key in paper_directions:
                port_directions[row['weld_id']] = paper_directions[key]
    return port_directions
