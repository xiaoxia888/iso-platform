"""Prepare original-sheet cut details and matched native delivery copies."""
from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import count, groupby, pairwise
import math
from pathlib import Path

from app.domain.connections import dn_mm
from app.domain.geometry import point_key, projection, segment_distance, subtract
from app.domain.location_state import effective_location_status
from app.domain.material_takeoff import auxiliary_tube_ids
from app.domain.models import InputError, PlotPatch, Sheet
from app.parsers.hit import parse_hit
from app.parsers.plt import parse_plt
from app.rendering.native_numbers import complete_number_style, native_number_style
from app.rendering.plt_edits import encode_edited_plot, segment_key
from app.services.cut_table import measured_pieces, verified_printed_table
from app.services.material_pieces import material_inventory
from app.services.locating import continuous_axis
from app.services.native_axis_anchors import support_controls
from app.services.native_coordinate_anchors import labelled_pipe_controls
from app.services.paired_cut_dimensions import PaperAxis, mark_cut_lengths, source_dimension
from app.services.native_port_geometry import unit
from app.services.paired_cut_glyphs import (bounds, corners, cut_weld_paths, matching_piece_tag, native_tag_words,
                                           original_butt_marks, original_weld_legend)
from app.services.paired_cut_table import draw_cut_table, erase_word, read_cut_rows, rectangle, same_table_slot
from app.services.stock_clearance import counted_tube
from app.services.split_locating import run_anchors
from app.services.weld_details import physical_tubes


OLD_PAIRED_CUT_WARNING = 'PLT 配套路线保留原始底图；分段焊口仅以引线和编号标注，原始 PLT／HIT 不变。'
CUT_REVIEW_PREFIX = '原图切管尺寸和切管表待复核。'
AUXILIARY_TABLE_WARNING = '原图切管表中的支架辅助折返已移除，原图安装尺寸需按模型复核。'


class SourceCutRowError(InputError):
    """The source table needs a more focused read before it can be matched."""


def interior(point, ends):
    gap, fraction = segment_distance(point, *ends)
    return gap < .15 and 1e-7 < fraction < 1-1e-7


def cut_runs(model, welds, cuts):
    cut_ids = {row['weld_id'] for row in cuts}
    original_welds = [row for row in welds if row['weld_id'] not in cut_ids]
    tubes = physical_tubes(model, original_welds)
    before = defaultdict(list)
    after = defaultdict(list)
    for rows, inventory in ((original_welds, before), (welds, after)):
        for piece in material_inventory(model, rows):
            if piece.ends_mm and counted_tube(piece.part):
                inventory[piece.part.id].append(piece)
    originals = {}
    grouped = defaultdict(list)
    for row in cuts:
        owners = {tubes[key]['representative'].id for key in row.get('stock_component_ids', row['component_ids'])
                  if key in tubes}
        candidates = [piece for key in owners for piece in before[key] if interior(row['xyz_mm'], piece.ends_mm)]
        if len(candidates) != 1:
            raise InputError(f'焊口 {row["number"] or "待编号"} 未能唯一对应到原图的一段计料直管。')
        original = candidates[0]
        grouped[original.physical_key].append(row)
        originals[original.physical_key] = original
    for key, rows in grouped.items():
        original = originals[key]
        start, end = original.ends_mm
        rows.sort(key=lambda row: segment_distance(row['xyz_mm'], start, end)[1])
        points = [start, *(row['xyz_mm'] for row in rows), end]
        pieces = []
        for a, b in pairwise(points):
            match = [piece for piece in after[original.part.id]
                     if math.dist(piece.ends_mm[0], a) < .02 and math.dist(piece.ends_mm[1], b) < .02]
            if len(match) != 1:
                raise InputError('分段位置与平台切管表的直管端点不一致。')
            pieces.append(match[0])
        yield original, points, rows, pieces


def paper_location(row):
    location = row.get('location')
    if location and effective_location_status(row) in {'located', 'manual'}:
        return location['page'], (location['x_mm'], location['y_mm'])
    return None


