"""Apply selected edits to the native pen paths in the original paper space."""
from array import array
import struct
import sys

from app.domain.models import InputError
from app.parsers.plt import parse_plt
from app.rendering.plt_pdf import PT


# Match the native PDF's heavier strokes and cover the registration tolerance.
PDF_CUT_STROKE_MM = .15
PDF_ERASE_STROKE_MM = .8


def segment_key(a, b):
    return (a, b) if a <= b else (b, a)


def encode_edited_plot(source, patch):
    """Copy the source pen stream, changing only selected draw operations."""
    chunks = []
    cursor = 0

    def remove(start, end, a, b, point):
        nonlocal cursor
        if segment_key(a, b) in patch.removed:
            chunks.extend((source[cursor:start], struct.pack('>3H', 3, *point)))
            cursor = end

    parse_plt(source, stroke=remove)
    ending = len(source)-2
    while struct.unpack_from('>H', source, ending)[0] == 15301:
        ending -= 2
    chunks.append(source[cursor:ending])
    words = array('H')
    for path in patch.added:
        coordinates = [(round(x*10), round(y*10)) for x, y in path]
        if any(not 0 <= value <= 65535 for point in coordinates for value in point):
            raise InputError('图元超出 PLT 坐标范围。')
        words.extend((3, *coordinates[0]))
        previous = coordinates[0]
        for point in coordinates[1:]:
            if point != previous:
                words.extend((4, *point))
                previous = point
    if sys.byteorder == 'little':
        words.byteswap()
    chunks.extend((words.tobytes(), source[ending:ending+2]))
    result = b''.join(chunks)
    # Original ISODRAFT binary plots are padded to 880-byte records.
    if len(source) % 880 == 0:
        result += b'\x3b\xc5' * ((-len(result) % 880)//2)
    return result


def pdf_edit_overlay(page, sheet):
    """Apply the same local edits to an accompanying native PDF underlay."""
    patch = sheet.plot_patch
    height = sheet.plot.height_mm

    def point(p):
        return p[0]*PT, (height-p[1])*PT

    erase = page.new_shape()
    for a, b in sorted(patch.removed):
        erase.draw_line(point(a), point(b))
    erase.finish(color=(1, 1, 1), width=PDF_ERASE_STROKE_MM*PT, lineCap=1, closePath=False)
    for polygon in patch.text_masks:
        erase.draw_polyline([point(p) for p in polygon])
        erase.finish(color=None, fill=(1, 1, 1), closePath=True)
    erase.commit()
    added = page.new_shape()
    for path in patch.added:
        added.draw_polyline([point(p) for p in path])
    added.finish(color=(0, 0, 0), width=PDF_CUT_STROKE_MM*PT, closePath=False)
    added.commit()


def svg_edit_overlay(sheet):
    patch = sheet.plot_patch
    height = sheet.plot.height_mm

    def coordinates(path):
        return ' '.join(f'{x:.2f},{height-y:.2f}' for x, y in path)

    erased = ''.join(f'<polyline points="{coordinates(line)}"/>' for line in sorted(patch.removed))
    masks = ''.join(f'<polygon points="{coordinates(path)}"/>' for path in patch.text_masks)
    added = ''.join(f'<polyline points="{coordinates(path)}"/>' for path in patch.added)
    return (f'<g fill="none" stroke="white" stroke-width="{PDF_ERASE_STROKE_MM}" stroke-linecap="round">'
            + erased + '</g><g fill="white">' + masks + '</g>'
            f'<g fill="none" stroke="black" stroke-width="{PDF_CUT_STROKE_MM}">' + added + '</g>')
