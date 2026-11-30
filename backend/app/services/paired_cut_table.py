"""Find the native cut list on its original sheet and replace verified cells."""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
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
from app.rendering.native_numbers import matches_bands, word_bands
from app.rendering.leaders import segment_hits_box
from app.rendering.plt_edits import segment_key
from app.rendering.plt_pdf import PT, STROKE_MM, draw_plt_base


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

    def published(self, page):
        return {'page': page, 'piece': self.number, 'length_mm': int(self.length.text),
                'dn_mm': self.diameter_mm()}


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
    if len(title) > 1:
        raise InputError('无法唯一识别原图的 CUT PIPE LENGTH 表。')
    if title:
        _, y = title[0].center
        possible = [word for word in words if word.text.upper() == 'PIECE' and 1 < y-word.center[1] < 24]
    else:
        # Some pen plots OCR the boxed title incompletely. The aligned
        # PIECE / NO and CUT / LENGTH headings also identify the cut list.
        possible = [word for word in words if word.text.upper() == 'PIECE' and cut_column_header(word, words)]
        if possible and max(word.center[1] for word in possible)-min(word.center[1] for word in possible) > 8.:
            raise InputError('原图有多组无法唯一对应的切管表栏位。')
    if not possible:
        raise InputError('原切管表缺少可核对的 PIECE 栏。')
    first_y = max(word.center[1] for word in possible)
    return sorted((word for word in possible if abs(first_y-word.center[1]) < 8.),
                  key=lambda word: word.box[0])


def cut_column_header(piece, words):
    x, y = piece.center
    texts = [(word.text.upper().strip('.'), *word.center) for word in words]
    if not any(text == 'NO' and abs(px-x) < 6 and 1 < y-py < 9 for text, px, py in texts):
        return False
    return any(text == 'CUT' and 6 < px-x < 32 and abs(py-y) < 2.5
               and any(label == 'LENGTH' and abs(lx-px) < 8 and 1 < py-ly < 9 for label,lx,ly in texts)
               for text,px,py in texts)


def table_rows(words, columns, *, inch_hint=False):
    rows = []
    units = {word.text.upper().strip('().') for word in words
             if any(25 < word.center[0]-heading.center[0] < 55
                    and -2 < heading.center[1]-word.center[1] < 15 for heading in columns)}
    inch_bore = bool(units & {'IN','INS','INCHES'} or inch_hint and 'MM' not in units)
    numbers = [replace(word, text=value) for word in words
               if (value := word.text.rstrip('.')).isascii() and BORE_VALUE.fullmatch(value)]
    for raw_piece in words:
        if not (identity := TABLE_ID.fullmatch(raw_piece.text)):
            continue
        piece = Word(f'<{identity[1].translate(OCR_DIGITS)}>', raw_piece.box)
        x, y = piece.center
        matches = [index for index, heading in enumerate(columns)
                   if abs(x-heading.center[0]) < 12 and 3 < heading.center[1]-y < 160]
        if len(matches) != 1:
            continue
        column = matches[0]
        head_x, head_y = columns[column].center
        next_x = columns[column+1].box[0] if column+1 < len(columns) else x+65
        values = sorted((word for word in numbers if abs(word.center[1]-y) < 1.35
                         and piece.box[2] < word.box[0] < next_x and word.box[0]-x < 55),
                        key=lambda word: word.box[0])
        length = next((word for word in values if word.text.isdigit()
                       and 6. < word.center[0]-head_x < 31.), None)
        bore = next((word for word in values if 25. < word.center[0]-head_x < 55.
                     and length and word.box[0]-length.box[2] >= .9), None)
        if length and bore:
            rows.append(CutRow(piece, length, bore, column, inch_bore))
    counts = Counter(row.number for row in rows)
    unique = [row for row in rows if counts[row.number] == 1]
    if not unique:
        raise InputError('原切管表的件号或长度列无法唯一识别。')
    return unique