def pipe_end(point, page, welds):
    locations = {location[1] for row in welds if row.get('xyz_mm') is not None
                 and math.dist(row['xyz_mm'], point) < .15
                 and (location := paper_location(row)) and location[0] == page}
    if len(locations) > 1:
        raise InputError(f'第 {page} 页直管端口缺少唯一的原图定位。')
    return next(iter(locations), None)


def visible_run(sheet, points, located, welds, supports, *, model=None, captions=None):
    start, end = points[0], points[-1]
    page = sheet.number
    ends = [pipe_end(point, page, welds) for point in (start, end)]
    cut_points = [location[1] for location in located]
    if all(ends):
        return [ends[0], *cut_points, ends[1]], True

    # A physical end can be a support/coordinate leader or lie off this page.
    # Only use anchors independently established on the visible tube.
    controls = [(xyz, loc) for xyz, loc in supports if loc['page'] == page]
    for row in welds:
        if row.get('xyz_mm') is None:
            continue
        loc = row.get('location') or {}
        if loc.get('page') != page:
            continue
        if row['source'] == 'split':
            if any(math.dist(row['xyz_mm'], point) < .02 for point in points[1:-1]):
                controls.extend((anchor['xyz_mm'], {**anchor, 'page': page})
                                for anchor in loc.get('stock_controls', ()))
        elif paper_location(row):
            controls.append((row['xyz_mm'], loc))
    if model is not None:
        anchors = run_anchors(start, end, controls)
        controls.extend(labelled_pipe_controls(model, {page:sheet}, (start,end), anchors,
                                              continuous_axis, captions))
    fractions = [segment_distance(point, start, end)[1] for point in (points[1], points[-2])]
    chosen = [None, None]
    for index, (existing, cut, threshold) in enumerate(zip(ends, (cut_points[0], cut_points[-1]), fractions)):
        if existing:
            chosen[index] = (float(index), existing)
            continue
        candidates = defaultdict(set)
        for xyz, loc in controls:
            gap, station = segment_distance(xyz, start, end)
            near = station < threshold if index == 0 else station > threshold
            paper = loc['x_mm'], loc['y_mm']
            if gap <= .15 and near and continuous_axis(sheet.plot, paper, cut):
                candidates[round(station, 8)].add(paper)
        if candidates:
            station = min(candidates) if index == 0 else max(candidates)
            positions = candidates[station]
            if len(positions) == 1:
                chosen[index] = (station, positions.pop())
    if not all(chosen):
        raise InputError(f'第 {page} 页直管端口缺少唯一的原图定位。')
    (lo, first), (hi, last) = chosen
    full_span = lo == 0. and hi == 1.
    if not continuous_axis(sheet.plot, first,last):
        raise InputError(f'第 {page} 页确认的两端之间缺少连续直管图形。')
    return [first, *cut_points, last], full_span


@dataclass(frozen=True)
class SheetRun:
    sheet: Sheet
    axis: PaperAxis
    boundaries: list[float]
    piece_indexes: list[int]
    cuts: list
    full_span: bool


def sheet_runs(model, sheets, points, rows, located, welds, supports, captions):
    # Neighbouring sheets may show different portions of the same stock pipe.
    # A page break bounds the visible range without creating a physical piece.
    for page, indices in groupby(range(len(located)), key=lambda index: located[index][0]):
        first, *rest = indices
        stop = (rest[-1] if rest else first)+1
        sheet = sheets[page]
        world = points[first:stop+2]
        paper, full_span = visible_run(sheet, world, located[first:stop], welds, supports,
                                       model=model, captions=captions)
        piece_indexes = list(range(first, stop+1))
        if paper[-1] < paper[0]:
            paper.reverse()
            piece_indexes.reverse()
        axis = PaperAxis(paper[0], paper[-1])
        if axis.length < 5:
            raise InputError(f'第 {page} 页直管在原图上的长度不足以布置分段尺寸。')
        positions = list(map(axis.project, paper))
        boundaries = [along for along, _ in positions]
        if any(abs(across) > .6 for _, across in positions) or any(a >= b for a, b in pairwise(boundaries)):
            raise InputError(f'第 {page} 页分段点与原图直管轴线的位置不一致。')
        cuts = [(row, loc[1]) for row, loc in zip(rows[first:stop], located[first:stop])]
        yield SheetRun(sheet, axis, boundaries, piece_indexes, cuts,
                       full_span and first == 0 and stop == len(located))


