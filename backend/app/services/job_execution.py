"""Native restoration and drawing exports reused by single and batch actions."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import uuid
import zipfile

from app.domain.models import InputError
from app.domain.location_state import end_weld_ids
from app.domain.rules import WeldRules
from app.domain.templates import drawing_template
from app.services.storage import timestamp
from app.services.weld_checks import branch_location_conflicts
from app.engines.pipe_cuts import CUT_PROTOCOL, embed_pipe_cuts, native_cuts_match, pipe_cut_rows
from app.parsers.idf import parse_idf
from app.services.paired_inputs import with_location_counts
from app.services.prefabrication import public_report


def record_event(job, message):
    job['events'].append({'time': timestamp(), 'message': message})


def restore_job(service, job, engine):
    directory = service.store.directory(job['id'])
    engine_root = Path(os.environ.get('PDMS_ISO_ENGINE_ROOT', str(Path(tempfile.gettempdir())/'pdms_iso_platform')))
    engine_directory = engine_root/job['id']/uuid.uuid4().hex
    job = service.store.mutate(job['id'], lambda row: row.update(engine_run_dir=str(engine_directory), engine_attempted=True))
    service.rebuild(job)
    _, audit = engine((directory/'source.idf').read_bytes(), job['name'], service.settings.value,
                      service.settings.password(), engine_directory, welds=deepcopy(job['welds']),
                      template_id=job.get('drawing_template', 'source'))
    audit['end_weld_ids'] = sorted(end_weld_ids(job))
    generated = directory/'generated'/engine_directory.name
    generated.mkdir(parents=True)
    for path in engine_directory.iterdir():
        if path.is_file() and path.suffix.lower() in {'.idf', '.plt', '.hit', '.pdf', '.dxf', '.log', '.txt', '.json'}:
            shutil.copy2(path, generated/path.name)
    job.update(bundle_dir=str(generated), engine_audit=audit)
    job['generated_inputs'] = [{'name': path.name, 'size': path.stat().st_size,
                                'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
                               for path in generated.iterdir() if path.suffix.lower() in {'.idf', '.plt', '.hit', '.pdf', '.dxf'}]
    service.rebuild(job)
    job['revision'] += 1
    job['status'] = 'ready'
    record_event(job, f'已准备 {len(job["pages"])} 页图纸底图，人工编号与分类保留。')
    return job


def render_job(service, job, renderer):
    active_welds=[row for row in job['welds'] if row.get('number')]
    if branch_location_conflicts(active_welds):
        raise InputError('支管台根部与支管端的纸面定位重合，请重新解析或出图。')
    if not job['pages']:
        raise InputError('该管线缺少图纸底图。')
    if active_welds and not any(row.get('location') for row in active_welds):
        raise InputError(f"已编号 {len(active_welds)} 个焊口，但全部未定位，未发布只有底图的出图结果。"
                         '请检查是否提供全部图页的 PLT／HIT，或在焊口表中人工定位；原图仍可预览。')
    enabled=[row for row in job.get('component_objects',[]) if row.get('enabled')]
    if enabled and not job['welds'] and not any(row.get('location') for row in enabled):
        raise InputError('启用的元件编号全部未定位，请先在元件表中核对定位。')
    directory = service.store.directory(job['id'])
    _, sheets = service.load(job)
    destination = directory/'outputs'/f'r{job["revision"]}-{uuid.uuid4().hex[:8]}'
    snapshot = {'pipeline': job['name'], 'job_id': job['id'], 'revision': job['revision'],
                'drawing_template': drawing_template(job.get('drawing_template','source')) if job['mode']=='restore' else None,
                'layout_source':('pdms-native-plt' if job.get('source_origin',{}).get('kind')=='pdms' else 'uploaded-plt') if job['mode']=='paired' else 'pdms-rendered',
                'source_origin':deepcopy(job.get('source_origin')),
                'paired_input':with_location_counts(job.get('paired_input'),job['welds']),
                'prefabrication':public_report(job),
                'project': {'id':job.get('project_id'),'name':job.get('project_name'),'revision':job.get('project_revision')},
                'profile': {'id':job.get('profile_id',job.get('project_id')),'name':job.get('profile_name',job.get('project_name')),'revision':job.get('profile_revision',job.get('project_revision'))},
                'material_revision':job.get('material_revision'), 'weld_table_import':job.get('table_import_id'),
                'rules': WeldRules.model_validate(job['rules']).model_dump(), 'inputs': job['inputs']+job.get('generated_inputs', []),
                'component_numbering':job.get('component_numbering',{}),'component_objects':deepcopy(job.get('component_objects',[])),
                'weld_table_sha256': hashlib.sha256(json.dumps(job['welds'], sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
                'created_at': timestamp()}
    result = renderer(sheets, deepcopy(job['welds']), destination, snapshot)
    result['incomplete']=result['annotated']<len(active_welds) or result.get('component_annotations',0)<len(enabled)
    if active_welds and not result['annotated']:
        raise InputError('焊口未能排布到图纸上，未发布空标注结果，请检查图幅和定位。')
    source = (directory/'source.idf').read_bytes()
    modified, _, _, _ = embed_pipe_cuts(source, parse_idf(source), job['welds'])
    (destination/'drawing.idf').write_bytes(modified)
    cuts = [dict(weld_id=row['weld_id'], number=row['number'], classification=row['classification'],
                 xyz_mm=row['xyz_mm'], reference='WELD_'+row['weld_id']) for row in pipe_cut_rows(job['welds'])]
    cut_report = {'protocol':CUT_PROTOCOL, 'welds':cuts,
                  'native_files_contain_cuts':not cuts or (job['mode']=='restore' and native_cuts_match(job))}
    (destination/'pipe-cuts.json').write_text(json.dumps(cut_report, ensure_ascii=False, indent=2),encoding='utf-8')
    result['files'].extend(['drawing.idf','pipe-cuts.json'])
    result['pipe_cuts'] = {'count':len(cuts),'native':cut_report['native_files_contain_cuts']}
    with zipfile.ZipFile(destination/'delivery.zip', 'a', zipfile.ZIP_DEFLATED) as archive:
        archive.write(destination/'drawing.idf','drawing.idf')
        archive.write(destination/'pipe-cuts.json','pipe-cuts.json')
        archive.write(directory/'source.idf', 'inputs/source.idf')
        if job['mode']=='restore':
            archive.write(destination/'drawing.idf','native/drawing.idf')
        for path in sorted(Path(job['bundle_dir']).iterdir()):
            if path.suffix.lower() in {'.plt', '.hit', '.pdf', '.dxf'}:
                archive.write(path, 'inputs/'+path.name)
                if job['mode']=='restore':
                    archive.write(path, 'native/'+path.name)
        if job.get('engine_audit'):
            archive.writestr('inputs/engine-audit.json', json.dumps(job['engine_audit'], ensure_ascii=False, indent=2))
        if job.get('table_import_id'):
            original=service.store.root/'weld-imports'/job['table_import_id']/'source.csv'
            if original.is_file():archive.write(original,'inputs/imported-welds.csv')
            else:
                import csv,io
                from app.domain.weld_table import FIELDS
                stream=io.StringIO(newline='');writer=csv.writer(stream);writer.writerow(FIELDS)
                for row in job['imported_rows']:writer.writerow([row['cells'].get(c,'') for c in FIELDS])
                archive.writestr('inputs/imported-welds.csv',stream.getvalue().encode('utf-8-sig'))
        if job.get('component_table_overrides'):
            import io
            from app.services.components.tables import write_table
            for kind,value in job['component_table_overrides'].items():
                stream=io.StringIO(newline='');write_table(stream,kind,deepcopy(value['rows']),round_trip=True)
                archive.writestr(f'inputs/imported-{kind}s.csv',stream.getvalue().encode('utf-8-sig'))
    job.update(artifact_dir=str(destination), artifacts=result['files'], result=result,
               status='review' if result['issues'] or job['warnings'] else 'completed')
    record_event(job, f'已生成 {result["pages"]} 页图纸，标注 {result["annotated"]} 个焊口、{result.get("component_annotations",0)} 个元件编号。')
    return job
