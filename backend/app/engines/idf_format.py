"""Prepare PDMS 12.1 transfer records without changing model geometry."""
from itertools import groupby, pairwise
import math

from app.domain.geometry import segment_distance
from app.domain.material_takeoff import auxiliary_tube_ids
from app.domain.models import InputError
from app.parsers.idf import parse_idf
from app.parsers.idf_fields import LAYOUT_RECORD_CODES, TEXT_RECORD_WIDTH, integer_fields, component_fields

GEOMETRY_WIDTHS = (10, 10, 10, 12, 10, 10, 8, 10)
MATERIAL_CODE_WIDTH_WORD = 27


def material_code_column_width(options):
    width = options[MATERIAL_CODE_WIDTH_WORD] if len(options) > MATERIAL_CODE_WIDTH_WORD else 0
    return width if width > 0 else 8


def longest_material_code(materials):
    return max((len(row['code'].removeprefix('/')) for row in materials.values()), default=0)


def oversized_material_code_records(lines, records):
    """Find ASCII code records with data outside the native text field."""
    for record, following in pairwise(records):
        if record.code != -20 or not record.text.isascii():
            continue
        physical = slice(record.line - 1, following.line - 1)
        if any(len(row[6:]) > TEXT_RECORD_WIDTH for row in lines[physical]):
            yield record, physical


def integer_columns(values, widths):
    if any(len(str(value)) > width for value, width in zip(values, widths)):
        raise InputError('IDF 数值超出当前 PDMS 引擎的字段范围，不能截断坐标或选项。')
    return ''.join(f'{value:{width}d}' for value, width in zip(values, widths))


def format_geometry_values(code, values, tail):
    return f'{code:5d} ' + integer_columns(values, GEOMETRY_WIDTHS) + tail


def normalize_transfer_fields(data, model):
    lines = data.removeprefix(b'\xef\xbb\xbf').splitlines()
    lines[:10] = [integer_columns(model.options[i:i+14], (8,) * 14).encode('ascii')
                  for i in range(0, 140, 14)]
    for record in model.records:
        if record.start is not None:
            values, _, _ = component_fields(record.text)
            text = format_geometry_values(record.code, values, ',' + record.text.split(',', 1)[1])
        elif record.code in LAYOUT_RECORD_CODES or record.code == 502:
            values = integer_fields(record.text, 13, ((8,) * 13, (10,) * 13))
            text = f'{record.code:5d} ' + integer_columns(values, (8,) * 13)
        elif record.code == 501:
            parts = record.text.split(',')
            if parts[2].strip().upper() == 'NONE':
                parts[2] = parts[2].replace(parts[2].strip(), 'NONE')
            text = f'{record.code:5d} ' + ','.join(parts)
        else:
            continue
        lines[record.line-1] = text.encode('ascii')
    return b'\r\n'.join(lines) + b'\r\n'


def arrange_pipe_start_supports(lines, model):
    """Keep a leading support block adjacent to its tube in the working IDF."""
    if model.components[0].kind != 'support':
        return lines
    tube = next((part for part in model.components if part.kind != 'support'), None)
    if tube is None or tube.kind != 'pipe' or len(tube.ports) != 2:
        return lines
    start, end = tube.ports
    supports = [part for part in model.components if part.line < tube.line]
    if any(support.ports[0] != start for support in supports):
        return lines

    # ISODRAFT cannot position the start support when a flow arrow separates it
    # from the tube. Move only flow arrows confirmed to belong to that tube.
    tube_start = tube.line - 1
    arrow_start = tube_start
    for record in reversed(model.records):
        if record.line >= tube.line:
            continue
        if record.line <= supports[-1].line or record.code != 149 or record.skey != 'FLOW':
            break
        point = tuple(value+origin for value, origin in zip(record.start, model.origin_mm))
        distance, fraction = segment_distance(point, start, end)
        if distance >= .15 or not 0 < fraction < 1:
            break
        arrow_start = record.line - 1
    if arrow_start == tube_start:
        return lines
    support_start = supports[0].line - 1
    return lines[:support_start] + lines[arrow_start:tube_start] + lines[support_start:arrow_start] + lines[tube_start:]


