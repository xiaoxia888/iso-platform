from functools import lru_cache
import pymupdf

LABEL_HEIGHT_MM = 7.0
LABEL_SIZE_MM = 3.5


@lru_cache(maxsize=2)
def label_font(ascii_only):
    return pymupdf.Font('helv' if ascii_only else 'china-s')


def label_metrics(text):
    ascii_only = text.isascii()
    width = label_font(ascii_only).text_length(text, fontsize=LABEL_SIZE_MM)
    return ('helv' if ascii_only else 'china-s'), max(7.0, width+4.0)
