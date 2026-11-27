from typing import Literal

from fastapi import APIRouter, Query, Request

from app.api.report_tables import table_download, table_page
from app.services.jobs import require_idle
from app.services.material_table import MaterialView, material_columns, material_table_rows

router = APIRouter(prefix='/api/jobs')


def material_table_download(service, jobs, view, file_format, search=''):
    title = '材料明细' if view == 'detail' else '材料表'
    widths = {'管线号1': 30, '元件编号': 24, '材料编码': 22, '备注（描述）': 64}
    return table_download(title, material_columns(view), material_table_rows(service, jobs, view),
                          file_format, widths, search=search)


@router.get('/{job_id}/material-table')
def material_table(job_id: str, request: Request, view: MaterialView = 'summary', search: str = '',
                   page: int = Query(1, ge=1), limit: int = Query(10, ge=1, le=100)):
    service = request.app.state.jobs
    with service.store.lock:
        job = service.store.get(job_id)
        rows = list(material_table_rows(service, [job], view))
    return {'view': view, **table_page(material_columns(view), rows, search, page, limit)}


@router.get('/{job_id}/material-table.{file_format}')
def download(job_id: str, file_format: Literal['csv', 'xlsx'], request: Request, view: MaterialView = 'summary',
             search: str = ''):
    service = request.app.state.jobs
    with service.store.lock:
        job = service.store.get(job_id)
        require_idle(job)
        return material_table_download(service, [job], view, file_format, search)
