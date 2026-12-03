"""Select the original drawing window and borrow its annotation geometry."""
from dataclasses import dataclass
from itertools import pairwise
import math
import re
from statistics import median

from app.domain.geometry import segment_distance
from app.domain.models import InputError
from app.rendering.native_numbers import matches_bands, same_strokes, word_bands
from app.services.fabrication_native_tables import prepare_native_tables
from app.services.paired_cut_dimensions import PaperAxis, source_dimension, upright_direction
from app.services.paired_cut_drawing import pipe_end
from app.services.paired_cut_glyphs import bounds, matching_piece_tag
from app.services.paired_cut_table import Word


@dataclass(frozen=True)
class NativeFrame:
    window: tuple
    right: float
    protected: tuple


def source_frame(sheet):
    plot = sheet.plot
    width, height = plot.width_mm, plot.height_mm
    upright = sorted((a[0], *sorted((a[1], b[1]))) for a, b in plot.segments if abs(a[0]-b[0]) < .12)
    columns = []
    for x, y, top in upright:
        if not (2 < x < width-2 and y < height*.22 and top > height*.78 and top-y > height*.58):
            continue
        if columns and x-columns[-1][0][0] < 1.05:
            columns[-1].append((x, y, top))
        else:
            columns.append([(x, y, top)])
    rules = [(median(line[0] for line in group), min(line[1] for line in group),
              max(line[2] for line in group)) for group in columns]
    left = next((line for line in rules if line[0] < width*.22), None)
    right = next((line for line in reversed(rules) if line[0] > width*.83), None)
    between = [line for line in rules if width*.35 < line[0] < width*.85 and right and line[0] < right[0]-43]
    if left is None or right is None or not between:
        raise InputError('原图图框或材料栏分界线无法确认。')
    divider = between[0][0]
    x0, bottom, top = left
    if not all(abs(a-b) < 3. for a, b in zip(left[1:], right[1:])):
        raise InputError('原图图框的上下边界无法核对。')
    protected = edge_panels(plot, (x0, bottom, divider, top), upright)
    return NativeFrame((x0, bottom, divider, top), right[0], protected)


def edge_panels(plot, window, upright):
    """Logo, direction marker and the title fields enclosed by the source frame."""
    left, bottom, right, top = window
    rectangles = set()
    footer = bottom
    for a, b in plot.segments:
        if abs(a[1]-b[1]) > .15:
            continue
        p, q = sorted((a[0], b[0]))
        y = a[1]
        if q-p < 11 or p < left-1 or q > right+1.2:
            continue
        if bottom+5 < y < bottom+32 and abs(q-right) < 1.1 and q-p > 22:
            footer = max(footer, y)
        if not top-36 < y < top-4:
            continue
        if abs(p-left) < 1.2:
            end = q
        elif abs(q-right) < 1.2:
            end = p
        else:
            continue
        if any(abs(x-end) < .65 and abs(low-y) < 1.1 and high > top-1.05 for x, low, high in upright):
            rectangles.add((p-.55, y-.52, q+.55, top+.55))
    if footer > bottom:
        rectangles.add((left, bottom, right, footer+.58))
    return tuple(sorted(rectangles))


def rectangular_difference(box, excluded):
    pending = [box]
    for a, b, c, d in excluded:
        result = []
        for x0, y0, x1, y1 in pending:
            left, bottom, right, top = max(x0, a), max(y0, b), min(x1, c), min(y1, d)
            if left >= right or bottom >= top:
                result.append((x0, y0, x1, y1))
                continue
            for rect in ((x0, y0, left, y1), (right, y0, x1, y1), (left, y0, right, bottom),
                         (left, top, right, y1)):
                if rect[0] < rect[2] and rect[1] < rect[3]:
                    result.append(rect)
        pending = result
    return pending


@dataclass(frozen=True)
class DetailTemplate:
    sheet: object
    frame: NativeFrame
    tables: object
    drawing_masks: tuple


def prepare_detail_template(sheet, model):
    frame = source_frame(sheet)
    left, bottom, divider, top = frame.window
    content = left+.62, bottom+.62, divider-.62, top-.62
    drawing_masks = rectangular_difference(content, frame.protected)
    table_box = divider, bottom, frame.right, top
    return DetailTemplate(sheet, frame, prepare_native_tables(sheet, model, table_box), tuple(drawing_masks))


