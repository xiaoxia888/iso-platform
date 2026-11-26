"""Select the IDF component context for each native weld locator."""
import math
from app.domain.branches import is_wall_branch, WALL_KINDS


PRIORITY = {'weld': 0, 'olet': 1, 'elbow': 2, 'bend': 2, 'tee': 2, 'cross': 2,
            'flange': 3, 'cap': 3, 'valve': 4, 'pipe': 8}
WELD_LOCATOR_PROTOCOL = 'port-context-v4'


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
    owner = min(owners, key=lambda part: (PRIORITY.get(part.kind, 6), part.line), default=None)
    point = weld['xyz_mm']
    if owner and owner.kind == 'elbow' and owner.branch_ports and any(math.dist(port, point) < .15 for port in owner.run_ports):
        # The branched elbow's opening record puts both main-port locators at its center.
        tubes = [part for part in owners if part.kind == 'pipe' and len(part.ports) == 2
                 and part.idf_flags not in {'1100000', '1200000'}
                 and any(math.dist(port, point) < .15 for port in part.ports)]
        if len(tubes) == 1:
            return tubes[0]
    return owner


def needs_locator_update(model, welds, audit):
    components = {part.id: part for part in model.components}
    previous_owners = audit.get('weld_locator_owners', {})
    for weld in welds:
        if weld['location_status'] == 'manual':
            continue
        owner = locator_owner(weld, components)
        if not owner:
            continue
        if audit.get('weld_locator_protocol') == 'port-context-v2' and return_locator_line(owner, weld['xyz_mm']):
            return True
        previous = components.get(previous_owners.get(weld['weld_id'], {}).get('component_id'))
        if owner.kind == 'pipe' and previous and previous.kind == 'elbow' and previous.branch_ports:
            return True
    return False
