import io
import json
import math
import uuid
from typing import Literal
from urllib.parse import quote
from fastapi import APIRouter, Request, Query,File,Form,UploadFile
from fastapi.responses import Response, FileResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field
from app.domain.models import InputError
from app.api.cut_table_routes import cut_table_download
from app.api.material_table_routes import material_table_download
from app.rendering.export import weld_workbook, write_weld_csv
from app.rendering.workbook import XLSX_MEDIA_TYPE
from app.services.jobs import require_idle
from app.services.workspace_scope import Scope, selected_ids, scope_page, project_health
from app.services.error_workbook import material_rows, workbook_bytes, COLUMNS
from app.services.components.tables import write_table
from app.services.task_exports import export_task
from app.services.fabrication_delivery import export_fabrication_details

router=APIRouter(prefix='/api/workspace')


class Selection(BaseModel):
    scope: Scope
    search: str=''
    state: str=''
    page: int=Field(default=1,ge=1)
    limit: int=Field(default=20,ge=1,le=100)


class Action(BaseModel):
    scope: Scope
    action: Literal['parse','draw','fabrication','classify','segment','number','weld-number','material-number']
    object_type: str=''
    enabled: bool=True


class Export(BaseModel):
    scope: Scope
    kind: Literal['welds','welds-xlsx','materials','materials-xlsx','cuts','cuts-xlsx','valve','flange','support','material-errors','drawings','fabrication-details']
    operation_id: str|None=None


class DeleteSelection(BaseModel):
    scope: Scope
    versions: dict[str,int]=Field(min_length=1,max_length=10000)


class ImportCommit(BaseModel):
    import_id: str


@router.post('/pipelines/delete-preview')
def deletion_preview(payload:Selection,request:Request):
    from app.services.workspace_deletion import preview
    return preview(request.app.state.jobs,payload.scope)


@router.post('/pipelines/delete')
def delete_pipelines(payload:DeleteSelection,request:Request):
    from app.services.workspace_deletion import delete
    return delete(request.app.state.jobs,payload.scope,payload.versions)


@router.post('/tables/preview')
async def table_preview(request:Request,scope:str=Form(),kind:Literal['welds','valve','flange','support']=Form(),file:UploadFile=File()):
    from app.services.workspace_tables import stage
    try:data=await file.read(25*1024*1024+1)
    finally:await file.close()
    try:selection=Scope.model_validate_json(scope)
    except ValueError as error:raise InputError('选择范围无效。') from error
    return await run_in_threadpool(stage,request.app.state.jobs,selection,kind,file.filename or '',data)


@router.post('/tables/import')
def table_import(payload:ImportCommit,request:Request):
    from app.services.workspace_tables import commit
    return commit(request.app.state.jobs,payload.import_id)


@router.post('/pipelines')
def pipelines(payload:Selection,request:Request):
    return scope_page(request.app.state.jobs,payload.scope,payload.search,payload.state,payload.page,payload.limit)


@router.get('/health')
def health(request:Request,project_id:str,since:str=''):
    return project_health(request.app.state.jobs,project_id,since)


@router.post('/operations',status_code=202)
def run(payload:Action,request:Request):
    return request.app.state.workspace.submit(payload.scope,payload.action,payload.object_type,payload.enabled)


@router.get('/operations/current')
def current(request:Request,project_id:str):
    return request.app.state.workspace.current(project_id)


@router.get('/operations/{key}')
def operation(key:str,request:Request):
    service=request.app.state.workspace
    return service.public(service.get(key))


@router.post('/operations/{key}/stop')
def stop_operation(key:str,request:Request):
    return request.app.state.workspace.stop(key)


@router.get('/operations/{key}/files/{name}')
def operation_file(key:str,name:str,request:Request):
    return FileResponse(request.app.state.workspace.artifact(key,name),
                        filename='预制管段图.zip' if name == 'fabrication.zip' else name)


@router.get('/operations/{key}/pipelines')
def operation_rows(key:str,request:Request,page:int=Query(1,ge=1),limit:int=Query(10,ge=1,le=100)):
    rows=request.app.state.workspace.get(key)['rows']
    pages=max(1,math.ceil(len(rows)/limit));page=min(page,pages)
    return {'items':rows[(page-1)*limit:page*limit],'total':len(rows),'filtered':len(rows),'page':page,'pages':pages,'limit':limit}