def run_piece_tags(runs, number, font, *, ink_only=False):
    tags, errors = {}, []
    for index, run in enumerate(runs):
        try:
            tags[index] = matching_piece_tag(run.sheet, run.axis, number, run.boundaries, font, ink_only=ink_only)
        except InputError as error:
            errors.append(error)
    if not tags:
        raise errors[0]
    if len({runs[index].piece_indexes[tag.child] for index, tag in tags.items()}) != 1:
        raise InputError(f'跨页原件号 <{number}> 对应到不同的分段直管。')
    return tags


def piece_pages(runs, tags):
    owners, widths = {}, {}
    for index, run in enumerate(runs):
        for piece, (left, right) in zip(run.piece_indexes, pairwise(run.boundaries)):
            if right-left > widths.get(piece, 0.):
                owners[piece], widths[piece] = index, right-left
    for index, tag in tags.items():
        owners[runs[index].piece_indexes[tag.child]] = index
    return owners


def draw_run_lengths(run, patch, names, lengths, font, tag, selected):
    level = 0.
    if run.full_span:
        try:
            dimension = source_dimension(run.sheet, run.axis)
        except InputError:
            pass
        else:
            level = dimension.offset
            patch.text_boxes.append(bounds(dimension.label_box))
            ux, uy = run.axis.direction
            side = math.copysign(1., level)
            for _, point in run.cuts:
                patch.weld_leader_directions[point] = (side*uy, -side*ux)
    mark_cut_lengths(run.sheet, patch, run.axis, run.boundaries, names, lengths, font, tag,
                     selected=selected, dimension_level=level)
    return patch


def sheet_number_style(sheet, rows, styles, page_words):
    if sheet.number not in styles:
        words = [word for row in rows for word in (row.piece, row.length, row.bore)]
        styles[sheet.number] = native_number_style(sheet.plot, words, page_words[sheet.number])
    return styles[sheet.number]


def matching_cut_row(sheets, runs, cache, styles, page_words, length, bore, traced_length):
    pages = {run.sheet.number for run in runs}
    candidates, errors = [], []
    # ISODRAFT can round the native length at individual component boundaries.
    allowed_lengths = (length, traced_length) if traced_length-length > 1 else (length,)
    for legacy, target in enumerate((*allowed_lengths, None)):
        if candidates:
            break
        for sheet in sheets:
            rows = cache[sheet.number]
            if isinstance(rows, InputError):
                continue
            for row in rows:
                if row.diameter_mm() != bore or (target is not None and abs(int(row.length.text)-target) > 1):
                    continue
                try:
                    font = sheet_number_style(sheet, rows, styles, page_words)
                    tags = run_piece_tags(runs, row.number, font, ink_only=target is None)
                except InputError as error:
                    if target is not None:
                        errors.append(error)
                else:
                    candidates.append(((legacy, sheet.number not in pages), sheet, rows, row, font, tags))
    candidates.sort(key=lambda item: item[0])
    if candidates and (len(candidates) == 1 or candidates[0][0] < candidates[1][0]):
        return candidates[0][1:]
    page = runs[0].sheet.number
    if candidates:
        raise InputError(f'第 {page} 页 DN {bore:g}、净长 {length:.0f} mm 对应多个原切管表行。')
    if len(errors) == 1:
        raise SourceCutRowError(str(errors[0])) from errors[0]
    if all(isinstance(rows, InputError) for rows in cache.values()):
        raise SourceCutRowError(f'第 {page} 页切管表无法核对。{cache[page]}')
    raise SourceCutRowError(f'第 {page} 页无法唯一对应 DN {bore:g}、净长 {length:.0f} mm 的原切管表行。')


