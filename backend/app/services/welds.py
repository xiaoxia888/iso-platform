from __future__ import annotations

from collections import Counter, defaultdict
from itertools import combinations
import math
import re

from app.domain.geometry import interpolate, point_key, segment_distance, stable_id
from app.domain.location_state import model_rows
from app.domain.models import InputError, Pipeline
from app.domain.rules import WeldRules, display_number
from app.domain.branches import is_wall_branch, WALL_KINDS
from app.domain.connections import (ConnectionResolver, END_KIND, EXPLICIT_PORT_TOLERANCE_MM, SUPPORT_KEYS,
                                    facing_ports, free_port, reference_connection)
from app.services.numbering import renumber_welds
from app.services.numbering_order import START_REVIEW, main_first_order
from app.services.classification import PendingClassifier, WeldClassifier
from app.services.weld_identity import previous_weld
from app.services.stock_clearance import (clearance_points, counted_tube, length_by_dn, minimum_remainder_mm,
                                         requires_stock_cut, stock_clearance_cuts)

EXCLUDED = {'gasket', 'bolt', 'support', 'weld'}


def material_group(component, model: Pipeline, rules: WeldRules, resolver=None):
    material = model.materials.get(component.material, {})
    if resolver is not None:
        result = resolver.resolve(material.get('description',''), material.get('code',''), material.get('native_ref',''))
        return result.get('group') if result['status'] == 'matched' else None
    code = material.get('code', '')
    if code in rules.material_groups:
        return rules.material_groups[code]
    text = (code+' '+material.get('description', '')).upper()
    if re.search(r'API\s*5L\b', text):
        return 'CS'
    if re.search(r'(?<![A-Z0-9])(?:SS|SUS\d*|304L?|316L?|321|347|2205|2507|825|904L)(?![A-Z0-9])', text):
        return 'SS'
    if re.search(r'(?<![A-Z0-9])(?:CS|A106|A53|A333|Q235\w*|20#|20G|16MN|15CRMO\w*)(?![A-Z0-9])', text):
        return 'CS'
    return None


def is_weldable(component):
    if component.kind in EXCLUDED or component.skey.upper() in SUPPORT_KEYS:
        return False
    if component.kind == 'flange':
        return component.skey not in {'FLBL', 'FLSE', 'FLRG'}
    return True


def unattached_explicit_welds(model):
    """Find source weld records with no physical owner under the normal tolerance."""
    markers = [part for part in model.components if part.kind == 'weld' and part.ports
               and part.idf_flags not in {'1100000', '1200000'} and part.skey.upper() in END_KIND]
    if not markers:
        return []
    ports = [point for part in model.components if is_weldable(part) for point in part.ports]
    return [marker for marker in markers if not any(math.dist(marker.ports[0], point) < .15 for point in ports)]


def has_explicit_weld_at(model, point):
    return any(part.kind == 'weld' and any(math.dist(port, point) < .15 for port in part.ports)
               for part in model.components)


