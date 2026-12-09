"""Find disconnected piping in a single transfer and preserve its source records."""
from collections import defaultdict
from dataclasses import dataclass
from itertools import product
import math

from app.domain.branches import is_wall_branch
from app.domain.connections import EXPLICIT_PORT_TOLERANCE_MM, SUPPORT_KEYS
from app.domain.geometry import segment_distance
from app.domain.location_state import model_rows
from app.domain.material_takeoff import auxiliary_tube_ids
from app.domain.models import InputError
from app.parsers.idf import parse_idf
from app.parsers.idf_fields import LAYOUT_RECORD_CODES
from app.services.fabrication_details import fastener_owners
from app.services.fabrication_idf import COMPONENT_CODES, END_RECORDS, raw_records


PORT_TOLERANCE = .15
NEIGHBOUR_CELLS = tuple(product((-1, 0, 1), repeat=3))
ANCILLARY_CODES = {0, *LAYOUT_RECORD_CODES, 148, 149, 151, 152, 153, 160, 161, 200, 201, 300, 301, 501, 502, 999}


def section_owners(sections):
    return {key: index for index, group in enumerate(sections) for key in group}


def collect_neighbours(parts):
    ports = defaultdict(list)
    neighbours = defaultdict(set)
    pipes = [part for part in parts if part.kind == 'pipe' and len(part.ports) == 2]

    def join(a, b):
        neighbours[a].add(b)
        neighbours[b].add(a)

    for part in parts:
        for point in part.ports:
            cell = tuple(math.floor(value / PORT_TOLERANCE) for value in point)
            for offset in NEIGHBOUR_CELLS:
                bucket = tuple(value + shift for value, shift in zip(cell, offset))
                for other, other_point in ports.get(bucket, ()):
                    if other != part.id and math.dist(point, other_point) < PORT_TOLERANCE:
                        join(part.id, other)
            ports[cell].append((part.id, point))
        if is_wall_branch(part) and part.segments:
            root = part.segments[0][1]
            for pipe in pipes:
                if segment_distance(root, *pipe.ports)[0] < PORT_TOLERANCE:
                    join(part.id, pipe.id)
    return neighbours


def groups_at(point, parts, owners, *, on_tube=False, tolerance=PORT_TOLERANCE):
    return {owners[part.id] for part in parts if part.id in owners and (
        any(math.dist(point, end) < tolerance for end in part.ports)
        or (on_tube and part.kind == 'pipe' and len(part.ports) == 2
            and segment_distance(point, *part.ports)[0] < tolerance))}


def find_sections(model):
    """A separate drawing requires a separate physical network, including all fittings."""
    auxiliary = auxiliary_tube_ids(model)
    parts = [part for part in model.components if part.ports and part.kind not in {'bolt', 'support', 'weld'}
             and part.skey.upper() not in SUPPORT_KEYS and not part.tapping_point and part.id not in auxiliary]
    neighbours = collect_neighbours(parts)
    owners = {}
    section_count = 0
    for part in parts:
        if part.id in owners:
            continue
        pending = [part.id]
        owners[part.id] = section_count
        while pending:
            for child in neighbours[pending.pop()]:
                if child not in owners:
                    owners[child] = section_count
                    pending.append(child)
        section_count += 1
    if section_count < 2:
        return []

    # Geometry the parser cannot interpret might provide the missing connection.
    unknown = next((record for record in model.records if record.code >= 0
                    and record.code not in COMPONENT_CODES | ANCILLARY_CODES), None)
    if unknown or any('缺少延续记录' in warning for warning in model.warnings):
        detail = f'第 {unknown.line} 行记录 {unknown.code}' if unknown else '未完整定义的管件'
        raise InputError(f'IDF 存在疑似断开的管段，{detail} 的连接不能确认，无法自动拆分。')

    bolts = fastener_owners(model, {key: key for key in owners})
    # A temporary tube associated with a support can extend away from the run.
    # Assign it to its host first so the support can then follow that same run.
    attachments = [part for part in model.components if part.id not in owners]
    attachments.sort(key=lambda part: part.id not in auxiliary)
    for part in attachments:
        candidates = {owners[bolts[part.id]]} if bolts.get(part.id) in owners else set()
        if not candidates and part.kind != 'bolt':
            candidates = set().union(*(groups_at(point, model.components, owners, on_tube=True)
                                       for point in part.ports))
        if not candidates and part.kind == 'weld':
            candidates = groups_at(part.ports[0], parts, owners, tolerance=EXPLICIT_PORT_TOLERANCE_MM)
        if len(candidates) != 1:
            raise InputError(f'IDF 第 {part.line} 行的附属元件无法唯一归入连通段，无法自动拆分。')
        owners[part.id], = candidates

    sections = [[] for _ in range(section_count)]
    for part in model.components:
        sections[owners[part.id]].append(part.id)
    return sections


