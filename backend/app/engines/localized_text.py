"""Restore Unicode text using the native PDF and DXF placement evidence."""
from collections import Counter
import json
import math
import os
from pathlib import Path
import re

import pymupdf

from app.domain.models import InputError
from app.engines.e3d import token_pattern


def normalize_pdf_pages(directory):
    pdfs = sorted(directory.glob('drawing*.pdf'))
    plots = sorted(directory.glob('drawing*.plt'))
    if not pdfs:
        return
    pages = []
    for path in pdfs:
        with pymupdf.open(path) as document:
            for index in range(len(document)):
                with pymupdf.open() as single:
                    single.insert_pdf(document, from_page=index, to_page=index)
                    pages.append(single.tobytes(garbage=4, deflate=True))
    if len(pages) != len(plots):
        raise InputError('PDMS 原始 PDF 页数与 PLT 页数不一致。')
    for plot, data in zip(plots, pages):
        plot.with_suffix('.pdf').write_bytes(data)


def restore_pdf(path, labels, font):
    counts = Counter()
    pattern = token_pattern(labels)
    staged = path.with_suffix('.localized.pdf')
    with pymupdf.open(path) as document:
        for page in document:
            replacements = []
            for block in page.get_text('rawdict')['blocks']:
                for line in block.get('lines', []):
                    for span in line['spans']:
                        chars = span['chars']
                        value = ''.join(char['c'] for char in chars)
                        for match in pattern.finditer(value):
                            token = match[0]
                            if token not in labels:
                                raise InputError('PDF 出现未知的中文补绘标识。')
                            selected = chars[match.start():match.end()]
                            origin = pymupdf.Point(selected[0]['origin'])
                            last = pymupdf.Point(selected[-1]['origin'])
                            width = abs(origin-last)+span['size']*.55
                            text = labels[token]
                            size = span['size'] if token.startswith('~') else min(span['size'], width/max(font.text_length(text, fontsize=1), .01))
                            angle = math.degrees(math.atan2(-line['dir'][1], line['dir'][0]))
                            for char in selected:
                                rectangle = pymupdf.Rect(char['bbox'])
                                center = (rectangle.tl+rectangle.br)/2
                                page.add_redact_annot(pymupdf.Rect(center.x-.01, center.y-.01, center.x+.01, center.y+.01), fill=False)
                            replacements.append((origin, text, size, angle, pymupdf.sRGB_to_pdf(span['color'])))
                            counts[token] += 1
            if replacements:
                page.apply_redactions(images=0, graphics=0, text=0)
                page.insert_font(fontname='ISO_UNICODE', fontbuffer=font.buffer)
                for origin, text, size, angle, color in replacements:
                    page.insert_text(origin, text, fontsize=size, fontname='ISO_UNICODE', color=color,
                                     morph=(origin, pymupdf.Matrix(angle)))
            if pattern.search(page.get_text()):
                raise InputError('PDF 的中文补绘标识未完全替换。')
        document.subset_fonts()
        document.save(staged, garbage=4, deflate=True)
    os.replace(staged, path)
    return counts


def restore_dxf(path, labels):
    # Only the group codes and our markers need to be ASCII. Round-trip the
    # original bytes in native text and metadata without guessing a code page.
    with path.open(encoding='ascii', errors='surrogateescape', newline='') as source:
        lines = source.readlines()
    counts, entity = Counter(), ''
    pattern = token_pattern(labels)

    def replace(match):
        token = match[0]
        if token not in labels:
            raise InputError('DXF 出现未知的中文补绘标识。')
        counts[token] += 1
        data = labels[token].encode('utf-16-be')
        return ''.join(chr(int.from_bytes(data[i:i+2], 'big')) if int.from_bytes(data[i:i+2], 'big') < 128
                       else '\\U+'+data[i:i+2].hex().upper() for i in range(0, len(data), 2))

    for index in range(0, len(lines)-1, 2):
        code = lines[index].strip()
        if code == '0':
            entity = lines[index+1].strip()
        elif entity in {'TEXT', 'MTEXT', 'ATTRIB', 'ATTDEF'} and code in {'1', '3'}:
            lines[index+1] = pattern.sub(replace, lines[index+1])
    staged = path.with_suffix('.localized.dxf')
    staged.write_text(''.join(lines), encoding='ascii', errors='surrogateescape', newline='')
    os.replace(staged, path)
    return counts


def restore_unicode(directory, labels):
    if not labels:
        return 0
    font_path = Path(os.environ.get('WINDIR', r'C:\Windows'))/'Fonts/msyh.ttc'
    font = pymupdf.Font(fontfile=str(font_path)) if font_path.is_file() else pymupdf.Font('china-s')
    pdfs, dxfs = sorted(directory.glob('drawing*.pdf')), sorted(directory.glob('drawing*.dxf'))
    if not pdfs or {p.stem for p in pdfs} != {p.stem for p in dxfs}:
        raise InputError('中文适配要求引擎同时生成逐页 PDF 和 DXF。')
    pdf_counts, dxf_counts = Counter(), Counter()
    for path in pdfs:
        pdf_counts.update(restore_pdf(path, labels, font))
    for path in dxfs:
        dxf_counts.update(restore_dxf(path, labels))
    (directory/'localization-audit.json').write_text(json.dumps({'pdf': pdf_counts, 'dxf': dxf_counts}, indent=2), encoding='utf-8')
    if pdf_counts != dxf_counts:
        raise InputError('PDF 与 DXF 的中文补绘数量不一致，图纸需要检查。')
    return sum(pdf_counts.values())
