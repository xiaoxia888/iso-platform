"""Keep original PLT table positions, headings and glyphs on fabrication sheets."""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from itertools import pairwise
import math
import re
from statistics import median

from app.domain.models import InputError
from app.rendering.native_numbers import Glyph, native_number_style, word_bands
from app.services.paired_cut_dimensions import PaperAxis
from app.services.paired_cut_glyphs import original_weld_legend, region_words
from app.services.paired_cut_table import Word, read_cut_rows, table_row_positions


QUANTITY = re.compile(r'\d+(?:\.\d+)?[M]?', re.I)
CODE_LETTERS = str.maketrans({'I': '1', 'O': '0', '|': '1'})


@dataclass(frozen=True)
class MaterialRow:
    code: str
    serial: str
    quantity: Word
    box: tuple


@dataclass(frozen=True)
class NativeTables:
    cuts: tuple
    material: tuple
    font: object
    cut_box: tuple
    weld_legends: dict


def code_text(value):
    return re.sub(r'[^A-Z0-9]', '', value.upper().translate(CODE_LETTERS))


def native_material_code(word, codes):
    value = code_text(word)
    if len(value) < 4:
        return ''
    exact = [code for code in codes if code_text(code) == value]
    if len(exact) == 1:
        return exact[0]
    # The native column can wrap a long stock code over the next line.
    prefixes = [code for code in codes if len(value) >= 8 and len(code_text(code))-len(value) in {1, 2, 3}
                and code_text(code).startswith(value)]
    return prefixes[0] if len(prefixes) == 1 else ''


def aligned_words(words, tolerance=.8, *, centered=False):
    """Group words which start at the same native column position."""
    def column(word):
        return word.center[0] if centered else word.box[0]

    groups = []
    for word in sorted(words, key=column):
        if groups and column(word)-column(groups[-1][0]) <= tolerance:
            groups[-1].append(word)
        else:
            groups.append([word])
    return groups


def glyph_lines(plot, left, right, low, high):
    intervals = sorted((min(a[1], b[1]), max(a[1], b[1])) for a, b in plot.segments
                       if all(left < point[0] < right and low < point[1] < high for point in (a, b))
                       and math.dist(a, b) < 11.)
    bands = []
    for y0, y1 in intervals:
        if bands and y0-bands[-1][1] < .48:
            bands[-1][1] = max(y1, bands[-1][1])
        else:
            bands.append([y0, y1])
    return bands


def material_row_box(sheet, qty, divider, right, floor, ceiling, prior_y, next_y):
    x, y = qty.center
    # Descriptions and stock codes can wrap below the serial and quantity line.
    bands = glyph_lines(sheet.plot, divider+11, x-8, max(floor, next_y+2.5, y-22),
                        min(ceiling, prior_y-2., y+3.0))
    low, high = qty.box[1:4:2]
    for a, b in reversed(bands):
        if b < y-1.8 and low-b > 2.2:
            break
        if a < y+2.6 and b >= low-2.2:
            low, high = min(low, a), max(high, b)
    return divider+.62, max(floor, low-.36), right-.63, min(ceiling, high+.40)