def local_explicit_owners(model, resolver, previous):
    cross_line = {boundary['component_id'] for boundary in model.boundaries}
    markers = unattached_explicit_welds(model)
    if not markers:
        return {}
    edited = {point_key(row['xyz_mm'], 1) for row in previous
              if row.get('source') != 'explicit' and (row.get('number_source') in {'manual', 'imported'}
                  or row.get('classification_source') in {'manual', 'external'} or row.get('location_status') == 'manual')}
    ports = [(part, point) for part in model.components if is_weldable(part) for point in part.ports]
    matches = {}
    for marker in markers:
        kind = END_KIND[marker.skey.upper()]
        candidates = []
        for part, point in ports:
            if math.dist(marker.ports[0], point) > EXPLICIT_PORT_TOLERANCE_MM or point_key(point, 1) in edited:
                continue
            port = resolver.port(part, point)
            if (resolver.matches_explicit_port(part, point, port, marker, model.bore_unit)
                    and not has_explicit_weld_at(model, point)):
                candidates.append((part, tuple(point), dict(port, xyz_mm=list(point))))
        if marker.id in cross_line:
            if len(candidates) == 1:
                part, point, _ = candidates[0]
                if free_port(model, part, point):
                    matches[marker.id] = tuple(candidates)
            continue
        pairs = []
        for (first, a, first_port), (second, b, second_port) in combinations(candidates, 2):
            if (first.id == second.id or math.dist(a, b) > EXPLICIT_PORT_TOLERANCE_MM
                    or not facing_ports(first, a, second, b)
                    or kind not in {END_KIND.get(first_port['end_type']), END_KIND.get(second_port['end_type'])}):
                continue
            if any(other.id not in {first.id, second.id} and (math.dist(point, a) < .15 or math.dist(point, b) < .15)
                   for other, point in ports):
                continue
            pairs.append(((first, a, first_port), (second, b, second_port)))
        if len(pairs) == 1:
            matches[marker.id] = pairs[0]
    claims = Counter((part.id, point) for owners in matches.values() for part, point, _ in owners)
    return {key: pair for key, pair in matches.items() if all(claims[part.id, point] == 1 for part, point, _ in pair)}


def continuous_stock(a, side_a, b, side_b):
    if (a.material, a.bore, a.spec) != (b.material, b.bore, b.spec):
        return False
    va = tuple(y-x for x, y in zip(a.ports[side_a], a.ports[1-side_a]))
    vb = tuple(y-x for x, y in zip(b.ports[side_b], b.ports[1-side_b]))
    lengths = math.hypot(*va)*math.hypot(*vb)
    return bool(lengths and sum(x*y for x, y in zip(va, vb))/lengths <= -.99999)


def sheet_tube_joins(model):
    """Find implicit straight tubes divided by an IDF drawing-sheet break."""
    tubes = {part.line: part for part in model.components if part.code == 100 and len(part.ports) == 2}
    previous, page_break = None, False
    joins = set()
    for record in model.records:
        if record.code == -38:
            page_break = record.text.strip() == '++++'
        elif record.code >= 0 and record.code != 149:
            current = tubes.get(record.line)
            if (page_break and previous and current and point_key(previous.ports[1], 1) == point_key(current.ports[0], 1)
                    and continuous_stock(previous, 1, current, 0)):
                joins.add(frozenset((previous.id, current.id)))
            previous, page_break = current, False
    return joins


def stock_runs(model):
    """Join continuous stock across attachment records and tube continuations."""
    pipes = [component for component in model.components if counted_tube(component)]
    page_joins = sheet_tube_joins(model)
    supports = {point_key(point, 1) for component in model.components if component.kind == 'support' for point in component.ports}
    wall_roots = {point_key(component.segments[0][1], 1) for component in model.components
                  if is_wall_branch(component) and component.segments}
    explicit = {point_key(point, 1) for component in model.components if component.kind == 'weld' for point in component.ports}
    at = defaultdict(list)
    for index, pipe in enumerate(pipes):
        for side, point in enumerate(pipe.ports):
            at[point_key(point, 1)].append((index, side))
    adjacency = defaultdict(set)
    for point, endpoints in at.items():
        if len(endpoints) != 2 or point in explicit:
            continue
        (left, side_a), (right, side_b) = endpoints
        a, b = pipes[left], pipes[right]
        if (point not in supports and point not in wall_roots and a.reference != b.reference
                and frozenset((a.id, b.id)) not in page_joins):
            continue
        if not continuous_stock(a, side_a, b, side_b):
            continue
        adjacency[left].add(right)
        adjacency[right].add(left)
    visited, runs = set(), []
    for index in range(len(pipes)):
        if index in visited:
            continue
        pending, run = [index], []
        while pending:
            current = pending.pop()
            if current in visited:
                continue
            visited.add(current)
            run.append(pipes[current])
            pending.extend(adjacency[current]-visited)
        runs.append(sorted(run, key=lambda component: component.line))
    return runs