def ocr_cut_rows(page, offset, page_words, *, inch_hint=False, retry_columns=False):
    columns = []
    for dpi in (210, 265):
        observation = plot_words(page, offset, dpi=dpi)
        page_words.extend(observation)
        try:
            detected = headers(observation)
        except InputError as error:
            header_error = error
            continue
        if len(detected) > len(columns):
            columns, words = detected, observation
        if len(columns) >= 2:
            break
    if not columns:
        raise header_error
    try:
        full_rows = table_rows(words, columns, inch_hint=inch_hint)
    except InputError:
        full_rows = []
    dx, dy = offset
    left = max(dx, columns[0].box[0]-6)
    top = min(dy+page.rect.height/PT, max(word.box[3] for word in columns)+8)
    tags = [word for word in words if TABLE_ID.fullmatch(word.text) and word.box[3] < top
            and any(abs(word.center[0]-heading.center[0]) < 12 for heading in columns)
            and top-word.box[1] < 160]
    bottom = max(dy, min((word.box[1] for word in tags), default=top-55)-8)
    right = min(dx+page.rect.width/PT, columns[-1].box[0]+88)
    clip = pymupdf.Rect((left-dx)*PT, page.rect.height-(top-dy)*PT,
                        (right-dx)*PT, page.rect.height-(bottom-dy)*PT)
    with pymupdf.open() as cropped:
        detail = cropped.new_page(width=clip.width, height=clip.height)
        detail.show_pdf_page(detail.rect, page.parent, page.number, clip=clip)
        details = {}
        for dpi in (350, 470):
            local = plot_words(detail, (left, bottom), dpi=dpi)
            try:
                reading = table_rows(local, columns, inch_hint=inch_hint)
            except InputError:
                continue
            add_unread_rows(details, reading)
            if covers_piece_tags(details, tags):
                break
    result = {row.number: table_cell_bounds(row, details.get(row.number)) for row in full_rows}
    add_unread_rows(result, details.values())
    if not result or not covers_piece_tags(result, tags):
        # Tesseract groups digits differently at higher resolution. Retry
        # when a visible piece number still has no readable length or bore.
        extra = plot_words(page, offset, dpi=340)
        page_words.extend(extra)
        try:
            add_unread_rows(result, table_rows(extra, columns, inch_hint=inch_hint))
        except InputError:
            pass
    if not result:
        raise InputError('原切管表的件号或长度列无法唯一识别。')
    if retry_columns:
        return reread_columns(page, offset, columns, list(result.values()), inch_hint)
    inch_bore = any(row.inch_bore for row in result.values())
    return [replace(row, inch_bore=inch_bore) for row in result.values()]


def covers_piece_tags(rows, tags):
    return all(TABLE_ID.fullmatch(word.text)[1].translate(OCR_DIGITS) in rows for word in tags)


def add_unread_rows(rows, reading):
    for row in reading:
        if row.number not in rows and not any(same_table_slot(row, old) for old in rows.values()):
            rows[row.number] = row


def same_table_slot(a, b):
    return a.column == b.column and abs(a.length.center[1]-b.length.center[1]) < 1.5


def table_cell_bounds(row, detail):
    if (detail and detail.column == row.column and detail.length.text == row.length.text
            and detail.bore.text == row.bore.text and detail.inch_bore == row.inch_bore):
        return detail
    return row


