"""Identify and subdivide the existing dimension of an affected straight run."""
from dataclasses import dataclass
from functools import cached_property
from itertools import pairwise, product
import math

from app.domain.geometry import subtract
from app.domain.models import InputError, PlotPatch
from app.rendering.leaders import segment_hits_box
from app.rendering.native_numbers import Glyph, NumericStyle
from app.rendering.plt_edits import segment_key
from app.services.paired_cut_glyphs import bounds, corners, printed_dimension, translated_pen_paths


@dataclass(frozen=True)
class PaperAxis:
    start: tuple[float, float]
    end: tuple[float, float]

    @cached_property
    def length(self):
        return math.dist(self.start, self.end)

    @cached_property
    def direction(self):
        dx, dy = self.end[0]-self.start[0], self.end[1]-self.start[1]
        return dx/self.length, dy/self.length

    def project(self, point):
        dx, dy = point[0]-self.start[0], point[1]-self.start[1]
        ux, uy = self.direction
        return dx*ux+dy*uy, -dx*uy+dy*ux

    def point(self, along, across):
        ux, uy = self.direction
        return self.start[0]+along*ux-across*uy, self.start[1]+along*uy+across*ux


@dataclass(frozen=True)
class Dimension:
    axis: PaperAxis
    offset: float
    segments: set[tuple]
    label_box: list[tuple[float, float]]
    span: tuple[float, float]
    end_marks: tuple
    number_height: float | None


def source_dimension(sheet, axis):
    length = axis.length
    if length < 5:
        raise InputError('直管在原图上的长度不足以布置分段尺寸。')
    reach = min(28., max(8., length*.23))
    endpoint_tolerance = min(6., length*.12)
    projected = [(axis.project(a), axis.project(b), segment_key(a, b)) for a, b in sheet.plot.segments]
    parallel = []
    for (a, h), (b, k), key in projected:
        first, last = sorted((a, b))
        offset = (h+k)/2
        if (abs(h-k) < .19 and 2.2 < abs(offset) < 29 and last-first > 3
                and -reach <= first < last <= length+reach):
            parallel.append((first, last, offset, key))
    choices = []
    for first, left, h, first_key in parallel:
        if not -reach <= first <= endpoint_tolerance or left < 1.:
            continue
        for right, last, k, second_key in parallel:
            if abs(h-k) > .23 or not 1.15 < right-left < 18 or last < length-endpoint_tolerance:
                continue
            level = (h+k)/2
            y0, y1 = level-1.7, level+1.7
            a0, a1 = left-.06, right+.06
            label_segments = {key for a, b, key in projected
                              if all(a0 <= p[0] <= a1 and y0 <= p[1] <= y1 for p in (a, b))}
            if len(label_segments) < 5 and not sheet.base_pdf:
                continue
            # Only the two arrows facing into this dimension belong to it.
            arrows = {key for a, b, key in projected
                      if abs(a[1]-level) < 1.05 and abs(b[1]-level) < 1.05
                      and math.dist(a, b) < 2.55
                      and ((min(a[0], b[0]) >= first-.10 and max(a[0], b[0]) <= first+2.55
                            and min(abs(a[0]-first), abs(b[0]-first)) < .16)
                           or (max(a[0], b[0]) <= last+.10 and min(a[0], b[0]) >= last-2.55
                               and min(abs(a[0]-last), abs(b[0]-last)) < .16))}
            box = [axis.point(s, t) for s, t in ((a0, y0), (a1, y0), (a1, y1), (a0, y1))]
            if sheet.base_pdf and not label_segments:
                # The original PDF can carry the dimension text omitted from its PLT.
                if not any(a0 < axis.project(((x0+x1)/2, (y0_+y1_)/2))[0] < a1
                           and y0-.65 < axis.project(((x0+x1)/2, (y0_+y1_)/2))[1] < y1+.65
                           for x0, y0_, x1, y1_ in sheet.plot.text_boxes):
                    continue
            score = abs(first)+abs(last-length)
            lines = {first_key, second_key}
            marks = []
            for end in (first, last):
                mark = [tuple((s-end, t-level) for s, t in map(axis.project, line))
                        for line in sorted(arrows) if all(abs(axis.project(point)[0]-end) < 2.65 for point in line)]
                marks.append(mark)
            text_levels = [axis.project(point)[1] for line in label_segments for point in line]
            height = max(text_levels)-min(text_levels) if text_levels else None
            choices.append((score, Dimension(axis, level, lines|label_segments|arrows, box,
                                             (first, last), tuple(marks), height)))
    choices.sort(key=lambda item: item[0])
    if not choices or len(choices)>1 and choices[1][0]-choices[0][0]<.45:
        raise InputError('原图直管尺寸线无法唯一识别。')
    return choices[0][1]


