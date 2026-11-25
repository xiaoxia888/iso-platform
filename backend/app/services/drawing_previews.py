"""Render and cache only the sheet visible in the workbench."""
from functools import lru_cache
from pathlib import Path

import pymupdf

from app.domain.models import InputError
from app.rendering.export import svg_document
from app.rendering.native_pdf import PT, draw_pdf_base
from app.services.bundles import read_sheet, sheet_files


def source_files(job, number):
    directory = job.get('bundle_dir')
    if directory:
        files = next((row for row in sheet_files(Path(directory), job['name']) if row.number == number), None)
        if files:
            return files
    raise InputError('找不到对应图页。')


def source_svg(job, number):
    return svg_document(read_sheet(source_files(job, number)))


def file_stamp(path):
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size


def page_image(page, pixels):
    rect = page.rect
    scale = pixels / max(rect.width, rect.height)
    return page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes('png')


@lru_cache(maxsize=16)
def cached_source(files, _stamps, pixels):
    sheet = read_sheet(files)
    if not sheet.base_pdf:
        return svg_document(sheet), 'image/svg+xml'
    with pymupdf.open() as paper:
        page = paper.new_page(width=sheet.plot.width_mm*PT, height=sheet.plot.height_mm*PT)
        draw_pdf_base(page, sheet)
        return page_image(page, pixels), 'image/png'


@lru_cache(maxsize=16)
def cached_annotated(path, _stamp, index, pixels):
    with pymupdf.open(path) as document:
        if index >= len(document):
            raise InputError('PDF 图页与当前任务不一致，请重新生成图纸。')
        return page_image(document[index], pixels)


def preview_image(job, number, *, annotated=False, detail=False):
    pixels = 3600 if detail else 1800
    if annotated:
        if not job.get('result') or not job.get('artifact_dir'):
            raise InputError('请先生成标注图纸。')
        index = next((index for index, page in enumerate(job['pages']) if page['number'] == number), None)
        if index is None:
            raise InputError('找不到对应图页。')
        path = Path(job['artifact_dir'])/'drawing.pdf'
        return cached_annotated(path, file_stamp(path), index, pixels), 'image/png'

    files = source_files(job, number)
    stamps = tuple(file_stamp(path) for path in (files.plot, files.hit, files.pdf) if path)
    return cached_source(files, stamps, pixels if files.pdf else 0)
