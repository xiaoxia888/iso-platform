"""Recognize the original piece tags and butt weld symbols in paper coordinates."""
from dataclasses import dataclass
from itertools import pairwise, product
import math

import pymupdf

from app.domain.models import InputError, Plot
from app.domain.geometry import segment_distance, subtract
from app.rendering.native_numbers import matches_bands, word_bands
from app.rendering.plt_pdf import PT, draw_plt_base
from app.services.native_port_geometry import axis_evidence
from app.services.paired_cut_table import OCR_DIGITS, TABLE_ID, Word, plot_words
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
    relocated_paths: tuple = ()


@dataclass(frozen=True)
class NativeTagInk:
    word: Word
    station: float | None
    paths: tuple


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


def native_tag_words(sheet, axis, number, font, rotate):
    """Read angle-bracket tags from their own pen strokes, including leader tags."""
    project = axis.project if rotate else lambda point: point
    paths = sheet.plot.paths
    brackets = {}
    for index, path in enumerate(paths):
        if len(path) != 3:
            continue
        (x, y), (tip, middle), (end, top) = map(project, path)
        spread = tip-(x+end)/2
        if (abs(x-end) <= .19 and 1.3 < abs(top-y) < 4.5 and .63 < abs(spread) < 3.8
                and abs(middle-(y+top)/2) < .24):
            brackets[index] = spread, middle, abs(y-top), tip
    for index, (spread, middle, height, left) in brackets.items():
        along, across = axis.project(paths[index][1])
        if spread > 0 or not -34 < along < axis.length+34 or not .65 <= abs(across) < 34:
            continue
        for end in range(index+2, min(index+20, len(paths))):
            if end not in brackets:
                continue
            other, level, rise, right = brackets[end]
            if other <= 0 or abs(level-middle) > .26 or abs(rise-height) > .27 or not 3.5 < right-left < 24:
                continue
            letters = [tuple(map(project, path)) for path in paths[index:end+1]]
            box = bounds(point for path in letters for point in path)
            if box[2]-box[0] > 24 or box[3]-box[1] > height*1.8:
                continue
            word = Word(f'<{number}>', box)
            if not same_number_ink(word, letters, font):
                continue
            station, leader_paths = tag_leader(paths, index, axis)
            yield NativeTagInk(word, station, (*paths[index:end+1], *leader_paths))


def tag_leader(paths, index, axis):
    candidates = {}
    for i in range(max(1, index-22), index):
        head, leader = paths[i-1], paths[i]
        if len(head) != 3 or len(leader) not in {2, 3} or head[1] != leader[0]:
            continue
        root, tail = leader[0], leader[-1]
        station, offset = axis.project(root)
        dx, dy = subtract(tail, paths[index][1])
        # A spool ID can precede the piece tag on the same drawing label.
        near_label = abs(dy) < 2.5 and abs(dx) < 19. or i == index-1 and math.hypot(dx,dy) <= 13.
        if (abs(offset) <= .45 and -.1 < station < axis.length+.1
                and near_label and 2 <= math.dist(root, tail) <= 38.):
            candidates[station] = (head, leader)
    if len(candidates) == 1:
        return next(iter(candidates.items()))
    return None, ()


def same_number_ink(word, paths, font):
    segments = [line for path in paths for line in pairwise(path)]
    return matches_bands(word.text, word_bands(Plot(0, 0, paths, segments, 0), word), font)


