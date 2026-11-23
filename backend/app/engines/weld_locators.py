"""Select the IDF component context for each native weld locator."""
import math
from app.domain.branches import is_wall_branch, WALL_KINDS


PRIORITY = {'weld': 0, 'olet': 1, 'elbow': 2, 'bend': 2, 'tee': 2, 'cross': 2,
            'flange': 3, 'cap': 3, 'valve': 4, 'pipe': 8}
WELD_LOCATOR_PROTOCOL = 'port-context-v3'


def return_locator_line(component, point):
    if (component.kind in {'tee', 'cross'} and component.run_return_line and component.run_ports
            and not is_wall_branch(component) and math.dist(component.run_ports[-1], point) < .15):
        return component.run_return_line
    return None


def locator_owner(weld, components):
    owners = [components[key] for key in weld['component_ids'] if key in components]
    if weld['kind'] in WALL_KINDS and any(is_wall_branch(part) for part in owners):
        # A 149/-73 locator is interpreted within its current IDF component.
        # Root and branch-end markers on the same olet collapse onto one HIT
        # point in PDMS 12.1. Anchor the root to the adjoining host pipe instead.
        hosts = [part for part in owners if not is_wall_branch(part) and
                 any(math.dist(point, weld['xyz_mm']) < .15 for point in part.ports)]
        if not hosts:
            return None
        return min(hosts, key=lambda part: (part.kind != 'pipe',
                   math.dist(part.ports[-1], weld['xyz_mm']) >= .15, part.line))
    return min(owners, key=lambda part: (PRIORITY.get(part.kind, 6), part.line)) if owners else None


def has_return_locators(model, welds):
    components = {part.id: part for part in model.components}
    for weld in welds:
        if weld['location_status'] == 'manual':
            continue
        owner = locator_owner(weld, components)
        if owner and return_locator_line(owner, weld['xyz_mm']):
            return True
    return False