def stock_cut_candidates(model, rules):
    """Find continuous stock that can require a cut under the active rules."""
    by_dn = rules.stock_by_dn
    lengths = (by_dn.small_length_m, by_dn.large_length_m) if by_dn else (rules.cs_length_m, rules.ss_length_m)
    shortest_stock_mm = min(lengths) * 1000
    minimum_mm = minimum_remainder_mm(rules)
    for run in stock_runs(model):
        origin, tip = run[0].ports
        magnitude = math.dist(origin, tip)
        if magnitude < 1e-8:
            continue
        direction = tuple((y-x)/magnitude for x, y in zip(origin, tip))
        positions = [sum((value-start)*axis for value, start, axis in zip(port, origin, direction))
                     for part in run for port in part.ports]
        low, high = min(positions), max(positions)
        if not requires_stock_cut(high-low, shortest_stock_mm, minimum_mm):
            continue
        a = tuple(value+axis*low for value, axis in zip(origin, direction))
        b = tuple(value+axis*high for value, axis in zip(origin, direction))
        yield run, a, b


def topology_order(model: Pipeline, welds: list[dict], *, start_weld_id=None, follow_ports=False) -> list[dict]:
    """Visit source-directed runs and their branch legs, including inserted cuts."""
    graph = defaultdict(list)
    at = defaultdict(list)
    for weld in welds:
        at[point_key(weld.get('topology_port_mm', weld['xyz_mm']), 1)].append(weld)
    for component in model.components:
        if component.kind in EXCLUDED or not component.ports:
            continue
        if component.kind == 'pipe' and len(component.ports) == 2:
            a, b = component.ports
            controls = {0.0: a, 1.0: b}
            for weld in welds:
                gap, fraction = segment_distance(weld['xyz_mm'], a, b)
                if gap <= 0.15 and 0 < fraction < 1:
                    controls[fraction] = tuple(weld['xyz_mm'])
            points = [controls[key] for key in sorted(controls)]
            pairs = list(zip(points, points[1:]))
        elif follow_ports and component.run_ports and component.branch_ports and component.segments:
            center = component.segments[0][1]
            pairs = [(component.run_ports[0], center),
                     *((center, port) for port in [*component.run_ports[1:], *component.branch_ports])]
        elif len(component.ports) > 2:
            center = component.segments[0][1]
            pairs = [(port, center) for port in component.ports]
        else:
            pairs = list(zip(component.ports, component.ports[1:]))
        for leg, (a, b) in enumerate(pairs):
            ka, kb = point_key(a, 1), point_key(b, 1)
            if ka == kb:
                continue
            edge = component.id, leg
            graph[ka].append((False, component.line, leg, kb, edge))
            graph[kb].append((follow_ports, component.line, leg, ka, edge))
    starts = sorted(graph, key=lambda key: (len(graph[key]) != 1, min(edge[:2] for edge in graph[key]), key))
    if start_weld_id:
        picked = next((point for point, rows in at.items() if any(row['weld_id'] == start_weld_id for row in rows)), None)
        if picked is not None:
            starts.insert(0, picked)
    ordered, seen_welds, seen_edges = [], set(), set()
    for start in starts:
        stack = [start]
        while stack:
            point = stack.pop()
            for weld in sorted(at.get(point, []), key=lambda row: (row['weld_id'] != start_weld_id, row['weld_id'])):
                if weld['weld_id'] not in seen_welds:
                    seen_welds.add(weld['weld_id'])
                    ordered.append(weld)
            for _, _, _, other, edge in sorted(graph[point], reverse=True):
                if edge not in seen_edges:
                    seen_edges.add(edge)
                    stack.append(other)
    ordered.extend(sorted((weld for weld in welds if weld['weld_id'] not in seen_welds),
                          key=lambda row: (row['source_line'], row['xyz_mm'])))
    return ordered


