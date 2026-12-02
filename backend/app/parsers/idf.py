"""ASCII IDF reader with fixed-width switches and interleaved branch legs."""
from __future__ import annotations

from collections import Counter
import math
import re

from app.domain.geometry import point_key, stable_id
from app.domain.models import Component, InputError, Pipeline, Record
from app.parsers.text import decode_text,decode_pdms_text
from app.parsers.idf_fields import integer_fields,component_fields,validate_symbol_record

STARTS = {30: ('bend', {31}), 35: ('elbow', {36}), 40: ('olet', {41, 42}),
          45: ('tee', {46, 47}), 50: ('cross', {51, 52, 53}),
          70: ('elbow', {71, 72}), 90: ('instrument', {91, 92, 93}),
          95: ('misc', {96}), 136: ('misc', {137})}
KINDS = {55: 'reducer', 100: 'pipe', 101: 'pipe', 102: 'closure', 105: 'flange', 106: 'flange',
         107: 'flange', 110: 'gasket', 115: 'bolt', 120: 'weld', 125: 'cap',
         126: 'coupling', 127: 'union', 130: 'valve', 150: 'support'}
CONTINUATIONS = {code for _, codes in STARTS.values() for code in codes}
BRANCHED_LEGS = {40: (42, (41,)), 45: (47, (46,)), 50: (53, (51, 52)), 70: (72, (71,))}


def is_reference_weld(record: Record) -> bool:
    # PDMS can emit a 120 for the plotted adjoining end. Keep the raw record,
    # but do not pass it to the physical weld, numbering or stock algorithms.
    return record.code == 120 and record.flags == '1100000'


def read_switches(lines: list[str]) -> tuple[list[int], int]:
    if len(lines) < 10:
        raise InputError('IDF 头部不完整：需要 10 行、140 个选项字段。')
    options = []
    for number, line in enumerate(lines[:10], 1):
        # Native fields are eight columns wide, including adjacent full fields.
        try:
            values = integer_fields(line, 14, ((8,) * 14, (10,) * 14))
        except ValueError as error:
            raise InputError(f'IDF 第 {number} 行选项无效：需要 14 个整数。') from error
        options.extend(values)
    return options, 10


def logical_records(lines: list[str], start=10) -> list[Record]:
    records = []
    ended = False
    for number, raw in enumerate(lines[start:], start+1):
        if not raw.strip():
            continue
        match = re.match(r'^\s*(-?\d+)(?:[ \t](.*))?$', raw)
        if not match:
            if ended:
                break
            raise InputError(f'IDF 第 {number} 行无法识别。')
        if re.fullmatch(r'\s*-?\d+', raw[:5]):
            code, text = int(raw[:5]), raw[6:] if len(raw) > 5 else ''
        else:
            code, text = int(match[1]), match[2] or ''
        if code == -1:
            if not records or records[-1].code >= 0:
                raise InputError(f'IDF 第 {number} 行的续行没有对应文本记录。')
            records[-1].text += text
            continue
        if ended:
            break
        record = Record(code=code, line=number, text=text)
        if code == 3 and ',' not in text:
            # E3D emits text/layout settings as thirteen eight-column integers,
            # without the comma-separated fields used by component geometry.
            try:
                integer_fields(text, 13, ((8,) * 13, (10,) * 13))
            except ValueError as error:
                raise InputError(f'IDF 第 {number} 行版面记录 3 无效：需要 13 个整数。') from error
        elif code in {501, 502}:
            validate_symbol_record(code, text, number)
        elif code >= 0:
            if ',' not in text:
                raise InputError(f'IDF 第 {number} 行不是支持的 ASCII 元件记录。')
            try:
                values, skey, flags = component_fields(text)
                record.start = tuple(value/100 for value in values[:3])
                record.end = tuple(value/100 for value in values[3:6])
                record.bore, record.material = values[6:8]
                record.skey = skey
                record.flags = flags
            except (ValueError, IndexError) as error:
                raise InputError(f'IDF 第 {number} 行的坐标、口径或材料记录无效。') from error
            ended = code == 999
        records.append(record)
    if not ended:
        raise InputError('IDF 缺少 999 结束记录。')
    return records