def selected_jobs(service,scope,*,materials_only=False):
    ids=selected_ids(service,scope)
    if materials_only:
        if not ids:return []
        # Error lists never load the full weld, component or drawing payloads.
        projection="json_object('id',id,'name',json_extract(payload,'$.name'),'status',json_extract(payload,'$.status'),'scope_busy',json_extract(payload,'$.scope_busy'),'segmentation',json_object('issues',json_extract(payload,'$.segmentation.issues')))"
        with service.store.connection() as db:
            rows=db.execute('SELECT '+projection+' FROM jobs WHERE id IN ('+','.join('?' for _ in ids)+')',ids).fetchall()
        values={row['id']:row for row in (json.loads(entry[0]) for entry in rows)}
        return [values[key] for key in ids]
    return [service.store.get(key) for key in ids]


@router.post('/material-errors')
def errors(payload:Selection,request:Request):
    service=request.app.state.jobs
    rows=material_rows(selected_jobs(service,payload.scope,materials_only=True))
    items=[dict(zip(['pipeline','code','description','reason','matches','count'],row)) for row in rows]
    if payload.search.strip():items=[row for row in items if payload.search.casefold() in ' '.join(str(v) for v in row.values()).casefold()]
    pages=max(1,math.ceil(len(items)/payload.limit));page=min(payload.page,pages)
    return {'items':items[(page-1)*payload.limit:page*payload.limit],'total':len(rows),'filtered':len(items),
            'page':page,'limit':payload.limit,'pages':pages,'material_version':service.materials.version,'columns':COLUMNS}


@router.post('/export')
def export(payload:Export,request:Request):
    service=request.app.state.jobs
    if payload.kind=='fabrication-details':
        with service.store.lock:
            jobs=selected_jobs(service,payload.scope)
        if not jobs:
            raise InputError('当前范围没有管线。')
        stream,failed=export_fabrication_details(service,jobs)
        headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote('预制管段图.zip'),
                 'X-Fabrication-Failed':str(failed)}
        return StreamingResponse(iter(lambda:stream.read(1024*1024),b''),media_type='application/zip',
                                 headers=headers,background=BackgroundTask(stream.close))
    with service.store.lock:
        if payload.kind=='material-errors' and payload.operation_id:
            operation=request.app.state.workspace.get(payload.operation_id)
            if operation['project_id']!=payload.scope.project_id or operation['action']!='segment':raise InputError('当前操作没有对应的分段材质清单。')
            ids=[r['job_id'] for r in operation['rows'] if r['status']=='failed']
            jobs=selected_jobs(service,Scope(project_id=payload.scope.project_id,kind='pipelines',job_ids=ids),materials_only=True) if ids else []
            return Response(workbook_bytes(material_rows(jobs)),media_type=XLSX_MEDIA_TYPE,
                            headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote('材质错误清单.xlsx')})
        jobs=selected_jobs(service,payload.scope,materials_only=payload.kind=='material-errors')
        if not jobs:raise InputError('当前范围没有管线。')
        if payload.kind!='material-errors':
            for job in jobs:require_idle(job)
        if payload.kind=='material-errors':
            return Response(workbook_bytes(material_rows(jobs)),media_type=XLSX_MEDIA_TYPE,
                            headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote('材质错误清单.xlsx')})
        if payload.kind=='welds-xlsx':
            return Response(weld_workbook(jobs), media_type=XLSX_MEDIA_TYPE,
                            headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote('焊口表.xlsx')})
        if payload.kind in {'materials', 'materials-xlsx'}:
            return material_table_download(service, jobs, 'summary', 'xlsx' if payload.kind == 'materials-xlsx' else 'csv')
        if payload.kind in {'cuts', 'cuts-xlsx'}:
            return cut_table_download(service, jobs, 'xlsx' if payload.kind == 'cuts-xlsx' else 'csv')
        if payload.kind=='drawings':
            key=uuid.uuid4().hex
            task={'id':key,'revision':1,'title':'所选范围图纸'}
            result=export_task(service.store.root,task,jobs,category='workspace-exports')
            service.store.put_entity('workspace-export',key,dict(id=key,project_id=payload.scope.project_id,**result))
            return FileResponse(result['artifact_dir']+'/delivery.zip',filename='所选图纸.zip')
        output=io.StringIO(newline='')
        if payload.kind=='welds':
            write_weld_csv(output, jobs)
        else:
            write_table(output,payload.kind,[r for j in jobs for r in j.get('component_objects',[]) if r['object_type']==payload.kind and r.get('enabled')],round_trip=True)
        filename={'welds':'焊口表','valve':'阀门表','flange':'法兰表','support':'支架表'}[payload.kind]+'.csv'
        return Response(output.getvalue().encode('utf-8-sig'),media_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(filename)})