def paper_obstacles(sheet, patch, axis):
    segments = [(axis.project(a), axis.project(b)) for a, b in sheet.plot.segments
                if segment_key(a, b) not in patch.removed]
    segments.extend((axis.project(a), axis.project(b)) for path in patch.added for a, b in pairwise(path))
    boxes = [bounds(axis.project(point) for point in corners(box))
             for box in [*sheet.plot.text_boxes, *patch.text_boxes]]
    return segments, boxes


def empty_area(sheet, axis, box, segments, boxes):
    left, bottom, right, top = box
    if not all(2 <= x <= sheet.plot.width_mm-2 and 2 <= y <= sheet.plot.height_mm-2
               for x, y in (axis.point(*point) for point in corners(box))):
        return False
    if any(x0 < right+.2 and x1 > left-.2 and y0 < top+.2 and y1 > bottom-.2 for x0, y0, x1, y1 in boxes):
        return False
    return not any(segment_hits_box(line, box, .22) for line in segments)


def witness_slope(sheet, dimension):
    """Read the direction of the original dimension's two extension lines."""
    axis, level = dimension.axis, dimension.offset
    sign = 1 if level > 0 else -1
    candidates = [set(), set()]
    for a, b in sheet.plot.segments:
        (x, y), (xx, yy) = axis.project(a), axis.project(b)
        if (abs(yy-y) < 1.25 or not min(y, yy)-.16 <= level <= max(y, yy)+.16
                or abs(level)-min(sign*y, sign*yy) < 1.):
            continue
        slope = (xx-x)/(yy-y)
        if abs(slope) > 1.2:
            continue
        station = x+slope*(level-y)
        for end, slopes in zip(dimension.span, candidates):
            if abs(station-end) <= .26:
                slopes.add(slope)
    slopes = [(start+end)/2 for start in candidates[0] for end in candidates[1] if abs(start-end) <= .1]
    if not slopes or max(slopes)-min(slopes) > .1:
        raise InputError('原尺寸线两端的界线方向无法唯一确认。')
    return (min(slopes)+max(slopes))/2


def dimension_end_offsets(components, point, outward, paper_overhang):
    """Find longitudinal offsets from the pipe end to connected fitting geometry."""
    if abs(paper_overhang) <= 1.:
        return {0.}
    if paper_overhang < 0:
        return set()
    offsets = set()
    for part in components:
        if part.kind == 'pipe' or not any(math.dist(port, point) <= .15 for port in part.ports):
            continue
        for a, b in part.segments:
            if math.dist(a, point) > .15:
                a, b = b, a
            if math.dist(a, point) > .15:
                continue
            along = sum(d*v for d, v in zip(subtract(b, point), outward))
            projected = tuple(p+along*v for p, v in zip(point, outward))
            if along > .15 and math.dist(b, projected) <= .15:
                offsets.add(round(along, 3))
    return offsets


