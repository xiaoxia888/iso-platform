"""Checks shared by task presentation and drawing submission."""
import math
from app.domain.branches import WALL_KINDS


def branch_location_conflicts(welds):
    conflicts = []
    for root in welds:
        location = root.get('location')
        if root['kind'] not in WALL_KINDS or not location or root.get('location_status') == 'manual':
            continue
        owners = set(root['component_ids'])
        for end in welds:
            other = end.get('location')
            if end is root or not other or end.get('location_status') == 'manual' or not owners.intersection(end['component_ids']):
                continue
            if location['page'] == other['page'] and math.dist(root['xyz_mm'],end['xyz_mm']) > .15 and math.hypot(location['x_mm']-other['x_mm'],location['y_mm']-other['y_mm']) < .05:
                conflicts.append({'root':root['weld_id'],'end':end['weld_id'],'numbers':[root['number'],end['number']]})
    return conflicts
