"""Extract only native strokes proved to lie on a detail's visible geometry."""
from dataclasses import dataclass
from itertools import chain, combinations, pairwise
import math

from app.domain.branches import is_wall_branch
from app.domain.geometry import interpolate, projection, segment_distance, subtract
from app.domain.models import InputError, Point2, Point3, Sheet
from app.services.native_joint_ports import weld_necks
from app.services.native_port_geometry import axis_coverage, unit, wall_contours
from app.services.native_reducer_ports import taper_edges
from app.services.native_support_marks import dot, flow_strokes, tube_strokes
from app.services.paired_cut_dimensions import PaperAxis
from app.services.paired_cut_drawing import paper_location
from app.services.paired_cut_glyphs import cut_weld_paths, original_butt_marks
from app.services.plot_symbols import cross, native_weld_symbols, plate_faces


@dataclass(frozen=True)
class NativeSheet:
    sheet: Sheet
    tubes: tuple
    weld_paths: dict

    @classmethod
    def from_sheet(cls, sheet):
        tubes = tuple(chain(tube_strokes(sheet.plot, capture_paths=True, path_lengths=(10, 14, 18)),
                            flow_strokes(sheet.plot, capture_paths=True)))
        glyphs = {symbol['point']: symbol['paths'] for symbol in native_weld_symbols(sheet.plot, capture_paths=True)
                  if symbol.get('paths')}
        return cls(sheet, tubes, glyphs)


@dataclass(frozen=True)
class NativeDetail:
    page: int
    points: dict[Point3, Point2]
    paths: tuple
    anchor: Point2


def source_pages(detail, sheets):
    refs = {item.part.reference for item in detail.items if item.part.kind != 'pipe' and item.part.reference}
    return sorted({loc[0] for weld in detail.welds if (loc := paper_location(weld.row))}
                  | {sheet.number for sheet in sheets if any(hit.reference in refs for hit in sheet.hits)})


def shared_port_locations(item, welds):
    locations = {}
    for point in item.ports:
        matches = {loc for weld in welds if math.dist(weld.point, point) < .15 and (loc := paper_location(weld.row))}
        if not matches:
            if item.part.kind in {'tee', 'cross'} and point in item.part.branch_ports:
                continue
            if item.part.kind == 'flange' or is_wall_branch(item.part):
                continue
        if len(matches) != 1:
            return None
        locations[point], = matches
    pages = {page for page, _ in locations.values()}
    if len(pages) == 1:
        return next(iter(pages)), {world: point for world, (_, point) in locations.items()}
    return None


def clip_tube(path, axis, first, last):
    clipped, run = [], []
    for a, b in pairwise(path):
        left, right = axis.project(a)[0], axis.project(b)[0]
        if max(left, right) < first or min(left, right) > last:
            continue
        if left != right:
            fractions = sorted(((first-left)/(right-left), (last-left)/(right-left)))
            a, b = interpolate(a, b, max(0., fractions[0])), interpolate(a, b, min(1., fractions[1]))
        if a == b:
            continue
        if not run or math.dist(run[-1], a) > 1e-6:
            if run:
                clipped.append(run)
            run = [a]
        run.append(b)
    if run:
        clipped.append(run)
    return clipped


def traced_leg(native, axis):
    """A thin dimension stroke can't supply the coverage of a native tube."""
    intervals, paths = [], []
    for a, b, path in native.tubes:
        left, h = axis.project(a)
        right, k = axis.project(b)
        if max(abs(h), abs(k)) > .48:
            continue
        lo, hi = sorted((left, right))
        lo, hi = max(0., lo), min(axis.length, hi)
        if hi-lo <= .4:
            continue
        paths.extend(clip_tube(path, axis, lo, hi))
        intervals.append((lo, hi))
    return sorted(intervals), paths


def fully_drawn(intervals, length):
    last = 0.
    for lo, hi in intervals:
        if lo-last > .8:
            return False
        last = max(last, hi)
    return length-last <= .8 and axis_coverage(intervals, 0., length) >= length*.9


