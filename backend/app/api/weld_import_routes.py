from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.api.schemas import Revision
from app.domain.models import InputError
from app.domain.rules import WeldRules
from app.domain.weld_table import FIELDS
from app.engines.pipe_cuts import pipe_cut_rows
from app.services.jobs import require_idle
from app.services.weld_imports import reconcile
from app.services.welds import build_welds

router=APIRouter(prefix='/api')


class ImportCommit(BaseModel):
    import_id: str = Field(min_length=32,max_length=32)
    job_id: str | None = None
    revision: int | None = None


@router.get('/weld-table/template')
def import_template():
    import csv, io
    stream=io.StringIO(newline='');csv.writer(stream).writerow(FIELDS)
    return Response(stream.getvalue().encode('utf-8-sig'),media_type='text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename="weld-table-template.csv"'})


@router.post('/projects/{project_id}/weld-table/preview')
async def preview_import(project_id: str,request: Request,file: UploadFile=File(),job_id: str | None=Form(default=None)):
    jobs=request.app.state.jobs
    try:data=await file.read(25*1024*1024+1)
    finally:await file.close()
    record=jobs.imports.stage(project_id,file.filename or '',data)
    result={key:record[key] for key in ('id','count','pipelines','warnings','sha256')}
    result.update(columns=FIELDS,rows=[row['cells'] for row in record['rows'][:10]])
    if job_id:
        job=jobs.store.get(job_id)
        if job.get('project_id')!=project_id:raise InputError('任务不属于当前项目。')
        model,_=jobs.load(job)
        cuts=job.get('segmentation',{}).get('cuts',pipe_cut_rows(job['welds']))
        generated,_=build_welds(model,WeldRules.model_validate(job['rules']),resolver=jobs.materials.resolver(),
                                split_plan=cuts,boundaries=job.get('end_weld_plan', []))
        comparison=reconcile(model,generated,record['rows'],authoritative=True)
        comparison.pop('rows')
        result.update(comparison=comparison,job_revision=job['revision'])
        result['rows']=[row['cells'] for row in record['rows'] if row['cells']['管线号']==model.name][:10]
    return result


@router.post('/projects/{project_id}/weld-table/import')
def commit_import(project_id: str,payload: ImportCommit,request: Request):
    jobs=request.app.state.jobs
    record=jobs.store.entity('weld-import',payload.import_id)
    if record['project_id']!=project_id:raise InputError('导入表不属于当前项目。')
    if payload.job_id:
        job=jobs.store.get(payload.job_id)
        if job.get('project_id')!=project_id or payload.revision is None:raise InputError('任务项目或版本不匹配。')
        return jobs.apply_import(payload.job_id,payload.import_id,payload.revision)
    raise InputError('请在出图任务内导入已有焊口表。项目配置只维护模板和焊口规则。')


@router.post('/jobs/{job_id}/weld-table/reset')
def reset_import(job_id: str,payload: Revision,request: Request):
    return request.app.state.jobs.reset_import(job_id,payload.revision)
