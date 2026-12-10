"""Structural IDF fields shared by transfer records from different exporters."""
from app.domain.models import InputError

LAYOUT_RECORD_CODES = {3, 4}
REPORT_FILE_RECORDS = {-104: 'matc', -108: 'matl', -112: 'supp'}
GEOMETRY_WIDTHS = ((10,10,10,12,10,10,8,10), (12,12,12,12,12,12,11,11))
TEXT_RECORD_WIDTH = 13


def integer_fields(text, count, widths=()):
    candidates = [text.split()]
    for layout in widths:
        if len(text) != sum(layout):
            continue
        fields, cursor = [], 0
        for width in layout:
            fields.append(text[cursor:cursor+width])
            cursor += width
        candidates.append(fields)
    for fields in candidates:
        if len(fields) != count:
            continue
        try:
            return [int(field) for field in fields]
        except ValueError:
            continue
    raise ValueError(f'需要 {count} 个整数')


def component_fields(text):
    parts = text.split(',')
    if len(parts) < 5:
        raise ValueError('元件尾部字段不完整')
    values = integer_fields(parts[0], 8, GEOMETRY_WIDTHS)
    # Exporters may insert material/extension columns in the middle. The last
    # three sections remain numeric flags, SKEY (possibly empty), and angles.
    return values, parts[-2].strip(), parts[-3].strip()


def validate_symbol_record(code, text, number):
    try:
        if code == 501:
            parts = text.split(',')
            if len(parts) != 4 or not all(value.strip() for value in parts[:3]):
                raise ValueError('符号头部无效')
            integer_fields(parts[3], 10, ((8,) * 10,))
        else:
            integer_fields(text, 13, ((8,) * 13, (10,) * 13))
    except ValueError as error:
        raise InputError(f'IDF 第 {number} 行自定义符号记录 {code} 无效。') from error