def pipe_paths(item, detail, native, points, viewpoint):
    a, b = item.ports
    pa, pb = points[a], points[b]
    expected = unit(projection(subtract(b, a), viewpoint))
    actual = unit(subtract(pb, pa))
    if not expected or not actual or dot(actual, expected) < .995 or math.dist(pa, pb) < 2:
        return None
    axis = PaperAxis(pa, pb)
    # An interior branch weld still references its original 3D position.
    for weld in detail.welds:
        if weld.point not in points:
            location = paper_location(weld.row)
            if not location or location[0] != native.sheet.number or segment_distance(location[1], pa, pb)[0] > .5:
                return None
            points[weld.point] = location[1]
    intervals, paths = traced_leg(native, axis)
    if fully_drawn(intervals, axis.length):
        return paths, interpolate(pa, pb, .5)
    return None


def fitting_centre(item, points, viewpoint, sheet):
    centres = set(point for leg in item.segments for point in leg) - set(item.ports)
    hits = {hit.point for hit in sheet.hits if hit.reference == item.part.reference}
    if len(centres) != 1 or len(hits) != 1:
        return None
    centre, = centres
    hit, = hits
    rays = [(paper, unit(projection(subtract(centre, world), viewpoint))) for world, paper in points.items()]
    if any(direction is None for _, direction in rays):
        return None
    choices = []
    for (a, da), (b, db) in combinations(rays, 2):
        determinant = cross(da, db)
        if abs(determinant) > .35:
            distance = cross(subtract(b, a), db)/determinant
            choices.append(tuple(p + distance*v for p, v in zip(a, da)))
    center = min(choices, key=lambda point: math.dist(hit, point)) if choices else hit
    if math.dist(hit, center) > 1.1:
        return None
    if all(abs(cross(subtract(center, paper), direction)) <= .35 and dot(subtract(center, paper), direction) > 1
           for paper, direction in rays):
        return center
    return None


def fitting_paths(item, native, points, viewpoint):
    kind = item.part.kind
    if kind == 'flange':
        return flange_paths(item, native.sheet, points, viewpoint)
    if kind == 'reducer':
        return reducer_paths(item, native.sheet, points)
    if kind not in {'tee', 'cross', 'elbow', 'bend'}:
        return None
    center = fitting_centre(item, points, viewpoint, native.sheet)
    if center is None:
        return None
    if len(points) < len(item.ports):
        missing = set(item.ports) - points.keys()
        if len(missing) != 1 or (tip := open_branch_tip(item, native, center, next(iter(missing)), viewpoint)) is None:
            return None
        points[next(iter(missing))] = tip
    paths, tips = [], []
    for paper in points.values():
        axis = PaperAxis(paper, center)
        intervals, leg = traced_leg(native, axis)
        if kind in {'tee', 'cross'}:
            if not fully_drawn(intervals, axis.length):
                return None
        else:
            if not intervals:
                return None
            last = max(hi for _, hi in intervals)
            if last < axis.length*.3 or axis.length-last < .7 or not fully_drawn(intervals, last):
                return None
            tips.append(axis.point(last, 0))
        paths.extend(leg)
    if tips:
        if len(tips) != 2 or (curve := isolated_bend_path(native.sheet.plot.paths, tips, center)) is None:
            return None
        paths.append(curve)
    return paths, center


def flange_paths(item, sheet, points, viewpoint):
    if len(item.ports) != 2 or not points:
        return None
    hits = {hit.point for hit in sheet.hits if hit.reference == item.part.reference}
    if len(hits) != 1:
        return None
    hit, = hits
    plates = plate_faces(sheet.plot, capture_paths=True)
    necks = list(weld_necks(sheet.plot, capture_paths=True)) if item.part.skey == 'FLWN' else None
    matches = {}
    for world, weld in points.items():
        other, = [port for port in item.ports if port != world]
        direction = unit(projection(subtract(other, world), viewpoint))
        if direction is None:
            continue
        for plate in plates:
            if abs(dot(plate['axis'], direction)) < .96:
                continue
            base, face = sorted(plate['faces'], key=lambda point: dot(point, direction))
            delta = subtract(face, weld)
            if not .15 < dot(delta, direction) < 11 or abs(cross(delta, direction)) > .5:
                continue
            if segment_distance(hit, weld, face)[0] > .9:
                continue
            if other in points and math.dist(points[other], face) > .45:
                continue
            if necks is None:
                paths = [plate['path']] if math.dist(weld, base) <= .48 else []
            else:
                candidates = [path for start, end, axis, path in necks if dot(axis, direction) < -.985
                              and math.dist(start, base) <= .36 and math.dist(end, weld) <= .85]
                paths = [plate['path'], *candidates] if len(candidates) == 1 else []
            if paths:
                identity = tuple(tuple(path) for path in paths)
                matches[identity] = other, face, paths, interpolate(base, face, .5)
    if len(matches) != 1:
        return None
    other, face, paths, centre = next(iter(matches.values()))
    points.setdefault(other, face)
    return paths, centre