def traced_stock_length(model, tubes, original):
    """Use the raw length only to identify a legacy row that counted tube retracing."""
    group = tubes[original.part.id]
    if original.ends_mm != (group['start'], group['end']):
        return original.quantity
    return sum(math.dist(*part.ports) for part in model.components if part.id in group['members'])


def auxiliary_piece_tag(model, sheets, parts, number, font):
    references = {part.reference.removeprefix('LSTU_') for part in parts}
    support_refs = {part.reference for part in model.components if part.kind == 'support'}
    a, b = parts[0].ports
    direction = unit(projection(subtract(b, a), model.options[41]))
    if not direction:
        return None
    ux, uy = direction if direction[0] >= 0 else tuple(-value for value in direction)
    matches = {}
    for sheet in sheets:
        for x, y in {hit.point for hit in sheet.hits if hit.reference in references & support_refs}:
            axis = PaperAxis((x-28*ux, y-28*uy), (x+28*ux, y+28*uy))
            for rotate in (False, True):
                for ink in native_tag_words(sheet, axis, number, font, rotate):
                    center = axis.point(*ink.word.center) if rotate else ink.word.center
                    if ink.station is None or abs(ink.station-28) > 12 or math.dist(center, (x, y)) > 20:
                        continue
                    box = bounds(axis.point(*point) for point in corners(ink.word.box)) if rotate else ink.word.box
                    matches[sheet.number, point_key(center, 1)] = sheet.number, box, ink.paths
    return next(iter(matches.values())) if len(matches) == 1 else None


def remove_auxiliary_cut_rows(model, sheets, welds, patches, table_cache, page_words, used_rows, additions):
    auxiliary = auxiliary_tube_ids(model)
    unused = [(sheet, row) for sheet in sheets if not isinstance(table_cache[sheet.number], InputError)
              for row in table_cache[sheet.number] if row.number not in used_rows[sheet.number]]
    published = [row.published(sheet.number) for sheet, row in unused]
    if not auxiliary or verified_printed_table(model, {'welds':welds}, [*published, *additions]):
        return unused, []
    traces = defaultdict(list)
    for part in model.components:
        if part.id in auxiliary:
            traces[tuple(sorted(map(point_key, part.ports)))].append(part)
    omitted = {}
    for parts in traces.values():
        if len(parts) != 2 or parts[0].bore != parts[1].bore:
            continue
        bore = dn_mm(parts[0].bore, model.bore_unit)
        length = sum(math.dist(*part.ports) for part in parts)
        candidate = [(sheet, row) for sheet, row in unused if row.diameter_mm() == bore
                     and abs(int(row.length.text)-length) <= 1]
        if len(candidate) != 1:
            continue
        (table_sheet, row), = candidate
        font = native_number_style(table_sheet.plot, [row.piece, row.length, row.bore], page_words[table_sheet.number])
        if tag := auxiliary_piece_tag(model, sheets, parts, row.number, font):
            omitted[table_sheet.number, row.number] = table_sheet, row, tag
    remaining = [(sheet, row) for sheet, row in unused if (sheet.number, row.number) not in omitted]
    if not omitted or not verified_printed_table(
        model, {'welds':welds}, [*(row.published(sheet.number) for sheet, row in remaining), *additions]
    ):
        return unused, []
    for sheet, row, (page, box, paths) in omitted.values():
        for word in (row.piece, row.length, row.bore):
            erase_word(sheet, patches[sheet.number], word)
        patches[page].removed.update(segment_key(a, b) for path in paths for a, b in pairwise(path))
        patches[page].text_masks.append(rectangle(box, .15))
    return remaining, [row.published(sheet.number) for sheet, row, _ in omitted.values()]


