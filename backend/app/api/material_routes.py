from pathlib import Path
import json
from typing import Literal

from fastapi import APIRouter, File, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from app.domain.materials import MaterialInput, MaterialResolver
from app.domain.models import InputError
from app.engines.catalogue import parse_catalogue
from app.services.material_transfer import import_library as restore_library

router=APIRouter(prefix='/api/materials')


class MatchInput(BaseModel):
    description: str = Field(default='',max_length=8000)
    code: str = Field(default='',max_length=300)
    native_ref: str = Field(default='',max_length=300)
    grade: str = Field(default='',max_length=160)
    draft: MaterialInput | None = None
    draft_id: str | None = None


class NativeBinding(BaseModel):
    ids: list[str] = Field(min_length=1,max_length=500)
    material_id: str | None = None
    ignored: bool = False


class DimensionInput(BaseModel):
    nps: str
    od_mm: float = Field(gt=0,le=20000,allow_inf_nan=False)
    revision: int | None = None


@router.get('')
def materials(request: Request, page: int | None=Query(default=None,ge=1),limit: int=Query(default=10,ge=1,le=100), search: str=''):
    service=request.app.state.jobs.materials
    if page is not None:
        from app.services.paging import entity_page
        return dict(entity_page(service.store,'material',search=search,fields=('name','description','aliases'),page=page,limit=limit,order="LOWER(json_extract(payload,'$.name')),id"),version=service.version)
    return {'items':service.list(),'version':service.version}


@router.post('',status_code=201)
def create_material(payload: MaterialInput,request: Request):
    return request.app.state.jobs.materials.save(payload)


@router.post('/test')
def test_match(payload: MatchInput,request: Request):
    service=request.app.state.jobs.materials
    resolver=service.resolver()
    if payload.draft:
        records=[row for row in service.list() if row['id']!=payload.draft_id]
        records.append(dict(payload.draft.model_dump(),id=payload.draft_id or 'preview'))
        resolver=MaterialResolver(records,service.store.entities('native-material'),service.version)
    return resolver.resolve(payload.description,payload.code,payload.native_ref,payload.grade)


@router.get('/native')
def native_materials(request: Request,search: str='',unmapped: bool=False,page: int=Query(default=1,ge=1),limit: int=Query(default=10,ge=1,le=100),scope: Literal['all','piping','other']='all',state: Literal['all','needs_rule','matched','excluded']='all'):
    return request.app.state.jobs.materials.native_list(search,unmapped,page,limit,scope,state)


@router.get('/native/{native_id}')
def native_detail(native_id: str, request: Request):
    service=request.app.state.jobs.materials
    row=service.store.entity('native-material',native_id)
    material=service.store.entity('material',row['material_id'],{}) if row.get('material_id') else {}
    from app.services.native_materials import record_explanation
    result=dict({k:v for k,v in row.items() if k!='codes'},code_count=len(row.get('codes',[])),code_examples=row.get('codes',[])[:12],material_name=material.get('name',''),group=material.get('group'),material_enabled=material.get('enabled',True))
    result['recognition'],result['explanation']=record_explanation(result)
    return result


@router.post('/native/{native_id}/material',status_code=201)
def create_native_material(native_id: str,payload: MaterialInput,request: Request):
    service=request.app.state.jobs.materials
    with service.store.lock:
        service.store.entity('native-material',native_id)
        row=service.save(payload)
        service.bind([native_id],row['id'])
    return row


@router.put('/native/bind')
def bind_native(payload: NativeBinding,request: Request):
    return request.app.state.jobs.materials.bind(payload.ids,payload.material_id,payload.ignored)


@router.get('/sync')
def sync_status(request: Request):
    return request.app.state.jobs.catalogue_status()


@router.post('/sync',status_code=202)
def sync_catalogue(request: Request):
    return request.app.state.jobs.sync_catalogue()


@router.get('/sync/log')
def sync_log(request: Request):
    jobs=request.app.state.jobs
    meta=jobs.store.entity('meta','catalogue-sync',{})
    path=Path(meta.get('directory',''))/'engine.log'
    if not path.is_file():raise InputError('当前没有材质同步日志。')
    secret=jobs.settings.password()
    value=path.read_text(encoding='utf-8')
    return Response(value.replace(secret,'[REDACTED]') if secret else value,media_type='text/plain; charset=utf-8')


@router.post('/native/import')
async def import_native(request: Request,file: UploadFile=File()):
    try:data=await file.read(80*1024*1024+1)
    finally:await file.close()
    records,catalogues=parse_catalogue(data)
    return request.app.state.jobs.materials.merge_native(records,{'engine':'目录文件导入','catalogues':catalogues,'catalogue_count':len(catalogues)})


@router.get('/dimensions')
def dimensions(request: Request,page: int | None=Query(default=None,ge=1),limit: int=Query(default=10,ge=1,le=100),search: str=''):
    if page is not None:
        from app.services.paging import entity_page
        return entity_page(request.app.state.jobs.store,'dimension',search=search,fields=('dn','nps'),page=page,limit=limit,order="CAST(json_extract(payload,'$.dn') AS REAL),id")
    return request.app.state.jobs.materials.dimensions()


@router.put('/dimensions/{dn}')
def save_dimension(dn: int,payload: DimensionInput,request: Request):
    return request.app.state.jobs.materials.save_dimension(dn,payload.nps,payload.od_mm,payload.revision)


@router.get('/export')
def export_library(request: Request):
    jobs=request.app.state.jobs
    values={'format':'pdms-iso-materials-v1','materials':jobs.materials.list(),'native':jobs.store.entities('native-material'),'dimensions':jobs.materials.dimensions()}
    return Response(json.dumps(values,ensure_ascii=False,indent=2),media_type='application/json',headers={'Content-Disposition':'attachment; filename="material-library.json"'})


@router.post('/import')
async def import_library(request: Request,file: UploadFile=File()):
    try:data=await file.read(80*1024*1024+1)
    finally:await file.close()
    return restore_library(request.app.state.jobs.materials,data)


@router.put('/{material_id}')
def save_material(material_id: str,payload: MaterialInput,request: Request):
    return request.app.state.jobs.materials.save(payload,material_id)
