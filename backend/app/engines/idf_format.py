"""Prepare PDMS 12.1 transfer records without changing model geometry."""
from app.domain.geometry import segment_distance
from app.domain.models import InputError
from app.parsers.idf_fields import integer_fields, component_fields

GEOMETRY_WIDTHS = (10, 10, 10, 12, 10, 10, 8, 10)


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
        elif record.code in {3, 502}:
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
