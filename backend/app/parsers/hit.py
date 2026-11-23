import math
import re

from app.domain.models import Hit, InputError
from app.parsers.text import decode_text

ROW = re.compile(r"\s*([+-]?[\d.]+)\s+([+-]?[\d.]+)\s+=([^\s]+)\s+'(.*)'\s*")


def parse_hit(data: bytes) -> list[Hit]:
    hits = []
    for number, line in enumerate(decode_text(data).splitlines(), 1):
        if not line.strip():
            continue
        match = ROW.fullmatch(line)
        if not match:
            raise InputError(f'HIT 第 {number} 行格式未适配。')
        try:
            point = float(match[1]), float(match[2])
        except ValueError as error:
            raise InputError(f'HIT 第 {number} 行坐标无效。') from error
        if not all(math.isfinite(value) for value in point):
            raise InputError(f'HIT 第 {number} 行坐标不是有限数。')
        hits.append(Hit(match[3], match[4], point))
    return hits
