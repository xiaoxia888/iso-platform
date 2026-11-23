from fastapi import APIRouter,Request,Query
from pydantic import BaseModel,Field

router=APIRouter(prefix='/api/drawing-tree')

class SiteInput(BaseModel):
    name:str=Field(min_length=1,max_length=100)
    project_id:str

class ZoneInput(BaseModel):
    name:str=Field(min_length=1,max_length=100)
    site_id:str

@router.get('/sites')
def sites(request:Request,project_id:str,page:int=Query(1,ge=1),limit:int=Query(100,ge=1,le=100)):
    return request.app.state.tree.sites(project_id,page,limit)

@router.post('/sites',status_code=201)
def create_site(payload:SiteInput,request:Request):
    return request.app.state.tree.create('site',payload.name,project_id=payload.project_id)

@router.get('/sites/{site_id}/zones')
def zones(site_id:str,request:Request,page:int=Query(1,ge=1),limit:int=Query(100,ge=1,le=100)):
    return request.app.state.tree.zones(site_id,page,limit)

@router.post('/zones',status_code=201)
def create_zone(payload:ZoneInput,request:Request):
    return request.app.state.tree.create('zone',payload.name,site_id=payload.site_id)

@router.get('/zones/{zone_id}')
def zone(zone_id:str,request:Request):
    return request.app.state.tree.zone(zone_id)

@router.get('/zones/{zone_id}/pipelines')
def pipelines(zone_id:str,request:Request,search:str='',page:int=Query(1,ge=1),limit:int=Query(20,ge=1,le=100),selected_id:str=''):
    return request.app.state.tree.pipelines(zone_id,search,page,limit,selected_id)

@router.delete('/sites/{key}')
def delete_site(key:str,request:Request):return request.app.state.tree.delete('site',key)

@router.delete('/zones/{key}')
def delete_zone(key:str,request:Request):return request.app.state.tree.delete('zone',key)
