from typing import Literal
from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.api.schemas import PdmsInstallation, Revision
from app.domain.templates import template_catalog
from app.services.projects import ProjectInput

router=APIRouter(prefix='/api')


class ProjectSelection(Revision):
    project_id: str = Field(min_length=1,max_length=100)


@router.get('/pdms-projects')
def pdms_projects(request: Request):
    return local_projects(request.app.state.jobs.settings.value.get('install'))


@router.post('/pdms-projects')
def inspect_pdms_installation(payload: PdmsInstallation):
    return local_projects(payload.install)


def local_projects(install):
    from app.engines.pdms import validate_install
    from app.engines.pdms_environment import installed_projects

    return {'items': installed_projects(validate_install(install)) if install else []}


@router.get('/projects')
def projects(request: Request, page: int | None=Query(default=None,ge=1), limit: int=Query(default=10,ge=1,le=100), search: str='', status: Literal['all','enabled','disabled']='all', include_deleted: bool=False):
    service=request.app.state.jobs
    if page is not None:
        return dict(service.projects.page(search,status,page,limit), templates=template_catalog())
    return {'items':service.projects.list(include_deleted),'templates':template_catalog()}


@router.post('/projects',status_code=201)
def create_project(payload: ProjectInput,request: Request):
    return request.app.state.jobs.projects.save(payload)


@router.put('/projects/{project_id}')
def save_project(project_id: str,payload: ProjectInput,request: Request):
    return request.app.state.jobs.projects.save(payload,project_id)


@router.delete('/projects/{project_id}')
def delete_project(project_id: str,payload: Revision,request: Request):
    return request.app.state.jobs.projects.delete(project_id,payload.revision)


@router.put('/jobs/{job_id}/project')
def apply_project(job_id: str,payload: ProjectSelection,request: Request):
    return request.app.state.jobs.apply_project(job_id,payload.project_id,payload.revision)


@router.post('/jobs/{job_id}/material-check')
def check_materials(job_id: str,payload: Revision,request: Request):
    return request.app.state.jobs.refresh_materials(job_id,payload.revision)

class Pull(BaseModel):
    refs:list[str]=Field(min_length=1,max_length=2000)

@router.post('/projects/{project_id}/pdms/read')
def read(project_id:str,request:Request):
    from app.services.pdms_sync import inspect
    from app.services.pdms_sync_state import PdmsSyncState
    service=request.app.state.jobs
    project=service.projects.get(project_id)
    rows=inspect(service,project)
    state=PdmsSyncState(service.store,project)
    state.reconcile_removed()
    states=state.listing(rows)
    return {'items':[dict(row,sync=states[row['ref']]) for row in rows],
            'source_format':'idf', 'inventory_scope':'site-zone-pipe'}

@router.get('/projects/{project_id}/pdms/status')
def pdms_status(project_id:str,request:Request):
    from app.services.pdms_sync_state import PdmsSyncState
    service=request.app.state.jobs
    return {'items':PdmsSyncState(service.store,service.projects.get(project_id)).listing()}

@router.get('/projects/{project_id}/pdms/log')
def pdms_log(project_id:str,request:Request,ref:str=Query(min_length=1,max_length=200)):
    from app.services.pdms_sync_state import PdmsSyncState
    service=request.app.state.jobs
    path=PdmsSyncState(service.store,service.projects.get(project_id)).log(ref)
    return FileResponse(path,media_type='text/plain; charset=utf-8',filename='pdms-engine.log')

@router.post('/projects/{project_id}/pdms/pull')
def pull(project_id:str,request:Request,payload:Pull):
    from app.services.pdms_sync import pull
    return pull(request.app.state.jobs,request.app.state.tasks,request.app.state.jobs.projects.get(project_id),payload.refs)