def material_list(sheet, model, words, divider, right, floor, top):
    codes = {''.join(row.get('code', '').split()) for row in model.materials.values()} - {''}
    observations = [word for word in words if divider+10 < word.center[0] < right-2
                    and floor+2 < word.center[1] < top-9]
    code_matches = {word: native_material_code(word.text, codes) for word in observations}
    groups = aligned_words([word for word, code in code_matches.items() if code], 1.5)
    if not groups:
        raise InputError('原图材料表的材料编码列无法核对。')
    code_words = max(groups, key=len)
    code_x = median(word.box[0] for word in code_words)
    possible_qty = [replace(word, text=word.text.upper().translate(CODE_LETTERS))
                    for word in observations if code_x+11 < word.box[0] < right-2
                    and QUANTITY.fullmatch(word.text.upper().translate(CODE_LETTERS))]
    qty_columns = aligned_words(possible_qty, 3.3, centered=True)
    if not qty_columns:
        raise InputError('原图材料表的数量列无法核对。')
    quantities = max(qty_columns, key=lambda column: (
        sum(any(abs(q.center[1]-w.center[1]) < 1.5 and w.box[2] < q.box[0]+.25 for w in code_words)
            for q in column), len(column)))
    rows = {}
    for qty in quantities:
        y = qty.center[1]
        equivalent = next((old for old in rows if abs(old-y) < 1.85), None)
        if equivalent is None:
            rows[y] = qty
        elif len(qty.text) > len(rows[equivalent].text):
            rows[equivalent] = qty
    quantity_x = median(quote.center[0] for quote in quantities)
    for word in code_words:
        y = word.center[1]
        if any(abs(y-existing) < 1.85 for existing in rows):
            continue
        # An unread quantity must not leave an unrelated material on the
        # detail. Use the code baseline to remove the unused row.
        rows[y] = Word('', (quantity_x-1., word.box[1], quantity_x+1., word.box[3]))
    positions = sorted(rows, reverse=True)
    result = []
    for i, y in enumerate(positions):
        matches = {code_matches[w] for w in code_words
                   if abs(w.center[1]-y) < 1.5 and w.box[2] < rows[y].box[0]+.25}
        serials = {word.text.rstrip('|').translate(CODE_LETTERS)
                   for word in words if divider+.8 < word.center[0] < divider+13
                   and abs(word.center[1]-y) < 1.3 and word.text.rstrip('|').translate(CODE_LETTERS).isdigit()}
        prior = positions[i-1] if i else top
        next_y = positions[i+1] if i+1 < len(positions) else floor
        result.append(MaterialRow(next(iter(matches)) if len(matches) == 1 else '',
                                  next(iter(serials)) if len(serials) == 1 else '', rows[y],
                                  material_row_box(sheet, rows[y], divider, right, floor, top, prior, next_y)))
    if not any(row.code for row in result):
        raise InputError('原图材料表的编码与数量无法配对。')
    return tuple(result)


def prepare_native_tables(sheet, model, box):
    words = []
    inch_hint = model.bore_unit == 'inch-sixteenths'
    try:
        cuts = read_cut_rows(sheet, words, inch_hint=inch_hint)
    except InputError:
        words.clear()
        cuts = read_cut_rows(sheet, words, inch_hint=inch_hint, retry_columns=True)
    if not cuts:
        raise InputError('原图缺少可核对的切管表。')
    left, bottom, right, top = box
    highest = max(row.piece.center[1] for row in cuts)
    lowest = min(row.piece.center[1] for row in cuts)
    divider = max((a[1] for a, b in sheet.plot.segments if abs(a[1]-b[1]) < .15
                   and min(a[0], b[0]) <= left+2 and max(a[0], b[0]) >= right-2
                   and bottom + 2 < a[1] < lowest-2), default=bottom)
    cap = min((a[1] for a, b in sheet.plot.segments if abs(a[1]-b[1]) < .15
               and min(a[0], b[0]) <= left+2 and max(a[0], b[0]) >= right-2
               and highest+8 < a[1] < top-8), default=highest+19)
    body = (left+.58, divider+.62, right-.62, max(r.piece.box[3] for r in cuts)+.5)
    material_words = region_words(sheet, PaperAxis((0., 0.), (1., 0.)),
                                  (left+.55, cap+.45, right-.48, top-.75), rotate=False)
    material = material_list(sheet, model, [*material_words, *words], left, right, cap+.45, top)
    table_words = [word for row in cuts for word in (row.piece, row.length, row.bore)]
    font = native_number_style(sheet.plot, table_words, [*words, *material_words])
    legends = {kind: original_weld_legend(sheet, words, kind) for kind in ('shop', 'field')}
    return NativeTables(tuple(cuts), material, font, body, legends)


def material_codes(detail, model):
    source_codes = {row['材料项']: row['材料编码'] for row in detail.materials}
    for item in detail.items:
        code = ''.join(model.materials.get(item.part.material, {}).get('code', '').split())
        for tag in detail.material_tags.get(item.key, ()):
            if code and len(detail.material_tags[item.key]) == 1:
                source_codes[tag] = code
    return source_codes


