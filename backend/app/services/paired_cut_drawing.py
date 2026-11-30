"""Prepare original-sheet cut details and matched native delivery copies."""
from collections import defaultdict
from dataclasses import replace
from itertools import count, pairwise
import math
from pathlib import Path

from app.domain.connections import dn_mm
from app.domain.geometry import segment_distance
from app.domain.location_state import effective_location_status
from app.domain.models import InputError, PlotPatch
from app.parsers.hit import parse_hit
from app.parsers.plt import parse_plt
from app.rendering.native_numbers import native_number_style
from app.rendering.plt_edits import encode_edited_plot, segment_key
from app.services.material_pieces import material_inventory
from app.services.paired_cut_dimensions import PaperAxis, mark_piece, source_dimension, split_dimension
from app.services.paired_cut_glyphs import cut_weld_paths, matching_piece_tag, original_butt_marks
from app.services.paired_cut_table import read_cut_rows, replace_cut_row
from app.services.stock_clearance import counted_tube
from app.services.weld_details import physical_tubes


OLD_PAIRED_CUT_WARNING = 'PLT 配套路线保留原始底图；分段焊口仅以引线和编号标注，原始 PLT／HIT 不变。'
CUT_REVIEW_PREFIX = '原图切管尺寸和切管表待复核。'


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
        lengths = []
        for a, b in pairwise(points):
            match = [piece for piece in after[original.part.id]
                     if math.dist(piece.ends_mm[0], a) < .02 and math.dist(piece.ends_mm[1], b) < .02]
            if len(match) != 1:
                raise InputError('分段位置与平台切管表的直管端点不一致。')
            lengths.append(round(match[0].quantity))
        yield original, points, rows, lengths


def paper_location(row):
    location = row.get('location')
    if location and effective_location_status(row) in {'located', 'manual'}:
        return location['page'], (location['x_mm'], location['y_mm'])
    return None


def pipe_end(point, page, welds):
    locations = {location[1] for row in welds if row.get('xyz_mm') is not None
                 and math.dist(row['xyz_mm'], point) < .15
                 and (location := paper_location(row)) and location[0] == page}
    if len(locations) != 1:
        raise InputError(f'第 {page} 页直管端口缺少唯一的原图定位。')
    return locations.pop()


def matching_cut_row(sheets, page, cache, length, bore):
    candidates = []
    for sheet in sorted(sheets, key=lambda sheet: sheet.number != page):
        rows = cache[sheet.number]
        if isinstance(rows, InputError):
            continue
        # ISODRAFT can round a native cut length at the individual component
        # boundaries. Permit its last-millimetre difference in the source only.
        matches = [(sheet, rows, row) for row in rows
                   if abs(int(row.length.text)-length) <= 1 and row.diameter_mm() == bore]
        if sheet.number == page and len(matches) == 1:
            return matches[0]
        candidates.extend(matches)
    if len(candidates) == 1:
        return candidates[0]
    if all(isinstance(rows, InputError) for rows in cache.values()):
        raise InputError(f'第 {page} 页切管表无法核对。{cache[page]}')
    raise InputError(f'第 {page} 页无法唯一对应 DN {bore:g}、净长 {length:.0f} mm 的原切管表行。')


def build_paired_cut_edits(model, sheets, welds, cuts, bundle):
    """Return updated sheets, native file bytes, and the pieces used on the drawing."""
    by_page = {sheet.number: sheet for sheet in sheets}
    by_stem = {(path.stem.casefold(), path.suffix.casefold()): path for path in Path(bundle).iterdir()
               if path.is_file()}
    patches = defaultdict(PlotPatch)
    hit_additions = defaultdict(list)
    table_cache = {}
    page_words = defaultdict(list)
    reserved_rows = defaultdict(dict)
    used_rows = defaultdict(set)
    drawing_pieces = []
    number_styles = {}
    butt_marks = {}
    cut_ids = {row['weld_id'] for row in cuts}
    original_welds = [row for row in welds if row['weld_id'] not in cut_ids]
    original_count = sum(counted_tube(piece.part) for piece in material_inventory(model, original_welds))
    largest = original_count
    for sheet in sheets:
        try:
            native_rows = read_cut_rows(sheet, page_words[sheet.number])
            table_cache[sheet.number] = native_rows
            largest = max(largest, *(int(row.number.split('.')[0]) for row in native_rows))
        except InputError as error:
            table_cache[sheet.number] = error
    numbers = count(largest+1)

    for original, points, rows, lengths in cut_runs(model, welds, cuts):
        located = [paper_location(row) for row in rows]
        pages = {location[0] for location in located if location}
        weld_numbers = '、'.join(row['number'] or '待编号' for row in rows)
        if None in located or len(pages) != 1:
            raise InputError(f'切管焊口 {weld_numbers} 缺少同页的可靠定位。')
        page = pages.pop()
        sheet = by_page[page]
        first, last = (pipe_end(point, page, welds) for point in (points[0], points[-1]))
        paper = [first, *(location[1] for location in located), last]
        if (last[0], last[1]) < (first[0], first[1]):
            paper.reverse()
            points.reverse()
            lengths.reverse()
        dimension = source_dimension(sheet, PaperAxis(paper[0], paper[-1]))
        patch = patches[page]
        if patch.removed.intersection(dimension.segments):
            raise InputError(f'第 {page} 页两个直管段对应到同一条原尺寸线。')

        bore = dn_mm(original.part.bore, model.bore_unit)
        if not bore:
            raise InputError('原直管缺少可核对的公称口径。')
        length = original.quantity
        table_sheet, native_rows, original_row = matching_cut_row(sheets, page, table_cache, length, bore)
        table_page = table_sheet.number
        if original_row.number in used_rows[table_page]:
            raise InputError(f'第 {table_page} 页同一切管表行对应多段直管。')
        used_rows[table_page].add(original_row.number)
        axis = dimension.axis
        boundaries = [axis.project(point)[0] for point in paper]
        tag = matching_piece_tag(sheet, axis, original_row.number, boundaries)
        patch.text_boxes.append(tag.box)
        if table_page not in number_styles:
            table_words = [word for row in native_rows for word in (row.piece, row.length, row.bore)]
            number_styles[table_page] = native_number_style(table_sheet.plot, table_words, page_words[table_page])
        font = number_styles[table_page]
        names = replace_cut_row(table_sheet, patches[table_page], native_rows, original_row, lengths, tag.child,
                                reserved_rows[table_page], numbers, font)
        split_dimension(sheet, patch, dimension, paper, (points[0], points[-1]), model.components, lengths, font)
        for index, (span, name) in enumerate(zip(pairwise(boundaries), names)):
            if index != tag.child:
                mark_piece(sheet, patch, axis, span, name, dimension.offset, font, tag)
        if page not in butt_marks:
            sources = [location[1] for row in original_welds if row['kind'] == 'bw'
                       and (location := paper_location(row)) and location[0] == page]
            butt_marks[page] = original_butt_marks(sheet, sources)
        for row, (_, point) in zip(rows, located):
            patch.added.extend(cut_weld_paths(sheet, axis, point, butt_marks[page]))
            hit_additions[page].append((row['weld_id'], point))
        drawing_pieces.extend({'page':page, 'table_page':table_page, 'piece':name, 'length_mm':length, 'dn_mm':bore}
                              for name, length in zip(names, lengths))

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
    return output, edited, drawing_pieces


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
