"""Register a native TrueType PDF against its matching PLT geometry."""
import math
from statistics import median
import xml.etree.ElementTree as ET

import pymupdf

from app.domain.models import InputError

PT = 72/25.4


def pdf_segments(page):
    height = page.rect.height

    def point(value):
        return value.x/PT, (height-value.y)/PT
    result = []
    for drawing in page.get_drawings():
        for item in drawing['items']:
            if item[0] == 'l':
                result.append((point(item[1]), point(item[2])))
            elif item[0] in {'qu', 're'}:
                shape = item[1]
                corners = [shape.ul, shape.ur, shape.lr, shape.ll] if item[0] == 'qu' else [shape.tl, shape.tr, shape.br, shape.bl]
                result.extend((point(a), point(b)) for a, b in zip(corners, corners[1:]+corners[:1]))
    return result


def registration_offset(plot, page):
    def longest(segments, limit):
        values = [(math.dist(a, b), a, b) for a, b in segments if math.dist(a, b) > 2]
        return sorted(values, reverse=True)[:limit]
    plotted, native = longest(plot.segments, 250), longest(pdf_segments(page), 800)
    candidates = []
    for length, a, b in plotted:
        for other_length, c, d in native:
            if abs(length-other_length) > .2:
                continue
            for first, second in ((c, d), (d, c)):
                x, y = a[0]-first[0], a[1]-first[1]
                xx, yy = b[0]-second[0], b[1]-second[1]
                if math.hypot(x, y) < 2 and math.hypot(x-xx, y-yy) < .18:
                    candidates.append(((x+xx)/2, (y+yy)/2))
    if len(candidates) < 3:
        raise InputError('原始 PDF 与 PLT 缺少足够的对应几何，不能确定底图位置。')
    offset = median(p[0] for p in candidates), median(p[1] for p in candidates)
    inliers = [point for point in candidates if math.dist(point, offset) < .13]
    if len(inliers) < 3:
        raise InputError('原始 PDF 与 PLT 的坐标关系不一致。')
    return median(p[0] for p in inliers), median(p[1] for p in inliers)


def pdf_page_count(path):
    try:
        with pymupdf.open(path) as document:
            if document.needs_pass or not len(document):
                raise InputError('原始 PDF 必须包含图页且未加密。')
            return len(document)
    except (RuntimeError, pymupdf.FileDataError) as error:
        raise InputError('无法读取对应的原始 PDF 底图。') from error


def attach_pdf(sheet, path, index=0, expected_pages=1):
    try:
        with pymupdf.open(path) as document:
            if len(document) != expected_pages or document.needs_pass:
                raise InputError('原始 PDF 页数需要与配套图页一致，且未加密。')
            page = document[index]
            rect = page.rect
            if abs(rect.width/PT-sheet.plot.width_mm) > 2 or abs(rect.height/PT-sheet.plot.height_mm) > 2:
                raise InputError('原始 PDF 与对应 PLT 的图幅不同。')
            sheet.pdf_offset = registration_offset(sheet.plot, page)
            sheet.base_pdf = str(path)
            sheet.pdf_page = index
            dx, dy = sheet.pdf_offset
            for block in page.get_text('dict')['blocks']:
                for line in block.get('lines', []):
                    x0, y0, x1, y1 = line['bbox']
                    sheet.plot.text_boxes.append((x0/PT+dx, (rect.height-y1)/PT+dy,
                                                  x1/PT+dx, (rect.height-y0)/PT+dy))
    except (RuntimeError, pymupdf.FileDataError) as error:
        raise InputError('无法读取对应的原始 PDF 底图。') from error


def draw_pdf_base(target, sheet):
    with pymupdf.open(sheet.base_pdf) as document:
        source = document[sheet.pdf_page]
        dx, dy = sheet.pdf_offset
        top = sheet.plot.height_mm-source.rect.height/PT-dy
        rectangle = pymupdf.Rect(dx*PT, top*PT, dx*PT+source.rect.width, top*PT+source.rect.height)
        target.show_pdf_page(rectangle, document, sheet.pdf_page, keep_proportion=False)


def svg_pdf_base(sheet):
    with pymupdf.open(sheet.base_pdf) as document:
        page = document[sheet.pdf_page]
        dx, dy = sheet.pdf_offset
        top = sheet.plot.height_mm-page.rect.height/PT-dy
        root = ET.fromstring(page.get_svg_image(text_as_path=True))
        contents = ''.join(ET.tostring(child, encoding='unicode') for child in root)
        return f'<g transform="translate({dx},{top}) scale({1/PT})">{contents}</g>'