def cut_source(template, cut, item, original, welds, current_axis):
    sheet = template.sheet
    tables = template.tables
    original = [piece for piece in original if piece.part.id == item.part.id and
                all(segment_distance(point, *piece.ends_mm)[0] < .15 for point in cut.ends)]
    choices = []
    if len(original) == 1:
        piece, = original
        ends = [pipe_end(point, sheet.number, welds) for point in piece.ends_mm]
        if all(ends) and math.dist(*ends) >= 2.:
            choices.append((piece.quantity, PaperAxis(*sorted(ends))))
    # An IDF engine page may already have the current stock cuts laid out.
    if not choices or abs(choices[0][0]-cut.length) > 1.05:
        choices.append((cut.length, current_axis))
    bore = cut.cells['DN(mm)']
    for length, axis in choices:
        matches = []
        for row in tables.cuts:
            if row.diameter_mm() != bore or abs(int(row.length.text)-length) >= 1.05:
                continue
            try:
                tag = matching_piece_tag(sheet, axis, row.number, [0., axis.length], tables.font)
            except InputError:
                continue
            matches.append((row, tag))
        if len(matches) == 1:
            row, tag = matches[0]
            return row, tag, axis
    raise InputError(f'原图 DN {bore} 的直管件号与切管表行无法唯一对应。')


def measured_dimension_style(sheet, axis):
    dimension = source_dimension(sheet, axis)
    choices = []
    for path in sheet.plot.paths:
        if len(path) != 3:
            continue
        (x, y), (station, level), (xx, yy) = map(axis.project, path)
        if (abs(level-dimension.offset) < .27 and abs(station) <= 12.
                and .6 < min(x, xx)-station < 3.8 and .15 < abs(y-yy) < 2.3
                and (y-level)*(yy-level) < 0):
            choices.append((abs(station), station, ((x-station, y-level), (0., 0.), (xx-station, yy-level))))
    if not choices:
        raise InputError('原图尺寸线缺少可复用的端部箭头。')
    _, station, arrow = min(choices)
    slope = station/dimension.offset
    if abs(slope) > 1.65:
        raise InputError('原图尺寸界线与直管端口无法核对。')
    return dimension.offset, slope, arrow


def original_axis_styles(sheet, pieces, welds):
    styles = {}
    for piece in pieces:
        ends = [pipe_end(point, sheet.number, welds) for point in piece.ends_mm]
        if not all(ends) or math.dist(*ends) < 5:
            continue
        axis = PaperAxis(*sorted(ends))
        try:
            styles[axis] = measured_dimension_style(sheet, axis)
        except InputError:
            continue
    return styles


def native_dimension_style(sheet, axis, *, styles=None):
    if styles is None:
        return measured_dimension_style(sheet, axis)
    if axis in styles:
        return styles[axis]
    try:
        return measured_dimension_style(sheet, axis)
    except InputError:
        pass
    if not styles:
        raise InputError('原图缺少可复用的尺寸线及箭头。')
    near = min(styles, key=lambda source: (abs(source.direction[0]*axis.direction[1]
                                              -source.direction[1]*axis.direction[0]),
                                          math.dist(source.start, axis.start)))
    return styles[near]


def dimension_ink(axis, style, font, length):
    level, slope, arrow = style
    row = str(length)
    side = math.copysign(1., level)
    height = font.height
    width = font.width(row, height)
    first = slope*level
    last = axis.length+first
    middle = (first+last)/2
    gap = width/2+.65
    external = middle-gap <= first+.35
    strokes = []
    for root, end, direction in ((0., first, 1), (axis.length, last, -1)):
        start_level = .45*side
        end_level = level+1.1*side
        strokes.append([axis.point(root+slope*start_level, start_level), axis.point(root+slope*end_level, end_level)])
        flip = -direction if external else direction
        strokes.append([axis.point(end+dx*flip, level+dy) for dx, dy in arrow])
    if external:
        middle = last+gap+3.1
        strokes.append([axis.point(first-2.8, level), axis.point(middle-gap, level)])
    else:
        strokes.extend([[axis.point(first, level), axis.point(middle-gap, level)],
                        [axis.point(middle+gap, level), axis.point(last, level)]])
    strokes.extend(font.draw(row, axis.point(middle, level), height, upright_direction(axis)))
    return strokes


