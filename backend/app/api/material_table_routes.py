from fastapi import APIRouter, Query, Request

from app.api.report_tables import table_download, table_page
from app.services.jobs import require_idle
from app.services.material_table import MaterialView, material_columns, material_table_rows

router = APIRouter(prefix='/api/jobs')


def material_table_download(service, jobs, view, search=''):
    title = '材料明细' if view == 'detail' else '材料表'
    return table_download(title, material_columns(view), material_table_rows(service, jobs, view), 'csv', {}, search=search)


@router.get('/{job_id}/material-table')
def material_table(job_id: str, request: Request, view: MaterialView = 'summary', search: str = '',
                   page: int = Query(1, ge=1), limit: int = Query(10, ge=1, le=100)):
    service = request.app.state.jobs
    with service.store.lock:
        job = service.store.get(job_id)
        rows = list(material_table_rows(service, [job], view))
    return {'view': view, **table_page(material_columns(view), rows, search, page, limit)}


@router.get('/{job_id}/material-table.csv')
def download(job_id: str, request: Request, view: MaterialView = 'summary', search: str = ''):
    service = request.app.state.jobs
    with service.store.lock:
        job = service.store.get(job_id)
        require_idle(job)
        return material_table_download(service, [job], view, search=search)
