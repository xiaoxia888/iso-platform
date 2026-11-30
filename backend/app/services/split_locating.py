"""Locate cuts on the closest proven native pipe interval, without adding glyphs."""
from collections import defaultdict
import math
from itertools import chain
from app.domain.geometry import interpolate, point_key, segment_distance, subtract
from app.services.native_axis_anchors import support_controls
from app.services.native_coordinate_anchors import labelled_pipe_controls
from app.services.native_port_geometry import axis_coverage, unit
from app.services.native_support_marks import flow_strokes, tube_strokes


def run_anchors(start, end, controls):
    by_page = defaultdict(list)
    for xyz, location in controls:
        gap, at = segment_distance(xyz, start, end)
        if gap <= .15:
            by_page[location['page']].append((at, location))
    return by_page


def bracketing_controls(anchors, fraction, tube_length):
    exact = [location for at, location in anchors if abs(at-fraction)*tube_length <= .15]
    if exact:
        return [(location, location, 0., fraction, fraction) for location in exact]
    before = [(at, loc) for at, loc in anchors if at < fraction]
    after = [(at, loc) for at, loc in anchors if at > fraction]
    if not before or not after:
        return []
    low = max(at for at, _ in before)
    high = min(at for at, _ in after)
    return [(left, right, (fraction-low)/(high-low), at, end)
            for at, left in before if abs(at-low) < 1e-8
            for end, right in after if abs(end-high) < 1e-8]


def crossed_stock_axis(plot, start, end, point):
    """Recognize the native gap where a different pipe crosses in the drawing."""
    direction = unit(subtract(end, start))
    if direction is None:
        return False
    ux, uy = direction
    length = math.dist(start, end)
    intervals, crossings = [], []
    for first, last in chain(tube_strokes(plot), flow_strokes(plot)):
        (a, h), (b, k) = [(x*ux+y*uy, -x*uy+y*ux)
                         for x, y in (subtract(first, start), subtract(last, start))]
        if max(abs(h), abs(k)) <= .28:
            low, high = sorted((a, b))
            if min(length, high) > max(0., low):
                intervals.append((max(0., low), min(length, high)))
        elif h*k < 0 and abs(k-h) >= .32*math.dist(first, last):
            crossings.append(a-h*(b-a)/(k-h))
    intervals.sort()
    if not intervals or intervals[0][0] > .5 or axis_coverage(intervals, 0., length) < length*.8:
        return False
    cursor = 0.
    for low, high in intervals:
        if low-cursor > 2. and (
            low-cursor > 12. or sum(abs(value-(low+cursor)/2) < 1.25 for value in crossings) != 1
        ):
            return False
        cursor = max(cursor, high)
    station = math.dist(start, point)
    return cursor >= length-.5 and any(low <= station <= high for low, high in intervals)


def locate_on_run(ends, fraction, anchors, pages, axis_check):
    a, b = ends
    length = math.dist(a, b)
    choices = {}
    for number, values in anchors.items():
        for left, right, ratio, lo, hi in bracketing_controls(values, fraction, length):
            pa, pb = [(loc['x_mm'], loc['y_mm']) for loc in (left, right)]
            point = interpolate(pa, pb, ratio)
            plot = pages[number].plot
            if left is not right and not axis_check(plot, pa, pb) and not crossed_stock_axis(plot, pa, pb, point):
                continue
            refs = sorted(set(left.get('references', [])+right.get('references', [])))
            method = ('single-pipe-independent-terminal-interpolation' if lo <= 1e-8 and hi >= 1-1e-8
                      else 'pipe-bracketing-native-anchor-interpolation')
            location = {'page':number, 'x_mm':point[0], 'y_mm':point[1], 'method':method, 'references':refs}
            if left is not right:
                location['stock_controls'] = [
                    {'xyz_mm':interpolate(a, b, station),'x_mm':loc['x_mm'],'y_mm':loc['y_mm'],
                     'method':loc.get('method',''),'references':loc.get('references',[])}
                    for loc, station in ((left, lo), (right, hi))
                ]
            choices[(number, *point_key(point))] = location
    return choices


def locate_splits(model,sheets,welds,axis_check,*,support_points=None):
    pending = [row for row in welds if row['source'] == 'split' and not row.get('location')]
    if not pending:
        return welds
    controls = [(row['xyz_mm'], row['location']) for row in welds
                if row['source'] != 'split' and row.get('location')]
    controls.extend(support_controls(model,sheets) if support_points is None else support_points)
    parts = {part.id:part for part in model.components}
    pages = {sheet.number:sheet for sheet in sheets}
    runs, supplemental, caption_cache = {}, {}, {}
    for row in pending:
        if any(value.get('method') in {'native-weld-point-HIT','explicit-IDF-weld-HIT'}
               for value in row.get('location_candidates', [])) or not row.get('component_ids'):
            continue
        component = parts.get(row['component_ids'][0])
        if component is None or len(component.ports) != 2:
            continue
        ends = tuple(map(tuple, row.get('stock_ends_mm', component.ports)))
        _, fraction = segment_distance(row['xyz_mm'], *ends)
        if ends not in runs:
            runs[ends] = run_anchors(*ends, controls)
        anchors = runs[ends]
        choices = locate_on_run(ends, fraction, anchors, pages, axis_check)
        if not choices:
            if ends not in supplemental:
                inferred = labelled_pipe_controls(model, pages, ends, anchors, axis_check, caption_cache)
                supplemental[ends] = run_anchors(*ends, [*controls, *inferred])
            choices = locate_on_run(ends, fraction, supplemental[ends], pages, axis_check)
        if len(choices)==1:
            location=next(iter(choices.values()));row.update(location=location,location_status='located',location_candidates=[location])
        elif choices:row.update(location=None,location_status='ambiguous',location_candidates=list(choices.values()))
    return welds