def installation_offsets(sheet, dimension, pipe_ends, components, slope):
    total = printed_dimension(sheet, dimension)
    if total is None:
        raise InputError('无法识别原尺寸值，无法核对分段后的安装总长。')
    pipe_start, pipe_end = pipe_ends
    pipe_length = math.dist(pipe_start, pipe_end)
    direction = tuple(value/pipe_length for value in subtract(pipe_end, pipe_start))
    first, last = (station-dimension.offset*slope for station in dimension.span)
    starts = dimension_end_offsets(components, pipe_start, tuple(-value for value in direction), -first)
    ends = dimension_end_offsets(components, pipe_end, direction, last-dimension.axis.length)
    matches = [(start, end) for start in starts for end in ends if abs(start+pipe_length+end-total) <= 1.]
    if len(matches) != 1:
        raise InputError(f'原尺寸 {total} mm 的两端无法唯一对应到直管端口和相接管件。')
    return matches[0]


def dimension_extension(axis, station, start, end, segments, boxes, *, slope=0.):
    """Leave gaps in new extension lines at the original drawing strokes."""
    low, high = sorted((start, end))
    gaps = [(y0-.42, y1+.42) for x0, y0, x1, y1 in boxes
            if x0-max(slope*y0, slope*y1)-.25 < station < x1-min(slope*y0, slope*y1)+.25]
    for (x, y), (xx, yy) in segments:
        x, xx = x-slope*y, xx-slope*yy
        if max(x, xx) < station-.18 or min(x, xx) > station+.18:
            continue
        if abs(x-xx) <= .18:
            gaps.append((min(y, yy)-.24, max(y, yy)+.24))
        elif min(x, xx) <= station <= max(x, xx):
            crosses = y+(yy-y)*(station-x)/(xx-x)
            gaps.append((crosses-.42, crosses+.42))
    strokes = []
    def point(y):
        return axis.point(station+slope*y, y)

    for a, b in sorted(gaps):
        if b <= low or a >= high:
            continue
        if a-low > .30:
            strokes.append([point(low), point(a)])
        low = max(low, b)
    if high-low > .30:
        strokes.append([point(low), point(high)])
    return strokes


def upright_direction(axis):
    direction = axis.direction
    if direction[0] < -.0001 or abs(direction[0]) < .0001 and direction[1] < 0:
        return tuple(-value for value in direction)
    return direction


def split_dimension(sheet, patch, dimension, paper, pipe_ends, components, pipe_lengths, font):
    axis = dimension.axis
    if not all(dimension.end_marks):
        raise InputError('原尺寸线缺少可复用的两端标记。')
    level = dimension.offset
    slope = witness_slope(sheet, dimension)
    start, end = installation_offsets(sheet, dimension, pipe_ends, components, slope)
    # The original reference can sit beyond the pipe face. Include that face as
    # a separate break and give the straight sections the exact cut-list values.
    first, last = (0 if start else 1), (len(paper) if end else -1)
    breaks = paper[first:last]
    lengths = [*([round(start)] if start else []), *pipe_lengths, *([round(end)] if end else [])]
    paper_positions = [axis.project(point) for point in breaks]
    if any(abs(across) > .6 for _, across in paper_positions):
        raise InputError('管端或切管点与原图直管轴线的位置不一致。')
    break_stations = [along-slope*across for along, across in paper_positions]
    distances = [dimension.span[0], *(s+slope*level for s in break_stations), dimension.span[1]]
    if any(length <= 0 for length in lengths) or any(left >= right for left, right in pairwise(distances)):
        raise InputError('切管点超出原尺寸线的起止范围。')
    patch.removed.update(dimension.segments)
    patch.text_masks.append(dimension.label_box)
    sign = 1 if level > 0 else -1
    ux, uy = axis.direction
    for point in paper[1:-1]:
        patch.weld_leader_directions[point] = (sign*uy, -sign*ux)
    segments, boxes = paper_obstacles(sheet, patch, axis)
    for station, (_, across) in zip(break_stations, paper_positions):
        patch.added.extend(dimension_extension(axis, station, across+.65*sign, level+1.05*sign,
                                              segments, boxes, slope=slope))
    draw_dimension_spans(sheet, patch, dimension, distances, lengths, font)


