from fastapi import APIRouter, Request
from fastapi.responses import FileResponse
from app.services.source_files import listing, source_file, source_bundle, download_name

router = APIRouter(prefix='/api/jobs')


@router.get('/{job_id}/source-files')
def list_sources(job_id: str, request: Request):
    return listing(request.app.state.jobs, job_id)


@router.get('/{job_id}/source-files/{filename}')
def download_source(job_id: str, filename: str, request: Request):
    service = request.app.state.jobs
    return FileResponse(source_file(service, job_id, filename), filename=download_name(service, job_id, filename))


@router.get('/{job_id}/source-bundle')
def download_sources(job_id: str, request: Request):
    return FileResponse(source_bundle(request.app.state.jobs, job_id), filename='管线源文件.zip')
