"""Report physical straight-pipe cut lengths using the saved stock cuts."""
from collections import Counter
from itertools import count
import json
from pathlib import Path

from app.domain.connections import dn_mm
from app.domain.geometry import stable_id
from app.domain.models import InputError
from app.services.components.state import job_unit
from app.services.material_pieces import material_inventory
from app.services.stock_clearance import counted_tube

CUT_COLUMNS = ('件号', '切割长度(mm)', 'DN(mm)', '备注')
SCOPE_COLUMNS = ('管线号', *CUT_COLUMNS, '单元号')


def cut_table_rows(service, jobs, *, include_pipeline=False):
    for job in jobs:
        context = {'管线号': job['name'], '单元号': job_unit(job)} if include_pipeline else {}
        cut_result = (job.get('result') or {}).get('pipe_cuts', {})
        report = {}
        if job.get('artifact_dir') and (cut_result.get('verified_table') or
                                       (job.get('mode') == 'paired' and cut_result.get('native') and cut_result.get('count'))):
            try:
                report = json.loads((Path(job['artifact_dir'])/'pipe-cuts.json').read_bytes())
            except (OSError, ValueError):
                pass
        if cut_result.get('verified_table') and (printed := report.get('table_rows')):
            for row in printed:
                remark = row['remark']
                if job.get('idf_sections'):
                    remark = ' · '.join(filter(None, (f'第 {row["page"]} 页', remark)))
                yield {'id': stable_id(job['id'], row['page'], row['piece']),
                       'cells': {**context, '件号': row['piece'], '切割长度(mm)': row['length_mm'],
                                 'DN(mm)': row['dn_mm'], '备注': remark}}
            continue
        try:
            model = service.load_model(job)
        except OSError as error:
            raise InputError(f'管线 {job["name"]} 的 IDF 源文件无法读取。') from error
        # Split rows can be matched exactly even when the rest of the original table needs review.
        drawn = {(row['physical_key'], row['dn_mm'], row['length_mm']): row['piece'][1:-1]
                 for row in report.get('drawing_pieces', ()) if row.get('physical_key')}
        reserved = set(drawn.values())
        available_numbers = (number for number in count(1) if str(number) not in reserved)
        piece_numbers = {}
        for piece, bore, remark in measured_pieces(model, job):
            length = round(piece.quantity)
            number = drawn.get((piece.physical_key, bore, length))
            if number is None:
                # Use the stock identity and unrounded length to group like EP3D.
                part = piece.part
                stock = model.materials[part.material]
                group = (piece.code, part.spec, part.bore, stock.get('description', ''),
                         tuple(sorted(part.end_types.items())), round(piece.quantity, 4))
                if group not in piece_numbers:
                    piece_numbers[group] = next(available_numbers)
                number = piece_numbers[group]
            cells = {**context, '件号': number, '切割长度(mm)': length,
                     'DN(mm)': bore, '备注': remark}
            yield {'id': stable_id(job['id'], piece.key), 'cells': cells}


def measured_pieces(model, job, *, pieces=None):
    if pieces is None:
        cuts = (job.get('segmentation') or {}).get('cuts', ())
        pieces = material_inventory(model, job['welds'], cuts=cuts)
    numbers = {row['weld_id']: row.get('number', '') for row in job['welds']}
    seen = set()
    for piece in pieces:
        if not counted_tube(piece.part) or piece.key in seen:
            continue
        seen.add(piece.key)
        end_numbers = dict.fromkeys(numbers.get(key) or '待编号' for key in piece.split_weld_ids)
        remark = '分段焊口 ' + ' / '.join(end_numbers) if end_numbers else ''
        yield piece, dn_mm(piece.part.bore, model.bore_unit), remark


def verified_printed_table(model, job, rows, *, measured=None):
    """Check the delivered table against the physical cut inventory before linking it."""
    if not rows or len({(row['page'], row['piece']) for row in rows}) != len(rows):
        return []
    measured = list(measured_pieces(model, job) if measured is None else measured)
    if len(measured) != len(rows):
        return []
    if Counter(bore for _, bore, _ in measured) != Counter(row['dn_mm'] for row in rows):
        return []
    indexed = sorted(enumerate(rows), key=lambda pair: (pair[1]['dn_mm'], pair[1]['length_mm']))
    measured.sort(key=lambda item: (item[1], item[0].quantity))
    for (_, row), (piece, _, _) in zip(indexed, measured):
        if abs(row['length_mm']-piece.quantity) > 1.01:
            return []
    published = list(rows)
    for (index, row), (_, bore, _) in zip(indexed, measured):
        possible = {remark for piece, size, remark in measured
                    if size == bore and abs(row['length_mm']-piece.quantity) <= 1.01}
        published[index] = {**row, 'remark': row.get('remark') or (possible.pop() if len(possible) == 1 else '')}
    return published