def reread_unchanged_rows(sheets, table_cache, used_rows, *, inch_hint, from_plot=False):
    found = []
    for sheet in sheets:
        number = sheet.number
        initial = table_cache[number]
        if isinstance(initial, InputError):
            continue
        used = used_rows[number]
        source = replace(sheet, base_pdf='') if from_plot and sheet.base_pdf else sheet
        try:
            rows = read_cut_rows(source, [], inch_hint=inch_hint, retry_columns=True)
        except InputError:
            rows = initial
        by_number = {row.number: row for row in rows}
        for old in initial:
            if old.number not in used:
                continue
            reread = by_number.get(old.number)
            if (not reread or not same_table_slot(old, reread)
                    or old.published(number) != reread.published(number)):
                rows = initial
                break
        found.extend((sheet, row) for row in rows if row.number not in used)
    return found


def bind_unchanged_rows(inventory, source, replaced):
    """Retain proven original numbers and write lengths from the IDF inventory."""
    remaining = sorted((value for key, value in inventory.items() if key not in replaced),
                       key=lambda item: (item[1], item[0].quantity))
    if len(remaining) != len(source) or any(not row.diameter_mm() for _, row in source):
        return None
    order = sorted(range(len(source)), key=lambda i: (source[i][1].diameter_mm(), int(source[i][1].length.text)))
    result = list(source)
    for index, (piece, bore, remark) in zip(order, remaining):
        sheet, row = source[index]
        if row.diameter_mm() != bore or abs(int(row.length.text)-piece.quantity) > 1.01:
            return None
        result[index] = (sheet, row, {'page':sheet.number, 'piece':row.number, 'length_mm':round(piece.quantity),
                                      'dn_mm':bore, 'remark':remark})
    return result


def build_paired_cut_edits(model, sheets, welds, cuts, bundle):
    """Return updated sheets, native file bytes, and the pieces used on the drawing."""
    try:
        return edit_paired_cut_sheets(model, sheets, welds, cuts, bundle, retry_columns=False)
    except SourceCutRowError:
        # Read the piece, length and bore columns separately before giving up
        # on a cut whose original row disappeared in the full-sheet OCR.
        return edit_paired_cut_sheets(model, sheets, welds, cuts, bundle, retry_columns=True)


