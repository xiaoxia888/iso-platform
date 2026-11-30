"""Read the original dimension and piece tag in their local paper coordinates."""
from dataclasses import dataclass
from itertools import product
import math

import pymupdf

from app.domain.models import InputError, Plot
from app.rendering.plt_pdf import PT, draw_plt_base
from app.services.native_port_geometry import axis_evidence
from app.services.paired_cut_table import OCR_DIGITS, TABLE_ID, plot_words
from app.services.plot_symbols import dashed_butt_paths, native_weld_symbols


def bounds(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def corners(box):
    return list(product((box[0], box[2]), (box[1], box[3])))


def region_words(sheet, axis, box, *, rotate=True):
    """Read only pen strokes belonging to the requested band of the sheet."""
    left, bottom, right, top = box
    x0, y0, x1, y1 = box if rotate else bounds(axis.point(*point) for point in corners(box))
    pad = 5.
    paths = []
    for a, b in sheet.plot.segments:
        projected = axis.project(a), axis.project(b)
        if all(left <= x <= right and bottom <= y <= top for x, y in projected):
            paths.append([(x-x0+pad, y-y0+pad) for x, y in (projected if rotate else (a, b))])
    if not paths:
        return []
    width, height = x1-x0+2*pad, y1-y0+2*pad
    with pymupdf.open() as document:
        page = document.new_page(width=width*PT, height=height*PT)
        draw_plt_base(page, Plot(width, height, paths, [], 0), stroke_mm=.145)
        return plot_words(page, (x0-pad, y0-pad), dpi=350)


def printed_dimension(sheet, dimension):
    axis = dimension.axis
    left, bottom, right, top = bounds(axis.project(point) for point in dimension.label_box)
    if sheet.base_pdf:
        with pymupdf.open(sheet.base_pdf) as document:
            words = plot_words(document[sheet.pdf_page], sheet.pdf_offset)
        candidates = [word.text for word in words for x, y in [axis.project(word.center)]
                      if left < x < right and bottom < y < top and word.text.isascii() and word.text.isdigit()]
        if len(candidates) == 1:
            return int(candidates[0])
    words = region_words(sheet, axis, (left-.5, bottom-.5, right+.5, top+.5))
    values = [word.text.translate(OCR_DIGITS) for word in words]
    numbers = [int(value) for value in values if value.isascii() and value.isdigit()]
    return numbers[0] if len(numbers) == 1 else None


@dataclass(frozen=True)
class MaterialMark:
    origin: tuple
    paths: tuple
    reach: float
    depth: float


@dataclass(frozen=True)
class PieceTag:
    child: int
    box: tuple
    height: float
    direction: tuple
    material: MaterialMark | None


def material_frame(plot, word, project, to_paper):
    """Read the adjacent material box and lettering from the same pen stream."""
    matches = []
    for index, path in enumerate(plot.paths):
        if len(path) != 5 or path[0] != path[-1]:
            continue
        frame = tuple(map(project, path))
        left, low, right, high = bounds(frame)
        if not (word.box[2]-1 < left < word.box[2]+6 and abs((low+high)/2-word.center[1]) < 2.6
                and 1.8 <= right-left <= 12 and 2.8 <= high-low <= 6.5):
            continue
        if any(min(abs(x-x0), abs(y-y0)) > .18 for (x0, y0), (x, y) in zip(frame, frame[1:])):
            continue
        preceding = [(raw, tuple(map(project, raw))) for raw in plot.paths[max(0, index-12):index]]
        angle_ends = [b for _, line in preceding if len(line) == 3
                      for (a, p), (b, q), (c, r) in [line]
                      if abs(a-c) < .2 and b-max(a, c) > .55 and min(p, r) < q < max(p, r)
                      and abs(p-r) >= 1 and .6 < left-b < 4.
                      and abs(b-word.box[2]) < 3 and abs(q-(low+high)/2) < 1.35]
        if len(angle_ends) != 1:
            continue
        letters = [(raw, line) for raw, line in preceding
                   if all(left+.25 < x < right-.25 and low+.25 < y < high-.25 for x, y in line)]
        if not letters:
            raise InputError('原图件号的材料框内缺少可复用的编号笔画。')
        _, base, _, cap = bounds(point for _, line in letters for point in line)
        center = (base+cap)/2
        origin = to_paper((angle_ends[0], center))
        mark = MaterialMark(origin, (*(raw for raw, _ in letters), path),
                            right-angle_ends[0], max(high-center, center-low))
        matches.append((mark, cap-base, path))
    if len(matches) > 1:
        raise InputError('原图件号旁的材料框无法唯一对应。')
    return matches[0] if matches else (None, word.box[3]-word.box[1], ())


def matching_piece_tag(sheet, axis, number, boundaries):
    def match(words, rotate):
        candidates = []
        for word in words:
            identity = TABLE_ID.fullmatch(word.text)
            if not identity or identity[1].translate(OCR_DIGITS) != number:
                continue
            projected = word.center if rotate else axis.project(word.center)
            along, across = projected
            if not 0 < along < axis.length or not .9 <= abs(across) < 22:
                continue
            # A callout close to a new boundary cannot identify its child piece.
            projected_box = word.box if rotate else bounds(axis.project(point) for point in corners(word.box))
            clearance = max((projected_box[2]-projected_box[0])/2+.3, min(5., abs(across)/2))
            intervals = [index for index, (low, high) in enumerate(zip(boundaries, boundaries[1:]))
                         if low+clearance < along < high-clearance]
            if intervals:
                candidates.append((intervals[0], word))
        if len(candidates) != 1:
            return None
        child, word = candidates[0]
        project = axis.project if rotate else lambda point: point
        to_paper = (lambda point: axis.point(*point)) if rotate else lambda point: point
        mark, height, frame = material_frame(sheet.plot, word, project, to_paper)
        box = bounds([*map(to_paper, corners(word.box)), *frame])
        return PieceTag(child, box, height, axis.direction if rotate else (1., 0.), mark)

    if sheet.base_pdf:
        with pymupdf.open(sheet.base_pdf) as document:
            words = plot_words(document[sheet.pdf_page], sheet.pdf_offset)
        if found := match(words, False):
            return found
    bands = ((1.85, 6.8, True), (-6.8, -1.85, True), (1., 8., True),
             (-18., -1., False), (1., 18., False), (-18., -1., True))
    for low, high, rotate in bands:
        if found := match(region_words(sheet, axis, (0., low, axis.length, high), rotate=rotate), rotate):
            return found
    raise InputError(f'第 {sheet.number} 页原件号 <{number}> 缺少与分段直管的唯一对应。')


def original_butt_marks(sheet, points):
    symbols = [mark for mark in native_weld_symbols(sheet.plot, capture_paths=True) if mark.get('paths')]
    marks = {}
    for point in points:
        matches = [mark for mark in symbols if math.dist(point, mark['point']) <= .3]
        if len(matches) == 1:
            mark, = matches
            marks[mark['point']] = mark['paths']
        elif not matches and (dashes := dashed_butt_paths(sheet.plot, point)):
            marks[point] = dashes
    return marks


def translated_pen_paths(paths, origin, target):
    # Move the whole mark on the PLT grid so each stroke keeps its original size.
    dx, dy = (round((new-old)*10)/10 for old, new in zip(origin, target))
    return [[(x+dx, y+dy) for x, y in path] for path in paths]


def cut_weld_paths(sheet, axis, point, marks):
    """Translate a proven original butt mark of the same paper direction."""
    local = [center for center in marks if min(math.dist(center, end) for end in (axis.start, axis.end)) <= .3]
    candidates = local or [center for center in marks if axis_evidence(sheet.plot, center, axis.direction)]
    if not candidates:
        raise InputError(f'第 {sheet.number} 页缺少可复用的同方向对接焊口符号。')
    center = min(candidates, key=lambda p: math.dist(p, point))
    return translated_pen_paths(marks[center], center, point)
