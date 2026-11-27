from typing import Literal

from fastapi import APIRouter, Query, Request

from app.api.report_tables import table_download, table_page
from app.services.cut_table import CUT_COLUMNS, SCOPE_COLUMNS, cut_table_rows
from app.services.jobs import require_idle

router = APIRouter(prefix='/api/jobs')


def cut_table_download(service, jobs, file_format, search=''):
    include_pipeline = len(jobs) > 1
    columns = SCOPE_COLUMNS if include_pipeline else CUT_COLUMNS
    rows = cut_table_rows(service, jobs, include_pipeline=include_pipeline)
    widths = {'管线号': 30, '切割长度(mm)': 17, '备注': 40}
    return table_download('切管表', columns, rows, file_format, widths, search=search)


@router.get('/{job_id}/cut-table')
def cut_table(job_id: str, request: Request, search: str = '',
              page: int = Query(1, ge=1), limit: int = Query(10, ge=1, le=100)):
    service = request.app.state.jobs
    with service.store.lock:
        job = service.store.get(job_id)
        rows = list(cut_table_rows(service, [job]))
    return table_page(CUT_COLUMNS, rows, search, page, limit)


@router.get('/{job_id}/cut-table.{file_format}')
def download(job_id: str, file_format: Literal['csv', 'xlsx'], request: Request, search: str = ''):
    service = request.app.state.jobs
    with service.store.lock:
        job = service.store.get(job_id)
        require_idle(job)
        return cut_table_download(service, [job], file_format, search)