def reducer_paths(item, sheet, points):
    if len(points) != 2:
        return None
    first, last = points.values()
    hits = {hit.point for hit in sheet.hits if hit.reference == item.part.reference}
    if len(hits) != 1 or segment_distance(next(iter(hits)), first, last)[0] > 1.2:
        return None
    choices = []
    for path in sheet.plot.paths:
        if len(path) not in (5, 6) or path[0] != path[-1]:
            continue
        for a, b in taper_edges(path):
            faces = sorted((interpolate(*a, .5), interpolate(*b, .5)))
            widths = sorted((math.dist(*a), math.dist(*b)))
            if (widths[0] >= .4 and widths[0]*1.4 < widths[1] <= 8
                    and all(math.dist(x, y) <= .85 for x, y in zip(sorted((first, last)), faces))):
                choices.append(path)
                break
    if len(choices) == 1:
        return choices, interpolate(first, last, .5)
    return None


def wall_fitting_paths(model, item, native, points):
    sheet = native.sheet
    hits = [hit.point for hit in sheet.hits if hit.reference == item.part.reference]
    if len(hits) != 1:
        return None
    contours = wall_contours(item.part, model, sheet, native_weld_symbols(sheet.plot),
                             hit_points=hits, capture_paths=True)
    shapes = [(root, tip, start, end, path) for root, tip, start, end, path in contours
              if all(world in (start, end) and math.dist(paper, root if world == start else tip) < .4
                     for world, paper in points.items())]
    if len(shapes) != 1:
        return None
    root, tip, start, end, path = shapes[0]
    points.setdefault(start, root)
    points.setdefault(end, tip)
    return [path], root


def open_branch_tip(item, native, center, point, viewpoint):
    from app.services.native_coordinate_anchors import coordinate_leaders

    # The third endpoint must have a source continuation leader on its native
    # leg. A pipe running past the fitting centre cannot serve as that leg.
    world_center = next(p for leg in item.segments for p in leg if p not in item.ports)
    direction = unit(projection(subtract(point, world_center), viewpoint))
    if not direction:
        return None
    terminals = [root for root, _ in coordinate_leaders(native.sheet.plot)]
    tips = set()
    for a, b, _ in native.tubes:
        for root, tip in ((a, b), (b, a)):
            along = unit(subtract(tip, root))
            if (math.dist(root, center) < .48 and along and dot(along, direction) > .995
                    and 2.5 < math.dist(center, tip) < 33. and
                    (shown := [p for p in terminals if math.dist(p, tip) < .38])):
                tips.update(shown)
    return tips.pop() if len(tips) == 1 else None


def isolated_bend_path(paths, tips, center):
    first, last = tips
    if math.dist(first, last) < 1:
        return None
    x, y = zip(first, last, center)
    left, bottom, right, top = min(x)-.7, min(y)-.7, max(x)+.7, max(y)+.7
    curves = [path for path in paths if len(path) >= 8 and
              all(left <= a <= right and bottom <= b <= top for a, b in path) and
              all(min(math.dist(tip, point) for point in path) <= .65 for tip in tips) and
              max(segment_distance(point, first, last)[0] for point in path) > .5]
    return curves[0] if len(curves) == 1 else None


def assembly_end(sheet, fixed, direction, world):
    from app.services.native_coordinate_anchors import coordinate_caption, coordinate_leaders

    choices = set()
    for root, tail in coordinate_leaders(sheet.plot):
        offset = subtract(root, fixed)
        if (2 < dot(offset, direction) < 35 and abs(cross(offset, direction)) <= .35
                and any(math.dist(point, world) <= 1. for point in coordinate_caption(sheet, tail, depth=21.))):
            choices.add(root)
    return choices.pop() if len(choices) == 1 else None