@dataclass(frozen=True)
class SectionTransfer:
    data: bytes
    part_ids: dict[str, str]  # IDs from the source, mapped to IDs in this transfer.


def split_transfers(data, model, sections):
    """Copy full component records and their continuations into standalone IDFs."""
    lines = data.removeprefix(b'\xef\xbb\xbf').splitlines()
    owners = section_owners(sections)
    part_by_line = {line: part for part in model.components for line in part.record_lines}
    output = [[] for _ in sections]
    source_parts = [{} for _ in sections]
    first = next(record for record in model.records if record.code in COMPONENT_CODES)
    context = owners[model.components[0].id]
    if first.line not in part_by_line:
        point = tuple(a + b for a, b in zip(first.start, model.origin_mm))
        candidates = groups_at(point, model.components, owners)
        if len(candidates) == 1:
            context, = candidates
    first_owner = context
    headers, trailer = [], []
    header_size, start_size = 10, 0
    catalogue = False

    for record in model.records:
        raw = raw_records(lines, record.line)
        if record.line < first.line:
            is_start = record.code in END_RECORDS
            headers.append((is_start, raw))
            if is_start:
                start_size += len(raw)
            else:
                header_size += len(raw)
            continue
        catalogue = catalogue or record.code in {-20, 999}
        if catalogue:
            trailer.extend(raw)
            continue
        part = part_by_line.get(record.line)
        if part:
            context = owners[part.id]
            if record.line == part.line:
                prefix = header_size + (start_size if context == first_owner else 0)
                source_parts[context][prefix + len(output[context]) + 1] = part.id
        elif record.code in COMPONENT_CODES:
            # Reference tubes and reference welds are plotted but excluded
            # from the parsed component list. Keep them with their local end.
            candidates = set()
            for end in (record.start, record.end):
                point = tuple(a + b for a, b in zip(end, model.origin_mm))
                candidates.update(groups_at(point, model.components, owners))
            if context not in candidates and len(candidates) == 1:
                context, = candidates
            if candidates and context not in candidates:
                raise InputError(f'IDF 第 {record.line} 行的参照元件无法归入连通段，无法自动拆分。')
        output[context].extend(raw)

    for index, rows in enumerate(output):
        header = [row for is_start, raw in headers if not is_start or index == first_owner for row in raw]
        transfer = b'\r\n'.join([*lines[:10], *header, *rows, *trailer]) + b'\r\n'
        mapping = {source_parts[index].get(part.line): part.id for part in parse_idf(transfer).components}
        if set(mapping) != set(sections[index]):
            raise InputError(f'连通段 {index + 1} 的临时 IDF 元件未完整保留。')
        yield SectionTransfer(transfer, mapping)


def row_sections(rows, model, sections):
    """Assign an original weld row using component identity before a point fallback."""
    owners = section_owners(sections)
    assigned = [[] for _ in sections]
    for row in model_rows(rows):
        ids = set(row.get('stock_component_ids', ())) | set(row['component_ids'])
        candidates = {owners[key] for key in ids if key in owners}
        if not candidates:
            candidates = groups_at(row['xyz_mm'], model.components, owners, on_tube=True)
        if len(candidates) != 1:
            raise InputError(f'焊口 {row.get("number") or "待编号"}（IDF 第 {row["source_line"]} 行）'
                             '无法唯一归入连通段，未生成图纸。')
        index, = candidates
        assigned[index].append(row)
    return assigned


def transfer_welds(rows, mapping):
    """Keep the original weld ID and label while translating component IDs."""
    for row in rows:
        translated = dict(row, component_ids=[mapping[key] for key in row['component_ids'] if key in mapping])
        if 'stock_component_ids' in row:
            translated['stock_component_ids'] = [mapping[key] for key in row['stock_component_ids'] if key in mapping]
        yield translated
