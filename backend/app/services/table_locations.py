"""Use a confirmed drawing anchor to attach an imported label to model geometry."""
import math

from app.domain.location_state import effective_location_status
from app.domain.models import InputError
from app.domain.weld_table import coordinate_text
from app.services.components.build import build_objects
from app.services.components.locating import locate_objects
from app.services.components.state import job_unit
from app.services.end_welds import remove_adjacent_duplicates
from app.services.idf_section_drawings import locate_sections
from app.services.locating import locate_welds
from app.services.weld_imports import model_welds_for_import


def unique_anchor(candidates, location):
    point = location['x_mm'], location['y_mm']
    matches = [row for row in candidates if effective_location_status(row) == 'located'
               and (anchor := row.get('location')) and anchor['page'] == location['page']
               and math.dist(point, (anchor['x_mm'], anchor['y_mm'])) <= 1.]
    return matches[0] if len(matches) == 1 else None


def bind_imported_weld(service, job, row):
    """Keep the clicked paper location and fill 3D fields when the model agrees."""
    imported = next((item for item in job['imported_rows'] if item.get('weld_id') == row['weld_id']), None)
    if not imported:
        return False
    try:
        model, sheets = service.load(job)
        welds = remove_adjacent_duplicates(job, model_welds_for_import(model, job, service.materials.resolver()))
        audit = job.get('engine_audit', {})
        if audit.get('section_pages'):
            locate_sections(model, sheets, welds, [], job['idf_sections'], audit)
        else:
            locate_welds(model, sheets, welds, audit.get('weld_references'))
    except (InputError, OSError):
        return False
    match = unique_anchor([weld for weld in welds if not row['kind'] or row['kind'] == weld['kind']], row['location'])
    if not match or any(weld['weld_id'] == match['weld_id'] for weld in job['welds']):
        return False
    if job.get('numbering_start_weld_id') == row['weld_id']:
        job['numbering_start_weld_id'] = match['weld_id']
    for key in ('weld_id', 'kind', 'xyz_mm', 'component_ids', 'component_refs'):
        row[key] = match[key]
    imported.update(weld_id=row['weld_id'], xyz_mm=row['xyz_mm'])
    imported['cells'].update(焊接类型=row['kind'], 焊点位置=coordinate_text(row['xyz_mm']))
    return True


def bind_imported_component(service, job, row):
    kind = row['object_type']
    overrides = job.get('component_table_overrides', {}).get(kind, {}).get('rows', [])
    index = next((index for index, item in enumerate(overrides) if item['object_id'] == row['object_id']), None)
    if index is None:
        return
    try:
        model, sheets = service.load(job)
        objects = [item for item in build_objects(model, unit_no=job_unit(job)) if item['object_type'] == kind]
        audit = job.get('engine_audit', {})
        if audit.get('section_pages'):
            locate_sections(model, sheets, [], objects, job['idf_sections'], audit)
        else:
            locate_objects(model, sheets, objects, audit)
    except (InputError, OSError):
        return
    match = unique_anchor(objects, row['location'])
    if not match or any(item['object_id'] == match['object_id'] for item in job['component_objects']):
        return
    original = overrides[index]
    cells = dict(match['cells'])
    cells.update({key: value for key, value in original['cells'].items() if value != ''})
    overrides[index] = dict(match, number=original['number'], sequence=original['sequence'], cells=cells)
    row['object_id'] = match['object_id']
