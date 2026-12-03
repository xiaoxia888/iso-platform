from contextlib import asynccontextmanager
import io
import mimetypes
import os
from pathlib import Path
import tempfile
from typing import Annotated
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from app.api.schemas import ClassificationBatch, EngineSettings, PdmsConnectionDeletion, PdmsConnectionSettings, Revision, RuleUpdate, TemplateUpdate, WeldUpdate
from app.domain.models import ConflictError, InputError
from app.domain.file_names import pipeline_stem
from app.identity import APP_TITLE, SERVICE_ID
from app.rendering.export import write_weld_table
from app.services.jobs import Jobs, public_job
from app.api.project_routes import router as project_router
from app.api.material_routes import router as material_router
from app.api.material_table_routes import router as material_table_router
from app.api.cut_table_routes import router as cut_table_router
from app.api.weld_import_routes import router as weld_import_router
from app.api.task_routes import router as task_router
from app.api.task_import_routes import router as task_import_router
from app.api.source_file_routes import router as source_file_router
from app.api.workspace_routes import router as workspace_router
from app.services.workspace_operations import WorkspaceOperations
from app.api.annotation_routes import router as annotation_router
from app.api.component_routes import router as component_router
from app.services.tasks import DrawingTasks
from app.services.drawing_tree import DrawingTree
from app.api.drawing_tree_routes import router as drawing_tree_router
from app.api.profile_routes import router as profile_router
from app.api.pdms_template_routes import router as pdms_template_router

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def create_app(data_root=None, start_worker=True, frontend_root=None, *, initial_configuration=None):
    # Windows registry associations can incorrectly override .js as text/plain.
    for extension, content_type in {'.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css',
                                    '.svg': 'image/svg+xml', '.woff2': 'font/woff2', '.pdf': 'application/pdf',
                                    '.json': 'application/json', '.wasm': 'application/wasm'}.items():
        mimetypes.add_type(content_type, extension)
    @asynccontextmanager
    async def lifespan(application):
        root = Path(data_root or os.environ.get('PDMS_ISO_DATA', PROJECT_ROOT/'data'))
        application.state.jobs = Jobs(root, start_worker=start_worker, initial_configuration=initial_configuration)
        from app.services.import_progress import recover
        recover(application.state.jobs.store)
        application.state.tasks = DrawingTasks(application.state.jobs)
        application.state.tree = DrawingTree(application.state.jobs.store,application.state.jobs.projects)
        application.state.workspace = WorkspaceOperations(application.state.jobs)
        yield
        application.state.jobs.close()

    app = FastAPI(title=APP_TITLE, version='0.1.0', lifespan=lifespan)
    app.include_router(project_router)
    app.include_router(material_router)
    app.include_router(material_table_router)
    app.include_router(cut_table_router)
    app.include_router(weld_import_router)
    app.include_router(task_router)
    app.include_router(task_import_router)
    app.include_router(source_file_router)
    app.include_router(workspace_router)
    app.include_router(annotation_router)
    app.include_router(component_router)
    app.include_router(drawing_tree_router)
    app.include_router(profile_router)
    app.include_router(pdms_template_router)

    @app.get('/api/capabilities')
    def capabilities():
        return {'project_deletion':'permanent', 'batch_import':'partial-v1', 'tree_scope':'v1', 'import_progress':'v1', 'segmentation':'explicit-v1','batch_delete':'v1','table_import':'replace-v1','weld_numbering':'internal-first-v2'}

    @app.exception_handler(InputError)
    async def input_error(request, error):
        return JSONResponse({'detail': str(error)}, status_code=400)

    @app.exception_handler(ConflictError)
    async def conflict_error(request, error):
        return JSONResponse({'detail': str(error)}, status_code=409)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        if request.url.path.startswith('/api/settings'):
            details = [{key: item[key] for key in ('type', 'loc', 'msg')} for item in error.errors()]
            return JSONResponse({'detail': details}, status_code=422)
        return await request_validation_exception_handler(request, error)

    @app.middleware('http')
    async def local_origin(request: Request, call_next):
        origin = request.headers.get('origin')
        if request.method not in {'GET', 'HEAD', 'OPTIONS'} and origin:
            if urlsplit(origin).netloc != request.headers.get('host'):
                return JSONResponse({'detail': '仅允许同源操作。'}, status_code=403)
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/api/health')
    def health():
        return {'status': 'ok', 'service': SERVICE_ID, 'formats': ['idf', 'plt', 'hit'], 'pcf': 'planned'}

    @app.get('/api/settings')
    def settings(request: Request):
        return request.app.state.jobs.settings.public()

    @app.put('/api/settings')
    def update_settings(payload: EngineSettings, request: Request):
        return request.app.state.jobs.settings.update(payload.model_dump())

    @app.put('/api/settings/connections')
    def save_connection(payload: PdmsConnectionSettings, request: Request):
        return request.app.state.jobs.settings.save_connection(payload.model_dump())

    @app.post('/api/settings/connections/test')
    def verify_connection(payload: PdmsConnectionSettings, request: Request):
        return request.app.state.jobs.settings.verify_connection(payload.model_dump())

    @app.put('/api/settings/connections/{connection_id}/default')
    def set_default_connection(connection_id: str, request: Request):
        return request.app.state.jobs.settings.set_default_connection(connection_id)

    @app.get('/api/settings/connections/{connection_id}/usage')
    def pdms_connection_usage(connection_id: str, request: Request):
        jobs = request.app.state.jobs
        return jobs.settings.connection_usage(connection_id, jobs.store)

    @app.delete('/api/settings/connections/{connection_id}')
    def delete_connection(connection_id: str, payload: PdmsConnectionDeletion, request: Request):
        return request.app.state.jobs.settings.delete_connection(connection_id, **payload.model_dump())

    @app.get('/api/jobs')
    def list_jobs(request: Request):
        return [public_job(job, detail=False) for job in request.app.state.jobs.store.list()]

    @app.post('/api/jobs', status_code=201)
    async def upload(request: Request, mode: Annotated[str, Form()], files: Annotated[list[UploadFile], File()], project_id: Annotated[str | None,Form()]=None):
        values = []
        for file in files:
            data = await file.read(80*1024*1024+1)
            values.append((file.filename or '', data))
            await file.close()
        jobs = request.app.state.jobs
        job = jobs.create(mode, values, project_id=project_id)
        request.app.state.tasks.register(job['id'])
        return public_job(jobs.store.get(job['id']))

    @app.post('/api/jobs/example', status_code=201)
    def example(request: Request, project_id: str | None=None):
        directory = PROJECT_ROOT/'examples/100-B-2'
        if not directory.is_dir():
            raise InputError('未附带示例文件。')
        jobs = request.app.state.jobs
        job = jobs.create('paired', [(path.name, path.read_bytes()) for path in sorted(directory.iterdir()) if path.is_file()], project_id=project_id)
        request.app.state.tasks.register(job['id'])
        return public_job(jobs.store.get(job['id']))

    @app.get('/api/jobs/{job_id}')
    def get_job(job_id: str, request: Request):
        return public_job(request.app.state.jobs.store.get(job_id))
    @app.delete('/api/jobs/{job_id}')
    def remove(request:Request,job_id:str,payload:Revision):
        from app.services.pipelines import delete
        return delete(request.app.state.jobs,job_id,payload.revision)

    @app.put('/api/jobs/{job_id}/rules')
    def update_rules(job_id: str, payload: RuleUpdate, request: Request):
        return request.app.state.jobs.rules(job_id, payload.rules, payload.revision)

    @app.post('/api/jobs/{job_id}/paired-inputs')
    async def paired_inputs(job_id:str,request:Request,revision:Annotated[int,Form()],files:Annotated[list[UploadFile],File()]):
        values=[];total=0
        for file in files:
            data=await file.read(80*1024*1024+1)
            await file.close()
            total+=len(data)
            if len(data)>80*1024*1024 or total>2*1024*1024*1024:
                raise InputError('配套文件大小超出限制。')
            values.append((file.filename or '',data))
        return request.app.state.jobs.paired_files(job_id,values,revision)

    @app.put('/api/jobs/{job_id}/template')
    def update_template(job_id: str, payload: TemplateUpdate, request: Request):
        return request.app.state.jobs.template(job_id, payload.template_id, payload.revision)

    @app.patch('/api/jobs/{job_id}/welds/{weld_id}')
    def edit_weld(job_id: str, weld_id: str, payload: WeldUpdate, request: Request):
        values = payload.model_dump(exclude_unset=True, exclude={'revision'})
        return request.app.state.jobs.edit_weld(job_id, weld_id, values, payload.revision)

    @app.put('/api/jobs/{job_id}/classifications')
    def classifications(job_id: str, payload: ClassificationBatch, request: Request):
        return request.app.state.jobs.classifications(job_id, payload.mapping, payload.revision, payload.version)

    @app.get('/api/jobs/{job_id}/engine-log')
    def engine_log(job_id: str, request: Request):
        return Response(request.app.state.jobs.engine_log(job_id), media_type='text/plain; charset=utf-8',
                        headers={'Content-Disposition': 'attachment; filename="engine.log"'})

    @app.post('/api/jobs/{job_id}/number-welds')
    def number_welds(job_id:str,payload:Revision,request:Request):
        from app.services.jobs import require_idle,public_job
        jobs=request.app.state.jobs
        with jobs.store.lock:
            require_idle(jobs.store.get(job_id),payload.revision)
            return public_job(jobs.number_welds_batch([job_id])[0])

    @app.post('/api/jobs/{job_id}/recheck-interfaces')
    def recheck_interfaces(job_id: str, payload: Revision, request: Request):
        from app.services.pipeline_imports import recheck_pipeline_interfaces
        return recheck_pipeline_interfaces(request.app.state.jobs, job_id, payload.revision)

    @app.post('/api/jobs/{job_id}/{action}', status_code=202)
    def submit(job_id: str, action: str, payload: Revision, request: Request):
        return request.app.state.jobs.submit(job_id, action, payload.revision)

    @app.get('/api/jobs/{job_id}/preview/{page}')
    def preview(job_id: str, page: int, request: Request):
        return Response(request.app.state.jobs.preview(job_id, page), media_type='image/svg+xml')

    @app.get('/api/jobs/{job_id}/preview/{page}/image')
    def workbench_preview(job_id: str, page: int, request: Request, annotated: bool = False, detail: bool = False):
        from app.services.drawing_previews import preview_image
        job = request.app.state.jobs.store.get(job_id)
        data, media_type = preview_image(job, page, annotated=annotated, detail=detail)
        return Response(data, media_type=media_type, headers={'Cache-Control': 'private, max-age=300'})

    @app.get('/api/jobs/{job_id}/welds.csv')
    def weld_csv(job_id: str, request: Request):
        jobs = request.app.state.jobs
        path = jobs.store.directory(job_id)/'current-welds.csv'
        with jobs.store.lock:
            write_weld_table(path, jobs.store.get(job_id)['welds'])
            data = path.read_bytes()
        return Response(data, media_type='text/csv; charset=utf-8', headers={'Content-Disposition': 'attachment; filename="welds.csv"'})

    @app.get('/api/jobs/{job_id}/working-idf')
    def working_idf(job_id: str, request: Request):
        service = request.app.state.jobs
        name = pipeline_stem(service.store.get(job_id)['name']) + '.idf'
        return Response(service.working_idf(job_id),media_type='application/octet-stream',
                        headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(name)})

    @app.get('/api/jobs/{job_id}/pages/{number}/pdf')
    def download_page_pdf(job_id: str, number: int, request: Request):
        from app.services.drawing_delivery import page_pdf
        job = request.app.state.jobs.store.get(job_id)
        name = f'{pipeline_stem(job["name"])}_{number}.pdf'
        return Response(page_pdf(job, number), media_type='application/pdf',
                        headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(name)})

    @app.get('/api/jobs/{job_id}/files/{filename}')
    def download(job_id: str, filename: str, request: Request):
        service = request.app.state.jobs
        path = service.artifact(job_id, filename)
        name = pipeline_stem(service.store.get(job_id)['name']) + '.pdf' if filename == 'drawing.pdf' else filename
        return FileResponse(path, filename=name)

    distribution = Path(frontend_root) if frontend_root is not None else PROJECT_ROOT/'frontend/dist'
    if distribution.is_dir():
        app.mount('/', StaticFiles(directory=distribution, html=True), name='frontend')
    return app


app = create_app()
