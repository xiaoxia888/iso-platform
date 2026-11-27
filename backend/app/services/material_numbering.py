"""Number physical material instances using an independent project counter per stock code."""
from collections import defaultdict

from app.domain.weld_table import MATERIAL_NUMBER_FIELDS
from app.services.material_pieces import material_pieces
from app.services.storage import timestamp
from app.services.weld_details import enrich_welds
from app.services.weld_imports import overlay_imported_fields


def bind_material_numbers(welds, pieces, numbers):
    for row in welds:
        for field in MATERIAL_NUMBER_FIELDS:
            row['details'].pop(field, None)
        for field, side in zip(MATERIAL_NUMBER_FIELDS, row.get('sides', ())):
            key, _ = pieces.get(side.get('physical_key'), ('', ''))
            if key in numbers:
                row['details'][field] = numbers[key]


def prepare_material_numbering(job, model, resolver, dimensions):
    welds = job['welds']
    cuts = (job.get('segmentation') or {}).get('cuts', ())
    # Recompute the side bindings for saved jobs that predate oriented tube spans.
    enrich_welds(model, welds, resolver, dimensions, cuts=cuts)
    overlay_imported_fields(welds)
    job['_material_pieces'] = material_pieces(model, welds, cuts=cuts)


def save_material_numbering(database, job, pieces):
    previous = job.get('material_piece_numbers', {})
    eligible = dict(pieces.values())
    numbers = {key: previous[key] for key in eligible if key in previous}
    missing = defaultdict(list)
    for key, code in eligible.items():
        if key not in numbers:
            missing[code].append(key)
    for code, keys in missing.items():
        count = len(keys)
        last, = database.execute("""
            INSERT INTO material_number_counters (project_id, code, last_number) VALUES (?, ?, ?)
            ON CONFLICT(project_id, code) DO UPDATE SET last_number=last_number+excluded.last_number
            RETURNING last_number
        """, (job['project_id'], code, count)).fetchone()
        for sequence, key in enumerate(keys, last - count + 1):
            numbers[key] = f'{code}-{sequence}'
    bind_material_numbers(job['welds'], pieces, numbers)
    job['material_piece_numbers'] = numbers
    job['revision'] += 1
    job['events'] = (job['events'] + [{'time': timestamp(),
        'message': f'已核对 {len(numbers)} 件材料元件的编号，新增 {sum(map(len, missing.values()))} 个编号。'}])[-100:]