def extract_inline_assembly(model, detail, native_sheets):
    """Read native flange assemblies between proven ends and their own HITs."""
    if detail.cuts or not all(item.part.kind in {'flange', 'gasket', 'valve', 'instrument'}
                              for item in detail.items):
        return None
    world = set(point for item in detail.items for point in item.ports)
    if len(world) < 2:
        return None
    ends = max(combinations(sorted(world), 2), key=lambda pair: math.dist(*pair))
    if any(segment_distance(point, *ends)[0] > .15 for point in world):
        return None
    known = {}
    pages = set()
    for weld in detail.welds:
        if (location := paper_location(weld.row)) is None:
            return None
        page, paper = location
        pages.add(page)
        matched = [point for point in ends if math.dist(weld.point, point) < .15]
        if len(matched) != 1:
            return None
        known[matched[0]] = paper
    if len(pages) != 1:
        return None
    page, = pages
    if (native := native_sheets.get(page)) is None:
        return None
    viewpoint = model.options[41] if len(model.options) > 41 else 3
    direction = unit(projection(subtract(ends[1], ends[0]), viewpoint))
    if not direction:
        return None
    if len(known) == 1:
        fixed, = known
        target, = set(ends)-known.keys()
        offset = direction if fixed == ends[0] else tuple(-v for v in direction)
        if (point := assembly_end(native.sheet, known[fixed], offset, target)) is None:
            return None
        known[target] = point
    axis = PaperAxis(*(known[point] for point in ends))
    if axis.length < 2 or dot(axis.direction, direction) < .995:
        return None
    refs = {item.part.reference for item in detail.items if item.part.kind != 'gasket'}
    centers = {}
    for hit in native.sheet.hits:
        s, t = axis.project(hit.point)
        if hit.reference in refs and 0 < s < axis.length and abs(t) <= 1.:
            centers.setdefault(hit.reference, set()).add(hit.point)
        elif .9 < s < axis.length-.9 and abs(t) < 1.:
            return None
    if not refs or '' in refs or set(centers) != refs or any(len(points) != 1 for points in centers.values()):
        return None
    paths, intervals = [], []
    for path in native.sheet.plot.paths:
        projection_points = [axis.project(point) for point in path]
        stations, offsets = zip(*projection_points)
        first, last = min(stations), max(stations)
        reach = 2.2 if max(offsets)-min(offsets) >= 1.8 else .42
        if (first < -reach or last > axis.length+reach or max(map(abs, offsets)) > 5.4
                or min(offsets) > .65 or max(offsets) < -.65 or math.dist(*bounds_2d(path)) < .6):
            continue
        paths.append(path)
        if first < axis.length and last > 0.:
            intervals.append((max(0., first), min(axis.length, last)))
    if not fully_drawn(sorted(intervals), axis.length):
        return None
    points = {weld.point: known[min(ends, key=lambda end: math.dist(weld.point, end))] for weld in detail.welds}
    points.update(known)
    return NativeDetail(page, points, tuple(paths), axis.point(axis.length/2, 0.))


def bounds_2d(path):
    xs, ys = zip(*path)
    return (min(xs), min(ys)), (max(xs), max(ys))


def extract_native_detail(model, detail, native_sheets, *, weld_legend=None):
    if len(detail.items) != 1:
        return extract_inline_assembly(model, detail, native_sheets)
    item, = detail.items
    if len(item.ports) < 2 or (visible := shared_port_locations(item, detail.welds)) is None:
        return None
    page, points = visible
    if (native := native_sheets.get(page)) is None:
        return None
    viewpoint = model.options[41] if len(model.options) > 41 else 3
    if item.part.kind == 'pipe' and len(item.ports) == 2:
        extracted = pipe_paths(item, detail, native, points, viewpoint)
    elif is_wall_branch(item.part):
        extracted = wall_fitting_paths(model, item, native, points)
    else:
        extracted = fitting_paths(item, native, points, viewpoint)
    if extracted is None or any(weld.point not in points for weld in detail.welds):
        return None
    paths, anchor = extracted
    for weld in detail.welds:
        point = points[weld.point]
        marks = [path for center, path in native.weld_paths.items() if math.dist(center, point) <= .3]
        if len(marks) == 1:
            paths.extend(marks[0])
        elif weld.row['source'] == 'split' and item.part.kind == 'pipe':
            axis = PaperAxis(*(points[port] for port in item.ports))
            kind = weld.row.get('classification')
            legend = weld_legend(page, kind) if weld_legend is not None else None
            try:
                paths.extend(cut_weld_paths(native.sheet, axis, point, native.weld_paths, legend,
                                            prefer_legend=kind == 'field'))
            except InputError:
                return None
        else:
            paths.extend(path for paths_at_point in original_butt_marks(native.sheet, [point]).values()
                         for path in paths_at_point)
    return NativeDetail(page, points, tuple(paths), anchor)