def draw_dimension_spans(sheet, patch, dimension, distances, lengths, font):
    axis, level = dimension.axis, dimension.offset
    direction = upright_direction(axis)
    size = dimension.number_height or font.height
    arrow_width = sum(max(abs(s) for path in mark for s, _ in path) for mark in dimension.end_marks)
    for (left, right), length in zip(pairwise(distances), lengths):
        if right-left < arrow_width:
            raise InputError('原尺寸线的间距不足以区分相邻尺寸标记。')
        text = str(length)
        mid = (left+right)/2
        gap = font.width(text, size)/2+.65
        label = mid, level
        if right-left >= 2*gap+arrow_width:
            patch.added.extend([
                [axis.point(left, level), axis.point(mid-gap, level)],
                [axis.point(mid+gap, level), axis.point(right, level)],
            ])
        else:
            label = outside_dimension_label(sheet, patch, dimension, mid, gap, size)
            patch.added.append([axis.point(left, level), axis.point(right, level)])
        patch.added.extend(font.draw(text, axis.point(*label), size, direction))
        x, y = label
        box = x-gap, y-size/2, x+gap, y+size/2
        patch.text_boxes.append(bounds(axis.point(*point) for point in corners(box)))
        for end, mark in zip((left, right), dimension.end_marks):
            patch.added.extend([[axis.point(end+s, level+t) for s, t in path] for path in mark])


def outside_dimension_label(sheet, patch, dimension, mid, half_width, height):
    """Keep a short span on its rail and move just its number out of the arrows."""
    axis, level = dimension.axis, dimension.offset
    segments, boxes = paper_obstacles(sheet, patch, axis)
    sign = 1 if level > 0 else -1
    for distance in (3.8, 5.8, 8.0):
        y = level+sign*distance
        for shift in (0., -3., 3., -6., 6.):
            x = mid+shift
            box = x-half_width, y-height/2, x+half_width, y+height/2
            if empty_area(sheet, axis, box, segments, boxes):
                foot = y-sign*(height/2+.45)
                patch.added.append([axis.point(mid, level), axis.point(x, foot)])
                return x, y
    raise InputError('原尺寸线附近无法为短尺寸布置可读的数字。')


def mark_piece(sheet, patch, axis, span, name, dimension_level, font, tag, *, remote=False):
    left, right = span
    height = tag.height if 1.4 <= tag.height <= 3.8 else font.height
    width = font.width(name, height)
    ux, uy = axis.direction
    vx, vy = tag.direction
    material = tag.material
    reach = material.reach if material else 0.
    total_width = width+reach
    total_height = max(height, 2*material.depth) if material else height
    parallel = abs(ux*vx+uy*vy)
    normal = abs(ux*vy-uy*vx)
    half_along = (total_width*parallel+total_height*normal)/2
    half_across = (total_width*normal+total_height*parallel)/2
    if not remote and right-left < 2*half_along+1.:
        raise InputError(f'直管件号 {name} 的纸面间距不足。')
    segments, boxes = paper_obstacles(sheet, patch, axis)
    preferred = -1 if dimension_level > 0 else 1
    distances = (3.5, 5.2, 7.2, 9.2, 12.5, 16., 21., 27., 33.) if remote else (3.5, 5.2, 7.2)
    shifts = (0., -4.5, 4.5, -8., 8.) if remote else (0.,)
    for distance, sign, ratio, shift in product(distances, (preferred, -preferred), (.5, .35, .65, .2, .8), shifts):
        t = distance*sign
        station = left+(right-left)*ratio
        s = station+shift
        box = s-half_along, t-half_across, s+half_along, t+half_across
        overhang = box[0] < left+.5 or box[2] > right-.5
        if (overhang and (not remote or distance <= 4.) or (shift and distance < 7.2)
                or not empty_area(sheet, axis, box, segments, boxes)):
            continue
        leader = []
        if distance > 4.:
            foot = t-half_across*sign
            if foot*sign <= 1.:
                continue
            leader = dimension_extension(axis, station, .7*sign, foot, segments, boxes, slope=shift/foot)
            if remote and (not leader or math.dist(*leader[0]) < .75):
                continue
        x, y = axis.point(s, t)
        patch.added.extend(font.draw(name, (x-reach*vx/2, y-reach*vy/2), height, tag.direction))
        if material:
            end = x+(width-reach)*vx/2, y+(width-reach)*vy/2
            patch.added.extend(translated_pen_paths(material.paths, material.origin, end))
        patch.added.extend(leader)
        patch.text_boxes.append(bounds(axis.point(*point) for point in corners(box)))
        return
    raise InputError(f'原图附近没有放置直管件号 {name} 的空间。')


