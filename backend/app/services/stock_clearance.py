"""Choose stock cuts along a tube axis, including clearance and remainder rules."""
from bisect import bisect_right
import math

from app.domain.branches import is_wall_branch
from app.domain.geometry import segment_distance
from app.domain.models import InputError


def counted_tube(component):
    # IDF 101 represents a finished, fixed-length pipe component.
    return (component.kind == 'pipe' and component.code != 101
            and len(component.ports) == 2 and component.idf_flags != '1200000')


def minimum_remainder_mm(rules):
    return rules.min_remainder_m * 1000 if rules.short_remainder_mode == 'merge' else None


def requires_stock_cut(length_mm, stock_mm, minimum_mm):
    return length_mm > stock_mm + 1e-7 and length_mm >= stock_mm + (minimum_mm or 0.) - 1e-7


def length_by_dn(component, bore_unit, settings):
    from app.services.weld_details import dn_mm

    bore = dn_mm(component.bore, bore_unit)
    if not bore:
        raise InputError(f'IDF 第 {component.line} 行直管的公称直径无法识别，不能按 DN 分段。')
    return settings.small_length_m if bore <= settings.threshold_dn else settings.large_length_m


def clearance_points(model, rules):
    from app.services.weld_details import dn_mm

    for part in model.components:
        if rules.support_clearance_mm and part.kind == 'support' and part.ports:
            yield part.ports[0], rules.support_clearance_mm
        elif rules.branch_clearance_mm is not None and is_wall_branch(part) and part.segments:
            bore = dn_mm(part.bore, model.bore_unit) or 0
            yield part.segments[0][1], rules.branch_clearance_mm + bore


def split_positions(length_m: float, maximum: float, minimum: float) -> list[float]:
    """Place nominal cuts, joining a short final remainder to the previous length."""
    if length_m < maximum + minimum - 1e-8:
        return []
    count = int(length_m // maximum)
    remainder = length_m - count * maximum
    if 1e-8 < remainder < minimum - 1e-8:
        count -= 1
    return [index * maximum for index in range(1, count + 1) if index * maximum < length_m - 1e-8]


def stock_clearance_cuts(a, b, stock_mm, joint_mm, constraints, *, minimum_mm=None):
    length = math.dist(a, b)
    if not requires_stock_cut(length, stock_mm, minimum_mm):
        return []
    anchors = {length: joint_mm}
    for point, clearance in constraints:
        gap, fraction = segment_distance(point, a, b)
        if gap <= .15 and 0 < fraction < 1:
            distance = round(fraction * length, 6)
            anchors[distance] = max(anchors.get(distance, 0), clearance)
    stops = sorted(anchors)
    remainder = minimum_mm or 0.
    if len(stops) == 1 and not joint_mm:
        return split_positions(length / 1000, stock_mm / 1000, remainder / 1000)

    def retreat(distance):
        return (math.floor(distance / 100) + 1) * 100

    cuts = []
    start = 0.
    shortest_piece = 10 if minimum_mm is None else minimum_mm
    while requires_stock_cut(length - start, stock_mm, minimum_mm):
        position = start + stock_mm
        first = bisect_right(stops, start + .05)
        for _ in range(128):
            if position <= start + 1e-7 or position - start < shortest_piece - 1e-7 or position >= length:
                raise InputError('管段避让后找不到可切位置，请核对分段长度和避让距离。')
            right = bisect_right(stops, position + .05, lo=first)
            if right == len(stops):
                right -= 1
            before = stops[right - 1] if right > first else start
            after = stops[right]
            margin_before = anchors[before] if right > first else joint_mm
            margin_after = anchors[after]
            before_gap, after_gap = abs(position - before), after - position
            if before_gap >= margin_before and after_gap >= margin_after:
                break
            if after - before < margin_before + margin_after or before_gap < margin_before:
                position = before - retreat(margin_before)
            else:
                position -= retreat(margin_after - after_gap)
        else:
            raise InputError('管段避让达到搜索次数上限，请核对支架或开口位置。')
        cuts.append(position / 1000)
        start = position
    return cuts
