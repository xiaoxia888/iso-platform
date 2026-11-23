from __future__ import annotations

import hashlib
import math


def stable_id(*values: object) -> str:
    return hashlib.sha256('|'.join(map(str, values)).encode('utf-8')).hexdigest()[:20]


def point_key(point, precision=2) -> tuple:
    return tuple(round(value, precision) for value in point)


def subtract(a, b):
    return tuple(x-y for x, y in zip(a, b))


def interpolate(a, b, fraction):
    return tuple(x + (y-x)*fraction for x, y in zip(a, b))


def projection(point, viewpoint=3):
    x, y, z = point
    directions = {0: (x, y), 1: (-x, -y), 2: (-x, y), 3: (x, y),
                  4: (x, -y), 5: (-x, -y), 6: (-x, y), 7: (x, y), 8: (x, -y)}
    a, b = directions.get(viewpoint, (x, y))
    return math.sqrt(3)/2*(a-b), (a+b)/2+z


def segment_distance(point, a, b):
    vector = subtract(b, a)
    length2 = sum(x*x for x in vector)
    fraction = sum((p-x)*v for p, x, v in zip(point, a, vector))/length2 if length2 else 0
    fraction = min(1, max(0, fraction))
    return math.dist(point, interpolate(a, b, fraction)), fraction
