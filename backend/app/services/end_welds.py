"""Plan cross-line welds from the ports and continuation records in IDF."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import math
import re

from app.domain.branches import WALL_KINDS, is_wall_branch
from app.domain.connections import ConnectionResolver, END_KIND, EXPLICIT_PORT_TOLERANCE_MM, facing_ports, free_port
from app.domain.geometry import point_key
from app.domain.location_state import model_rows
from app.domain.rules import WeldRules
from app.services.welds import has_explicit_weld_at, is_weldable, unattached_explicit_welds

PROTOCOL='idf-end-welds-v1'
REUSE_MM=1.
NEIGHBOUR_MM=3.
IDF_AUTO_MM=.5
WELD_ENDS=set(END_KIND)
PLAIN_SMALL_END = re.compile(r'\bBLE\s*[X×/]\s*PSE\b', re.IGNORECASE)
NOMINAL_SIZE = re.compile(r'\bDN\s*(\d+)(?:\s*[X×]\s*(?:DN\s*)?(\d+))?\b', re.IGNORECASE)


@dataclass
class End:
    job:dict
    model:object
    part:object
    point:tuple
    port:dict
    fitting:bool

    @property
    def identity(self):return self.job['id'],self.part.id,point_key(self.point,2)


def named(value):return str(value or '').strip().lstrip('/').casefold()


def pipeline_context(job, name):
    return job.get('project_id'), job.get('zone_id'), named(name)


def can_pair_zones(first, second, contexts):
    """Keep a locally named counterpart ahead of a copy in another ZONE."""
    project, zone, name = first
    other_project, other_zone, other_name = second
    if project != other_project:
        return False
    return zone == other_zone or ((project, zone, other_name) not in contexts and
                                  (project, other_zone, name) not in contexts)


def end_weld_mode(job):
    rules = job.get('rules', {})
    return rules.get('end_weld_mode') or WeldRules.model_validate(rules).end_weld_mode


def fitting_end(part,port):
    if part.kind in {'pipe','weld','flange','instrument','gasket','bolt','support'}:return False
    if part.kind=='cap' and port['p_point']!=1:return False
    if part.kind=='reducer' and port['p_point']>2:return False
    return is_weldable(part) and port['end_type'] in WELD_ENDS and port['source']!='unresolved-default'


def compatible(a,b):
    if any(e.port['source']=='unresolved-default' for e in (a,b)):return False
    types={a.port['end_type'],b.port['end_type']}
    if types.intersection({'PL','PE'}):return bool(types.intersection({'BW','SW'}))
    if a.port['end_type'] not in WELD_ENDS or b.port['end_type'] not in WELD_ENDS:return False
    # IDF tubes have no SW/SC end metadata; the receiving fitting determines
    # their connection form, just as the existing connection resolver does.
    if a.part.kind=='pipe' or b.part.kind=='pipe':return True
    kinds={END_KIND[a.port['end_type']],END_KIND[b.port['end_type']]}
    return len(kinds)==1


def described_weld_end(end):
    port = end.port
    if (end.part.kind == 'pipe' or end.part.idf_flags == '1200000' or port['p_point'] == 28
            or port['end_type'] not in WELD_ENDS or port['source'] == 'unresolved-default'
            or not is_weldable(end.part)):
        return False
    return not (is_wall_branch(end.part) and end.part.segments
                and math.dist(end.point, end.part.segments[0][1]) < .15)


def plain_small_end(end):
    if (end.part.kind != 'reducer' or end.port['end_type'] != 'BW'
            or not end.port['source'].startswith('skey-')):
        return ''
    description = end.model.materials.get(end.part.material, {}).get('description', '')
    return description if PLAIN_SMALL_END.search(description) else ''


def socket_owner(a, b):
    """Identify a socket mating with an explicitly specified plain small end."""
    receiver, swage = (a, b) if a.port['end_type'] == 'SW' else (b, a)
    if (not receiver.fitting or not swage.fitting or receiver.port['end_type'] != 'SW'
            or any(end.port.get('unresolved_conditions') for end in (receiver, swage))):
        return None
    swage_sizes = NOMINAL_SIZE.findall(plain_small_end(swage))
    if len(swage_sizes) != 1:
        return None
    large, small = swage_sizes[0]
    if not small or int(small) >= int(large):
        return None
    description = receiver.model.materials.get(receiver.part.material, {}).get('description', '')
    socket_sizes = NOMINAL_SIZE.findall(description)
    if len(socket_sizes) != 1:
        return None
    run, branch = socket_sizes[0]
    # In a reducing tee's nominal size pair, the second size applies to P3 only.
    if branch and receiver.part.kind != 'tee':
        return None
    socket = branch if receiver.port['p_point'] == 3 and branch else run
    return receiver if int(socket) == int(small) else None


def opposing_ends(a, b):
    return facing_ports(a.part, a.point, b.part, b.point)


def port_evidence(end):
    return {'reference':end.part.reference, 'skey':end.part.skey, 'idf_line':end.part.line,
            'p_point':end.port['p_point'], 'end_type':end.port['end_type'], 'xyz_mm':list(end.point)}


def closest_port(end, entries, resolvers):
    points = ((job, model, part, point) for job, model, _ in entries if job['id'] != end.job['id']
              for part in model.components if part.kind not in {'weld','support','bolt','gasket'} for point in part.ports[:4])
    closest = min(points, key=lambda row: (math.dist(end.point, row[3]), row[2].line), default=None)
    if not closest:
        return None
    job, model, part, point = closest
    return End(job, model, part, point, resolvers[job['id']].port(part, point), False)


def confirmed_ends(first, second):
    for end, peer in ((first, second), (second, first)):
        for record in end.job.get('end_weld_plan', []):
            linked = record.get('peer', {})
            if (record['status'] == 'confirmed' and record['component_id'] == end.part.id
                    and linked.get('job_id') == peer.job['id'] and linked.get('component_id') == peer.part.id
                    and math.dist(record.get('port', {}).get('xyz_mm', record['xyz_mm']), end.point) < .15
                    and math.dist(linked['xyz_mm'], peer.point) < .15):
                return True
    return False


def recover_explicit_continuations(entries, boundaries, ends, resolvers, contexts, strict_targets):
    """Propose wider matches only for a real IDF weld with no ordinary owner."""
    matches = {}
    for job, model, _ in entries:
        references = boundaries[job['id']]
        if not references:
            continue
        targets = defaultdict(set)
        for boundary in references:
            targets[boundary['component_id']].add(named(boundary['other_pipeline']))
        markers = [marker for marker in unattached_explicit_welds(model) if len(targets[marker.id]) == 1]
        source = pipeline_context(job, model.name)
        local = [end for end in ends[source[0], source[2]] if end.job['id'] == job['id']]
        for marker in markers:
            target, = targets[marker.id]
            kind = END_KIND[marker.skey.upper()]
            local_ports = [end for end in local if not strict_targets[end.identity] - {target}
                           and resolvers[job['id']].matches_explicit_port(end.part, end.point, end.port, marker, model.bore_unit)
                           and not has_explicit_weld_at(model, end.point)]
            peers = [end for end in ends[source[0], target] if end.job['id'] != job['id']
                     and not strict_targets[end.identity] - {source[2]}
                     and can_pair_zones(source, pipeline_context(end.job, end.model.name), contexts)
                     and resolvers[end.job['id']].matches_explicit_port(end.part, end.point, end.port, marker, model.bore_unit)]
            pairs = [(end, peer) for end in local_ports for peer in peers
                     if math.dist(end.point, peer.point) <= EXPLICIT_PORT_TOLERANCE_MM
                     and kind in {END_KIND.get(end.port['end_type']), END_KIND.get(peer.port['end_type'])}
                     and compatible(end, peer) and opposing_ends(end, peer)]
            if len(pairs) > 1:
                pairs = [(end, peer) for end, peer in pairs if confirmed_ends(end, peer)]
            if len(pairs) == 1:
                end, peer = pairs[0]
                matches[job['id'], marker.id] = end, peer, marker
    claims = Counter(end.identity for end, _, _ in matches.values())
    partners = defaultdict(set)
    for end, peer, _ in matches.values():
        partners[end.identity].add(peer.identity)
        partners[peer.identity].add(end.identity)
    return {(end.identity, named(peer.model.name)): (end, peer, marker) for end, peer, marker in matches.values()
            if claims[end.identity] == 1 and claims[peer.identity] <= 1
            and len(partners[end.identity]) == len(partners[peer.identity]) == 1}


def reserved_endpoints(entries, subjects, active_job_ids):
    """Keep confirmed assignments outside the group being rebuilt together."""
    entry_ids = {job['id'] for job, _, _ in entries}
    active = entry_ids.union(active_job_ids)
    reserved = set()

    def outside_refresh(key, peer):
        return peer in active and (peer not in entry_ids or (key not in subjects and peer not in subjects))

    for job, _, _ in entries:
        key = job['id']
        for record in job.get('end_weld_plan', []):
            if record['status'] == 'confirmed' and outside_refresh(key, record.get('peer', {}).get('job_id')):
                point = record.get('port', {}).get('xyz_mm', record['xyz_mm'])
                reserved.add((key, record['component_id'], point_key(point)))
        for port in job.get('suppressed_end_ports', []):
            if outside_refresh(key, port['peer_job_id']):
                reserved.add((key, port['component_id'], point_key(port['xyz_mm'])))
    return reserved


def build_end_plans(entries, *, subjects=None, known_contexts=(), active_job_ids=()):
    """Confirm interfaces from IDF ports before building the weld tables."""
    entries = [(job, model, model_rows(rows)) for job, model, rows in entries]
    results={job['id']:{'additions':[],'suppressed':[],'suppressed_ports':[],'issues':[],'notes':[],'reused':0}
             for job,model,rows in entries}
    entries_by_name = defaultdict(list)
    for entry in entries:
        job, model, _ = entry
        entries_by_name[job.get('project_id'), named(model.name)].append(entry)
    context_by_id = {job['id']: pipeline_context(job, model.name) for job, model, _ in entries}
    contexts = set(context_by_id.values()).union(known_contexts)
    if subjects is None:
        subjects = set(results)
    subject_names = {(job.get('project_id'), named(model.name))
                     for job, model, _ in entries if job['id'] in subjects}
    boundaries = {
        job['id']: [boundary for boundary in model.boundaries if job['id'] in subjects or
                    (job.get('project_id'), named(boundary['other_pipeline'])) in subject_names]
        for job, model, _ in entries
    }
    referenced = {(job.get('project_id'), named(boundary['other_pipeline']))
                  for job, _, _ in entries for boundary in boundaries[job['id']]}
    if not referenced:
        return results
    ends=defaultdict(list)
    resolvers = {}
    entry_by_id={job['id']:(job,model,rows) for job,model,rows in entries}
    modes = {key: end_weld_mode(job) for key, (job, _, _) in entry_by_id.items()}
    threaded_modes = {job['id']: job.get('rules', {}).get('threaded_weld_mode', 'ports') for job, _, _ in entries}
    for job,model,rows in entries:
        name_key=job.get('project_id'),named(model.name)
        if not boundaries[job['id']] and name_key not in referenced:
            continue
        mode = modes[job['id']]
        resolver = resolvers[job['id']] = ConnectionResolver(model)
        for part in model.components:
            if part.kind in {'weld','support','bolt','gasket'}:continue
            for point in part.ports[:4]:
                if not free_port(model,part,point):continue
                port=resolver.port(part,point)
                if port['end_type'] not in WELD_ENDS|{'PL','PE'}:continue
                fitting = fitting_end(part, port) and (mode != 'deal-end' or part.idf_flags != '1200000')
                end=End(job,model,part,tuple(point),port,fitting)
                ends[name_key].append(end)
    requests=[]
    for job,model,rows in entries:
        by_id={p.id:p for p in model.components}
        local_ends=ends[job.get('project_id'),named(model.name)]
        for boundary in boundaries[job['id']]:
            part=by_id.get(boundary['component_id'])
            point=tuple(boundary['xyz_mm'])
            # The endpoint's plotted reference or physical weld can carry -30
            # in place of the fitting that owns the open port.
            if boundary.get('reference_weld') or (part and part.kind=='weld'):
                local=[e for e in local_ends if e.job['id']==job['id'] and math.dist(e.point,point)<.15]
            elif part:
                local=[e for e in local_ends if e.job['id']==job['id'] and e.part.id==part.id and math.dist(e.point,point)<.15]
            else:
                continue
            for end in local:requests.append((end,boundary['other_pipeline']))
    strict_targets = defaultdict(set)
    for end, other in requests:
        strict_targets[end.identity].add(named(other))
    recoveries = recover_explicit_continuations(entries, boundaries, ends, resolvers, contexts, strict_targets)
    requests.extend((end, peer.model.name) for (_, target), (end, peer, _) in recoveries.items()
                    if target not in strict_targets[end.identity])
    requested, claims_by_target = defaultdict(set), defaultdict(list)
    for end, other in requests:
        target = named(other)
        requested[end.identity].add(target)
        claims_by_target[end.job.get('project_id'), target].append(end)

    def references(end, peer):
        return named(peer.model.name) in requested[end.identity]

    def sole_claim(end, peer):
        target = peer.job.get('project_id'), named(peer.model.name)
        claims = {claim.identity for claim in claims_by_target[target]
                  if can_pair_zones(context_by_id[claim.job['id']], context_by_id[peer.job['id']], contexts)
                  and math.dist(claim.point, peer.point) < .15}
        return claims == {end.identity}

    def issue(end, other, reason, *, peer=None, retained=False):
        details = {'pipeline':end.model.name, 'other_pipeline':other, 'component_id':end.part.id,
                   'reference':end.part.reference, 'xyz_mm':list(end.point), 'reason':reason,
                   'local_port':port_evidence(end)}
        if peer:
            details.update(other_port=port_evidence(peer), distance_mm=math.dist(end.point, peer.point))
        if retained:
            details['resolution'] = 'retained-local'
        results[end.job['id']]['notes' if retained else 'issues'].append(details)

    def unmatched(end, other, candidates, tolerance, *, retained=False):
        peer = closest_port(end, candidates, resolvers)
        if not peer:
            reason = '相邻 IDF 缺少可用于配对的元件端口。'
        elif math.dist(end.point, peer.point) >= tolerance:
            reason = f'最近的相邻端口超出 {tolerance:g} mm 配对距离。'
        elif not free_port(peer.model, peer.part, peer.point):
            reason = '相邻端口在它所属管线内已有连接。'
        elif not compatible(end, peer):
            reason = '两侧端口形式未能确认兼容。'
        elif 'idf-auto' in {modes[end.job['id']], modes[peer.job['id']]}:
            reason = '当前策略需要两侧的续接引用和明确的焊接端口。'
        else:
            reason = '现有续接信息不足以确认两侧配对。'
        issue(end, other, reason, peer=peer, retained=retained)

    def request_order(request):
        end, other = request
        return (end.identity, named(other)) not in recoveries, named(end.model.name), end.part.line, end.identity

    reserved = reserved_endpoints(entries, subjects, active_job_ids)
    partners = defaultdict(set)
    proposals = []
    for end,other in sorted(requests,key=request_order):
        mode = modes[end.job['id']]
        other_key=end.job.get('project_id'),named(other)
        context = context_by_id[end.job['id']]
        matching = [entry for entry in entries_by_name[other_key] if entry[0]['id'] != end.job['id'] and
                    can_pair_zones(context, context_by_id[entry[0]['id']], contexts)]
        candidate_ids = {job['id'] for job, _, _ in matching}
        if end.job['id'] not in subjects and not candidate_ids.intersection(subjects):
            continue
        tolerance = IDF_AUTO_MM if mode == 'idf-auto' else NEIGHBOUR_MM
        nearby = {e.identity:e for e in ends[other_key] if e.job['id'] in candidate_ids and math.dist(end.point, e.point) < tolerance}
        recovery = recoveries.get((end.identity, other_key[1]))
        if recovery:
            nearby = {key: value for key, value in nearby.items() if key == recovery[1].identity}
        coincident = [e for e in nearby.values() if math.dist(end.point, e.point) < .15]
        peers, different_ports = [], []
        for e in nearby.values():
            peer_mode = modes[e.job['id']]
            reciprocal = references(end, e) and references(e, end)
            if peer_mode != mode and (not reciprocal or math.dist(end.point, e.point) >= .15 or
                                      len(requested[end.identity]) != 1 or len(requested[e.identity]) != 1):
                continue
            if 'idf-auto' in {mode, peer_mode} and (not reciprocal or not {end.port['end_type'], e.port['end_type']} <= WELD_ENDS):
                continue
            if compatible(end, e):
                peers.append(e)
            elif math.dist(end.point, e.point) < .15 and described_weld_end(end) and described_weld_end(e):
                different_ports.append(e)
        if mode == 'deal-end' and end.fitting and not recovery:
            peers = [e for e in peers if not e.fitting or math.dist(end.point, e.point) < REUSE_MM]
        receiver = None
        if not peers and mode != 'idf-auto' and len(coincident) == 1:
            candidate = coincident[0]
            peer_mode = modes[candidate.job['id']]
            socket = socket_owner(end, candidate)
            # On a one-way reference, a uniquely matching socket size and
            # opposing component axes provide independent physical evidence.
            if socket and peer_mode != 'idf-auto':
                supported = references(candidate, end)
                if not supported and socket is end and mode == peer_mode and not requested[candidate.identity]:
                    supported = sole_claim(end, candidate) and opposing_ends(end, candidate)
                if supported:
                    receiver, peers = socket, coincident
        local_port_types = False
        if not peers and len(coincident) == len(different_ports) == 1:
            candidate = different_ports[0]
            types = {end.port['end_type'], candidate.port['end_type']}
            plain_socket = types == {'BW', 'SW'} and any(plain_small_end(e) for e in (end, candidate))
            reciprocal = references(candidate, end)
            # Port types do not decide whether the two source records identify
            # the same interface. Require independent evidence of that link.
            if (not plain_socket and len(requested[end.identity]) == 1 and sole_claim(end, candidate)
                    and (reciprocal and len(requested[candidate.identity]) == 1 and sole_claim(candidate, end)
                         or not requested[candidate.identity] and opposing_ends(end, candidate))):
                local_port_types, peers = True, [candidate]
        if recovery and not peers and other_key[1] not in strict_targets[end.identity]:
            continue
        if len(peers) == 1:
            peer = peers[0]
            if end.job['id'] not in subjects and peer.job['id'] not in subjects:
                continue
            if not recovery and mode != 'idf-auto' and end.fitting and peer.fitting and math.dist(end.point, peer.point) >= REUSE_MM:
                issue(end, other, '两侧管件端口超出 1 mm 焊口复用容差。', peer=peer)
                continue
        proposals.append((end, other, matching, tolerance, coincident, peers, receiver, local_port_types))
        for peer in peers:
            partners[end.identity].add(peer.identity)
            partners[peer.identity].add(end.identity)

    # Collect both directions before assigning either endpoint, including
    # one-way references that compete for the same receiving port.
    ambiguous = {key for key, peers in partners.items() if len(peers) > 1}
    handled = set()
    for end, other, matching, tolerance, coincident, peers, receiver, local_port_types in proposals:
        if end.identity in handled:
            continue
        if len(peers) > 1:
            issue(end, other, '相邻管线存在多个空闲且类型兼容的候选端口，未自动合并接口。')
            continue
        peer = peers[0] if peers else None
        if peer and (end.identity in ambiguous or peer.identity in ambiguous):
            issue(end, other, '多个接口可能使用同一个端口，未自动补焊，请核对续接关系。', peer=peer)
            continue
        if end.identity in reserved or (peer and peer.identity in reserved):
            if peer:
                issue(end, other, '端口已与另一处接口确认连接，未自动补焊。', peer=peer)
            continue
        if not peer and end.identity in partners:
            continue
        mode = modes[end.job['id']]
        in_scope = bool(matching)
        if peer:handled.add(peer.identity)
        handled.add(end.identity)

        def recovered_marker(e):
            if peer is None:
                return None
            neighbour = peer if e is end else end
            recovered = recoveries.get((e.identity, named(neighbour.model.name)))
            return recovered[2] if recovered and recovered[1].identity == neighbour.identity else None

        def endpoint_rows(e):
            marker = recovered_marker(e)
            return [row for row in entry_by_id[e.job['id']][2] if row['kind'] not in WALL_KINDS and
                    row['source'] != 'split' and (math.dist(row['xyz_mm'],e.point)<.15
                                                or marker and marker.id in row['component_ids'])]

        def has_source_weld(e):
            return recovered_marker(e) is not None or has_explicit_weld_at(e.model, e.point)

        def eligible_owner(e):
            if not local_port_types:
                return e.fitting or modes[e.job['id']] == 'idf-auto'
            other_end = peer if e is end else end
            # Only the owning end must be unambiguous for local weld typing.
            return (references(e, other_end) and not e.port.get('unresolved_conditions')
                    and (e.fitting or e.part.kind == 'flange' or modes[e.job['id']] == 'idf-auto')
                    and (END_KIND[e.port['end_type']] != 'scw' or threaded_modes[e.job['id']] == 'ports'))

        candidates=[e for e in (end,peer) if e and eligible_owner(e)
                    and (not e.job.get('weld_table_authoritative') or endpoint_rows(e))]
        candidates = [e for e in candidates if modes[e.job['id']] != 'deal-end' or
                      named(other if e is end else end.model.name) in requested[e.identity]]
        def human_rows(e):
            return [r for r in endpoint_rows(e) if r.get('number_source') in {'manual','imported'} and r.get('number')]
        humans=[e for e in (end,peer) if e and human_rows(e)]
        source_owners = [e for e in (end,peer) if e and has_source_weld(e) and
                         (not e.job.get('weld_table_authoritative') or endpoint_rows(e))]
        kinds = {END_KIND.get(e.port['end_type']) for e in (end,peer) if e}
        kind = next((value for value in ('scw','sw','bw') if value in kinds), 'bw')
        if kind == 'scw' and not local_port_types:
            port_owners = [e for e in (end,peer) if e and threaded_modes[e.job['id']] == 'ports']
            if not (humans or source_owners or port_owners):
                continue
            candidates = [e for e in candidates if e in source_owners or e in port_owners]
        if not peer and not humans and (mode != 'deal-end' or not candidates):
            # A continuation callout names the neighbouring model. Only paired
            # ports justify inserting a new weld. IDF's explicit welds survive
            # independently when the local table is subsequently generated.
            if in_scope:
                unmatched(end, other, matching, tolerance)
            continue
        preserve_numbered_pair = len(humans) == 2
        if preserve_numbered_pair:
            if any(len(human_rows(e)) != 1 for e in humans):
                issue(end, other, '同一接口存在多个已编号焊口，无法唯一对应，请核对编号。', peer=peer)
                continue
            issue(end, other, '同一接口两侧均有人工或导入编号，已保留两侧原编号，汇总时计一个焊口。', peer=peer)
        require_named_ends = mode == 'idf-auto' or bool(peer and modes[peer.job['id']] == 'idf-auto')
        owner=humans[0] if humans else min(source_owners or candidates,
                                          key=lambda e:(receiver is not None and e is not receiver,
                                                        require_named_ends and e.part.kind == 'pipe',
                                                        named(e.model.name), e.part.line, e.job['id']),default=None)
        preserve_two = (peer and not local_port_types and mode == modes[peer.job['id']] == 'idf-auto'
                        and len(source_owners) == 2)
        owners = humans if preserve_numbered_pair else source_owners if preserve_two else [owner] if owner else []
        if not owners and (local_port_types or kind == 'scw'):
            continue
        if not peer and in_scope:
            retained = bool(owner and mode == 'deal-end' and len(coincident) == 1 and
                            not (references(coincident[0], end) or has_source_weld(coincident[0]) or human_rows(coincident[0])))
            unmatched(end, other, matching, tolerance, retained=retained)
        # Existing explicit welds keep their original ownership when the other end pairs.
        for e in (end,peer) if peer else ():
            if e in owners:continue
            adjacent = owner or (peer if e is end else end)
            duplicate = results[e.job['id']]
            duplicate['suppressed_ports'].append({'component_id':e.part.id,'xyz_mm':list(e.point),
                                                 'peer_job_id':adjacent.job['id']})
            for row in endpoint_rows(e):
                if row.get('number_source') not in {'manual','imported'}:
                    duplicate['suppressed'].append(row['weld_id'])
                    duplicate.setdefault('suppressed_links',{})[row['weld_id']]=adjacent.job['id']
        for owner in owners:
            neighbour=peer if owner is end else end
            owner_mode = modes[owner.job['id']]
            status = 'confirmed' if neighbour else 'fitting-end' if owner_mode == 'deal-end' else (
                'unmatched' if in_scope else 'neighbour-outside-scope')
            record={'component_id':owner.part.id,'xyz_mm':list(owner.point),'other_pipeline':neighbour.model.name if neighbour else other,
                    'status':status,'protocol':PROTOCOL, 'method':owner_mode,
                    'port':dict(owner.port, xyz_mm=list(owner.point)),'kind':kind,
                    'reused':has_source_weld(owner) or any(r['source']!='boundary' for r in endpoint_rows(owner))}
            marker = recovered_marker(owner)
            if marker:
                record.update(xyz_mm=list(marker.ports[0]), explicit_weld_component_id=marker.id,
                              kind=END_KIND[marker.skey.upper()],
                              pair_basis='explicit-weld-port-match')
            if receiver:
                record['pair_basis'] = 'matching-socket-and-plain-small-end'
            if local_port_types:
                local = resolvers[owner.job['id']].resolve([owner.part], owner.point)
                record.update(kind=local['kind'], pair_basis='local-port-type')
                issue(owner, neighbour.model.name, '两侧识别到的端型不同。', peer=neighbour, retained=True)
            if preserve_numbered_pair:
                existing, = human_rows(owner)
                record.update(xyz_mm=existing['xyz_mm'], kind=existing['kind'], reused=True)
            if neighbour:
                record['peer']={'job_id':neighbour.job['id'],'pipeline':neighbour.model.name,'component_id':neighbour.part.id,
                    'reference':neighbour.part.reference,'port':neighbour.port,'xyz_mm':list(neighbour.point)}
            results[owner.job['id']]['additions'].append(record)
            results[owner.job['id']]['reused']+=record['reused']
    for result in results.values():
        result['suppressed']=sorted(set(result['suppressed']))
        result['additions']=list({(r['component_id'],point_key(r['xyz_mm'],2)):r for r in result['additions']}.values())
    return results


def apply_end_plan(job, plan, refreshed, *, related_names=None):
    """Retain endpoints outside the refresh, including old saved pipe links."""
    def carry(record):
        peer_id = record.get('peer', {}).get('job_id')
        if peer_id in refreshed:
            return False
        if record.get('status') == 'confirmed' and peer_id is not None:
            return True
        if related_names is not None:
            return named(record['other_pipeline']) not in related_names
        return False

    carried = [record for record in job.get('end_weld_plan', []) if carry(record)]
    additions = {(r['component_id'], point_key(r['xyz_mm'],2)):r for r in [*carried, *plan['additions']]}
    links = {key: peer for key, peer in job.get('suppressed_end_links', {}).items() if peer not in refreshed}
    links.update(plan.get('suppressed_links', {}))
    suppressed = [port for port in job.get('suppressed_end_ports', []) if port['peer_job_id'] not in refreshed]
    ports = {(p['component_id'], point_key(p['xyz_mm'],2)):p for p in [*suppressed, *plan['suppressed_ports']]}
    report = job.get('end_weld_report', {})
    carried_notes = {(named(r['other_pipeline']), point_key(r['xyz_mm'], 2)) for r in carried
                     if additions[r['component_id'], point_key(r['xyz_mm'], 2)] is r}

    def updated_entries(key):
        kept = [item for item in report.get(key, []) if
                (named(item['other_pipeline']) not in related_names if related_names is not None else
                 (named(item['other_pipeline']), point_key(item['xyz_mm'], 2)) in carried_notes)]
        return [*kept, *plan.get(key, [])]

    job.update(end_weld_plan=list(additions.values()), suppressed_end_links=links,
               suppressed_end_welds=sorted(set(links) | set(plan['suppressed'])), suppressed_end_ports=list(ports.values()),
               end_weld_report={'protocol':PROTOCOL, 'issues':updated_entries('issues'), 'notes':updated_entries('notes'),
                                'reused':sum(record['reused'] for record in additions.values()),
                                'suppressed':len(links), 'added':len(additions)})


def end_plan_state(job, *, diagnostics=True):
    state = [
        job.get('end_weld_plan', []), job.get('suppressed_end_links', {}),
        job.get('suppressed_end_ports', []),
    ]
    if diagnostics:
        report = job.get('end_weld_report', {})
        state.extend((report.get('issues', []), report.get('notes', [])))
    return json.dumps(state, sort_keys=True)


def discard_unconfirmed_automatic_ends(job):
    """Upgrade provisional continuation welds stored by older releases."""
    original = job.get('end_weld_plan', [])
    if not original:
        return False
    edited = [row['xyz_mm'] for row in model_rows(job['welds']) if row.get('number_source') in {'manual','imported'}
              and row['kind'] not in WALL_KINDS and row['source'] != 'split']
    retained = [record for record in original if record.get('status') == 'confirmed' or
                record.get('status') == 'fitting-end' and end_weld_mode(job) == 'deal-end' or
                any(math.dist(record['xyz_mm'], point)<.15 for point in edited)]
    if len(retained) == len(original):
        return False
    job['end_weld_plan'] = retained
    report = job.get('end_weld_report')
    if report is not None:
        report.update(added=len(retained), reused=sum(record.get('reused', False) for record in retained))
    return True


def remove_adjacent_duplicates(job, rows):
    suppressed_ids = set(job.get('suppressed_end_welds', []))
    suppressed_ports = defaultdict(list)
    for port in job.get('suppressed_end_ports', []):
        suppressed_ports[port['component_id']].append(port['xyz_mm'])
    return [
        row for row in rows
        if row.get('number_source') in {'manual','imported'} or row['kind'] in WALL_KINDS or row['source']=='split' or
        (row['weld_id'] not in suppressed_ids and not any(
            math.dist(row['xyz_mm'], point)<.15 for component in row['component_ids']
            for point in suppressed_ports.get(component, ())))
    ]
