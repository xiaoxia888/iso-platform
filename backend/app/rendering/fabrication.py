"""Render a fabrication detail on the source sheet with its native plot edits."""
from dataclasses import replace
from itertools import pairwise

import pymupdf

from app.domain.models import InputError, Plot, PlotPatch
from app.rendering.export import draw_weld_labels
from app.rendering.layout import place_labels
from app.rendering.leaders import segment_hits_box
from app.rendering.native_pdf import draw_pdf_base
from app.rendering.plt_edits import pdf_edit_overlay
from app.rendering.plt_pdf import PT, draw_plt_base
from app.services.fabrication_native_layout import (continuation_annotations, cut_source, dimension_ink,
                                                    material_frames, native_dimension_style, rectangular_difference)
from app.services.fabrication_native_tables import material_codes, material_edits, native_cut_text
from app.services.paired_cut_dimensions import PaperAxis, mark_piece
from app.services.paired_cut_table import box_contains, rectangle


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


def same_project_styles(template, detail, native, original, welds, styles, numbers, used):
    """Resolve original cut numbers, reference boxes and dimension rules before drawing."""
    selected = []
    items = {item.key: item for item in detail.items}
    for cut in detail.cuts:
        a, b = sorted(native.points[end] for end in cut.ends)
        axis = PaperAxis(a, b)
        row, tag, base_axis = cut_source(template, cut, items[cut.key], original, welds, axis)
        number = numbers.get(cut.key, f'<{row.number}>')
        if (native.page, number) in used:
            suffix = 2
            while (native.page, f'<{row.number}.{suffix}>') in used:
                suffix += 1
            number = f'<{row.number}.{suffix}>'
        style = native_dimension_style(template.sheet, base_axis, styles=styles)
        selected.append((cut, row, tag, axis, style, number))
    return selected


def render_fabrication_detail(model, job, detail, native, template, original, styles, numbers, used):
    sheet, tables = template.sheet, template.tables
    selected = same_project_styles(template, detail, native, original, job['welds'], styles, numbers, used)
    table_masks, table_paths = material_edits(sheet, tables, detail, model)
    indexes = {row.code: row.serial for row in tables.material}
    material_numbers = {key: indexes[code] for key, code in material_codes(detail, model).items()}
    if not all(material_numbers.values()):
        raise InputError('原图材料表的序号缺少可核对的笔画。')
    masks = [*template.drawing_masks, *preserve_table_rules(sheet, [tables.cut_box, *table_masks])]
    fit_paths = [*native.paths, *continuation_annotations(sheet, native)]
    if not selected and detail.materials:
        fit_paths.extend(material_frames(template, native, detail, model))
    for cut, source, tag, axis, style, number in selected:
        table_paths.extend(native_cut_text(sheet, tables, source, cut, number))
        fit_paths.extend(dimension_ink(axis, style, tables.font, cut.length))
    window = template.frame.window
    if any(not box_contains(window, point) for path in fit_paths for point in path):
        raise InputError('本段图元或尺寸超出原图绘图区。')
    paths = [*fit_paths, *table_paths]
    plot = retained_plot(template, masks, paths)
    patch = PlotPatch(text_masks=[rectangle(box) for box in masks])
    edited = replace(sheet, plot=plot, plot_patch=patch)
    # Large title and table rectangles are suitable for label placement, but
    # their rotated bounding boxes cover the tube when placing a piece tag.
    local = replace(edited, plot=replace(plot, text_boxes=[]))
    for _, source, tag, axis, style, number in selected:
        mark_piece(local, patch, axis, (0., axis.length), number, style[0], tables.font, tag, remote=True)
    if any(not box_contains(window, point) for path in patch.added for point in path):
        raise InputError('原图件号超出绘图区。')
    plot.paths.extend(patch.added)
    plot.segments.extend(line for path in patch.added for line in pairwise(path))
    plot.text_boxes.extend(patch.text_boxes)
    patch.added = [*paths, *patch.added]
    welds = [dict(weld.row, location={'page': sheet.number, 'x_mm': native.points[weld.point][0],
                                     'y_mm': native.points[weld.point][1]}) for weld in detail.welds]
    placements = place_labels(edited, welds)
    if any(row.get('error') or row.get('overlap') for row in placements):
        raise InputError('原图样式的焊口编号无法在本段清晰放置。')
    with pymupdf.open() as document:
        page = document.new_page(width=plot.width_mm*PT, height=plot.height_mm*PT)
        if sheet.base_pdf:
            draw_pdf_base(page, edited)
            pdf_edit_overlay(page, edited)
        else:
            draw_plt_base(page, plot)
        draw_weld_labels(page, edited, placements)
        document.set_metadata({'title': f'{job["name"]} {detail.number}',
                               'subject': f'原图第 {sheet.number} 页预制详图'})
        cut_numbers = {cut.key: number for cut, _, _, _, _, number in selected}
        return document.tobytes(garbage=4, deflate=True), cut_numbers, material_numbers
