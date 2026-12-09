"""Evidence-based 3D weld -> native paper mapping. Ambiguity stays explicit."""
from __future__ import annotations

from collections import Counter, defaultdict
import math
from statistics import median

from app.domain.geometry import point_key, projection, subtract
from app.domain.location_state import model_rows
from app.domain.branches import is_wall_branch, WALL_KINDS


from app.services.plot_symbols import native_weld_symbols
from app.services.port_matching import local_port_candidate,compatible_symbol,reject_shared_points
from app.services.terminal_matching import locate_terminals


def component_anchor(component, model):
    if component.reference in model.locators:
        return model.locators[component.reference]
    if component.kind in {'elbow', 'bend', 'tee', 'cross', 'olet'}:
        return component.segments[0][1]
    if component.kind == 'flange' and component.skey in {'FLWN', 'FLSW'}:
        return component.segments[0][1]
    return model.locators.get(component.reference) or tuple(
        sum(port[axis] for port in component.ports)/len(component.ports) for axis in range(3))


def infer_hit_offset(model, sheet, symbols):
    """Robustly fit perpendicular arm constraints from independent references.

    Symbol centres can shift along an arm between PDMS releases. Perpendicular
    constraints avoid assuming the same graphic leg length in every release.
    """
    hits = {hit.reference: hit for hit in sheet.hits}
    constraints = []
    for component in model.components:
        if component.reference not in hits or component.reference not in model.locators:
            continue
        if component.kind not in {'elbow', 'tee', 'flange'}:
            continue
        if component.kind == 'flange' and component.skey != 'FLWN':
            continue
        anchor = component_anchor(component, model)
        hit = hits[component.reference]
        for port_index,port in enumerate(component.ports):
            vector = projection(subtract(port, anchor), model.options[41])
            length = math.hypot(*vector)
            if length < .05:
                continue
            dx, dy = vector[0]/length, vector[1]/length
            for symbol in symbols:
                vx, vy = subtract(symbol['point'], hit.point)
                along, across = vx*dx+vy*dy, -vx*dy+vy*dx
                maximum = 5 if component.kind == 'flange' else 20
                if .1 < along < maximum and abs(across) < 2:
                    constraints.append((-dy, dx, across, component.reference, symbol['point'],port_index))
    hypotheses = []
    for index, first in enumerate(constraints):
        for second in constraints[index+1:]:
            determinant = first[0]*second[1]-first[1]*second[0]
            if abs(determinant) < .25 or first[4]==second[4] or (first[3]==second[3] and first[5]==second[5]):
                continue
            x = (first[2]*second[1]-first[1]*second[2])/determinant
            y = (first[0]*second[2]-first[2]*second[0])/determinant
            if math.hypot(x, y) > 2:
                continue
            inliers = [row for row in constraints if abs(row[0]*x+row[1]*y-row[2]) < .13]
            refs = {row[3] for row in inliers}
            independent={(row[3],row[5]) for row in inliers}
            if len(refs)>=2 or len(independent)>=2:
                hypotheses.append((len(refs), len(inliers), inliers))
    if not hypotheses:
        return (0., 0.), False
    hypotheses.sort(key=lambda item: item[:2], reverse=True)
    best = hypotheses[0]

    def fit(rows):
        aa = sum(row[0]**2 for row in rows)
        bb = sum(row[1]**2 for row in rows)
        ab = sum(row[0]*row[1] for row in rows)
        ac = sum(row[0]*row[2] for row in rows)
        bc = sum(row[1]*row[2] for row in rows)
        determinant = aa*bb-ab*ab
        return ((ac*bb-ab*bc)/determinant, (aa*bc-ab*ac)/determinant)

    offset = fit(best[2])
    competitors = [item for item in hypotheses if item[:2] == best[:2] and math.dist(offset, fit(item[2])) > .3]
    return ((0., 0.), False) if competitors else (offset, True)