def parse_idf(data: bytes) -> Pipeline:
    if not data or len(data) > 25*1024*1024:
        raise InputError('IDF 为空或超过 25 MB。')
    lines = decode_text(data).splitlines()
    options, offset = read_switches(lines)
    records = logical_records(lines, offset)
    names = [record.text.strip().lstrip('/') for record in records if record.code == -6]
    if len(names) != 1 or not names[0]:
        raise InputError('每个任务需要一条有效管线，请将多管线 IDF 分开导出。')
    origins = {tuple(value*1000 for value in component_fields(record.text)[0][:3])
               for record in records if record.code == 300}
    if len(origins) != 1:
        raise InputError('IDF 300 原点记录必须存在且唯一。')
    origin = next(iter(origins))
    exporter = next((record.text.strip() for record in records if record.code == -5), '')
    pipeline_spec = next((record.text.strip() for record in records if record.code == -11), '')
    bore_mode = int(str(abs(options[40]))[0]) if options[40] else 0
    bore_unit = 'inch-sixteenths' if bore_mode in (0, 1) else 'mm' if bore_mode in (2, 3) else 'unknown'
    if bore_unit == 'unknown':
        raise InputError('IDF 口径单位选项未适配，不能猜测口径。')
    materials = {}
    current_material = None
    locators = {}
    location = None
    groups = []
    pending = []
    context = None
    physical_context = None
    warnings = []
    boundary_groups = []
    for record in records:
        code = record.code
        if code == -20:
            current_material = len(materials)+1
            materials[current_material] = {'code': record.text.strip(), 'description': ''}
        elif code == -21 and current_material is not None:
            materials[current_material]['description'] = decode_pdms_text(record.text.strip())
        elif code == -39 and context is not None:
            if not context['reference']:
                context['reference'] = record.text.strip().lstrip('=')
        elif code == -26 and context is not None:
            context['spec'] = record.text.strip()
        elif code in {-22,-37} and context is not None:
            context.setdefault('attributes',{})[str(code)]=decode_pdms_text(record.text.strip())
        elif code == -30 and context is not None:
            boundary_groups.append((context, context['records'][-1].end, record.text.strip()))
        elif code == -31 and physical_context is not None and physical_context['kind'] in {'gasket','flange'}:
            # Equipment-tail markers follow the gasket's bolt/nut/washer rows.
            physical_context.setdefault('attributes',{})['equipment_connection']=record.text.strip()
        elif code == 149:
            location = record.start
        elif code == -73 and location is not None:
            match = re.match(r'##=([^\s]+)', record.text.strip())
            if match:
                locators[match[1]] = tuple(a+b for a, b in zip(location, origin))
        elif code in STARTS:
            kind, continuations = STARTS[code]
            context = {'records': [record], 'remaining': set(continuations), 'kind': kind, 'reference': ''}
            groups.append(context)
            pending.append(context)
            physical_context=context
        elif code in CONTINUATIONS:
            owner = next((group for group in reversed(pending) if code in group['remaining']), None)
            if owner is None:
                raise InputError(f'第 {record.line} 行延续记录 {code} 没有对应的起始管件。')
            owner['records'].append(record)
            owner['remaining'].remove(code)
            context = owner
            physical_context=owner
            if not owner['remaining']:
                pending.remove(owner)
        elif code in KINDS:
            context = {'records': [record], 'remaining': set(), 'kind': KINDS[code], 'reference': ''}
            groups.append(context)
            if context['kind'] not in {'bolt','support','weld'}:
                physical_context=context
        elif code not in {0, 3, 148, 149, 151, 152, 153, 160, 161, 200, 201, 300, 301, 501, 502, 999} and code >= 0:
            warnings.append(f'第 {record.line} 行元件记录 {code} 尚未参与焊口识别，原图仍按 PLT 保留。')
    components = []
    for group in groups:
        first = group['records'][0]
        if is_reference_weld(first):
            continue
        if group['kind'] == 'pipe' and first.flags == '1100000' and first.material == 999:
            # Keep the reference tube in the transfer records for native plotting.
            continue
        segments = [(tuple(a+b for a, b in zip(record.start, origin)),
                     tuple(a+b for a, b in zip(record.end, origin))) for record in group['records']]
        if group['kind'] in {'weld', 'support'}:
            ports = [segments[0][0]]
        elif group['kind'] == 'instrument' and len(segments) == 1 and segments[0][1] == origin:
            ports = [segments[0][0]]
        else:
            # A zero-length closing leg is a marker, not another physical edge.
            # Counting it twice hides a genuine end port of a multi-record part.
            edges=[segment for segment in segments if point_key(segment[0])!=point_key(segment[1])] or segments
            occurrences = Counter(point_key(point) for segment in edges for point in segment)
            ports = list(dict.fromkeys(point for segment in edges for point in segment
                                       if occurrences[point_key(point)] == 1))
            if not ports:
                ports = list(dict.fromkeys(point for segment in segments for point in segment))
            if group['kind'] == 'olet' and segments[0][0] == segments[0][1]:
                ports = list(dict.fromkeys([segments[0][0], *ports]))
        if group['remaining'] and group['kind'] not in {'instrument'}:
            warnings.append(f'第 {first.line} 行 {group["kind"]} 缺少延续记录 {sorted(group["remaining"])}，连接需复核。')
        detail = next((record for record in group['records'] if record.code == 41), first) if group['kind'] == 'olet' else first
        # Continuations can be interleaved with whole branch runs. Their codes,
        # rather than their arrival order, identify the source's port roles.
        run_ports, branch_ports, branch_ranges = [], [], []
        run_return_line = None
        if first.code in BRANCHED_LEGS and not group['remaining']:
            main_code, branch_codes = BRANCHED_LEGS[first.code]
            by_code = {record.code: segment for record, segment in zip(group['records'], segments)}
            leg_lines = {record.code: record.line for record in group['records']}
            run_ports = [segments[0][0], by_code[main_code][1]]
            run_return_line = leg_lines[main_code]
            branch_ports = [by_code[code][1] for code in branch_codes]
            branch_ranges = [(leg_lines[code], min((line for line in leg_lines.values() if line > leg_lines[code]), default=leg_lines[code]))
                             for code in branch_codes]
            if all(point_key(point) == point_key(segments[0][1]) for point in run_ports):
                ports = list(dict.fromkeys([segments[0][1], *ports]))
        components.append(Component(
            id=stable_id(names[0], first.line, first.code), code=first.code, kind=group['kind'],
            line=first.line, reference=group['reference'], skey=detail.skey or first.skey,
            material=detail.material or first.material, ports=ports, bore=detail.bore or first.bore, segments=segments,
            spec=group.get('spec', pipeline_spec), run_ports=run_ports, branch_ports=branch_ports, branch_ranges=branch_ranges,
            attributes=group.get('attributes',{}), idf_flags=first.flags, run_return_line=run_return_line,
            record_lines=tuple(record.line for record in group['records']),
            tapping_point=(first.code == 45 and not first.skey and not group['remaining']
                           and all(record.skey == 'TESI' for record in group['records'][1:])
                           and all(a == b == segments[0][0] for a, b in segments))))
    if not components:
        raise InputError('IDF 没有可识别的元件几何记录。')
    boundaries = []
    for group, point, name in boundary_groups:
        first = group['records'][0]
        boundary = {'component_id': stable_id(names[0], first.line, first.code),
                    'xyz_mm': [a+b for a, b in zip(point, origin)], 'other_pipeline': name}
        if is_reference_weld(first):
            boundary['reference_weld'] = True
        boundaries.append(boundary)
    return Pipeline(names[0], exporter, options, origin, bore_unit, components,
                    materials, locators, records, list(dict.fromkeys(warnings)), boundaries)
