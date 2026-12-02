"""Material takeoff eligibility shared by the inventory and weld-side geometry."""
import re
from collections import defaultdict

from app.domain.connections import SUPPORT_KEYS
from app.domain.geometry import point_key

NON_MATERIAL_FLAGS = {'1100000', '1200000'}
NO_MATERIAL_ATTRIBUTE = re.compile(r'\bneedbom\s*[:=]\s*(?:false|0)\b', re.I)
TAGGED_FITTING = re.compile(r'[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+', re.I)


def excluded_from_materials(part):
    return (part.kind in {'weld', 'support'} or part.tapping_point or part.skey.upper() in SUPPORT_KEYS
            or part.idf_flags in NON_MATERIAL_FLAGS
            or (part.kind == 'instrument' and part.idf_flags == '1000000')
            or any(NO_MATERIAL_ATTRIBUTE.search(value) for value in part.attributes.values()))


def billable_code(model, part):
    if excluded_from_materials(part):
        return ''
    # These IDF items are specified by tag in the EP3D takeoff. Their
    # material record can describe a generic catalogue model shared by many.
    code = ''.join(model.materials.get(part.material, {}).get('code', '').split())
    tag = part.attributes.get('-22', '').strip()
    if code and part.kind == 'misc' and part.skey.upper()[:2] in {'FA', 'FX'} and TAGGED_FITTING.fullmatch(tag):
        return tag
    return code


def bolt_quantity(flags):
    return (int(flags) or None) if flags.isascii() and flags.isdecimal() else None


def auxiliary_tube_ids(model):
    """Recognize the IDF out-and-back trace from a fitting to a support marker."""
    supports = {(part.reference, point_key(part.ports[0])) for part in model.components
                if part.kind == 'support' and part.reference and part.ports}
    if not supports:
        return set()
    fittings = {(point_key(point), part.skey.upper(), part.material)
                for part in model.components
                if part.kind not in {'pipe', 'weld', 'support', 'gasket', 'bolt'} and part.skey
                for point in part.ports}
    tubes = defaultdict(list)
    for part in model.components:
        if part.kind == 'pipe' and len(part.ports) == 2 and billable_code(model, part):
            tubes[tuple(point_key(point) for point in part.ports)].append(part)
    ignored = set()
    for (start, end), parts in tubes.items():
        if start == end or len(parts) != 1:
            continue
        part = parts[0]
        skey = part.skey.upper()
        if skey in {'', 'NONE'} or not part.reference.startswith('LSTU_'):
            continue
        if (part.reference[5:], start) not in supports or (end, skey, part.material) not in fittings:
            continue
        reverse = tubes.get((end, start), ())
        if len(reverse) == 1 and reverse[0].skey.upper() in {'', 'NONE'} and reverse[0].material != part.material:
            ignored.update((part.id, reverse[0].id))
    return ignored