def mark_cut_lengths(sheet, patch, axis, boundaries, names, lengths, font, tag, *, selected=None):
    """Preserve a shared installation chain and label the cut lengths at their pipes."""
    style = NumericStyle({**font.glyphs, 'L': Glyph(.56, (((0., 1.), (0., 0.), (.56, 0.)),)),
                          '=': Glyph(.61, (((0., .33), (.61, .33)), ((0., .65), (.61, .65))))},
                         font.height, font.spacing)
    spans = list(pairwise(boundaries))
    chosen = list(range(len(spans))) if selected is None else sorted(selected)
    short_first = sorted(chosen, key=lambda i: spans[i][1]-spans[i][0])
    for pieces_first, order in ((True, chosen), (False, short_first)):
        attempt = PlotPatch(added=list(patch.added), removed=patch.removed,
                            text_boxes=list(patch.text_boxes))
        try:
            for pieces in (pieces_first, not pieces_first):
                for index in order:
                    if not pieces:
                        mark_net_length(sheet, attempt, axis, spans[index], lengths[index], style, compact=not pieces_first)
                    elif index != tag.child or tag.relocated_paths:
                        mark_piece(sheet, attempt, axis, spans[index], names[index], 0., font, tag, remote=True)
        except InputError:
            if not pieces_first:
                raise
        else:
            patch.added, patch.text_boxes = attempt.added, attempt.text_boxes
            return


def mark_net_length(sheet, patch, axis, span, length, style, *, compact=False):
    left, right = span
    label = f'L={length}'
    normal = min(2.6, style.height)
    heights = (normal, min(normal, 1.9)) if compact and normal > 1.9 else (normal,)
    segments, boxes = paper_obstacles(sheet, patch, axis)
    for height in heights:
        width = style.width(label, height)/2+.28
        for distance, sign, fraction, shift in product((5.3, 7.5, 10.6, 15., 20., 26., 34., 43.), (-1, 1),
                                                       (.5, .34, .66, .2, .8, .12, .88),
                                                       (0., -5., 5., -9., 9., -14., 14.)):
            if shift and distance < 10.6:
                continue
            station = left+fraction*(right-left)
            along = station+shift
            offset = distance*sign
            box = along-width, offset-height/2, along+width, offset+height/2
            if not empty_area(sheet, axis, box, segments, boxes):
                continue
            foot = offset-(height/2+.35)*sign
            leader = dimension_extension(axis, station, .7*sign, foot, segments, boxes, slope=shift/foot)
            if not leader or math.dist(*leader[0]) < .75:
                continue
            patch.added.extend(leader)
            patch.added.extend(style.draw(label, axis.point(along, offset), height, upright_direction(axis)))
            patch.text_boxes.append(bounds(axis.point(*point) for point in corners(box)))
            return
    raise InputError(f'第 {sheet.number} 页原图附近没有放置 {length} mm 切管长度的空间。')
