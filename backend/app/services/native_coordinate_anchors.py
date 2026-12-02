"""Read native coordinate leaders at the end of a proven straight tube."""
from collections import defaultdict
import math
import re

import pymupdf

from app.domain.geometry import interpolate, point_key, projection, segment_distance, subtract
from app.domain.models import InputError, Plot
from app.rendering.plt_pdf import PT, draw_plt_base
from app.services.native_port_geometry import axis_intervals, unit
from app.services.paired_cut_table import OCR_DIGITS, plot_words


def caption_points(words):
    fields = defaultdict(set)
    for word in words:
        match = re.fullmatch(r'(EL|[EWNS])([+-]?[0-9Il|OS]*)', word.text.upper())
        if not match:
            continue
        axis, inline = match.groups()
        x, y = word.center
        if inline:
            values = [inline]
        else:
            later = sorted((token for token in words if abs(token.center[1]-y) <= 1.1
                            and .1 < token.box[0]-word.box[2] < 7.), key=lambda token: token.box[0])
            values = [later[0].text] if later else []
            if len(later) >= 2 and later[0].text in {'+', '-'}:
                values = [later[0].text+later[1].text]
        for value in values:
            number = value.translate(OCR_DIGITS)
            if re.fullmatch(r'[+-]?\d+', number):
                index = 2 if axis == 'EL' else 0 if axis in {'E', 'W'} else 1
                fields[index].add((word.box[0], y, int(number)*(-1 if axis in {'W', 'S'} else 1)))
    return {(e, n, z) for x, y, e in fields[0] for xx, yy, n in fields[1] for xxx, yyy, z in fields[2]
            if max(x, xx, xxx)-min(x, xx, xxx) <= 1.8 and 1.8 < y-yy < 6.5 and 1.8 < yy-yyy < 6.5}


def coordinate_caption(sheet, tail, *, depth=13.):
    x, y = tail
    candidates = set()
    for left, right in ((x+.25, x+32.), (x-32., x-.25)):
        low, high = y-depth, y+5.5
        source = [[(a-left+3., b-low+3.) for a, b in (start, stop)]
                  for start, stop in sheet.plot.segments
                  if all(left <= px <= right and low <= py <= high for px, py in (start, stop))]
        if len(source) < 16:
            continue
        width, height = right-left+6., high-low+6.
        with pymupdf.open() as document:
            page = document.new_page(width=width*PT, height=height*PT)
            draw_plt_base(page, Plot(width, height, source, [], 0), stroke_mm=.19)
            for dpi in (340, 460):
                try:
                    words = plot_words(page, (left-3., low-3.), dpi=dpi)
                except InputError:
                    break
                recognized = caption_points(words)
                if recognized:
                    candidates.update(recognized)
                    break
    return candidates


def coordinate_leaders(plot):
    for head, leader in zip(plot.paths, plot.paths[1:]):
        if len(head) != 3 or len(leader) not in {2, 3} or head[1] != leader[0]:
            continue
        a, tip, b = head
        tail = leader[-1]
        arrow = unit(subtract(leader[1], tip))
        arms = [subtract(point, tip) for point in (a, b)]
        if (arrow and 2.5 <= math.dist(tip, tail) <= 62.
                and all(1.1 <= math.hypot(*arm) <= 3.5 and sum(a*b for a, b in zip(arm, arrow)) > 1.
                        for arm in arms)):
            yield tip, tail


def labelled_pipe_controls(model, sheets, ends, controls, axis_check, cache):
    """Use a coordinate caption only when its leader hits the same native tube."""
    start, end = ends
    world_axis = unit(subtract(end, start))
    paper_axis = unit(projection(world_axis, model.options[41])) if world_axis else None
    if paper_axis is None:
        return []
    found = defaultdict(dict)
    for page, anchors in controls.items():
        sheet = sheets[page]
        leaders = list(coordinate_leaders(sheet.plot))
        for position, loc in anchors:
            origin = loc['x_mm'], loc['y_mm']
            for tip, tail in leaders:
                vx, vy = subtract(tip, origin)
                along = vx*paper_axis[0]+vy*paper_axis[1]
                if abs(along) < 4. or abs(vx*paper_axis[1]-vy*paper_axis[0]) > .33:
                    continue
                # The leader must finish at a drawn pipe edge or face. A note on
                # a nearby dimension rail cannot establish a pipe coordinate.
                direction = unit((vx, vy))
                distance = math.hypot(vx, vy)
                intervals = axis_intervals(sheet.plot, origin, direction, 0., distance+4., .25, minimum_length=3.)
                if (not intervals or max(stop for _, stop in intervals) > distance+.55
                        or abs(max(stop for _, stop in intervals)-distance) > .55
                        or not axis_check(sheet.plot, origin, tip)):
                    continue
                key = page, tail
                if key not in cache:
                    cache[key] = coordinate_caption(sheet, tail)
                for xyz in cache[key]:
                    gap, at = segment_distance(xyz, start, end)
                    if gap > .9 or (at-position)*along <= 0 or abs(at-position)*math.dist(start,end) < 1.:
                        continue
                    point = tuple(interpolate(start, end, at))
                    if min(math.dist(point, start), math.dist(point, end)) < .9:
                        point = tuple(min(ends, key=lambda known: math.dist(point, known)))
                    found[point_key(point)].setdefault(page, set()).add(tip)
    return [(xyz, {'page':page, 'x_mm':tip[0], 'y_mm':tip[1],
                   'method':'native-pipe-coordinate-leader', 'references':[]})
            for xyz, by_page in found.items()
            if len(by_page) > 1 or min(math.dist(xyz, start), math.dist(xyz, end)) <= .03
            for page, tips in by_page.items() if len(tips) == 1 for tip in tips]
