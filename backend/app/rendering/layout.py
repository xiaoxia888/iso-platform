from __future__ import annotations

from collections import defaultdict
import math
from app.rendering.leaders import leaders_conflict, segment_hits_box
from app.rendering.label_geometry import outline,leader as outline_leader


def overlaps(a, b, margin=0.6):
    return a[0] < b[2]+margin and a[2]+margin > b[0] and a[1] < b[3]+margin and a[3]+margin > b[1]


def grid_cells(box):
    for x in range(int(box[0]//10), int(box[2]//10)+1):
        for y in range(int(box[1]//10), int(box[3]//10)+1):
            yield x, y


def plotted_text_ink(text_boxes, grid, strokes):
    ink = {}
    for box in text_boxes:
        left, bottom, right, top = box[0]-.25, box[1]-.25, box[2]+.25, box[3]+.25
        candidates = {bounds for cell in grid_cells((left, bottom, right, top)) for bounds in grid[cell]}
        ink[box] = [segment for bounds in candidates
                    if left <= bounds[0] and bottom <= bounds[1] and bounds[2] <= right and bounds[3] <= top
                    for segment in strokes.get(bounds, ())]
    return ink


def leader_text_collisions(leader, text_boxes, ink):
    if not ink:
        return sum(segment_hits_box(leader, box, .25) for box in text_boxes)
    start, end = leader
    length = math.dist(start, end)
    # The leader starts on the weld symbol. Test the exposed part against the
    # actual ink inside a rotated or OCR-derived text bounding box.
    fraction = min(1., 1.2/length) if length else 0.
    exposed = ([a+(b-a)*fraction for a, b in zip(start, end)], end)
    return sum(segment_hits_box(leader, box, .25) and (
        not ink.get(box) or any(leaders_conflict(exposed, stroke, clearance=.26) for stroke in ink[box])
    ) for box in text_boxes)


def label_pen_collisions(box, obstacles, strokes, text_ink):
    collisions = 0
    for other in obstacles:
        ink = strokes.get(other) or text_ink.get(other)
        collisions += (any(segment_hits_box(line, box, .2) for line in ink)
                       if ink else overlaps(box, other, .2))
    return collisions


def place_labels(sheet, welds):
    """Reserve readable label boxes; never silently drop an unplaceable label."""
    grid = defaultdict(list)
    avoid_crossings = sheet.plot_patch is not None
    strokes = defaultdict(list)
    for a, b in sheet.plot.segments:
        box = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        if avoid_crossings:
            strokes[box].append((a, b))
        for cell in grid_cells(box):
            grid[cell].append(box)
    for box in sheet.plot.text_boxes:
        for cell in grid_cells(box):
            grid[cell].append(box)
    placements, occupied = [], []
    directions = sheet.plot_patch.weld_leader_directions if avoid_crossings else {}
    page_welds = [weld for weld in welds if weld.get('number') and weld['location'] and weld['location']['page'] == sheet.number]
    roots = [(weld['location']['x_mm'], weld['location']['y_mm']) for weld in page_welds]
    text_ink = plotted_text_ink(sheet.plot.text_boxes, grid, strokes) if avoid_crossings else {}
    for weld in page_welds:
        location = weld['location']
        x, y = location['x_mm'], location['y_mm']
        split = weld.get('source') == 'split'
        preferred = directions.get((x, y)) if split else None
        check_leader = avoid_crossings or split
        clear_score = (0,) * (6 if preferred else 5 if split else 4 if check_leader else 3)
        shape,width,height=outline(weld)
        nearby = [(px-x, py-y) for px, py in roots if 0 < math.hypot(px-x, py-y) <= 2.]
        candidates = []
        # Preserve the compact placements on clear drawings, then widen/densify
        # the search when the initial positions cover the drawing or turn back
        # towards another nearby anchor. Prefer extra space for cut drawings
        # when the compact placements cross existing text or other leaders.
        wide_radii = (11, 18, 26, 36, 48, 64, 84)
        searches = [((11, 18, 26, 36), 12), (wide_radii, 36)]
        if split:
            searches.append((wide_radii, 120))
        for radii, steps in searches:
            if any(item[0][:len(clear_score)] == clear_score for item in candidates):
                break
            for radius, index in ((radius, index) for radius in radii for index in range(steps)):
                angle = math.pi*2*index/steps
                cx, cy = x+math.cos(angle)*radius, y+math.sin(angle)*radius
                box = (cx-width/2, cy-height/2, cx+width/2, cy+height/2)
                if box[0] < 4 or box[1] < 4 or box[2] > sheet.plot.width_mm-4 or box[3] > sheet.plot.height_mm-4:
                    continue
                if any(overlaps(box, previous) for previous in occupied):
                    continue
                if segment_hits_box([(x, y), (x, y)], box, 1.):
                    continue
                obstacles = {other for cell in grid_cells(box) for other in grid[cell]}
                if split and avoid_crossings:
                    collisions = label_pen_collisions(box, obstacles, strokes, text_ink)
                else:
                    collisions = sum(overlaps(box, other, .2) for other in obstacles)
                covered_roots = sum(segment_hits_box((root, root), box, 1.) for root in roots)
                towards_neighbor = sum((cx-x)*dx+(cy-y)*dy > 1e-8 for dx, dy in nearby)
                leader = outline_leader((x,y),(cx,cy),box,shape)
                crossings = sum(segment_hits_box(leader, item['box']) + segment_hits_box(item['leader'], box)
                                + (avoid_crossings and leaders_conflict(leader, item['leader']))
                                for item in placements if not item.get('error'))
                text_collisions = leader_text_collisions(leader, sheet.plot.text_boxes, text_ink if split else {})
                dimension_side = int(preferred is not None and (cx-x)*preferred[0]+(cy-y)*preferred[1] <= 0.)
                scores = (text_collisions, crossings, towards_neighbor) if split else (
                    towards_neighbor, crossings+text_collisions, 0)
                score = (covered_roots, collisions, *scores, dimension_side, radius)
                candidates.append((score, cx, cy, box, leader, crossings, text_collisions))
        if not candidates:
            placements.append({'weld_id': weld['weld_id'], 'number': weld['number'], 'error': '图页没有足够空间排布编号。'})
            continue
        score, cx, cy, box, leader, box_crossings, text_collisions = min(candidates)
        occupied.append(box)
        placements.append({'weld_id': weld['weld_id'], 'number': weld['number'], 'root': [x, y],
                           'center': [cx, cy], 'box': list(box), 'shape':shape,'overlap': bool(score[0] or score[1]),
                           'leader': leader, 'leader_conflicts': box_crossings,
                           'leader_text_overlap': text_collisions > 0,
                           'classification': weld['classification'], 'location_status': weld['location_status']})
    return placements
