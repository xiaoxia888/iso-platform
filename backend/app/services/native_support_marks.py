"""Native PLT geometry used to confirm support locations."""
import math

from app.domain.geometry import interpolate, point_key, subtract
from app.services.native_port_geometry import axis_evidence, unit
from app.services.plot_symbols import cross


def dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def tube_strokes(plot, *, capture_paths=False, path_lengths=(10, 18)):
    for path in plot.paths:
        if len(path) not in path_lengths or path[0] != path[-1]:
            continue
        start = path[0]
        far = max(path, key=lambda p: math.dist(p, start))
        axis = unit(subtract(far, start))
        if axis is None:
            continue
        offsets = [subtract(p, start) for p in path]
        lengths = [dot(v, axis) for v in offsets]
        width_limit = 1.1 if len(path) == 14 else .75
        if max(lengths) < 2 or min(lengths) < -.35 or max(abs(cross(v, axis)) for v in offsets) > width_limit:
            continue
        end_points = [p for p, t in zip(path, lengths) if t >= max(lengths)-.42]
        if len(end_points) < 3:
            continue
        end = tuple((min(values)+max(values))/2 for values in zip(*end_points))
        yield (start, end, path) if capture_paths else (start, end)


def flow_strokes(plot, *, capture_paths=False):
    """Read a native tube stroke whose pen path starts with a filled flow arrow."""
    for path in plot.paths:
        if len(path) < 26:
            continue
        base = path[0]
        joins = [i for i in range(12, len(path)-9) if path[i] == base]
        if len(joins) != 1:
            continue
        join = joins[0]
        tip = path[join+1]
        if not 3. <= (rise := math.dist(base, tip)) <= 10.:
            continue
        axis = unit(subtract(tip, base))
        head = [subtract(p, base) for p in path[:join]]
        width = [cross(v, axis) for v in head]
        if (min(dot(v, axis) for v in head) < -1.2
                or max(dot(v, axis) for v in head) > rise+.4
                or not -3. <= min(width) <= -.6 or not .6 <= max(width) <= 3.):
            continue
        tail = [subtract(p, tip) for p in path[join+1:]]
        distance = max(dot(v, axis) for v in tail)
        if (distance >= 3. and min(dot(v, axis) for v in tail) >= -.45
                and max(abs(cross(v, axis)) for v in tail) <= .58):
            end = tuple(p+direction*distance for p, direction in zip(tip, axis))
            yield (base, end, path) if capture_paths else (base, end)


def joins_tube_strokes(strokes, point, direction):
    sides = set()
    for stroke in strokes:
        for start, end in (stroke, stroke[::-1]):
            if math.dist(point, start) > .28:
                continue
            axis = unit(subtract(end, start))
            alignment = dot(axis, direction)
            if abs(alignment) > .99:
                sides.add(alignment > 0)
    return len(sides) == 2


def bar_points(plot, direction, hits, *, radius=6):
    bars = []
    for path in plot.paths:
        if len(path) != 2 or not 3 <= (length := math.dist(*path)) <= 4.3:
            continue
        if abs(cross(subtract(path[1], path[0]), direction)) > length*.06:
            continue
        middle = interpolate(*path, .5)
        if any(math.dist(middle, hit) < radius+2 for hit in hits):
            bars.append((middle, length))
    points = {}
    for index, (a, length) in enumerate(bars):
        for b, other in bars[index+1:]:
            if abs(length-other) > .15 or not 3.7 <= math.dist(a, b) <= 4.3:
                continue
            if abs(cross(subtract(b, a), direction)) < 2.5:
                continue
            point = interpolate(a, b, .5)
            if any(math.dist(point, hit) <= radius for hit in hits):
                points[point_key(point)] = point
    return [p for p in points.values() if axis_evidence(plot, p, direction)]


def has_separate_callouts(plot, point):
    """A support cluster can use several arrow leaders at the same plate port."""
    leaders = set()
    for i, head in enumerate(plot.paths[:-1]):
        if len(head) != 3 or math.dist(head[1], point) > .2:
            continue
        tail = plot.paths[i+1]
        if len(tail) != 3 or math.dist(tail[0], point) > .2:
            continue
        delta = subtract(tail[1], tail[0])
        if not 4 <= math.hypot(*delta) < 70 or abs(tail[1][1]-tail[2][1]) > .1:
            continue
        axis = unit(delta)
        offsets = [subtract(p, head[1]) for p in (head[0], head[2])]
        if all(1 < dot(v, axis) < 3 and abs(cross(v, axis)) < .8 for v in offsets):
            leaders.add(point_key(tail[-1], 1))
    return len(leaders) >= 2