def matching_piece_tag(sheet, axis, number, boundaries, font, *, ink_only=False):
    def match(words, rotate):
        candidates = []
        for word, station, paths in words:
            identity = TABLE_ID.fullmatch(word.text)
            if not identity or identity[1].translate(OCR_DIGITS) != number:
                continue
            projected = word.center if rotate else axis.project(word.center)
            along, across = projected
            if not .9 <= abs(across) < (35 if station is not None else 25):
                continue
            # A callout close to a new boundary cannot identify its child piece.
            projected_box = word.box if rotate else bounds(axis.project(point) for point in corners(word.box))
            clearance = max((projected_box[2]-projected_box[0])/2+.3, min(5., abs(across)/2))
            if station is not None:
                along, clearance = station, .45
            if not 0 < along < axis.length:
                continue
            intervals = [index for index, (low, high) in enumerate(zip(boundaries, boundaries[1:]))
                         if low+clearance < along < high-clearance]
            if intervals:
                candidates.append((intervals[0], word, ()))
            elif paths:
                # A new boundary can run through the source label. Move that
                # exact label and retain its number on one of its child pieces.
                spans = list(zip(boundaries, boundaries[1:]))
                containing = [index for index, (low, high) in enumerate(spans)
                              if low-clearance <= along <= high+clearance]
                if containing:
                    child = max(containing, key=lambda index: spans[index][1]-spans[index][0])
                    candidates.append((child, word, paths))
        if len(candidates) != 1:
            return None
        child, word, paths = candidates[0]
        project = axis.project if rotate else lambda point: point
        to_paper = (lambda point: axis.point(*point)) if rotate else lambda point: point
        mark, height, frame = material_frame(sheet.plot, word, project, to_paper)
        box = bounds([*map(to_paper, corners(word.box)), *frame])
        relocated = (*paths, *(mark.paths if mark else ())) if paths else ()
        return PieceTag(child, box, height, axis.direction if rotate else (1., 0.), mark, relocated)

    exact = [found for rotate in (False, True)
             if (found := match(((ink.word, ink.station, ink.paths)
                                 for ink in native_tag_words(sheet, axis, number, font, rotate)),
                                rotate))]
    if len(exact) == 1:
        return exact[0]
    if ink_only:
        raise InputError(f'第 {sheet.number} 页原件号 <{number}> 缺少可核对的笔画。')
    if sheet.base_pdf:
        with pymupdf.open(sheet.base_pdf) as document:
            words = plot_words(document[sheet.pdf_page], sheet.pdf_offset)
        if found := match(((word, None, ()) for word in words), False):
            return found
    bands = ((1.85, 6.8, True), (-6.8, -1.85, True), (1., 8., True),
             (-18., -1., False), (1., 18., False), (-18., -1., True))
    for low, high, rotate in bands:
        words = region_words(sheet, axis, (0., low, axis.length, high), rotate=rotate)
        if found := match(((word, None, ()) for word in words), rotate):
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


def original_weld_legend(sheet, words, classification):
    """Find the project's documented shop or field weld strokes on this sheet."""
    caption_word = {'shop': 'SHOP', 'field': 'FIELD'}.get(classification)
    if caption_word is None:
        return None
    labels = [(word.center, word.text.upper().strip('.')) for word in words]
    glyphs = [mark for mark in native_weld_symbols(sheet.plot, capture_paths=True)
              if mark['kind'] == 'native-filled-butt-symbol' and mark.get('paths')]
    candidates = {}
    for (x, y), value in labels:
        if value != caption_word:
            continue
        for (wx, wy), caption in labels:
            if caption != 'WELD' or abs(wx-x) > 3 or not 1 < y-wy < 6:
                continue
            for mark in glyphs:
                gx, gy = mark['point']
                if abs(gx-wx) <= 2 and 1 < wy-gy < 7:
                    candidates[mark['point']] = mark['paths']
            # Some PLT writers draw the shop-weld stroke as one closed pen
            # path over the line sample. Copy just that compact closed path.
            for path in sheet.plot.paths:
                if not 7 <= len(path) <= 20 or path[0] != path[-1]:
                    continue
                gx, gy = path[0]
                if abs(gx-wx) > 2 or not 1 < wy-gy < 7:
                    continue
                left, low, right, high = bounds(path)
                if (.55 < right-left < 3.25 and .55 < high-low < 3.25
                        and abs((left+right)/2-gx) <= .25 and abs((low+high)/2-gy) <= .25
                        and not any(math.dist((gx, gy), key) < .24 for key in candidates)):
                    candidates[(gx, gy)] = [path]
    if len(candidates) != 1:
        return None
    center, paths = next(iter(candidates.items()))
    # The field-weld legend can place an X over the same filled butt glyph.
    if classification == 'field':
        crosses = [path for path in sheet.plot.paths if len(path) == 2
                   and all(math.dist(point, center) < 2.7 for point in path)
                   and all(abs(a-b) > 1.5 for a, b in zip(*path))
                   and segment_distance(center, *path)[0] < .18]
        slopes = {(b[0]-a[0])*(b[1]-a[1]) > 0 for a, b in crosses}
        if len(crosses) != 2 or len(slopes) != 2:
            return None
        paths = [*paths, *crosses]
    return center, paths


def cut_weld_paths(sheet, axis, point, marks, legend=None, *, prefer_legend=False):
    """Translate a proven original butt mark of the same paper direction."""
    local = [center for center in marks if min(math.dist(center, end) for end in (axis.start, axis.end)) <= .3]
    candidates = local or [center for center in marks if axis_evidence(sheet.plot, center, axis.direction)]
    if prefer_legend or not candidates:
        if legend:
            (x0, y0), paths = legend
            ux, uy = axis.direction
            x, y = point
            return [[(x+(a-x0)*ux-(b-y0)*uy, y+(a-x0)*uy+(b-y0)*ux)
                     for a, b in path] for path in paths]
    if not candidates:
        raise InputError(f'第 {sheet.number} 页缺少可复用的同方向对接焊口符号。')
    center = min(candidates, key=lambda p: math.dist(p, point))
    return translated_pen_paths(marks[center], center, point)
