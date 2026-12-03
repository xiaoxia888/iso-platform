"""Render a fabrication detail on the source sheet with its native plot edits."""
from dataclasses import replace
from itertools import pairwise

from app.domain.models import InputError, Plot, PlotPatch
from app.rendering.export import draw_weld_labels
from app.rendering.layout import place_labels
from app.rendering.leaders import segment_hits_box
from app.rendering.native_pdf import draw_pdf_base
from app.rendering.plt_edits import pdf_edit_overlay
from app.rendering.plt_pdf import PT, draw_plt_base
from app.services.fabrication_native_layout import (continuation_annotations, cut_source, dimension_ink,
                                                    native_dimension_style, rectangular_difference)
from app.services.fabrication_native_tables import material_edits, native_cut_text
from app.services.paired_cut_dimensions import PaperAxis, mark_net_length, mark_piece, net_length_style
from app.services.paired_cut_glyphs import bounds
from app.services.paired_cut_table import append_cut_row, rectangle, table_row_positions


def preserve_table_rules(sheet, masks):
    """Skip over the original column rules while changing table contents."""
    x0 = min(box[0] for box in masks)
    x1 = max(box[2] for box in masks)
    rules = [(a[0]-.23, min(a[1], b[1])-.23, a[0]+.23, max(a[1], b[1])+.23)
             for a, b in sheet.plot.segments if x0 < a[0] < x1 and abs(a[0]-b[0]) < .1
             and abs(a[1]-b[1]) > 18.]
    return [area for box in masks for area in rectangular_difference(box, rules)]


def retained_plot(template, masks, paths):
    original = template.sheet.plot
    result = []
    for path in original.paths:
        retained = []
        for a, b in pairwise(path):
            if any(segment_hits_box((a, b), mask, margin=0.) for mask in masks):
                if len(retained) > 1:
                    result.append(retained)
                retained = []
            else:
                if not retained:
                    retained = [a]
                retained.append(b)
        if len(retained) > 1:
            result.append(retained)
    x0, y0, x1, y1 = template.frame.window
    width, height = original.width_mm, original.height_mm
    text = [box for box in original.text_boxes if not any(
        x < box[2] and xx > box[0] and y < box[3] and yy > box[1] for x, y, xx, yy in masks)]
    text.extend([*template.frame.protected, (0, 0, x0, height), (x1, 0, width, height),
                 (0, 0, width, y0), (0, y1, width, height)])
    result.extend(paths)
    return Plot(width, height, result, [line for path in result for line in pairwise(path)], original.commands, text)


def same_project_styles(template, detail, native, original, welds, styles, numbers):
    """Resolve original cut numbers, reference boxes and dimension rules before drawing."""
    selected = []
    used = set(numbers.values())
    next_number = max((int(row.number.split('.')[0]) for row in template.tables.cuts), default=0) + 1
    items = {item.key: item for item in detail.items}
    for cut in detail.cuts:
        a, b = sorted(native.points[end] for end in cut.ends)
        axis = PaperAxis(a, b)
        row, tag, base_axis = cut_source(template, cut, items[cut.key], original, welds, axis)
        number = numbers.get(cut.key)
        if number is None:
            number = f'<{row.number}>'
            if number in used:
                while f'<{next_number}>' in used:
                    next_number += 1
                number = f'<{next_number}>'
                next_number += 1
        used.add(number)
        try:
            style = native_dimension_style(template.sheet, base_axis, styles=styles)
        except InputError:
            style = None
        selected.append((cut, row, tag, axis, style, number))
    return selected


def cut_table_paths(template, masks, selected):
    sheet, tables = template.sheet, template.tables
    slots = sorted(tables.cuts, key=lambda row: (-row.piece.center[1], row.column))
    patch = PlotPatch()
    for slot, (cut, source, _, _, _, number) in zip(slots, selected):
        patch.added.extend(native_cut_text(sheet, tables, slot, cut, number, bore=source.bore.text))
    if len(selected) > len(slots):
        cleared = replace(sheet, plot=retained_plot(template, masks, ()))
        columns = table_row_positions(sheet, tables.cuts, tables.font)
        reserved = {}
        for cut, source, _, _, _, number in selected[len(slots):]:
            append_cut_row(cleared, patch, columns, source, number, cut.length, reserved, tables.font)
    return patch.added


