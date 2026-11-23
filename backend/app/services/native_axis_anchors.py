"""Recognize support anchors independently from their raw component hotspots."""
from collections import defaultdict
import math

from app.domain.branches import is_wall_branch
from app.domain.geometry import point_key, projection, segment_distance, subtract
from app.services.native_port_geometry import unit, wall_contours
from app.services.native_support_marks import bar_points, has_separate_callouts, joins_tube_strokes, tube_strokes
from app.services.plot_symbols import native_weld_symbols


def support_axes(model, root, pipes):
    axes = {}
    for pipe in pipes:
        if segment_distance(root, *pipe.ports)[0] >= .15:
            continue
        if (direction := unit(projection(subtract(pipe.ports[1], pipe.ports[0]), model.options[41]))):
            axes[point_key(direction, 4)] = direction
    return list(axes.values())


def support_controls(model, sheets):
    groups = defaultdict(list)
    for part in model.components:
        if part.kind == 'support' and len(part.ports) == 1 and part.reference:
            groups[tuple(part.ports[0])].append(part.reference)
    if not groups:
        return []
    pipes = [part for part in model.components if part.kind == 'pipe' and len(part.ports) == 2]
    walls = defaultdict(list)
    for part in model.components:
        if is_wall_branch(part) and part.segments:
            walls[point_key(part.segments[0][1])].append(part)
    hits_by_page = defaultdict(set)
    for sheet in sheets:
        for hit in sheet.hits:
            hits_by_page[sheet.number, hit.reference].add(hit.point)
    tubes_by_page, symbols_by_page = {}, {}
    proposals = defaultdict(dict)
    for root, refs in groups.items():
        directions = support_axes(model, root, pipes)
        if not directions:
            continue
        attached_walls = walls.get(point_key(root), ())
        for sheet in sheets:
            native = {ref: hits_by_page.get((sheet.number, ref), set()) for ref in refs}
            hits = set().union(*native.values())
            if len(hits) != 1:
                continue
            choices = proposals[root]
            def offer(point, method):
                choices[sheet.number, *point_key(point)] = {'page': sheet.number, 'x_mm': point[0], 'y_mm': point[1],
                                                            'method': method, 'references': list(dict.fromkeys(refs))}
            for direction in directions:
                for point in bar_points(sheet.plot, direction, hits):
                    offer(point, 'native-support-bar-pair')
            if any(key[0] == sheet.number for key in choices):
                continue
            if attached_walls and sum(bool(value) for value in native.values()) >= 2:
                if sheet.number not in symbols_by_page:
                    symbols_by_page[sheet.number] = native_weld_symbols(sheet.plot)
                for wall in attached_walls:
                    if (sheet.number, wall.reference) not in hits_by_page:
                        continue
                    for point, _, *_ in wall_contours(wall, model, sheet, symbols_by_page[sheet.number]):
                        if math.dist(point, next(iter(hits))) <= 65 and has_separate_callouts(sheet.plot, point):
                            offer(point, 'native-support-shared-callouts')
                continue
            if attached_walls or sum(any(math.dist(root, p) < .15 for p in pipe.ports) for pipe in pipes) != 2:
                continue
            if sheet.number not in tubes_by_page:
                tubes_by_page[sheet.number] = list(tube_strokes(sheet.plot))
            for direction in directions:
                for point in bar_points(sheet.plot, direction, hits, radius=36):
                    if joins_tube_strokes(tubes_by_page[sheet.number], point, direction):
                        offer(point, 'native-support-bar-pair')
    owners = defaultdict(set)
    for root, choices in proposals.items():
        for key in choices:
            owners[key].add(root)
    return [(root, location) for root, choices in proposals.items() if len(choices) == 1
            for key, location in choices.items() if len(owners[key]) == 1]