def locate_welds(model, sheets, welds, native_references=None, *, support_points=None):
    all_welds = welds
    welds = model_rows(all_welds)
    if not welds:
        return all_welds
    components = {component.id: component for component in model.components}
    component_welds=defaultdict(list)
    for weld in welds:
        for key in weld['component_ids']: component_welds[key].append(weld)
    native_index = defaultdict(set)
    for sheet in sheets:
        for hit in sheet.hits:native_index[hit.reference].add((sheet.number, *hit.point))
    legacy_counts = Counter(weld.get('legacy_weld_id') for weld in welds)
    def native_points(weld):
        reference = (native_references or {}).get(weld['weld_id'], 'WELD_'+weld['weld_id'])
        points = native_index.get(reference, set())
        if not points and weld.get('legacy_weld_id') and legacy_counts[weld['legacy_weld_id']] == 1:
            reference = 'WELD_'+weld['legacy_weld_id']
            points = native_index.get(reference, set())
        return reference, points

    root_conflicts = set()
    for root in welds:
        if root['kind'] not in WALL_KINDS:
            continue
        branch_ids = {key for key in root['component_ids'] if key in components and is_wall_branch(components[key])}
        _, points = native_points(root)
        if not branch_ids or not points:
            continue
        for end in welds:
            if end is root or not branch_ids.intersection(end['component_ids']) or math.dist(root['xyz_mm'], end['xyz_mm']) <= .15:
                continue
            if points.intersection(native_points(end)[1]):
                root_conflicts.add(root['weld_id'])
                break
    sheet_indexes = {}
    for sheet in sheets:
        hits = defaultdict(list)
        for hit in sheet.hits:
            hits[hit.reference].append(hit)
        symbols = native_weld_symbols(sheet.plot)
        offset, verified = infer_hit_offset(model, sheet, symbols)
        sheet_indexes[sheet.number] = (hits, symbols, offset, verified)
    from app.services.valve_ports import valve_port_choices
    valve_choices=valve_port_choices(model,sheets,welds,{number:values[1] for number,values in sheet_indexes.items()})
    for weld in welds:
        if weld['location_status'] == 'manual':
            continue
        if weld['weld_id'] in root_conflicts:
            weld['location'], weld['location_status'], weld['location_candidates'] = None, 'unresolved', []
            note = '原生 HIT 将支管台根部与支管端映射到同一位置；IDF 出图会自动更新定位，配套文件可人工定位根部。'
            if note not in weld['review_notes']:weld['review_notes'].append(note)
            continue
        reference, points = native_points(weld)
        if reference:
            if len(points) == 1:
                page, x, y = next(iter(points))
                weld['location'] = {'page': page, 'x_mm': x, 'y_mm': y, 'method': 'native-weld-point-HIT', 'references': [reference]}
                weld['location_status'] = 'located'
                weld['location_candidates'] = [weld['location']]
                continue
            if len(points) > 1:
                weld['location'], weld['location_status'] = None, 'ambiguous'
                weld['location_candidates'] = [{'page': page, 'x_mm': x, 'y_mm': y, 'method': 'native-weld-point-HIT'} for page, x, y in sorted(points)]
                continue
        if weld['source']=='split':
            weld.update(location=None,location_status='unresolved',location_candidates=[])
            continue
        if weld['weld_id'] in valve_choices:
            choices=valve_choices[weld['weld_id']]
            weld.update(location_candidates=choices,location=choices[0] if len(choices)==1 else None,
                        location_status='located' if len(choices)==1 else 'ambiguous')
            continue
        choices = {}
        for component_id in weld['component_ids']:
            component = components[component_id]
            if not component.reference:
                continue
            for sheet in sheets:
                hits, symbols, offset, verified = sheet_indexes[sheet.number]
                for hit in hits.get(component.reference, []):
                    hit_point = tuple(hit.point[axis]+offset[axis] for axis in (0, 1))
                    if component.kind == 'weld':
                        key = (sheet.number, *point_key(hit_point))
                        choices.setdefault(key, {'point': hit_point, 'page': sheet.number, 'score': -20,
                                                 'references': set(), 'method': 'explicit-IDF-weld-HIT'})['references'].add(component.reference)
                        continue
                    local=local_port_candidate(component,weld,hit_point,symbols,component_welds[component_id])
                    if local:
                        key=(sheet.number,*point_key(local['point']))
                        value=choices.setdefault(key,{'point':local['point'],'page':sheet.number,'score':-4,
                            'references':set(),'method':'single-compatible-port-IDF-HIT'})
                        value['score']=min(value['score'],-4)
                        value['references'].add(component.reference)
                    anchor = component_anchor(component, model)
                    dx, dy = projection(subtract(weld['xyz_mm'], anchor), model.options[41])
                    length = math.hypot(dx, dy)
                    direction = (dx/length, dy/length) if length > .05 else None
                    expected = {'elbow': 9, 'bend': 9, 'tee': 9, 'olet': 9,
                                'flange': 2, 'reducer': 4.5, 'valve': 4.5}.get(component.kind, 5)
                    for symbol in symbols:
                        if not compatible_symbol(symbol,weld['kind']):continue
                        vx, vy = subtract(symbol['point'], hit_point)
                        along = vx*direction[0]+vy*direction[1] if direction else 0
                        across = abs(vx*direction[1]-vy*direction[0]) if direction else math.hypot(vx, vy)
                        if direction:
                            if along < .15 or along > 22 or across > .65:
                                continue
                        elif across > .25:
                            continue
                        score = across*10+abs(along-expected)*.18
                        key = (sheet.number, *point_key(symbol['point']))
                        value = choices.setdefault(key, {'point': symbol['point'], 'page': sheet.number,
                                                         'score': score, 'references': set(), 'method': symbol['kind']+'-IDF-HIT'})
                        value['score'] = min(value['score'], score)
                        value['references'].add(component.reference)
        ranked = sorted(choices.values(), key=lambda choice: (choice['score']-2*(len(choice['references'])-1), choice['page'], choice['point']))
        candidates = [{'page': row['page'], 'x_mm': row['point'][0], 'y_mm': row['point'][1],
                       'score': round(row['score']-2*(len(row['references'])-1), 3),
                       'method': row['method'], 'references': sorted(row['references'])} for row in ranked]
        weld['location_candidates'] = candidates[:8]
        if candidates:
            best = candidates[0]
            unique = len(candidates) == 1 or candidates[1]['score']-best['score'] >= 1.0
            proven = best['score'] < 1.4 or len(best['references']) > 1
            if unique and proven:
                weld['location'], weld['location_status'] = best, 'located'
            else:
                weld['location'], weld['location_status'] = None, 'ambiguous'
        else:
            weld['location'], weld['location_status'] = None, 'unresolved'
    from app.services.native_port_geometry import locate_native_ports
    locate_native_ports(model,sheets,welds,{number:values[1] for number,values in sheet_indexes.items()},blocked=root_conflicts)
    from app.services.native_chain_mapping import locate_wall_chains
    locate_wall_chains(model,sheets,welds,{number:values[1] for number,values in sheet_indexes.items()},blocked=root_conflicts)
    reject_shared_points(welds)
    from app.services.native_joint_ports import locate_port_variants
    locate_port_variants(model, sheets, welds, sheet_indexes, blocked=root_conflicts)
    reject_shared_points(welds)
    from app.services.native_reducer_ports import locate_reducer_ports
    locate_reducer_ports(model, sheets, welds, sheet_indexes)
    from app.services.native_fitting_ports import locate_fitting_ports, locate_joined_fitting_ports
    locate_joined_fitting_ports(model, sheets, welds, sheet_indexes, continuous_axis)
    paper_directions = locate_fitting_ports(model, sheets, welds, sheet_indexes, blocked=root_conflicts)
    reject_shared_points(welds)
    from app.services.native_axis_anchors import support_controls
    needs_pipe_anchors = any(not row.get('location') and (row['kind'] in {'bw', 'sw', *WALL_KINDS} or row['source'] == 'split')
                             for row in welds)
    if support_points is None:
        support_points = support_controls(model, sheets) if needs_pipe_anchors else []
    symbols_by_page = {number: values[1] for number, values in sheet_indexes.items()}
    locate_terminals(model, sheets, welds, symbols_by_page,
                     continuous_axis, support_points=support_points, paper_directions=paper_directions)
    reject_shared_points(welds)
    # A proven tube endpoint can establish the first port of a reducer or projected elbow.
    reducer_changed = locate_reducer_ports(model, sheets, welds, sheet_indexes)
    paper_directions = locate_fitting_ports(model, sheets, welds, sheet_indexes, blocked=root_conflicts,
                                             overlapping_only=not reducer_changed)
    from app.services.native_wall_tube_ports import locate_wall_ports_from_tubes
    wall_changed = locate_wall_ports_from_tubes(model, sheets, welds, symbols_by_page, continuous_axis,
                                               blocked=root_conflicts, support_points=support_points)
    if paper_directions or reducer_changed or wall_changed:
        reject_shared_points(welds)
        locate_terminals(model, sheets, welds, symbols_by_page, continuous_axis,
                         support_points=support_points, paper_directions=paper_directions)
    from app.services.native_port_geometry import locate_tee_branch_outlines
    locate_tee_branch_outlines(model,sheets,welds,symbols_by_page)
    reject_shared_points(welds)
    from app.services.split_locating import locate_splits
    locate_splits(model,sheets,welds,continuous_axis,support_points=support_points)
    return all_welds


def continuous_axis(plot, a, b):
    length = math.dist(a, b)
    if length < 1:
        return False
    ux, uy = ((b[0]-a[0])/length, (b[1]-a[1])/length)
    intervals = []
    for start, end in plot.segments:
        cross = [abs((p[0]-a[0])*uy-(p[1]-a[1])*ux) for p in (start, end)]
        if max(cross) > .18:
            continue
        positions = sorted((p[0]-a[0])*ux+(p[1]-a[1])*uy for p in (start, end))
        low, high = max(0, positions[0]), min(length, positions[1])
        if high > low:
            intervals.append((low, high))
    cursor = covered = 0.0
    for low, high in sorted(intervals):
        if low-cursor > 2:
            return False
        covered += max(0, high-max(cursor, low))
        cursor = max(cursor, high)
    return covered >= length*.8 and length-cursor < 2