def order_welds(model, rows, rules, *, start_weld_id=None):
    unbound = [row for row in rows if row.get('xyz_mm') is None]
    rows = model_rows(rows)
    mode = rules.numbering_order
    order = topology_order(model, rows, start_weld_id=start_weld_id, follow_ports=mode == 'flow')
    if mode == 'flow':
        result, warnings = order, []
    else:
        result, warnings = main_first_order(model, rows, order, bypass_only=mode == 'default',
                                           branch_first=mode == 'branch-first', start_weld_id=start_weld_id)
    if start_weld_id and (not result or result[0]['weld_id'] != start_weld_id):
        warnings.append(START_REVIEW)
    return [*result, *unbound], warnings


def build_welds(model: Pipeline, rules: WeldRules, previous=(), classifier: WeldClassifier | None = None, resolver=None, *, split_plan=None,number=True,boundaries=None,start_weld_id=None):
    previous = model_rows(previous)
    nodes = defaultdict(list)
    support_points = [point for component in model.components if component.kind == 'support' for point in component.ports]
    supports = {point_key(point, 1) for point in support_points}
    by_id = {component.id: component for component in model.components}
    welds = {}
    warnings = []
    connection_resolver = ConnectionResolver(model)
    matched_previous = {}

    def add(point, components, source, kind=None, split_group=None):
        point_identity = point_key(point, 1)
        resolved = connection_resolver.resolve(components, point)
        kind = kind or resolved['kind']
        if not kind:
            return None
        key = (point_identity, kind)
        if key in welds:
            entry = welds[key]
            if source == 'split' and entry['source'] == 'connection' and all(by_id[key].kind == 'pipe' for key in entry['component_ids']):
                entry['source'] = 'split'
            entry['component_ids'] = sorted(set(entry['component_ids']) | {component.id for component in components})
            entry['component_refs'] = sorted(set(entry['component_refs']) | {component.reference for component in components if component.reference})
            return entry
        prior = previous_weld(previous,point_identity,kind,{c.id for c in components})
        if kind == 'scw' and rules.threaded_weld_mode == 'explicit' and source != 'explicit':
            if not prior or prior.get('number_source') not in {'manual', 'imported'}:
                return None
        if prior: matched_previous[prior['weld_id']]=prior
        row = {'weld_id': prior['weld_id'] if prior else stable_id(model.name, point_identity, kind),
               'legacy_weld_id': stable_id(model.name, point_identity), 'pipeline': model.name, 'xyz_mm': list(point),
               'kind': kind, 'source': source,
               'connection_role': 'wall-root' if kind in WALL_KINDS else 'joint',
               'classification': 'unknown', 'classification_source': 'pending',
               'component_ids': sorted({component.id for component in components}),
               'component_refs': sorted({component.reference for component in components if component.reference}),
               'source_line': min(component.line for component in components),
               'bore_raw': min((component.bore for component in components if component.bore > 0), default=0),
               'bore_unit': model.bore_unit, 'sequence': 0, 'number': '', 'location': None,
               'location_status': 'unresolved', 'location_candidates': [], 'review_notes': resolved['review_notes'],
               'connection_ports': resolved['ports'],
               'split_material_group': split_group}
        welds[key] = row
        return row

    for component in model.components:
        if component.kind not in EXCLUDED:
            for point in component.ports:
                nodes[point_key(point, 1)].append(component)
    # A wall attachment may lie inside a single continuous tube record.
    # Its host is still a connected component even without a tube endpoint.
    for component in model.components:
        if not is_wall_branch(component) or not component.segments:
            continue
        root = component.segments[0][1]
        for host in model.components:
            if host.kind == 'pipe' and len(host.ports) == 2 and segment_distance(root, *host.ports)[0] <= .15:
                nodes[point_key(root, 1)].append(host)
    def wall_owners(components,point):
        return [c for c in components if is_wall_branch(c) and c.segments and math.dist(point,c.segments[0][1])<.15]

    explicit_at = defaultdict(list)
    for component in model.components:
        if component.kind == 'weld' and component.ports:
            explicit_at[point_key(component.ports[0],1)].append(component)
    consumed_explicit = set()
    local_owners = local_explicit_owners(model, connection_resolver, previous)
    merged_nodes = set()

    def attach_explicit(row, marker, port_point, ports):
        row.update(source_line=marker.line, bore_raw=marker.bore, topology_port_mm=list(port_point))
        row['connection_ports'] = [connection_resolver.port(marker, marker.ports[0]), *ports]

    def add_boundary(boundary, *, planned=False):
        component = by_id.get(boundary['component_id'])
        if component is None:
            return
        point = boundary['xyz_mm']
        eligible = component.kind == 'weld' or (component.kind not in EXCLUDED and is_weldable(component))
        if component.kind == 'flange' and not planned:
            other_ports = [port for port in component.ports if math.dist(port, point) > .15]
            contacts = [other for other in model.components if other.id != component.id
                        and any(math.dist(port, other_port) < .15 for port in other_ports for other_port in other.ports)]
            # A gasket on the opposite face identifies the free weld neck.
            eligible = eligible and any(other.kind == 'gasket' or
                                        (other.kind in {'valve', 'instrument'} and other.skey.endswith('FL')) for other in contacts)
        if not eligible:
            return
        key = point_key(point,1)
        explicit = explicit_at.get(key, []) if planned else []
        marker_id = boundary.get('explicit_weld_component_id')
        if marker_id:
            explicit = [marker for marker in explicit if marker.id == marker_id]
            if not explicit:
                return
        row = add(point, [component, *explicit], 'explicit' if explicit else 'boundary', boundary.get('kind'))
        if row is None:
            return
        if explicit:
            consumed_explicit.add(key)
        if marker_id:
            port = boundary['port']
            attach_explicit(row, explicit[0], port['xyz_mm'], [port])
        row['other_pipeline'] = boundary['other_pipeline']
        row['connection_role'] = 'pipeline-end'
        row['boundary_evidence'] = {key:value for key,value in boundary.items() if key not in {'component_id','xyz_mm'}}
        if boundary.get('peer'):
            row['boundary_peer'] = boundary['peer']
        if boundary.get('status') not in {'confirmed', 'fitting-end'}:
            row['review_notes'].append(f'相邻管线 {boundary["other_pipeline"]}。接口尚未完成配对。')

    if boundaries is not None:
        for boundary in boundaries:
            add_boundary(boundary, planned=True)

    # A wall attachment and a main-run seam can occupy the same centreline
    # coordinate. Build the wall interface separately from the run interface.
    for key,components in nodes.items():
        attachments=wall_owners(components,key)
        hosts=[c for c in components if c not in attachments and is_weldable(c)]
        if not hosts: continue
        for attachment in attachments:
            if reference_connection([attachment, *hosts]):
                continue
            add(attachment.segments[0][1],[attachment,*hosts],'connection')
    for key, explicit in explicit_at.items():
        if key in consumed_explicit:
            continue
        point = explicit[0].ports[0]
        if len(explicit) == 1 and (located := local_owners.get(explicit[0].id)):
            marker, = explicit
            parts, points, ports = zip(*located)
            row = add(point, [*parts, marker], 'explicit', END_KIND[marker.skey.upper()])
            attach_explicit(row, marker, points[0], ports)
            if len(points) == 2 and point_key(points[0], 1) == point_key(points[1], 1):
                merged_nodes.add((point_key(points[0], 1), frozenset(part.id for part in parts)))
            continue
        components=nodes.get(key,[])
        attachments=wall_owners(components,point)
        owners=[c for c in components if c not in attachments]
        if attachments and not any(any(math.dist(port,point)<.15 for port in c.ports) for c in owners):
            add(point,components+explicit,'explicit')
        else:
            add(point,owners+explicit,'explicit')
    page_joins = sheet_tube_joins(model)
    for key, components in nodes.items():
        if key in explicit_at:
            continue
        components = list({component.id: component for component in components}.values())
        attachments=wall_owners(components,key)
        components=[c for c in components if c not in attachments]
        eligible = [component for component in components if is_weldable(component)]
        if len(eligible) < 2 or reference_connection(eligible):
            continue
        if page_joins and len(eligible) == 2 and frozenset(c.id for c in eligible) in page_joins:
            continue
        if all(component.kind == 'pipe' for component in eligible) and key in supports:
            continue
        if attachments and all(component.kind=='pipe' for component in eligible):
            continue  # IDF splits host geometry at an attachment, not a seam.
        point = next(point for point in eligible[0].ports if point_key(point, 1) == key)
        if merged_nodes and (key, frozenset(c.id for c in eligible)) in merged_nodes:
            continue
        entry = add(point, eligible, 'connection')
        if entry is None:
            continue
        if len(eligible) > 2 and not any(is_wall_branch(component) for component in eligible):
            entry['review_notes'].append('同一坐标有多个焊接元件，需复核接口归属。')
    if boundaries is None:
        for boundary in model.boundaries:
            add_boundary(boundary)
    for cut in split_plan or []:
        owners = [by_id[key] for key in cut['component_ids'] if key in by_id]
        if not owners:
            continue
        entry = add(cut['xyz_mm'], owners, 'split', 'bw', cut.get('split_material_group'))
        for field in ('stock_ends_mm', 'stock_component_ids'):
            if field in cut:entry[field] = cut[field]
    constraints = list(clearance_points(model, rules)) if split_plan is None else []
    stock_by_dn = rules.stock_by_dn
    minimum_mm = minimum_remainder_mm(rules)
    for run, a, b in stock_cut_candidates(model, rules) if split_plan is None else []:
        component = run[0]
        group = material_group(component, model, rules, resolver)
        if group is None and stock_by_dn is None:
            material = model.materials.get(component.material, {}).get('code', str(component.material))
            warnings.append(f'材料 {material} 未识别为 CS／SS，该材料直管暂不自动分段；请在全局材质库维护分组。')
            continue
        length = math.dist(a, b)/1000
        if stock_by_dn:
            maximum = length_by_dn(component, model.bore_unit, stock_by_dn)
        else:
            maximum = rules.cs_length_m if group == 'CS' else rules.ss_length_m
        distances = stock_clearance_cuts(a, b, maximum * 1000, rules.joint_clearance_mm,
                                        constraints, minimum_mm=minimum_mm)
        for distance in distances:
            point = interpolate(a, b, distance/length)
            owners = [part for part in run if segment_distance(point, *part.ports)[0] < .15]
            entry = add(point, owners or [component], 'split', 'bw', group)
            entry['stock_ends_mm'] = [list(a), list(b)]
            entry['stock_component_ids'] = [part.id for part in run]
    ordered, order_warnings = order_welds(model, list(welds.values()), rules, start_weld_id=start_weld_id)
    warnings.extend(order_warnings)
    previous_by_id = {row['weld_id']: row for row in previous} | matched_previous
    algorithm_result = (classifier or PendingClassifier()).classify(model, ordered)
    for row in ordered:
        prior = previous_by_id.get(row['weld_id'], {})
        if prior.get('classification_source') in {'manual', 'external','algorithm'}:
            row['classification'], row['classification_source'] = prior['classification'], prior['classification_source']
            for key in ('prefabrication_rule','prefabrication_segment','prefabrication_trace','prefabrication_owners'):
                if key in prior:row[key]=prior[key]
        elif row['weld_id'] in algorithm_result:
            value = algorithm_result[row['weld_id']]
            if value not in {'shop', 'field', 'unknown'}:
                raise InputError('分类算法返回了无效的预制／安装类型。')
            row['classification'], row['classification_source'] = value, 'algorithm'
        if prior.get('location_status') == 'manual':
            row['location'], row['location_status'] = prior['location'], 'manual'
        if prior.get('number_source') == 'manual':
            row.update(number_source='manual', manual_number=prior['manual_number'])
        if not number or rules.numbering_action == 'supplement':
            for key in ('number','number_source','manual_number','raw_number','sequence','number_format','endpoint_weld_ids'):
                if key in prior:row[key]=prior[key]
    if number:warnings.extend(renumber_welds(ordered, rules, preserve_manual=True))
    return ordered, list(dict.fromkeys(model.warnings + warnings))