def material_frames(template, native, detail, model):
    """Copy the marked material index and its native leader for fittings."""
    from app.services.fabrication_native_tables import stock_quantities

    codes = {code for code, _ in stock_quantities(detail, model)}
    if len(detail.items) > 1 or detail.items[0].part.kind == 'flange':
        return flange_material_frames(template, native, detail, model)
    serials = {row.serial for row in template.tables.material if row.code in codes and row.serial}
    if len(codes) != 1 or len(serials) != 1:
        raise InputError('原图管件材料编号无法与材料表唯一核对。')
    serial, = serials
    sheet = template.sheet
    found = []
    for index, path in enumerate(sheet.plot.paths):
        if len(path) != 5 or path[0] != path[-1]:
            continue
        left, low, right, high = bounds(path)
        if not (2.7 < right-left < 11 and 2.8 < high-low < 9
                and all(abs(a[0]-b[0]) < .13 or abs(a[1]-b[1]) < .13 for a, b in pairwise(path))):
            continue
        inner = left+.23, low+.22, right-.23, high-.22
        if detail.items[0].part.kind in {'tee', 'cross'}:
            marked = branch_material_label(sheet, native, index, (left, low, right, high))
            if marked:
                letters = [line for line in sheet.plot.paths[max(0, index-8):index] if all(
                    inner[0] <= x <= inner[2] and inner[1] <= y <= inner[3] for x, y in line)]
                if letters:
                    found.append([path, *marked, *letters])
            continue
        ink = boxed_serial(sheet, inner, serial, template.tables.font)
        if not ink:
            continue
        center = (left+right)/2, (low+high)/2
        leaders = []
        for a, b in sheet.plot.segments:
            for root, tip in ((a, b), (b, a)):
                if (2.5 < math.dist(root, tip) < 35.
                        and math.dist(tip, center) < max(right-left, high-low)+1
                        and (math.dist(root, native.anchor) <= 1.35 or any(
                            segment_distance(root, x, y)[0] <= .75 for trace in native.paths for x, y in pairwise(trace)))):
                    leaders.append((root, tip))
        if len(set(leaders)) == 1:
            leader, = set(leaders)
            found.append([path, leader, *(line for _, _, lines in ink[2] for line in lines)])
    if len(found) != 1:
        raise InputError('原图管件材料编号的图框或引线无法唯一分离。')
    return found[0]


def boxed_serial(sheet, box, number, font):
    ink = word_bands(sheet.plot, Word(number, box), padding=0.)
    if matches_bands(number, ink, font):
        return ink
    if not ink:
        return None
    # Drawing callouts can use a condensed form of the same native font.
    height, base, bands = ink
    for char, (left, right, paths) in zip(number, bands):
        if right-left < .1 or char not in font.glyphs:
            return None
        observed = [[((x-left)/(right-left), (y-base)/height) for x, y in path] for path in paths]
        candidates = set()
        for digit, glyph in font.glyphs.items():
            if digit.isdigit() and glyph.width > .07:
                shape = [[(x/glyph.width, y) for x, y in path] for path in glyph.paths]
                if same_strokes(observed, shape, .18):
                    candidates.add(digit)
        if candidates != {char}:
            return None
    return ink


def branch_material_label(sheet, native, index, frame):
    left, low, right, high = frame
    choices = []
    for head, leader in pairwise(sheet.plot.paths[max(0, index-16):index]):
        if len(head) != 3 or len(leader) not in {2, 3} or head[1] != leader[0]:
            continue
        if math.dist(head[1], native.anchor) > 1.2:
            continue
        x, y = leader[-1]
        if left-23 < x < right+24 and low-2 < y < high+1:
            choices.append((head, leader))
    if len(choices) != 1:
        return []
    head, leader = choices[0]
    # The tee label can put nominal sizes and elevation on the lines below
    # its boxed material number, with the leader ending beside those lines.
    data = []
    for path in sheet.plot.paths[index+1:index+60]:
        if not all(left-.5 < x < left+30 and low-12. < y < low-.14 for x, y in path):
            break
        if max(x for x, _ in path)-min(x for x, _ in path) > 6:
            break
        data.append(path)
    return [head, leader, *data]


def attached_leaders(sheet, native):
    for head, leader in pairwise(sheet.plot.paths):
        if len(head) != 3 or len(leader) not in {2, 3} or head[1] != leader[0]:
            continue
        root = leader[0]
        if any(segment_distance(root, x, y)[0] <= .55 for trace in native.paths for x, y in pairwise(trace)):
            yield head, leader


def trailing_serial(sheet, box, number, font):
    left, low, right, high = box
    origins = sorted({x for a, b in sheet.plot.segments for x, y in (a, b)
                      if (left+right)/2 <= x <= right and low <= y <= high})
    return any(boxed_serial(sheet, (x-.08, low, right, high), number, font) for x in origins)


def flange_fields(sheet, words):
    """Keep only the ink of the fields belonging to this fabrication detail."""
    fields = {}
    for word in words:
        text = word.text.upper()
        matches = list(re.finditer(r'([FGB])([0-9SOIL]+)', text))
        if not matches or not (ink := word_bands(sheet.plot, word, mixed=True)):
            continue
        for match in matches:
            key = match[1] + match[2].translate(str.maketrans('SOIL', '5011'))
            fields[key] = [line for _, _, strokes in ink[2][match.start():match.end()] for line in strokes]
    return fields


