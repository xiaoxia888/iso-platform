"""Paper-space geometry shared by label placement and drawing exports (millimetres)."""

import math


def ellipse_leader(root, center, box):
    """Keep the true weld endpoint; stop the other end at the number ellipse."""
    dx, dy = root[0]-center[0], root[1]-center[1]
    rx, ry = (box[2]-box[0])/2, (box[3]-box[1])/2
    scale = 1/math.hypot(dx/rx, dy/ry)
    return [list(root), [center[0]+dx*scale, center[1]+dy*scale]]


def point_segment_distance(point, segment):
    a, b = segment
    dx, dy = b[0]-a[0], b[1]-a[1]
    length_squared = dx*dx+dy*dy
    t = max(0., min(1., ((point[0]-a[0])*dx+(point[1]-a[1])*dy)/length_squared)) if length_squared else 0.
    return math.dist(point, (a[0]+t*dx, a[1]+t*dy))


def segment_hits_box(segment, box, margin=.6):
    """Clip against a padded rectangle, including lines parallel to its edges."""
    a, b = segment
    lower, upper = 0., 1.
    for index in (0, 1):
        delta = b[index]-a[index]
        low, high = box[index]-margin, box[index+2]+margin
        if abs(delta) < 1e-9:
            if not low <= a[index] <= high:
                return False
            continue
        first, last = sorted(((low-a[index])/delta, (high-a[index])/delta))
        lower, upper = max(lower, first), min(upper, last)
        if lower > upper:
            return False
    return True


def leaders_conflict(first, second, clearance=.6):
    """Catch crossings and shared/near-parallel stretches, not just box overlap."""
    if math.dist(first[0], second[0]) < .05:
        # Two legitimate joint types can share a weld point; allow diverging leaders.
        def trim_root(segment):
            a, b = segment
            ratio = min(.5, 2/max(math.dist(a, b), 1e-9))
            return [(a[0]+(b[0]-a[0])*ratio, a[1]+(b[1]-a[1])*ratio), b]
        first, second = trim_root(first), trim_root(second)

    def cross(a, b, c):
        return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])

    a, b = first
    c, d = second
    if cross(a, b, c)*cross(a, b, d) < 0 and cross(c, d, a)*cross(c, d, b) < 0:
        return True
    return min(point_segment_distance(a, second), point_segment_distance(b, second),
               point_segment_distance(c, first), point_segment_distance(d, first)) < clearance


