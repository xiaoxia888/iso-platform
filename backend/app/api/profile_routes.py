from fastapi import APIRouter,Request,Query
from typing import Literal
from app.api.schemas import Revision
from app.domain.templates import template_catalog
from app.services.profiles import DrawingProfileInput

router=APIRouter(prefix='/api/profiles')

@router.get('')
def profiles(request:Request,page:int|None=Query(None,ge=1),limit:int=Query(10,ge=1,le=100),search:str='',status:Literal['all','enabled','disabled','deleted']='all',include_deleted:bool=False):
    service=request.app.state.jobs.profiles
    return dict(service.page(search,status,page,limit),templates=template_catalog()) if page else {'items':service.list(include_deleted),'templates':template_catalog()}

@router.get('/{key}')
def get_profile(key:str,request:Request):return request.app.state.jobs.profiles.get(key)

@router.post('',status_code=201)
def create_profile(payload:DrawingProfileInput,request:Request):return request.app.state.jobs.profiles.save(payload)

@router.put('/{key}')
def update_profile(key:str,payload:DrawingProfileInput,request:Request):return request.app.state.jobs.profiles.save(payload,key)

@router.delete('/{key}')
def delete_profile(key:str,payload:Revision,request:Request):return request.app.state.jobs.profiles.delete(key,payload.revision)

@router.post('/{key}/restore')
def restore_profile(key:str,payload:Revision,request:Request):return request.app.state.jobs.profiles.restore(key,payload.revision)

@router.get('/{key}')
def get_profile(key:str,request:Request):return request.app.state.jobs.profiles.get(key)
