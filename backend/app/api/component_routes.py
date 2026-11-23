from typing import Literal
from fastapi import APIRouter,Request,Query
from fastapi.responses import StreamingResponse
from pydantic import Field
from app.api.schemas import Revision,Location
from app.services.components.queries import object_page,object_csv
from app.services.components.editing import edit_object,renumber_objects

router=APIRouter()
@router.delete('/api/jobs/{job_id}')
def remove(job_id:str,payload:Revision,request:Request):
    from app.services.pipelines import delete
    return delete(request.app.state.jobs,job_id,payload.revision)
ObjectType=Literal['valve','flange','support']

class ObjectUpdate(Revision):
    number:str|None=Field(default=None,max_length=80)
    location:Location|None=None

class NumberingAction(Revision):
    object_type:ObjectType
    enabled:bool=True

class TaskNumberingAction(NumberingAction):
    job_ids:list[str]|None=Field(default=None,max_length=1000)

@router.post('/api/jobs/{job_id}/components/numbering')
@router.post('/api/jobs/{job_id}/components/renumber')
def renumber(job_id:str,payload:NumberingAction,request:Request):
    return renumber_objects(request.app.state.jobs,job_id,payload.revision,payload.object_type,payload.enabled)

@router.post('/api/tasks/{task_id}/components/numbering')
def task_numbering(task_id:str,payload:TaskNumberingAction,request:Request):
    return request.app.state.tasks.number_components(task_id,payload.revision,payload.object_type,payload.enabled,payload.job_ids)

@router.get('/api/jobs/{job_id}/components/positions')
def positions(job_id:str,request:Request):
    from app.services.components.state import selection
    job=request.app.state.jobs.store.get(job_id);selected=selection(job)
    return {'items':[dict(object_id=r['object_id'],object_type=r['object_type'],number=r['number'],location=r['location'],
                          location_candidates=r['location_candidates']) for r in job.get('component_objects',[])
                     if selected[r['object_type']] and r['number']]}

@router.get('/api/jobs/{job_id}/components')
def components(job_id:str,request:Request,object_type:ObjectType,search:str='',page:int=Query(1,ge=1),limit:int=Query(10,ge=1,le=100)):
    jobs=request.app.state.jobs;jobs.store.get(job_id)
    return object_page(jobs.store,job_id=job_id,object_type=object_type,search=search,page=page,limit=limit)

@router.patch('/api/jobs/{job_id}/components/{object_id}')
def edit(job_id:str,object_id:str,payload:ObjectUpdate,request:Request):
    return edit_object(request.app.state.jobs,job_id,object_id,payload.model_dump(exclude_unset=True,exclude={'revision'}),payload.revision)

@router.get('/api/jobs/{job_id}/components/object/{object_id}')
def object_detail(job_id:str,object_id:str,request:Request):
    from app.domain.models import InputError
    job=request.app.state.jobs.store.get(job_id)
    row=next((r for r in job.get('component_objects',[]) if r['object_id']==object_id),None)
    if row is None:raise InputError('该元件对象不存在，请重新解析。')
    return row

@router.get('/api/jobs/{job_id}/components/{object_type}.csv')
def job_csv(job_id:str,object_type:ObjectType,request:Request,search:str=''):
    jobs=request.app.state.jobs;jobs.store.get(job_id)
    return StreamingResponse(object_csv(jobs.store,object_type,job_id=job_id,search=search),media_type='text/csv; charset=utf-8',
                             headers={'Content-Disposition':f'attachment; filename="{object_type}s.csv"'})

@router.get('/api/tasks/{task_id}/components/{object_type}.csv')
def task_csv(task_id:str,object_type:ObjectType,request:Request,search:str=''):
    request.app.state.tasks.record(task_id)
    return StreamingResponse(object_csv(request.app.state.jobs.store,object_type,task_id=task_id,search=search),media_type='text/csv; charset=utf-8',
                             headers={'Content-Disposition':f'attachment; filename="{object_type}s.csv"'})
