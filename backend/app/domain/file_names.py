"""Windows-compatible names shared by delivered and re-imported drawings."""
import re


def pipeline_stem(name):
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(' .')[:120].rstrip(' .') or '管线'
    if re.fullmatch(r'CON|PRN|AUX|NUL|(?:COM|LPT)[1-9¹²³]', stem.split('.')[0], re.I):
        stem = '_' + stem
    return stem


def numbered_page(stem, aliases):
    prefix, separator, number = stem.casefold().rpartition('_')
    if separator and prefix in aliases and number.isascii() and number.isdecimal():
        return int(number)
    return None
