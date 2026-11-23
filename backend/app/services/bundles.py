from __future__ import annotations

from pathlib import Path
import re

from app.domain.models import InputError, Sheet
from app.parsers.hit import parse_hit
from app.parsers.plt import parse_plt
from app.rendering.native_pdf import attach_pdf


def pair_sheets(directory: Path, pipeline: str) -> list[Sheet]:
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
    if pdfs.keys()-plots.keys():
        raise InputError('原始 PDF 底图需要与对应 PLT 同名。')
    numbered = []
    used = set()
    for key, path in plots.items():
        match = re.search(r'(?:_sht_|plot|drawing)(\d+)$', key, re.I)
        if match:
            page = int(match[1])
        elif len(plots) == 1:
            page = 1
        else:
            raise InputError(f'多页文件需要使用 管线号_Sht_页码 或 plot001 格式：{path.name}')
        if page < 1 or page in used:
            raise InputError(f'图页编号无效或重复：{page}')
        used.add(page)
        plot = parse_plt(path.read_bytes())
        entries = parse_hit(hits[key].read_bytes())
        if any(not (-2 <= hit.point[0] <= plot.width_mm+2 and -2 <= hit.point[1] <= plot.height_mm+2) for hit in entries):
            raise InputError(f'{hits[key].name} 的定位坐标超出对应 PLT 图幅。')
        sheet = Sheet(page, path.stem, plot, entries)
        if key in pdfs:
            attach_pdf(sheet, pdfs[key])
        numbered.append(sheet)
    return sorted(numbered, key=lambda sheet: sheet.number)
