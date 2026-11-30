from __future__ import annotations

from collections import defaultdict
import math
from app.rendering.leaders import leaders_conflict, segment_hits_box
from app.rendering.label_geometry import outline,leader as outline_leader


def overlaps(a, b, margin=0.6):
    return a[0] < b[2]+margin and a[2]+margin > b[0] and a[1] < b[3]+margin and a[3]+margin > b[1]


def place_labels(sheet, welds):
    """Reserve readable label boxes; never silently drop an unplaceable label."""
    grid = defaultdict(list)
    boxes = [(min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])) for a, b in sheet.plot.segments]
    for box in boxes+sheet.plot.text_boxes:
        for x in range(int(box[0]//10), int(box[2]//10)+1):
            for y in range(int(box[1]//10), int(box[3]//10)+1):
                grid[x, y].append(box)
    placements, occupied = [], []
    avoid_crossings = sheet.plot_patch is not None
    directions = sheet.plot_patch.weld_leader_directions if avoid_crossings else {}
    page_welds = [weld for weld in welds if weld.get('number') and weld['location'] and weld['location']['page'] == sheet.number]
    roots = [(weld['location']['x_mm'], weld['location']['y_mm']) for weld in page_welds]
    for weld in page_welds:
        location = weld['location']
        x, y = location['x_mm'], location['y_mm']
        preferred = directions.get((x, y)) if weld.get('source') == 'split' else None
        clear_score = (0,) * (5 if preferred else 4 if avoid_crossings else 3)
        shape,width,height=outline(weld)
        nearby = [(px-x, py-y) for px, py in roots if 0 < math.hypot(px-x, py-y) <= 2.]
        candidates = []
        # Preserve the compact placements on clear drawings, then widen/densify
        # the search when the initial positions cover the drawing or turn back
        # towards another nearby anchor. Prefer extra space for cut drawings
        # when the compact placements cross existing text or other leaders.
        for radii, steps in (((11, 18, 26, 36), 12), ((11, 18, 26, 36, 48, 64, 84), 36)):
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
                obstacles = set()
                for gx in range(int(box[0]//10), int(box[2]//10)+1):
                    for gy in range(int(box[1]//10), int(box[3]//10)+1):
                        obstacles.update(grid[gx, gy])
                collisions = sum(overlaps(box, other, .2) for other in obstacles)
                covered_roots = sum(segment_hits_box((root, root), box, 1.) for root in roots)
                towards_neighbor = sum((cx-x)*dx+(cy-y)*dy > 1e-8 for dx, dy in nearby)
                leader = outline_leader((x,y),(cx,cy),box,shape)
                crossings = sum(segment_hits_box(leader, item['box']) + segment_hits_box(item['leader'], box)
                                + (avoid_crossings and leaders_conflict(leader, item['leader']))
                                for item in placements if not item.get('error'))
                text_collisions = sum(segment_hits_box(leader, other, .25) for other in sheet.plot.text_boxes)
                dimension_side = int(preferred is not None and (cx-x)*preferred[0]+(cy-y)*preferred[1] <= 0.)
                score = (covered_roots, collisions, towards_neighbor, crossings+text_collisions, dimension_side, radius)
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
