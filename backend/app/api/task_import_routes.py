from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from app.services.task_imports import get_report
from pydantic import BaseModel
from app.services import import_progress

router = APIRouter(prefix='/api/task-imports')


class ProgressInput(BaseModel):
    project_id:str


@router.post('/progress',status_code=201)
def begin_progress(payload:ProgressInput,request:Request):
    service=request.app.state.jobs
    service.projects.get(payload.project_id)
    return import_progress.start(service.store,payload.project_id)


@router.get('/progress/{key}')
def progress(key:str,request:Request):
    return import_progress.get(request.app.state.jobs.store,key)


@router.get('/{report_id}')
def report(report_id: str, request: Request):
    return get_report(request.app.state.jobs.store, report_id)


@router.get('/{report_id}/failures.csv')
def failures(report_id: str, request: Request):
    store = request.app.state.jobs.store
    get_report(store, report_id)
    return FileResponse(store.root/'task-imports'/report_id/'failures.csv', filename='导入失败清单.csv')
