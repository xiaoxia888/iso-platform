"""Find the native cut list on its original sheet and replace verified cells."""
from dataclasses import dataclass
from fractions import Fraction
from functools import cache
from itertools import pairwise
from pathlib import Path
import re
import shutil
from statistics import median
from tempfile import TemporaryDirectory

import pymupdf

from app.domain.connections import dn_mm
from app.domain.models import InputError
from app.rendering.native_numbers import word_bands
from app.rendering.plt_edits import segment_key
from app.rendering.plt_pdf import PT, draw_plt_base


TESSDATA = Path(__file__).resolve().parents[1] / 'assets' / 'tessdata'
TABLE_ID = re.compile(r'[<＜]([0-9Il|OS/]+(?:\.[0-9Il|OS/]+)*)[>＞]')
OCR_DIGITS = str.maketrans({'I': '1', 'l': '1', '|': '1', 'O': '0', '/': '7', 'S': '8'})
BORE_VALUE = re.compile(r'\d+(?:\.\d+|/\d+|[-.]\d+/\d+)?')


@dataclass(frozen=True)
class Word:
    text: str
    box: tuple[float, float, float, float]

    @property
    def center(self):
        left, bottom, right, top = self.box
        return (left+right)/2, (bottom+top)/2


@dataclass(frozen=True)
class CutRow:
    piece: Word
    length: Word
    bore: Word
    column: int
    inch_bore: bool

    @property
    def number(self):
        return TABLE_ID.fullmatch(self.piece.text)[1].translate(OCR_DIGITS)

    def diameter_mm(self):
        value = self.bore.text
        if self.inch_bore:
            try:
                values = re.split(r'[-.]', value) if '/' in value else [value]
                return dn_mm(float(sum(Fraction(part) for part in values))*16, 'inch-sixteenths')
            except (ValueError, ZeroDivisionError):
                return ''
        return float(value) if value.count('.') < 2 and '/' not in value else ''


@cache
def ocr_language_directory():
    if str(TESSDATA).isascii():
        return str(TESSDATA), None
    # The Tesseract library on Windows opens language files through a narrow path API.
    temporary = TemporaryDirectory(prefix='pdms-iso-ocr-')
    if not temporary.name.isascii():
        temporary.cleanup()
        raise InputError('当前临时目录含非 ASCII 字符，无法加载 PLT 切管表识别数据。')
    shutil.copyfile(TESSDATA/'eng.traineddata', Path(temporary.name)/'eng.traineddata')
    return temporary.name, temporary


def plot_words(page, offset, *, dpi=None):
    try:
        textpage = page.get_textpage_ocr(dpi=dpi, full=True, language='eng',
                                         tessdata=ocr_language_directory()[0]) if dpi else None
    except (RuntimeError, OSError, pymupdf.mupdf.FzErrorBase) as error:
        raise InputError('当前环境无法读取 PLT 切管表的笔画文字。') from error
    dx, dy = offset
    height = page.rect.height
    return [Word(text, (x0/PT+dx, (height-y1)/PT+dy, x1/PT+dx, (height-y0)/PT+dy))
            for x0, y0, x1, y1, text, *_ in page.get_text('words', textpage=textpage)]


def headers(words):
    # OCR may split the three title words into separate text lines.
    title = [word for word in words if word.text in {'切管表', '切管长度表'}]
    for first in (word for word in words if word.text.upper() == 'CUT'):
        x, y = first.center
        pipe = next((word for word in words if word.text.upper() == 'PIPE'
                     and abs(word.center[1]-y) < 3 and x < word.center[0] < x+16), None)
        if pipe and any(word.text.upper() in {'LENGTH', 'LENGTHS'} and abs(word.center[1]-y) < 3
                        and pipe.center[0] < word.center[0] < pipe.center[0]+22 for word in words):
            title.append(first)
    if len(title) != 1:
        raise InputError('无法唯一识别原图的 CUT PIPE LENGTH 表。')
    _, y = title[0].center
    possible = [word for word in words if word.text.upper() == 'PIECE' and 1 < y-word.center[1] < 24]
    if not possible:
        raise InputError('原切管表缺少可核对的 PIECE 栏。')
    first_y = max(word.center[1] for word in possible)
    return sorted((word for word in possible if abs(first_y-word.center[1]) < 2.5),
                  key=lambda word: word.box[0])


def table_rows(words, columns):
    rows = []
    inch_units = [word.center for word in words if word.text.upper().strip('().') in {'IN', 'INS', 'INCHES'}]
    for piece in words:
        if not TABLE_ID.fullmatch(piece.text):
            continue
        x, y = piece.center
        matches = [index for index, heading in enumerate(columns)
                   if abs(x-heading.center[0]) < 12 and 3 < heading.center[1]-y < 160]
        if len(matches) != 1:
            continue
        column = matches[0]
        next_x = columns[column+1].box[0] if column+1 < len(columns) else x+65
        values = sorted((word for word in words if word.text.isascii() and BORE_VALUE.fullmatch(word.text)
                         and abs(word.center[1]-y) < 1.35
                         and piece.box[2] < word.box[0] < next_x and word.box[0]-x < 55),
                        key=lambda word: word.box[0])
        if len(values) >= 2 and values[0].text.isdigit() and values[0].box[0]-piece.box[2] < 30:
            inch_bore = any(abs(x-values[1].center[0]) < 9 and abs(y-columns[column].center[1]) < 12
                            for x, y in inch_units)
            rows.append(CutRow(piece, values[0], values[1], column, inch_bore))
    if not rows or len({row.number for row in rows}) != len(rows):
        raise InputError('原切管表的件号或长度列无法唯一识别。')
    return rows