def flange_material_frames(template, native, detail, model):
    from app.services.fabrication_native_tables import material_codes
    from app.services.paired_cut_glyphs import region_words

    numbers = {row.code: row.serial for row in template.tables.material}
    codes = material_codes(detail, model)
    if any(not numbers.get(code) for code in codes.values()):
        raise InputError('法兰组合的材料编码或序号无法与原图材料表核对。')
    expected = {(row['名称'], numbers[codes[row['材料项']]]) for row in detail.materials}
    columns = {'FLAN': 'F', 'GASK': 'G', 'BOLT': 'B'}
    grouped = {columns[kind]+number for kind, number in expected if kind in columns}
    remaining = {number for kind, number in expected if kind not in columns}
    sheet = template.sheet
    leaders = [tuple(paths) for paths in attached_leaders(sheet, native)]
    points = {hit.point for item in detail.items if item.part.kind != 'gasket' for hit in sheet.hits
              if hit.reference == item.part.reference}
    roots = {leader[-1][0] for leader in leaders}
    for path in sheet.plot.paths:
        if len(path) not in {2, 3}:
            continue
        for line in (path, path[::-1]):
            if (line[0] not in roots and 2.5 < math.dist(line[0], line[-1]) < 42
                    and any(math.dist(line[0], point) <= 5.2 for point in points)
                    and any(segment_distance(line[0], a, b)[0] <= 2.8 for trace in native.paths
                            for a, b in pairwise(trace))):
                leaders.append((line,))
                roots.add(line[0])
    chart = PaperAxis((0., 0.), (1., 0.))
    preserved, captured = [], set()
    for path in sheet.plot.paths:
        if len(path) != 5 or path[0] != path[-1]:
            continue
        left, bottom, right, top = bounds(path)
        width, height = right-left, top-bottom
        if not (2.3 <= width <= 31 and 2.7 <= height <= 6.5
                and all(abs(a[0]-b[0]) < .13 or abs(a[1]-b[1]) < .13 for a, b in pairwise(path))):
            continue
        attached = [leader for leader in leaders if left-1.2 <= leader[-1][-1][0] <= right+1.2
                    and bottom-1.2 <= leader[-1][-1][1] <= top+1.2]
        if len(attached) != 1:
            continue
        box = (left+.22, bottom+.22, right-.22, top-.22)
        if width < 9:
            for number in remaining:
                if ink := boxed_serial(sheet, box, number, template.tables.font):
                    captured.add(number)
                    preserved.extend([path, *attached[0], *(line for _, _, strokes in ink[2] for line in strokes)])
                    break
        elif grouped:
            words = region_words(sheet, chart, box, rotate=False)
            seen = ''.join(word.text.upper() for word in words)
            fields = {prefix+digits.translate(str.maketrans('SOIL','5011'))
                      for prefix, digits in re.findall(r'([FGB])([0-9SOIL]+)', seen)}
            missing = grouped-fields
            if len(missing) == 1:
                serial, = missing
                if serial.startswith('B') and 'B' in seen and trailing_serial(sheet, box, serial[1:], template.tables.font):
                    fields.add(serial)
            if grouped == fields:
                content = [line for line in sheet.plot.paths if all(
                    box[0] <= x <= box[2] and box[1] <= y <= box[3] for x, y in line)]
            else:
                ink = flange_fields(sheet, words)
                if not grouped <= ink.keys():
                    continue
                content = [line for field in sorted(grouped) for line in ink[field]]
            captured.update(grouped)
            preserved.extend([path, *attached[0], *content])
    if captured != grouped | remaining:
        raise InputError('原图法兰组合标注无法与本段材料完整核对。')
    return preserved


def continuation_annotations(sheet, native):
    from app.services.native_coordinate_anchors import caption_points
    from app.services.paired_cut_glyphs import region_words

    result = []
    chart = PaperAxis((0., 0.), (1., 0.))
    for head, leader in attached_leaders(sheet, native):
        root = head[1]
        terminals = [world for world, paper in native.points.items() if math.dist(root, paper) < .31]
        if not terminals:
            continue
        x, y = leader[-1]
        lateral = -1 if x < root[0] else 1
        left, right = sorted((x+.2*lateral, x+38.*lateral))
        region = (left, y-20., right, y+7)
        observations = region_words(sheet, chart, region, rotate=False)
        if not any(math.dist(observed, world) <= 1.
                   for observed in caption_points(observations) for world in terminals):
            continue
        content = [path for path in sheet.plot.paths if all(
            left < px < right and region[1] < py < region[3] for px, py in path)]
        result.extend([head, leader, *content])
    return result