def stock_quantities(detail, model):
    amounts = defaultdict(float)
    source_codes = material_codes(detail, model)
    for row in detail.materials:
        amounts[(source_codes[row['材料项']], row['单位'])] += row['数量']
    return amounts


def quantity_ink(sheet, word):
    text = word.text
    alternatives = []
    if text.endswith('M') and '.' not in text:
        alternatives = [text[:index]+'.'+text[index:] for index in range(1, len(text)-1)]
    for pad in (.12, .20, .29, .38):
        ink = word_bands(sheet.plot, word, padding=pad, mixed=True)
        if ink:
            return text, *ink
        for candidate in alternatives:
            ink = word_bands(sheet.plot, replace(word, text=candidate), padding=pad, mixed=True)
            if ink is None:
                continue
            _, base, bands = ink
            left, right, strokes = bands[candidate.index('.')]
            ys = [y for path in strokes for _, y in path]
            if right-left <= .35 and max(ys)-min(ys) <= .38 and abs(min(ys)-base) <= .20:
                return candidate, *ink
    raise InputError('原图材料数量缺少可复用的笔画。')


def update_quantity(sheet, font, row, value, unit):
    if not row.quantity.text:
        raise InputError(f'原图材料 {row.code} 的数量无法核对。')
    expected_unit = 'M' if unit == '米' else ''
    if row.quantity.text.endswith('M') != bool(expected_unit):
        raise InputError(f'材料 {row.code} 的来源单位与详图计料单位无法核对。')
    actual = float(row.quantity.text.rstrip('M'))
    if not expected_unit and abs(actual-value) < .00001:
        return (), ()
    source, size, base, bands = quantity_ink(sheet, row.quantity)
    if abs(float(source.rstrip('M'))-value) < .00001:
        return (), ()
    glyphs = dict(font.glyphs)
    for char, (left, right, strokes) in zip(source, bands):
        ink = tuple(tuple(((x-left)/size, (y-base)/size) for x, y in path) for path in strokes)
        glyphs[char] = Glyph((right-left)/size, ink)
    local = replace(font, glyphs=glyphs, height=size,
                    spacing=median((b[0]-a[1])/size for a, b in pairwise(bands)) if len(bands) > 1 else font.spacing)
    text = f'{value:g}'+expected_unit
    center = ((bands[0][0]+bands[-1][1])/2, base+size/2)
    width = local.width(text, size)
    if center[0]+width/2 >= row.box[2]-.4:
        raise InputError(f'材料 {row.code} 的新数量超出原图栏位。')
    mask = (bands[0][0]-.22, base-.22, bands[-1][1]+.22, base+size+.22)
    return (mask,), local.draw(text, center, size)


def material_edits(sheet, tables, detail, model):
    amounts = stock_quantities(detail, model)
    counts = Counter(row.code for row in tables.material if row.code)
    unknown = sorted(code for code, unit in amounts if counts[code] != 1)
    if unknown:
        raise InputError('原图材料表无法唯一对应 '+ '、'.join(unknown[:4])+'。')
    updates = {code: (qty, unit) for (code, unit), qty in amounts.items()}
    masks, strokes = [], []
    for row in tables.material:
        if row.code not in updates:
            masks.append(row.box)
            continue
        area, ink = update_quantity(sheet, tables.font, row, *updates[row.code])
        masks.extend(area)
        strokes.extend(ink)
    return masks, strokes


def native_cut_text(sheet, tables, source, cut, number, *, bore=None):
    positions = table_row_positions(sheet, tables.cuts, tables.font)
    y, _, cell = next(entry for entry in positions[source.column] if entry[1] == source)
    style = tables.font
    size = style.height
    result = []
    for value, word, right in ((number, source.piece, False), (str(cut.length), cell, True),
                               (source.bore.text if bore is None else bore, source.bore, False)):
        width = style.width(value, size)
        center = word.box[2]-width/2 if right else word.box[0]+width/2
        result.extend(style.draw(value, (center, y), size))
    return result