def detail_window(frame):
    left, bottom, right, top = frame.window
    middle = (top + bottom) / 2
    low = max([bottom + 1, *(box[3] for box in frame.protected if box[3] < middle)])
    high = min([top - 1, *(box[1] for box in frame.protected if box[1] > middle)])
    return left, low, right, high


def centered_shift(window, paths):
    left, low, right, high = window
    x0, y0, x1, y1 = bounds(point for path in paths for point in path)
    if x1 - x0 > right - left - 2 or y1 - y0 > high - low - 2:
        raise InputError('原图绘图区无法容纳本段图形和标注。')
    dx, dy = (left + right - x0 - x1) / 2, (low + high - y0 - y1) / 2
    return dx, dy


def render_fabrication_detail(document, model, job, detail, native, template, original, styles, numbers, fitting_labels):
    sheet, tables = template.sheet, template.tables
    selected = same_project_styles(template, detail, native, original, job['welds'], styles, numbers)
    table_masks, table_paths = material_edits(sheet, tables, detail, model)
    masks = [*template.drawing_masks, *preserve_table_rules(sheet, [tables.cut_box, *table_masks])]
    table_paths.extend(cut_table_paths(template, masks, selected))
    body = [*native.paths, *fitting_labels, *continuation_annotations(sheet, native)]
    for cut, _, _, axis, style, _ in selected:
        if style:
            body.extend(dimension_ink(axis, style, tables.font, cut.length))
    plot = retained_plot(template, masks, body)
    # Large title and table rectangles are suitable for label placement, but
    # their rotated bounding boxes cover the tube when placing a piece tag.
    local = replace(sheet, plot=replace(plot, text_boxes=[]))
    marks = PlotPatch()
    for cut, _, tag, axis, style, number in selected:
        span = (0., axis.length)
        mark_piece(local, marks, axis, span, number, style[0] if style else 0., tables.font, tag, remote=True)
        if not style:
            mark_net_length(local, marks, axis, span, cut.length, net_length_style(tables.font))
    body.extend(marks.added)
    left, low, right, high = detail_window(template.frame)
    dx, dy = centered_shift((left, low, right, high - 8), body)
    body = [[(x + dx, y + dy) for x, y in path] for path in body]
    paths = [*body, *table_paths]
    plot = retained_plot(template, masks, paths)
    plot.text_boxes.extend((a + dx, b + dy, c + dx, d + dy) for a, b, c, d in marks.text_boxes)
    title = ((left + right) / 2 - 23, high - 7, (left + right) / 2 + 23, high)
    plot.text_boxes.append(title)
    patch = PlotPatch(added=paths, text_masks=[rectangle(box) for box in masks])
    edited = replace(sheet, plot=plot, plot_patch=patch)
    welds = []
    for weld in detail.welds:
        x, y = native.points[weld.point]
        welds.append(dict(weld.row, location={'page': sheet.number, 'x_mm': x + dx, 'y_mm': y + dy}))
    placements = place_labels(edited, welds)
    if len(placements) != sum(bool(row.get('number')) for row in welds) or any(
            row.get('error') or row.get('overlap') for row in placements):
        raise InputError('原图样式的焊口编号无法在本段清晰放置。')
    page = document.new_page(width=plot.width_mm * PT, height=plot.height_mm * PT)
    if sheet.base_pdf:
        draw_pdf_base(page, edited)
        pdf_edit_overlay(page, edited)
    else:
        draw_plt_base(page, plot)
    draw_weld_labels(page, edited, placements)
    x0, y0, x1, y1 = title
    page.insert_textbox((x0 * PT, (plot.height_mm - y1) * PT, x1 * PT, (plot.height_mm - y0) * PT),
                        f'预制管段 {detail.number}', fontsize=2.8 * PT, fontname='china-s', align=1)
    return [(cut, number) for cut, _, _, _, _, number in selected]
