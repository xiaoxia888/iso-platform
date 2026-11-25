from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from app.domain.models import InputError, Sheet
from app.domain.file_names import numbered_page, pipeline_stem
from app.parsers.hit import parse_hit
from app.parsers.plt import parse_plt
from app.rendering.native_pdf import attach_pdf, pdf_page_count


@dataclass(frozen=True)
class SheetFiles:
    number: int
    plot: Path
    hit: Path
    pdf: Path | None = None
    pdf_page: int = 0
    pdf_pages: int = 1


def sheet_files(directory: Path, pipeline: str) -> list[SheetFiles]:
    plots, hits, pdfs = {}, {}, {}
    for path in directory.iterdir():
        if path.suffix.lower() not in {'.plt', '.hit', '.pdf'}:
            continue
        mapping = {'.plt': plots, '.hit': hits, '.pdf': pdfs}[path.suffix.lower()]
        key = path.stem.casefold()
        if key in mapping:
            raise InputError(f'存在重名的 {path.suffix} 文件：{path.name}')
        mapping[key] = path
    if not plots:
        raise InputError('缺少 PLT 文件。')
    if plots.keys() != hits.keys():
        missing = sorted(plots.keys() ^ hits.keys())
        raise InputError('PLT 与 HIT 必须同名逐页配对：' + '、'.join(missing))
    combined = None
    if len(pdfs) == 1:
        pdf_stem, path = next(iter(pdfs.items()))
        count = pdf_page_count(path)
        # ISODRAFT often names its entire PDF after the first PLT.
        if count > 1 or pdf_stem not in plots:
            if count != len(plots):
                raise InputError('整管线 PDF 页数与 PLT／HIT 图页数不一致。')
            combined = path
    elif pdfs.keys()-plots.keys():
        raise InputError('可提供整管线 PDF，或为对应的 PLT 提供同名的单页 PDF。')
    numbered = []
    used = set()
    aliases = {pipeline.casefold(), pipeline_stem(pipeline).casefold()}
    for key, path in plots.items():
        match = re.search(r'(?:_sht_|plot|drawing)(\d+)$', key, re.I)
        page = int(match[1]) if match else numbered_page(key, aliases)
        if page is None:
            if len(plots) != 1:
                raise InputError(f'多页文件需要使用 管线号_页码、管线号_Sht_页码 或 plot001 格式：{path.name}')
            page = 1
        if page < 1 or page in used:
            raise InputError(f'图页编号无效或重复：{page}')
        used.add(page)
        numbered.append((page, key))
    numbered.sort()
    return [SheetFiles(page, plots[key], hits[key], combined or pdfs.get(key),
                       index if combined else 0, len(plots) if combined else 1)
            for index, (page, key) in enumerate(numbered)]


def read_sheet(files: SheetFiles) -> Sheet:
    plot = parse_plt(files.plot.read_bytes())
    entries = parse_hit(files.hit.read_bytes())
    if any(not (-2 <= hit.point[0] <= plot.width_mm+2 and -2 <= hit.point[1] <= plot.height_mm+2) for hit in entries):
        raise InputError(f'{files.hit.name} 的定位坐标超出对应 PLT 图幅。')
    sheet = Sheet(files.number, files.plot.stem, plot, entries)
    if files.pdf:
        attach_pdf(sheet, files.pdf, files.pdf_page, files.pdf_pages)
    return sheet


def pair_sheets(directory: Path, pipeline: str) -> list[Sheet]:
    return [read_sheet(files) for files in sheet_files(directory, pipeline)]
