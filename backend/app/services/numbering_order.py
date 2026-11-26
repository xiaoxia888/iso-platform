"""Follow source-defined through ports, deferring offline legs as whole runs."""
from collections import defaultdict, deque

from app.domain.geometry import point_key, segment_distance
from app.domain.branches import WALL_KINDS

EXCLUDED = {'bolt', 'support', 'weld'}
REVIEW = '主管优先：无法确认闭环、回接或分支的主通道，已沿用默认顺序，请复核连接路线。'
BRANCH_REVIEW = '支管优先：无法从 IDF 确认分支连接路线，已按端口连接顺序编号。'
START_REVIEW = '已选的编号起点在当前焊口表中不可用，已按 IDF 连接顺序编号。'


def main_first_order(model, welds, default_order, *, bypass_only=False, branch_first=False, start_weld_id=None):
    fallback = default_order, [] if bypass_only else [BRANCH_REVIEW if branch_first else REVIEW]
    if bypass_only and sum(bool(part.branch_ports) for part in model.components) < 2:
        return fallback
    graph, at, attachments = defaultdict(list), defaultdict(list), defaultdict(list)
    roots, deferred_welds = set(), set()
    overrides = {}
    taps = [part.segments[0][1] for part in model.components if part.branch_ports]
    for row in welds:
        at[point_key(row.get('topology_port_mm', row['xyz_mm']), 1)].append(row)

    # At a zero-length wall fitting P3 can coincide with the mother tube.
    # The offline record interval identifies which incident components leave
    # by that port; coordinates alone would merge them into the main run.
    for part in model.components:
        if not part.branch_ports:
            continue
        center = point_key(part.segments[0][1], 1)
        for index, port in enumerate(part.branch_ports):
            if point_key(port, 1) != center:
                continue
            if index >= len(part.branch_ranges):
                return fallback
            start, stop = part.branch_ranges[index]
            consumers = [other for other in model.components if start < other.line < stop and
                         other.kind not in {'support', 'bolt'} and any(point_key(p, 1) == center for p in other.ports)]
            if stop <= start:
                return fallback
            root = ('branch', part.id, index+2)
            for other in consumers:
                key = other.id, center
                if key in overrides and overrides[key] != root:
                    return fallback
                overrides[key] = root

    def node(part, point):
        key = point_key(point, 1)
        return overrides.get((part.id, key), key)

    def edge(a, b, part, leg):
        if a == b:
            return
        identity = part.id, leg
        graph[a].append((part.line, leg, b, identity))
        graph[b].append((part.line, leg, a, identity))

    for part in model.components:
        if part.kind in EXCLUDED or not part.ports:
            continue
        if part.kind in {'tee', 'cross', 'olet'} and not part.run_ports:
            return fallback
        if part.branch_ports:
            center = node(part, part.segments[0][1])
            for leg, port in enumerate(part.run_ports):
                edge(node(part, port), center, part, leg)
            for leg, port in enumerate(part.branch_ports, 2):
                root = ('branch', part.id, leg)
                target = point_key(port, 1)
                roots.add(root)
                graph.setdefault(root, [])
                attachments[center].append((part.line, leg, root))
                if target != center:
                    edge(root, target, part, leg)
                if all(point_key(p, 1) == center for p in part.run_ports):
                    for row in at.get(center, []):
                        if part.id in row['component_ids'] and row['kind'] in WALL_KINDS:
                            at[root].append(row)
                            deferred_welds.add(row['weld_id'])
        elif part.kind == 'pipe' and len(part.ports) == 2:
            a, b = part.ports
            controls = {0.: a, 1.: b}
            for point in [row['xyz_mm'] for row in welds] + taps:
                gap, fraction = segment_distance(point, a, b)
                if gap <= .15 and 0 < fraction < 1:
                    controls[fraction] = point
            points = [controls[key] for key in sorted(controls)]
            for leg, (a, b) in enumerate(zip(points, points[1:])):
                edge(node(part, a), node(part, b), part, leg)
        else:
            if len(part.ports) > 2:
                return fallback
            for leg, (a, b) in enumerate(zip(part.ports, part.ports[1:])):
                edge(node(part, a), node(part, b), part, leg)

    # Detaching the side ports leaves through runs, including a bypass path
    # whose two ends are side ports on the same parent run.
    groups, owner = [], {}
    for seed in graph:
        if seed in owner:
            continue
        group, stack = set(), [seed]
        while stack:
            point = stack.pop()
            if point in group:
                continue
            group.add(point)
            stack.extend(item[2] for item in graph[point] if item[2] not in group)
        if any(len(graph[p]) > 2 for p in group):
            return fallback
        if sum(len(graph[p]) for p in group)//2 >= len(group):
            return fallback
        index = len(groups)
        groups.append(group)
        owner.update(dict.fromkeys(group, index))
    attached_runs = defaultdict(list)
    for center, entries in attachments.items():
        for _, _, root in entries:
            if center not in owner or root not in owner or owner[center] == owner[root]:
                return fallback
            attached_runs[owner[root]].append((center, root))

    has_bypass = False
    for connections in attached_runs.values():
        if len(connections) < 2:
            continue
        if len(connections) != 2:
            return fallback
        (first, start), (last, end) = connections
        if first == last or owner[first] != owner[last] or len(graph[start]) != 1 or len(graph[end]) != 1:
            return fallback
        has_bypass = True
    if bypass_only and not has_bypass:
        return fallback

    def source_key(point):
        return min(item[:2] for item in graph[point]), repr(point)

    main_runs = [group for group in groups if not group.intersection(roots)]
    main_runs.sort(key=lambda group: min(source_key(p) for p in group))
    pending = deque(min((p for p in group if len(graph[p]) == 1), key=source_key) for group in main_runs)
    if start_weld_id:
        start_points = [point for point in graph if any(row['weld_id'] == start_weld_id and
                        (point in roots or start_weld_id not in deferred_welds) for row in at.get(point, []))]
        if start_points:
            pending.appendleft(start_points[0])
        else:
            return fallback
    ordered, seen, visited_runs, visited = [], set(), set(), set()
    while pending:
        start = pending.popleft()
        if owner[start] in visited_runs:
            continue
        stack = [start]
        while stack:
            point = stack.pop()
            if point in visited:
                continue
            visited.add(point)
            visited_runs.add(owner[point])
            for row in sorted(at.get(point, []), key=lambda row: (row['weld_id'] != start_weld_id, row['weld_id'])):
                if row['weld_id'] not in seen and (point in roots or row['weld_id'] not in deferred_welds):
                    ordered.append(row)
                    seen.add(row['weld_id'])
            stack.extend(item[2] for item in sorted(graph[point], key=lambda item: item[:2], reverse=True)
                         if item[2] not in visited)
            branches = [root for _, _, root in sorted(attachments.get(point, [])) if owner[root] not in visited_runs]
            if branch_first:
                stack.extend(reversed(branches))
            else:
                pending.extend(branches)
    missing = [row for row in default_order if row['weld_id'] not in seen]
    if len(visited_runs) != len(groups):
        return fallback
    return fallback if missing else (ordered, [])