def reread_columns(page, offset, columns, rows, inch_hint):
    # Whole-page OCR can borrow a length or a bore from an adjacent row.
    # Read each set of three number cells in isolation at several resolutions.
    dx, dy = offset
    bottom = max(dy, min(row.piece.box[1] for row in rows)-11.)
    refined = []
    for index, heading in enumerate(columns):
        x, y = heading.center
        left, right = max(dx, x-10.), min(dx+page.rect.width/PT, x+52.)
        top = min(dy+page.rect.height/PT, y+10.)
        if index+1 < len(columns):
            right = min(right, columns[index+1].box[0]-2.)
        clip = pymupdf.Rect((left-dx)*PT, page.rect.height-(top-dy)*PT,
                            (right-dx)*PT, page.rect.height-(bottom-dy)*PT)
        if clip.is_empty:
            continue
        seen = defaultdict(list)
        with pymupdf.open() as document:
            detail = document.new_page(width=clip.width, height=clip.height)
            detail.show_pdf_page(detail.rect, page.parent, page.number, clip=clip)
            for dpi in (275, 350, 425, 495, 535):
                words = plot_words(detail, (left, bottom), dpi=dpi)
                try:
                    reading = table_rows(words, [heading], inch_hint=inch_hint)
                except InputError:
                    continue
                for row in reading:
                    seen[row.number, row.length.text, row.bore.text].append(row)
        for observations in seen.values():
            if len(observations) >= 3 and all(same_table_slot(observations[0], row) for row in observations):
                refined.append(replace(observations[0], column=index))

    unchanged = [row for row in rows if not any(row.number == match.number or same_table_slot(row, match)
                                              for match in refined)]
    result = [*unchanged, *refined]
    inch_bore = any(row.inch_bore for row in result)
    return [replace(row, inch_bore=inch_bore) for row in result]


def read_cut_rows(sheet, page_words, *, inch_hint=False, retry_columns=False):
    if sheet.base_pdf:
        with pymupdf.open(sheet.base_pdf) as doc:
            page = doc[sheet.pdf_page]
            words = plot_words(page, sheet.pdf_offset)
            try:
                columns = headers(words)
                rows = table_rows(words, columns, inch_hint=inch_hint)
            except InputError:
                return ocr_cut_rows(page, sheet.pdf_offset, page_words, inch_hint=inch_hint,
                                    retry_columns=retry_columns)
            page_words.extend(words)
            return reread_columns(page, sheet.pdf_offset, columns, rows, inch_hint) if retry_columns else rows
    with pymupdf.open() as doc:
        plot = sheet.plot
        source = doc.new_page(width=plot.width_mm*PT, height=plot.height_mm*PT)
        # Slightly thicker pen strokes help OCR recover thin digits on the retry.
        draw_plt_base(source, plot, stroke_mm=.17 if retry_columns else STROKE_MM)
        return ocr_cut_rows(source, (0., 0.), page_words, inch_hint=inch_hint, retry_columns=retry_columns)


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
    if ink := table_word_ink(sheet, word):
        strokes = [line for _, _, glyph in ink[2] for line in glyph]
        xs, ys = zip(*(point for line in strokes for point in line))
        patch.removed.update(segment_key(a, b) for a, b in strokes)
        patch.text_masks.append(rectangle((min(xs), min(ys), max(xs), max(ys)), .14))
        return
    poly = rectangle(word.box, .34)
    box = (*poly[0], *poly[2])
    segments = segments_in_box(sheet.plot, box)
    if any(not (box_contains(box, a) and box_contains(box, b)) for a, b in segments):
        raise InputError('原切管表的数字与其他笔画重合，无法安全替换。')
    if not segments and not sheet.base_pdf:
        raise InputError('原切管表的数字位置无法对应到 PLT 笔画。')
    patch.removed.update(segment_key(a, b) for a, b in segments)
    patch.text_masks.append(poly)


def table_word_ink(sheet, word):
    for padding in (.22, .18, .10, .34):
        if ink := word_bands(sheet.plot, word, padding=padding):
            return ink
    return None


def length_cell(sheet, row):
    labels = (Word(f'<{row.number}>', row.piece.box), row.bore)
    ink = [found for word in labels if (found := table_word_ink(sheet, word))]
    if not ink or (len(ink) == 2 and abs(ink[0][1]-ink[1][1]) > .25):
        return row.length
    height, base, _ = ink[0]
    left, _, right, _ = row.length.box
    tight = Word(row.length.text, (left, base-.08, right, base+height+.08))
    return tight if table_word_ink(sheet, tight) else row.length


