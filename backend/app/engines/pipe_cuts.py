"""Write physical stock breaks without changing uploaded source files."""
from collections import defaultdict
from copy import deepcopy
import hashlib
import json
import math

from app.domain.geometry import segment_distance
from app.domain.models import InputError
from app.engines.e3d import locator_records, text_records
from app.engines.idf_format import format_geometry_values
from app.parsers.idf import CONTINUATIONS, parse_idf

CUT_PROTOCOL = 'physical-pipe-cuts-v2'


def pipe_cut_rows(welds):
    return [row for row in welds if row.get('xyz_mm') is not None and row['kind']=='bw' and row['source']!='explicit' and
            (row['source'] in {'split','imported'} or row.get('stock_ends_mm'))]


def cut_signature(welds):
    values = sorted((row['weld_id'], row['xyz_mm']) for row in pipe_cut_rows(welds))
    return hashlib.sha256(json.dumps([CUT_PROTOCOL, values], sort_keys=True).encode()).hexdigest()


def native_cuts_match(job):
    audit = job.get('engine_audit', {})
    if not audit.get('cut_signature'):
        return not pipe_cut_rows(job['welds'])
    return audit['cut_signature'] == cut_signature(job['welds'])


def geometry_row(code, a, b, bore, material, origin, tail):
    values = [*[round((value-base)*100) for value, base in zip(a, origin)],
              *[round((value-base)*100) for value, base in zip(b, origin)], round(bore), material]
    return format_geometry_values(code, values, tail).encode('ascii')


def embed_pipe_cuts(data, model, welds):
    """Return rewritten input, its model, translated locator rows and provenance."""
    cuts = pipe_cut_rows(welds)
    if not cuts:
        return data, model, welds, {'embedded_cuts': [], 'cut_signature': cut_signature(welds)}
    at_line = defaultdict(list)
    pipes = {part.id: part for part in model.components if part.kind == 'pipe' and len(part.ports) == 2}
    for cut in cuts:
        candidates = []
        for key in cut.get('stock_component_ids', cut['component_ids']):
            if key in pipes:
                gap, fraction = segment_distance(cut['xyz_mm'], *pipes[key].ports)
                if gap <= .15:
                    # Match at the IDF's .01 mm precision before choosing a
                    # record. Floating-point drift must not turn a boundary
                    # cut into an interior cut and create a zero-length tube.
                    if math.dist(cut['xyz_mm'],pipes[key].ports[0])<.005:fraction=0.
                    elif math.dist(cut['xyz_mm'],pipes[key].ports[1])<.005:fraction=1.
                    candidates.append((fraction in {0., 1.}, pipes[key].line, pipes[key], fraction))
        if not candidates:
            raise InputError(f'分段焊口 {cut["number"]} 无法匹配原始直管，未生成出图 IDF。')
        _, _, pipe, fraction = min(candidates, key=lambda item: (item[0], item[3] != 0, item[1]))
        at_line[pipe.line].append((fraction, cut))
    original = data.removeprefix(b'\xef\xbb\xbf').splitlines()
    source_parts = {part.line: part for part in model.components}
    specs, context = {}, None
    for record in model.records:
        if record.line in source_parts:
            context = record.line
        elif record.code in CONTINUATIONS:
            context = None
        if record.code == -26 and context in at_line:
            stop = record.line
            while stop < len(original) and original[stop][:5].strip() == b'-1':
                stop += 1
            specs[context] = original[record.line-1:stop]
    rows, origins, cut_lines, skipped = [], {}, {}, set()
    embedded = []

    def append_geometry(line, original_id):
        origins[len(rows)+1] = original_id
        rows.append(line)

    for number, line in enumerate(original, 1):
        if number in skipped:
            continue
        part = source_parts.get(number)
        if number not in at_line:
            if part:
                origins[len(rows)+1] = part.id
            rows.append(line)
            continue
        part = pipes[part.id]
        start, end = part.ports
        tail = ','+line.decode('ascii').split(',', 1)[1]
        ordered = sorted(at_line[number], key=lambda item: item[0])
        for index, (fraction, cut) in enumerate(ordered):
            point = tuple(part.ports[0] if fraction==0 else part.ports[1] if fraction==1 else cut['xyz_mm'])
            # A cut coincident with an existing tube-record boundary needs a
            # weld entity, not a zero-length artificial tube.
            if fraction > 0 and start != point:
                append_geometry(geometry_row(part.code, start, point, part.bore, part.material, model.origin_mm, tail), part.id)
                if index == len(ordered)-1 and point == end:
                    stop = number
                    while stop < len(original):
                        code = original[stop][:5].strip()
                        if (not code.startswith(b'-') and code != b'149') or code in {b'-20',b'-21',b'-5',b'-6',b'-11'}:
                            break
                        rows.append(original[stop]);skipped.add(stop+1);stop += 1
                else:
                    rows.extend(value.encode('ascii') for value in text_records(-39, f'CUT_TUBE_{part.id}_{index}'))
                    rows.extend(specs.get(number, []))
            cut_lines[cut['weld_id']] = len(rows)+1
            append_geometry(geometry_row(120, point, point, part.bore, 0, model.origin_mm,
                                          ',      ,       0 ,BW  ,      0     1'), part.id)
            reference = 'WELD_'+cut['weld_id']
            rows.extend(value.encode('ascii') for value in text_records(-39, reference))
            rows.extend(value.encode('ascii') for value in locator_records(reference, point, model.origin_mm, 'weld point'))
            embedded.append({'weld_id':cut['weld_id'], 'xyz_mm':list(point), 'reference':reference})
            start = point
        if start != end:
            append_geometry(geometry_row(part.code, start, end, part.bore, part.material, model.origin_mm, tail), part.id)
        elif rows and not any(value == 1. for value, _ in ordered):
            raise InputError('分段记录产生零长度尾管，未提交给引擎。')
    working = b'\r\n'.join(rows)+b'\r\n'
    transformed = parse_idf(working)
    by_source = defaultdict(list)
    reverse = {}
    for part in transformed.components:
        if part.line in origins:
            old_id = origins[part.line]
            by_source[old_id].append(part)
            reverse[part.id] = old_id
    translated = deepcopy(welds)
    cuts_by_line = {part.line:part for part in transformed.components if part.kind == 'weld'}
    for row in translated:
        related = [part for key in row['component_ids'] for part in by_source[key]]
        row['component_ids'] = sorted({part.id for part in related if
            (part.kind != 'pipe' or (len(part.ports)==2 and segment_distance(row['xyz_mm'], *part.ports)[0] <= .15)
             or (len(part.ports)==1 and math.dist(row['xyz_mm'],part.ports[0]) <= .15)) and
            (part.kind != 'weld' or math.dist(part.ports[0],row['xyz_mm']) <= .15)})
        if row['weld_id'] in cut_lines:
            explicit = cuts_by_line[cut_lines[row['weld_id']]]
            row['component_ids'] = [explicit.id]
    return working, transformed, translated, {'embedded_cuts':embedded, 'cut_signature':cut_signature(welds),
                                              'cut_protocol':CUT_PROTOCOL, '_component_origins':reverse}


def restore_original_ids(audit, cut_audit):
    mapping = cut_audit.pop('_component_origins', {})
    audit['references'] = {mapping.get(key, key): value for key, value in audit.get('references', {}).items()}
    for entry in audit.get('weld_locator_owners', {}).values():
        entry['native_component_id'] = entry['component_id']
        entry['component_id'] = mapping.get(entry['component_id'], entry['component_id'])
    audit.update(cut_audit)
