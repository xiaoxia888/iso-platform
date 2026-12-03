from urllib.parse import quote

from fastapi import APIRouter, File, Query, Request, UploadFile
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool

from app.engines.iso_options import MAX_OPTION_SIZE, project_option_files
from app.engines.pdms import validate_install
from app.services import pdms_templates


router = APIRouter(prefix='/api/pdms-templates')


@router.get('')
def templates(request: Request):
    return {'items': pdms_templates.list_templates(request.app.state.jobs.store)}


@router.get('/project')
def project_templates(request: Request, project: str = Query(pattern=r'^[A-Z0-9_-]{2,10}$')):
    install = validate_install(request.app.state.jobs.settings.value['install'])
    return {'items': [{'name': path.name} for path in project_option_files(install, project)]}


@router.post('', status_code=201)
async def upload(request: Request, response: Response, file: UploadFile = File()):
    try:
        data = await file.read(MAX_OPTION_SIZE+1)
        saved = await run_in_threadpool(pdms_templates.upload_template,
                                        request.app.state.jobs.store, file.filename or '', data)
        if saved['replaced']:
            response.status_code = 200
        return saved
    finally:
        await file.close()


@router.get('/{key}/file')
def download(key: str, request: Request):
    name, data = pdms_templates.read_template(request.app.state.jobs.store, key)
    return Response(data, media_type='application/octet-stream',
                    headers={'Content-Disposition': "attachment; filename*=UTF-8''"+quote(name)})


@router.delete('/{key}')
def delete(key: str, request: Request):
    return pdms_templates.delete_template(request.app.state.jobs.store, key)
