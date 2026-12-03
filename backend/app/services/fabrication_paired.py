"""Prepare fabrication sheets from the imported IDF, PLT and HIT."""
from collections import defaultdict
from dataclasses import replace
import math

import pymupdf

from app.domain.geometry import segment_distance
from app.domain.models import InputError
from app.rendering.fabrication import render_fabrication_detail
from app.services.fabrication_native_layout import material_frames, original_axis_styles, prepare_detail_template
from app.services.fabrication_plot import NativeDetail, NativeSheet, extract_native_detail, source_pages
from app.services.material_pieces import material_inventory
from app.services.stock_clearance import counted_tube


def item_welds(item, welds):
    return tuple(weld for weld in welds
                 if any(math.dist(weld.point, port) < .15 for port in item.ports)
                 or (item.part.kind == 'pipe' and len(item.ports) == 2
                     and item.members.intersection(weld.row.get('component_ids', ()))
                     and segment_distance(weld.point, *item.ports)[0] < .15))


def detail_subset(detail, items, welds):
    items = tuple(items)
    keys = {item.key for item in items}
    tags = {key: detail.material_tags[key] for key in keys if key in detail.material_tags}
    present = {tag for values in tags.values() for tag in values}
    return replace(detail, items=items, welds=tuple(welds), material_tags=tags,
                   materials=tuple(row for row in detail.materials if row['材料项'] in present),
                   cuts=tuple(cut for cut in detail.cuts if cut.key in keys))


class PairedFabrication:
    def __init__(self, model, sheets, job, numbers):
        self.model, self.job = model, job
        self.sheets = {sheet.number: NativeSheet.from_sheet(sheet) for sheet in sheets}
        original_welds = [row for row in job['welds'] if row['source'] != 'split']
        self.original = [piece for piece in material_inventory(model, original_welds) if counted_tube(piece.part)]
        self.templates = {}
        self.styles = {}
        self.numbers = numbers

    def template(self, number):
        if number not in self.templates:
            sheet = self.sheets[number].sheet
            self.templates[number] = prepare_detail_template(sheet, self.model)
            self.styles[number] = original_axis_styles(sheet, self.original, self.job['welds'])
        return self.templates[number]

    def weld_legend(self, page, kind):
        legends = self.template(page).tables.weld_legends
        return legends.get(kind, legends.get('shop'))

    def components(self, detail, check_cancel):
        pages = defaultdict(list)
        for item in detail.items:
            if check_cancel is not None:
                check_cancel()
            part = detail_subset(detail, (item,), item_welds(item, detail.welds))
            visible = extract_native_detail(self.model, part, self.sheets, weld_legend=self.weld_legend)
            if visible is None:
                welds = '、'.join(weld.label for weld in part.welds if weld.label)
                label = item.part.reference or f'IDF 第 {item.part.line} 行'
                page_numbers = source_pages(part, (native.sheet for native in self.sheets.values()))
                location = '原图第 ' + '、'.join(map(str, page_numbers)) + ' 页' if page_numbers else '原图'
                raise InputError(f'管段 {detail.number} 的 {label} 无法在{location}唯一定位'
                                 + (f'（焊口 {welds}）。' if welds else '。'))
            pages[visible.page].append((part, visible))
        return pages

    def draw(self, detail, check_cancel):
        pages = self.components(detail, check_cancel)
        with pymupdf.open() as document:
            rows = []
            for number, parts in sorted(pages.items()):
                if check_cancel is not None:
                    check_cancel()
                template = self.template(number)
                points, geometry, labels = {}, {}, []
                weld_ids = set()
                for part, visible in parts:
                    for world, paper in visible.points.items():
                        if world in points and math.dist(points[world], paper) > .15:
                            raise InputError(f'管段 {detail.number} 在原图第 {number} 页的端口定位冲突。')
                        points[world] = paper
                    for path in visible.paths:
                        geometry.setdefault(min(tuple(path), tuple(reversed(path))), path)
                    if part.items[0].part.kind != 'pipe' and part.materials:
                        labels.extend(material_frames(template, visible, part, self.model))
                    weld_ids.update(weld.row['weld_id'] for weld in part.welds)
                page_detail = detail_subset(detail, (part.items[0] for part, _ in parts),
                                            (weld for weld in detail.welds if weld.row['weld_id'] in weld_ids))
                native = NativeDetail(number, points, tuple(geometry.values()), parts[0][1].anchor)
                cuts = render_fabrication_detail(document, self.model, self.job, page_detail, native, template,
                                                 self.original, self.styles[number], self.numbers, labels)
                rows.extend({'管段号': detail.number, '页码': len(document), '件号': piece_number,
                             '切割长度(mm)': cut.length, 'DN(mm)': cut.cells['DN(mm)'],
                             '备注': cut.cells['备注']} for cut, piece_number in cuts)
            document.set_metadata({'title': f'{self.job["name"]} {detail.number}'})
            return document.tobytes(garbage=4, deflate=True), rows, len(document)
