"""Report physical straight-pipe cut lengths using the saved stock cuts."""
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
        try:
            model = service.load_model(job)
        except OSError as error:
            raise InputError(f'管线 {job["name"]} 的 IDF 源文件无法读取。') from error
        cuts = (job.get('segmentation') or {}).get('cuts', ())
        numbers = {row['weld_id']: row.get('number', '') for row in job['welds']}
        context = {'管线号': job['name'], '单元号': job_unit(job)} if include_pipeline else {}
        seen = set()
        piece_numbers = {}
        for piece in material_inventory(model, job['welds'], cuts=cuts):
            part = piece.part
            if not counted_tube(part) or piece.key in seen:
                continue
            seen.add(piece.key)
            # Use the stock identity and unrounded length to group like EP3D.
            stock = model.materials[part.material]
            group = (piece.code, part.spec, part.bore, stock.get('description', ''),
                     tuple(sorted(part.end_types.items())), round(piece.quantity, 4))
            number = piece_numbers.setdefault(group, len(piece_numbers) + 1)
            end_numbers = dict.fromkeys(numbers.get(key) or '待编号' for key in piece.split_weld_ids)
            remark = '分段焊口 ' + ' / '.join(end_numbers) if end_numbers else ''
            cells = {**context, '件号': number, '切割长度(mm)': round(piece.quantity),
                     'DN(mm)': dn_mm(part.bore, model.bore_unit), '备注': remark}
            yield {'id': stable_id(job['id'], piece.key), 'cells': cells}