def order_wall_branches(lines, model, *, source_lines=None):
    """Reorder attached wall branches on a proven single straight stock tube."""
    def tube(part):
        return part.code == 100 and part.skey == 'NONE' and len(part.ports) == 2

    def allowed(part):
        return tube(part) or part.code in {40, 120}

    ordered = sorted(model.components, key=lambda part: part.line)
    following = {a.line: b.line-1 for a, b in pairwise(ordered)}
    records = {record.line: record for record in model.records}
    updated = lines.copy()
    count = 0
    for valid, group in groupby(ordered, allowed):
        if not valid:
            continue
        parts = list(group)
        indices = [index for index, part in enumerate(parts) if tube(part)]
        if len(indices) < 3 or not any(part.code == 40 for part in parts):
            continue
        pipes = [parts[index] for index in indices]
        start, end = pipes[0].ports[0], pipes[-1].ports[1]
        if math.dist(start, end) < .1 or pipes[-1].line not in following:
            continue
        if any(a.ports[1] != b.ports[0] for a, b in pairwise(pipes)):
            continue
        stock = {(part.bore, part.material, part.spec, lines[part.line-1].split(b',', 1)[1]) for part in pipes}
        points = [segment_distance(part.ports[1], start, end) for part in pipes]
        stations = [station for _, station in points]
        if len(stock) != 1 or any(gap > .01 for gap, _ in points) or len(set(stations)) != len(stations):
            continue
        if stations == sorted(stations) or min(stations) <= 0:
            continue
        attachments = [parts[a+1:b] for a, b in pairwise(indices)] + [[]]
        if any(not part.segments or part.segments[0][1] != pipe.ports[1]
               for pipe, attached in zip(pipes, attachments) for part in attached):
            continue
        first, last = pipes[0].line-1, following[pipes[-1].line]
        if any(record.code not in {0, 40, 41, 42, 100, 120, 149} for record in model.records
               if first < record.line <= last and record.code >= 0):
            continue
        arrows = []
        for record in model.records:
            if not first < record.line <= last or record.code != 149 or record.skey != 'FLOW':
                continue
            point = tuple(value+origin for value, origin in zip(record.start, model.origin_mm))
            gap, station = segment_distance(point, start, end)
            if gap <= .01:
                arrows.append((station, record.line-1))
        flow_lines = {line for _, line in arrows}
        blocks = []
        positions = []
        previous = 0.
        previous_end = component_fields(records[pipes[0].line].text)[0][:3]
        for station, pipe, attached in sorted(zip(stations, pipes, attachments), key=lambda item: item[0]):
            values, _, _ = component_fields(records[pipe.line].text)
            values[:3] = previous_end
            previous_end = values[3:6]
            tail = ','+records[pipe.line].text.split(',', 1)[1]
            before_pipe = [index for distance, index in arrows if previous <= distance < station]
            blocks.extend(lines[index] for index in before_pipe)
            blocks.append(format_geometry_values(pipe.code, values, tail).encode('ascii'))
            stop = following[(attached or [pipe])[-1].line]
            trailing = [index for index in range(pipe.line, stop) if index not in flow_lines]
            blocks.extend(lines[index] for index in trailing)
            if source_lines is not None:
                positions.extend([*before_pipe, pipe.line-1, *trailing])
            previous = station
        if len(blocks) == last-first:
            updated[first:last] = blocks
            if source_lines is not None:
                source_lines[first:last] = positions
            count += 1
    return updated, count


def place_auxiliary_supports(lines, model):
    """Move a proven support detour onto its unique actual pipe interval."""
    auxiliary = auxiliary_tube_ids(model)
    if not auxiliary:
        return lines, 0
    ordered = sorted(model.components, key=lambda part: part.line)
    following = {a.line: b.line-1 for a, b in pairwise(ordered)}
    records = {record.line: record for record in model.records}
    edits = {}
    relocated = 0
    for a, support, b in zip(ordered, ordered[1:], ordered[2:]):
        if a.id not in auxiliary or b.id not in auxiliary or support.kind != 'support' or b.line not in following:
            continue
        point, = support.ports
        if a.ports[1] != point or b.ports != list(reversed(a.ports)):
            continue
        owners = [part for part in ordered if part.code == 100 and part.skey == 'NONE' and part.id not in auxiliary
                  and part.bore == support.bore and len(part.ports) == 2
                  for gap, t in [segment_distance(point, *part.ports)] if gap <= .01 and 0 < t < 1]
        if len(owners) != 1 or owners[0].line not in following:
            continue
        pipe, = owners
        first, last = a.line-1, following[b.line]
        pipe_range = (pipe.line-1, following[pipe.line])
        if any(not (end <= first or start >= last) or not (end <= pipe_range[0] or start >= pipe_range[1])
               for start, end in edits):
            continue
        if any(record.line not in {a.line, support.line, b.line}
               and not (support.line < record.line < b.line and record.code == 149
                        and tuple(value+origin for value, origin in zip(record.start, model.origin_mm)) == point)
               for record in model.records if first < record.line <= last and record.code >= 0):
            continue
        pipe_record = records[pipe.line]
        stock, _, _ = component_fields(pipe_record.text)
        coords = component_fields(records[support.line].text)[0][:3]
        tail = ','+pipe_record.text.split(',', 1)[1]
        before = format_geometry_values(100, [*stock[:3], *coords, *stock[6:]], tail).encode('ascii')
        after = format_geometry_values(100, [*coords, *stock[3:]], tail).encode('ascii')
        edits[first,last] = []
        edits[pipe_range] = [before, *lines[support.line-1:b.line-1], after, *lines[pipe.line:pipe_range[1]]]
        relocated += 1
    updated = lines.copy()
    for (first, last), replacement in sorted(edits.items(), reverse=True):
        updated[first:last] = replacement
    return updated, relocated


def normalize_working_geometry(data):
    model = parse_idf(data)
    lines = data.removeprefix(b'\xef\xbb\xbf').splitlines()
    lines, supports = place_auxiliary_supports(lines, model)
    if supports:
        data = b'\r\n'.join(lines)+b'\r\n'
        model = parse_idf(data)
    lines, branches = order_wall_branches(lines, model)
    if branches:
        data = b'\r\n'.join(lines)+b'\r\n'
    return data, {'ordered_wall_branch_runs':branches, 'relocated_auxiliary_supports':supports}
