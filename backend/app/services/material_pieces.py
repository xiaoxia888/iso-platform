"""Billable IDF items and physical pipe intervals used by numbering and takeoff."""
from collections import Counter
from dataclasses import dataclass
from itertools import pairwise
import math
import re

from app.domain.geometry import point_key, stable_id
from app.domain.material_takeoff import auxiliary_tube_ids, billable_code, bolt_quantity, excluded_from_materials
from app.domain.models import Component
from app.services.weld_details import physical_tubes, tube_boundaries, tube_piece_key

NATIVE_REFERENCE = re.compile(r'[1-9][0-9]*/[1-9][0-9]*')


@dataclass(frozen=True)
class MaterialPiece:
    physical_key: str
    key: str
    part: Component
    code: str
    quantity: int | float
    unit: str
    split_weld_ids: tuple[str, ...] = ()
    ends_mm: tuple[tuple[float, ...], tuple[float, ...]] | None = None


def material_inventory(model, welds, *, cuts=()):
    geometry_welds = [*welds, *cuts] if cuts else welds
    auxiliary = auxiliary_tube_ids(model)
    tubes = physical_tubes(model, geometry_welds, auxiliary=auxiliary)
    occurrences = Counter()
    references = {}

    def piece(physical_key, part, code, shape, quantity, unit, split_weld_ids=(), ends_mm=None):
        signature = stable_id(code, part.kind, part.skey, part.bore, shape)
        native = (part.reference, signature, quantity) if NATIVE_REFERENCE.fullmatch(part.reference) else None
        if native in references:
            return MaterialPiece(physical_key, references[native], part, code, quantity, unit, split_weld_ids, ends_mm)
        occurrences[signature] += 1
        key = f'{signature}:{occurrences[signature]}'
        if native:
            references[native] = key
        return MaterialPiece(physical_key, key, part, code, quantity, unit, split_weld_ids, ends_mm)

    skip_gasket_fasteners = False
    for part in model.components:
        if part.kind != 'bolt':
            skip_gasket_fasteners = part.kind == 'gasket' and excluded_from_materials(part)
        code = billable_code(model, part)
        if not code or part.id in auxiliary:
            continue
        if part.kind == 'pipe':
            group = tubes.get(part.id)
            if group is None or group['representative'].id != part.id:
                continue
            start, end = group['start'], group['end']
            length = math.dist(start, end)
            boundaries = tube_boundaries(group, geometry_welds)
            for interval in pairwise(sorted(boundaries)):
                ends_mm = tuple(tuple(a + (b - a) * fraction for a, b in zip(start, end))
                                for fraction in interval)
                points = tuple(point_key(point) for point in ends_mm)
                if points[0] != points[1]:
                    left, right = interval
                    yield piece(tube_piece_key(part, group, interval), part, code, points,
                                length * (right - left), '米', (*boundaries[left], *boundaries[right]), ends_mm)
            continue
        quantity, unit = 1, '个'
        if part.kind == 'bolt':
            quantity = None if skip_gasket_fasteners else bolt_quantity(part.idf_flags)
        elif part.kind == 'bend':
            # EP3D's takeoff uses the distance between the two bend endpoints.
            quantity = math.dist(*part.ports) if len(part.ports) == 2 else None
            unit = '米'
        if not quantity:
            continue
        shape = tuple(sorted(tuple(sorted((point_key(a), point_key(b)))) for a, b in part.segments))
        if not shape:
            shape = tuple(sorted(point_key(point) for point in part.ports))
        yield piece(part.id, part, code, shape, quantity, unit)


def material_pieces(model, welds, *, cuts=()):
    """Weld-side physical keys mapped to long-lived numbers within a pipeline."""
    return {piece.physical_key: (piece.key, piece.code)
            for piece in material_inventory(model, welds, cuts=cuts)}
