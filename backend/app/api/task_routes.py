from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from app.api.schemas import Revision
from app.domain.models import InputError
from app.services.task_inputs import remove_owned_directory

router = APIRouter(prefix='/api/tasks')


class TaskAction(Revision):
    job_ids: list[str] | None = Field(default=None, max_length=1000)


@router.get('')
def list_tasks(request: Request, search: str='', project_id: str='', status: Literal['active','deleted']='active',
               page: int=Query(default=1,ge=1), limit: int=Query(default=10,ge=1,le=100)):
    return request.app.state.tasks.page(search,project_id,status,page,limit)


@router.post('',status_code=201)
async def create_task(request: Request):
    tasks = request.app.state.tasks
    form = await request.form(max_files=5000, max_fields=10)
    mode, project_id, title = str(form.get('mode','')), str(form.get('project_id') or 'default'), str(form.get('title') or '')
    tasks.jobs.projects.get(project_id)
    key, inputs = tasks.inputs(mode)
    progress_id=str(form.get('progress_id') or '')
    from app.services.import_progress import update as update_progress, validate as validate_progress
    progress_valid=False
    uploads = form.getlist('files')
    try:
        if progress_id:
            validate_progress(tasks.store,progress_id,project_id)
            progress_valid=True
            update_progress(tasks.store,progress_id,status='running',phase='receiving',batch_id=key)
        if not uploads:raise InputError('请选择 IDF 文件或文件夹。')
        for upload in uploads:
            if not hasattr(upload,'filename'):raise InputError('源文件表单无效。')
            await inputs.add_upload(upload)
        if str(form.get('allow_partial', '')).lower() == 'true':
            from app.services.task_imports import import_staged
            try:
                ignored = int(str(form.get('ignored_count') or 0))
            except ValueError:
                raise InputError('忽略文件数无效。')
            progress=(lambda **values:update_progress(tasks.store,progress_id,**values)) if progress_id else None
            return await run_in_threadpool(import_staged, tasks, key, inputs, project_id, title,
                                          str(form.get('zone_id') or '') or None, ignored, progress)
        return await run_in_threadpool(tasks.create_staged,key,inputs,project_id,title,str(form.get('zone_id') or '') or None)
    except Exception as error:
        if progress_valid:
            update_progress(tasks.store,progress_id,status='failed',phase='failed',error=str(error) if isinstance(error,InputError) else '导入未完成，请重试。')
        remove_owned_directory(inputs.directory.parent,tasks.store.root/'tasks')
        raise
    finally:
        for upload in uploads:
            if hasattr(upload,'close'):await upload.close()


@router.post('/example',status_code=201)
def create_example(request: Request, project_id: str | None=None,zone_id:str|None=None):
    directory = Path(__file__).resolve().parents[3]/'examples/100-B-2'
    return request.app.state.tasks.create('paired',[(path.name,path.read_bytes()) for path in sorted(directory.iterdir()) if path.is_file()],project_id,zone_id=zone_id)


@router.get('/{task_id}')
def get_task(task_id: str, request: Request):
    return request.app.state.tasks.get(task_id)


@router.delete('/{task_id}')
def delete_task(task_id: str, payload: Revision, request: Request):
    return request.app.state.tasks.delete(task_id,payload.revision)


@router.post('/{task_id}/restore')
def restore_task(task_id: str, payload: Revision, request: Request):
    return request.app.state.tasks.restore(task_id,payload.revision)


@router.post('/{task_id}/parse',status_code=202)
@router.post('/{task_id}/draw',status_code=202)
@router.post('/{task_id}/classify',status_code=202)
def run_task(task_id: str, payload: TaskAction, request: Request):
    return request.app.state.tasks.submit(task_id,request.url.path.rsplit('/',1)[-1],payload.revision,payload.job_ids)


@router.get('/{task_id}/files/{filename}')
def download_task(task_id: str, filename: str, request: Request):
    return FileResponse(request.app.state.tasks.artifact(task_id,filename),filename=filename)
