"""Compose drawing numbers with the original sheet's own pen strokes."""
from dataclasses import dataclass
from statistics import median

from app.domain.models import InputError


NUMERIC_MARKS = frozenset('0123456789<>/-.')


@dataclass(frozen=True)
class Glyph:
    width: float
    paths: tuple


@dataclass(frozen=True)
class NumericStyle:
    glyphs: dict[str, Glyph]
    height: float
    spacing: float

    def letters(self, text):
        missing = set(text)-self.glyphs.keys()
        if missing:
            raise InputError('原图缺少可复用的切管字符笔画。' + '、'.join(sorted(missing)))
        return [self.glyphs[char] for char in text]

    def width(self, text, height):
        letters = self.letters(text)
        return (sum(letter.width for letter in letters)+self.spacing*(len(letters)-1))*height

    def draw(self, text, center, height, axis=(1., 0.)):
        cursor = -self.width(text, height)/2
        cx, cy = center
        ux, uy = axis
        result = []
        for letter in self.letters(text):
            for path in letter.paths:
                result.append([(cx+(cursor+x*height)*ux-(y-.5)*height*uy,
                                cy+(cursor+x*height)*uy+(y-.5)*height*ux) for x, y in path])
            cursor += (letter.width+self.spacing)*height
        return result


def word_bands(plot, word):
    text = word.text
    if not text or not set(text) <= NUMERIC_MARKS or not any(char.isdigit() for char in text):
        return None
    left, bottom, right, top = word.box
    left, bottom, right, top = left-.22, bottom-.22, right+.22, top+.22
    strokes = []
    for a, b in plot.segments:
        x0, x1 = sorted((a[0], b[0]))
        y0, y1 = sorted((a[1], b[1]))
        if x0 > right or x1 < left or y0 > top or y1 < bottom:
            continue
        if not (left <= x0 <= x1 <= right and bottom <= y0 <= y1 <= top):
            return None
        strokes.append((x0, x1, (a, b)))
    bands = []
    for x0, x1, line in sorted(strokes):
        if bands and x0 <= bands[-1][1]+.08:
            bands[-1][1] = max(x1, bands[-1][1])
            bands[-1][2].append(line)
        else:
            bands.append([x0, x1, [line]])
    if len(bands) != len(text):
        return None
    heights = [(min(y for line in paths for x, y in line), max(y for line in paths for x, y in line))
               for char, (_, _, paths) in zip(text, bands) if char.isdigit()]
    base = min(low for low, _ in heights)
    height = max(high for _, high in heights)-base
    if not 1.4 <= height <= 6 or any(low-base > .35 or base+height-high > .35 for low, high in heights):
        return None
    return (height, base, bands)


def native_number_style(plot, table_words, page_words):
    observed = [(word, found) for word in table_words if (found := word_bands(plot, word))]
    if not observed:
        raise InputError('原切管表缺少可复用的原图数字笔画。')
    height = median(found[0] for _, found in observed)
    spacing = []
    glyphs = {}
    known = {word for word, _ in observed}
    extras = [(word, found) for word in page_words if word not in known and (found := word_bands(plot, word))]
    for group in (observed, extras):
        for word, (size, base, bands) in sorted(group, key=lambda value: abs(value[1][0]-height)):
            if group is observed:
                spacing.extend((after[0]-before[1])/size for before, after in zip(bands, bands[1:]))
            for char, (left, right, paths) in zip(word.text, bands):
                if char not in glyphs:
                    strokes = tuple(tuple(((x-left)/size, (y-base)/size) for x, y in line) for line in paths)
                    glyphs[char] = Glyph((right-left)/size, strokes)
    if not spacing:
        raise InputError('原切管表缺少可核对的字符间距。')
    return NumericStyle(glyphs, height, median(spacing))
