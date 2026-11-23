"""Task-scoped current diagnostics. All object types share the same queries."""
from fastapi import APIRouter,Request,Query
from fastapi.responses import StreamingResponse
from app.services.annotations.query import AnnotationQueries

router=APIRouter(prefix='/api/tasks')


@router.get('/{task_id}/annotation-issues')
def issues(task_id:str,request:Request,search:str='',object_type:str='',code:str='',severity:str='',job_id:str='',
           page:int=Query(default=1,ge=1),limit:int=Query(default=10,ge=1,le=100)):
    tasks=request.app.state.tasks;task=tasks.record(task_id)
    return AnnotationQueries(tasks.store).page(task_id=task_id,search=search,object_type=object_type,
             code=code,severity=severity,job_id=job_id,page=page,limit=limit)


@router.get('/{task_id}/annotation-issues.csv')
def issue_csv(task_id:str,request:Request,search:str='',object_type:str='',code:str='',severity:str='',job_id:str=''):
    tasks=request.app.state.tasks;tasks.record(task_id)
    data=AnnotationQueries(tasks.store).csv(task_id=task_id,search=search,object_type=object_type,code=code,severity=severity,job_id=job_id)
    return StreamingResponse(data,media_type='text/csv; charset=utf-8',
                             headers={'Content-Disposition':'attachment; filename="annotation-issues.csv"'})


@router.get('/{task_id}/pipelines')
def pipelines(task_id:str,request:Request,search:str='',issues_only:bool=False,
              page:int=Query(default=1,ge=1),limit:int=Query(default=10,ge=1,le=100)):
    tasks=request.app.state.tasks;tasks.record(task_id)
    return AnnotationQueries(tasks.store).pipelines(task_id,search=search,issues_only=issues_only,page=page,limit=limit)