def ocr_cut_rows(page, offset, page_words):
    words = plot_words(page, offset, dpi=210)
    page_words.extend(words)
    columns = headers(words)
    full_rows = table_rows(words, columns)
    dx, dy = offset
    left = max(dx, columns[0].box[0]-6)
    top = min(dy+page.rect.height/PT, max(word.box[3] for word in columns)+8)
    tags = [word for word in words if TABLE_ID.fullmatch(word.text) and word.box[3] < top
            and any(abs(word.center[0]-heading.center[0]) < 12 for heading in columns)
            and top-word.box[1] < 160]
    bottom = max(dy, min((word.box[1] for word in tags), default=top-45)-5)
    right = min(dx+page.rect.width/PT, columns[-1].box[0]+88)
    clip = pymupdf.Rect((left-dx)*PT, page.rect.height-(top-dy)*PT,
                        (right-dx)*PT, page.rect.height-(bottom-dy)*PT)
    with pymupdf.open() as cropped:
        detail = cropped.new_page(width=clip.width, height=clip.height)
        detail.show_pdf_page(detail.rect, page.parent, page.number, clip=clip)
        try:
            details = {row.number: row for row in table_rows(plot_words(detail, (left, bottom), dpi=325), columns)}
        except InputError:
            return full_rows
    # A detail reading can add rows or tighten the bounds of the same cells.
    for row in full_rows:
        candidate = details.get(row.number)
        if candidate is None or (
            candidate.length.text, candidate.bore.text, candidate.column, candidate.inch_bore
        ) != (row.length.text, row.bore.text, row.column, row.inch_bore):
            details[row.number] = row
    return list(details.values())


def read_cut_rows(sheet, page_words):
    if sheet.base_pdf:
        with pymupdf.open(sheet.base_pdf) as doc:
            page = doc[sheet.pdf_page]
            words = plot_words(page, sheet.pdf_offset)
            try:
                rows = table_rows(words, headers(words))
            except InputError:
                return ocr_cut_rows(page, sheet.pdf_offset, page_words)
            page_words.extend(words)
            return rows
    with pymupdf.open() as doc:
        plot = sheet.plot
        source = doc.new_page(width=plot.width_mm*PT, height=plot.height_mm*PT)
        draw_plt_base(source, plot)
        return ocr_cut_rows(source, (0., 0.), page_words)


def rectangle(box, padding=0.):
    left, bottom, right, top = box
    return [(left-padding, bottom-padding), (right+padding, bottom-padding),
            (right+padding, top+padding), (left-padding, top+padding)]


def box_contains(box, point):
    x0, y0, x1, y1 = box
    return x0 <= point[0] <= x1 and y0 <= point[1] <= y1


def segments_in_box(plot, box):
    x0, y0, x1, y1 = box
    return [(a, b) for a, b in plot.segments if min(a[0], b[0]) <= x1 and max(a[0], b[0]) >= x0
            and min(a[1], b[1]) <= y1 and max(a[1], b[1]) >= y0]


def erase_word(sheet, patch, word):
    poly = rectangle(word.box, .34)
    box = (*poly[0], *poly[2])
    segments = segments_in_box(sheet.plot, box)
    if any(not (box_contains(box, a) and box_contains(box, b)) for a, b in segments):
        raise InputError('原切管表的数字与其他笔画重合，无法安全替换。')
    if not segments and not sheet.base_pdf:
        raise InputError('原切管表的数字位置无法对应到 PLT 笔画。')
    patch.removed.update(segment_key(a, b) for a, b in segments)
    patch.text_masks.append(poly)


def write_cell(sheet, patch, text, cell, y, font, *, align_right=False):
    ink = word_bands(sheet.plot, cell)
    height = ink[0] if ink else font.height
    half = font.width(text, height)/2
    left, right = (ink[2][0][0], ink[2][-1][1]) if ink else (cell.box[0], cell.box[2])
    x = right-half if align_right else left+half
    box = x-half-.25, y-height/2-.25, x+half+.25, y+height/2+.25
    if box[0] < 0 or box[1] < 0 or box[2] > sheet.plot.width_mm or box[3] > sheet.plot.height_mm:
        raise InputError('原切管表的行超出图幅。')
    if any(segment_key(a, b) not in patch.removed for a, b in segments_in_box(sheet.plot, box)):
        raise InputError('原切管表的可用区域不足以放置新增管段。')
    patch.added.extend(font.draw(text, (x, y), height))


def replace_cut_row(sheet, patch, rows, row, lengths, original_piece, reserved_y, numbers, font):
    """Use the native columns, alignment and spacing for the added rows."""
    peers = [peer for peer in rows if peer.column == row.column]
    ordinates = sorted(peer.length.center[1] for peer in peers)
    gaps = [b-a for a, b in pairwise(ordinates) if b-a > 1.5]
    length_ink = word_bands(sheet.plot, row.length)
    center_y = length_ink[1]+length_ink[0]/2 if length_ink else row.length.center[1]
    pitch = median(gaps) if gaps else font.height*1.65
    y = reserved_y.get(row.column, ordinates[0])-pitch
    erase_word(sheet, patch, row.length)
    names = [f'<{row.number}>' if index == original_piece else f'<{next(numbers)}>'
             for index in range(len(lengths))]
    write_cell(sheet, patch, str(lengths[original_piece]), row.length, center_y, font, align_right=True)
    for index, (name, length) in enumerate(zip(names, lengths)):
        if index == original_piece:
            continue
        write_cell(sheet, patch, name, row.piece, y, font)
        write_cell(sheet, patch, str(length), row.length, y, font, align_right=True)
        write_cell(sheet, patch, row.bore.text, row.bore, y, font)
        reserved_y[row.column] = y
        y -= pitch
    return names