def edit_paired_cut_sheets(model, sheets, welds, cuts, bundle, *, retry_columns):
    by_page = {sheet.number: sheet for sheet in sheets}
    by_stem = {(path.stem.casefold(), path.suffix.casefold()): path for path in Path(bundle).iterdir()
               if path.is_file()}
    patches = defaultdict(PlotPatch)
    hit_additions = defaultdict(list)
    table_cache = {}
    page_words = defaultdict(list)
    table_updates = defaultdict(dict)
    used_rows = defaultdict(set)
    drawing_pieces = []
    runs_to_draw = []
    number_styles = {}
    butt_marks = {}
    cut_ids = {row['weld_id'] for row in cuts}
    original_welds = [row for row in welds if row['weld_id'] not in cut_ids]
    tubes = physical_tubes(model, original_welds)
    supports = None
    captions = {}
    original_count = sum(counted_tube(piece.part) for piece in material_inventory(model, original_welds))
    largest = original_count
    for sheet in sheets:
        try:
            native_rows = read_cut_rows(sheet, page_words[sheet.number], inch_hint=model.bore_unit == 'inch-sixteenths',
                                        retry_columns=retry_columns)
            table_cache[sheet.number] = native_rows
            largest = max(largest, *(int(row.number.split('.')[0]) for row in native_rows))
        except InputError as error:
            table_cache[sheet.number] = error
    numbers = count(largest+1)

    for original, points, rows, pieces in cut_runs(model, welds, cuts):
        located = [paper_location(row) for row in rows]
        weld_numbers = '、'.join(row['number'] or '待编号' for row in rows)
        if None in located:
            raise InputError(f'切管焊口 {weld_numbers} 缺少可靠的原图定位。')
        page = located[0][0]
        if supports is None and (any(loc[0] != page for loc in located)
                                 or any(pipe_end(point, page, welds) is None for point in (points[0], points[-1]))):
            supports = support_controls(model, sheets)
        runs = list(sheet_runs(model, by_page, points, rows, located, welds, supports or (), captions))

        bore = dn_mm(original.part.bore, model.bore_unit)
        if not bore:
            raise InputError('原直管缺少可核对的公称口径。')
        length = original.quantity
        traced = traced_stock_length(model, tubes, original)
        table_sheet, _, original_row, font, tags = matching_cut_row(
            sheets, runs, table_cache, number_styles, page_words, length, bore, traced)
        table_page = table_sheet.number
        if original_row.number in used_rows[table_page]:
            raise InputError(f'第 {table_page} 页同一切管表行对应多段直管。')
        used_rows[table_page].add(original_row.number)
        if set('0123456789')-font.glyphs.keys():
            related = []
            for sheet in sheets:
                remaining = table_cache[sheet.number]
                if sheet.number == table_page or isinstance(remaining, InputError):
                    continue
                try:
                    related.append(sheet_number_style(sheet, remaining, number_styles, page_words))
                except InputError:
                    continue
            font = complete_number_style(font, related)
            number_styles[table_page] = font
        original_run, original_tag = next(iter(tags.items()))
        owner = piece_pages(runs, tags)
        order = runs[0].piece_indexes if len(runs) == 1 else list(range(len(pieces)))
        retained = runs[original_run].piece_indexes[original_tag.child]
        ends = list(pairwise([None, *rows, None]))
        plan = {}
        for index in order:
            left, right = ends[index]
            weld_labels = dict.fromkeys(row['number'] or '待编号' for row in (left, right) if row)
            piece = pieces[index]
            name = original_row.number if index == retained else str(next(numbers))
            plan[index] = {'page':runs[owner[index]].sheet.number, 'table_page':table_page,
                           'physical_key':piece.physical_key, 'piece':f'<{name}>', 'length_mm':round(piece.quantity),
                           'dn_mm':bore, 'remark':'分段焊口 ' + ' / '.join(weld_labels)}
        table_updates[table_page][original_row] = [
            {**piece, 'page':table_page, 'piece':piece['piece'][1:-1]} for piece in plan.values()
        ]
        drawing_pieces.extend(plan.values())
        runs_to_draw.append((runs, tags, owner, plan, font))

    additions = [{**piece, 'page':piece['table_page'], 'piece':piece['piece'][1:-1]} for piece in drawing_pieces]
    source_rows, omitted = remove_auxiliary_cut_rows(model, sheets, welds, patches, table_cache,
                                                     page_words, used_rows, additions)
    inventory = {piece.physical_key: (piece, bore, remark)
                 for piece, bore, remark in measured_pieces(model, {'welds':welds})}
    replaced = {row['physical_key'] for row in additions}
    unchanged = bind_unchanged_rows(inventory, source_rows, replaced)
    for from_plot in (False, True):
        if unchanged is not None or (from_plot and not any(sheet.base_pdf for sheet in sheets)):
            break
        refined = reread_unchanged_rows(sheets, table_cache, used_rows,
                                       inch_hint=model.bore_unit == 'inch-sixteenths', from_plot=from_plot)
        unchanged = bind_unchanged_rows(inventory, refined, replaced)
    for sheet, source, row in unchanged or ():
        if str(row['length_mm']) != source.length.text:
            table_updates[sheet.number][source] = [row]
    for page, updates in table_updates.items():
        rows = {row.number: row for row in table_cache[page]}
        rows.update((row.number, row) for row in updates)
        sheet = by_page[page]
        font = sheet_number_style(sheet, rows.values(), number_styles, page_words)
        draw_cut_table(sheet, patches[page], rows.values(), updates, font)

    for runs, tags, owner, plan, font in runs_to_draw:
        original_tag = next(iter(tags.values()))
        for index, run in enumerate(runs):
            sheet, axis = run.sheet, run.axis
            page = sheet.number
            patch = patches[page]
            tag = tags.get(index)
            if tag is None:
                tag = replace(original_tag, child=-1, relocated_paths=())
            elif tag.relocated_paths:
                patch.removed.update(segment_key(a, b) for path in tag.relocated_paths for a, b in pairwise(path))
                patch.text_masks.append(rectangle(tag.box, .16))
            else:
                patch.text_boxes.append(tag.box)
            selected = {local for local, piece in enumerate(run.piece_indexes) if owner[piece] == index}
            draw_run_lengths(run, patch, [plan[p]['piece'] for p in run.piece_indexes],
                             [plan[p]['length_mm'] for p in run.piece_indexes], font, tag, selected)
            if page not in butt_marks:
                sources = [loc[1] for row in original_welds if row['kind'] == 'bw'
                           and (loc := paper_location(row)) and loc[0] == page]
                legends = {kind: original_weld_legend(sheet, page_words[page], kind) for kind in ('shop', 'field')}
                butt_marks[page] = (original_butt_marks(sheet, sources), legends)
            for row, point in run.cuts:
                marks, legends = butt_marks[page]
                kind = row.get('classification')
                patch.added.extend(cut_weld_paths(sheet, axis, point, marks, legends.get(kind, legends['shop']),
                                                  prefer_legend=kind == 'field'))
                hit_additions[page].append((row['weld_id'], point))

    published = [*(row for _, _, row in unchanged), *additions] if unchanged is not None else []
    published.sort(key=lambda row: (row['page'], tuple(map(int, row['piece'].split('.')))))
    output = []
    edited = {}
    for sheet in sheets:
        if sheet.number not in patches:
            output.append(sheet)
            continue
        patch = patches[sheet.number]
        key = sheet.stem.casefold()
        plt, hit = by_stem[(key, '.plt')], by_stem[(key, '.hit')]
        edited[plt.name] = encode_edited_plot(plt.read_bytes(), patch)
        plot = parse_plt(edited[plt.name])
        kept = [segment for segment in sheet.plot.segments if segment_key(*segment) not in patch.removed]
        if ((plot.width_mm, plot.height_mm) != (sheet.plot.width_mm, sheet.plot.height_mm)
                or plot.segments[:len(kept)] != kept):
            raise InputError(f'第 {sheet.number} 页的原图几何校验未通过。')
        # OCR of the same sheet already located its printed words. Keep the
        # original continuation text clear of the new weld number leaders.
        printed_text_boxes = [
            word.box for word in page_words[sheet.number]
            if 3 <= len(word.text) and any(char.isalnum() for char in word.text)
            and .7 <= word.box[3]-word.box[1] <= 7
        ]
        plot.text_boxes = list(dict.fromkeys([*sheet.plot.text_boxes, *patch.text_boxes, *printed_text_boxes]))
        edited[hit.name] = with_cut_hits(hit.read_bytes(), sheet.hits, hit_additions[sheet.number])
        output.append(replace(sheet, plot=plot, hits=parse_hit(edited[hit.name]), plot_patch=patch))
    return output, edited, drawing_pieces, published, omitted


def with_cut_hits(source, hits, additions):
    if not additions:
        return source
    references = {hit.reference for hit in hits}
    lines = []
    for weld_id, (x, y) in additions:
        reference = 'WELD_' + weld_id
        if reference in references:
            raise InputError('切管焊口与原 HIT 中的定位引用重复。')
        references.add(reference)
        lines.append(f" {x:10.1f} {y:10.1f} ={reference} 'weld point'\r\n")
    separator = b'\r\n' if source and not source.endswith((b'\r', b'\n')) else b''
    return source + separator + ''.join(lines).encode('ascii')
