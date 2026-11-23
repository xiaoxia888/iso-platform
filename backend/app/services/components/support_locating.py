"""Validate a component HIT against support and pipe geometry on the same sheet."""
import math

from app.domain.geometry import point_key, segment_distance, subtract
from app.services.native_axis_anchors import support_axes, support_controls
from app.services.native_port_geometry import axis_evidence, unit
from app.services.native_support_marks import dot, tube_strokes


class SupportLocator:
    def __init__(self, model, sheets, controls=None):
        self.model = model
        self.pipes = [p for p in model.components if p.kind == 'pipe' and len(p.ports) == 2]
        self.pages = {sheet.number: sheet for sheet in sheets}
        self.strokes = {}
        if controls is None:
            controls = support_controls(model, sheets)
        self.positions = {point_key(xyz): loc for xyz, loc in controls}

    def candidates(self, row, hits):
        xyz = row['xyz_mm']
        if (location := self.positions.get(point_key(xyz))) and location['page'] in {hit['page'] for hit in hits}:
            return [location]
        axes = support_axes(self.model, xyz, self.pipes)
        result = []
        for hit in hits:
            number = hit['page']
            plot = self.pages[number].plot
            if number not in self.strokes:
                self.strokes[number] = list(tube_strokes(plot))
            strokes = self.strokes[number]
            if not strokes:
                result.append(hit)
                continue
            point = hit['x_mm'], hit['y_mm']
            if axes and any(axis_evidence(plot, point, direction) for direction in axes):
                result.append(hit)
                continue
            if axes and any(tube_contains(point, ends, axes) for ends in strokes):
                result.append(hit)
                continue
            if not axes and nearby_stroke(plot, point):
                result.append(hit)
        return result


def tube_contains(point, ends, axes):
    if segment_distance(point, *ends)[0] > .5:
        return False
    axis = unit(subtract(ends[1], ends[0]))
    return axis and any(abs(dot(axis, direction)) >= .99 for direction in axes)


def nearby_stroke(plot, point):
    margin = 1.25
    x, y = point
    for a, b in plot.segments:
        if not (min(a[0], b[0])-margin <= x <= max(a[0], b[0])+margin
                and min(a[1], b[1])-margin <= y <= max(a[1], b[1])+margin):
            continue
        if segment_distance(point, a, b)[0] <= margin:
            return True
    return False