def cell_paths(sheet, patch, text, cell, y, font, *, align_right=False):
    ink = table_word_ink(sheet, cell)
    height = ink[0] if ink else font.height
    half = font.width(text, height)/2
    left, right = (ink[2][0][0], ink[2][-1][1]) if ink else (cell.box[0], cell.box[2])
    x = right-half if align_right else left+half
    box = x-half-.25, y-height/2-.25, x+half+.25, y+height/2+.25
    if box[0] < 0 or box[1] < 0 or box[2] > sheet.plot.width_mm or box[3] > sheet.plot.height_mm:
        raise InputError('原切管表的行超出图幅。')
    if any(segment_key(a, b) not in patch.removed and segment_hits_box((a, b), box, 0.)
           for a, b in segments_in_box(sheet.plot, box)):
        raise InputError('原切管表的可用区域不足以放置新增管段。')
    return font.draw(text, (x, y), height)


def fitted_length_cell(sheet, cell, font):
    if table_word_ink(sheet, cell) or sheet.base_pdf:
        return cell
    left, low, right, high = cell.box
    region = left-.2, low-1.3, right+.2, high+1.3
    shapes = {}
    for y in {y for a, b in segments_in_box(sheet.plot,region) for _,y in (a,b)
              if low-1. < y < high-1.}:
        for height in (font.height, font.height-.14, font.height+.14):
            candidate = Word(cell.text, (left, y-.08, right, y+height+.08))
            ink = word_bands(sheet.plot, candidate, padding=.11)
            if matches_bands(cell.text, ink, font):
                shapes.setdefault(round(ink[1],2), candidate)
    return next(iter(shapes.values())) if len(shapes) == 1 else cell


def table_row_positions(sheet, rows, font):
    columns = {}
    for row in rows:
        cell = fitted_length_cell(sheet, length_cell(sheet, row), font)
        if ink := table_word_ink(sheet, cell):
            y = ink[1]+ink[0]/2
        else:
            y = cell.center[1]
        columns.setdefault(row.column, []).append((y, row, cell))
    return {column: sorted(values, key=lambda item: item[0]) for column, values in columns.items()}


def append_cut_row(sheet, patch, columns, native, name, length, reserved_y, font):
    for column in sorted(columns, key=lambda column: column != native.column):
        positions = columns[column]
        bottom, row, template = positions[0]
        gaps = [right[0]-left[0] for left, right in pairwise(positions) if right[0]-left[0] > 1.8]
        pitch = median(gaps) if gaps else font.height+1.
        y = reserved_y.get(column, bottom)-pitch
        left, right = row.piece.box[0]-2., row.bore.box[2]+2.
        # Stop at a border enclosing the original cut list. The other native
        # column can still have room beneath its last printed row.
        floor = max((min(a[1], b[1]) for a, b in sheet.plot.segments
                     if abs(a[1]-b[1]) < .2 and min(a[0], b[0]) <= left and max(a[0], b[0]) >= right
                     and min(a[1], b[1]) < bottom-1.),
                    default=max(2., positions[-1][0]-154.))
        while y > floor+font.height/2+.5:
            try:
                paths = [*cell_paths(sheet, patch, name, row.piece, y, font),
                         *cell_paths(sheet, patch, str(length), template, y, font, align_right=True),
                         *cell_paths(sheet, patch, native.bore.text, row.bore, y, font)]
            except InputError:
                y -= pitch
            else:
                patch.added.extend(paths)
                reserved_y[column] = y
                return
    raise InputError('原切管表的可用区域不足以放置新增管段。')


def draw_cut_table(sheet, patch, rows, updates, font):
    """Write a physical cut plan into the original table's cells and free rows."""
    columns = table_row_positions(sheet, rows, font)
    slots = {source.number: (y, cell) for column in columns.values() for y, source, cell in column}
    reserved = {}
    for source, planned_rows in updates.items():
        for row in planned_rows:
            if row['dn_mm'] != source.diameter_mm():
                raise InputError('新切管表的口径与原图件号对应的直管不一致。')
            if row['piece'] != source.number:
                append_cut_row(sheet, patch, columns, source, f'<{row["piece"]}>', row['length_mm'], reserved, font)
                continue
            length = str(row['length_mm'])
            if length != source.length.text:
                y, cell = slots[source.number]
                erase_word(sheet, patch, cell)
                patch.added.extend(cell_paths(sheet, patch, length, cell, y, font, align_right=True))
