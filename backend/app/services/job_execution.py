"""Native restoration and drawing exports reused by single and batch actions."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import shutil
import uuid

from app.domain.models import InputError
from app.domain.location_state import end_weld_ids, model_rows
from app.domain.rules import WeldRules
from app.domain.templates import drawing_template
from app.services.storage import timestamp
from app.services.weld_checks import branch_location_conflicts
from app.engines.pipe_cuts import CUT_PROTOCOL, embed_pipe_cuts, native_cuts_match, pipe_cut_rows
from app.engines.idf_format import material_code_column_width, normalize_working_geometry
from app.engines.workspace import engine_workspace_root
from app.parsers.idf import parse_idf
from app.services.paired_inputs import with_location_counts
from app.services.pdms_templates import drawing_credentials, is_synced_idf, synchronized_options
from app.services.prefabrication import public_report
from app.services.drawing_delivery import DELIVERY_FORMAT, write_delivery
from app.services.cut_table import measured_pieces, verified_printed_table
from app.services.idf_section_drawings import restore_sections
from app.services.idf_sections import section_owners
from app.services.paired_cut_drawing import (AUXILIARY_TABLE_WARNING, CUT_REVIEW_PREFIX,
                                            OLD_PAIRED_CUT_WARNING, build_paired_cut_edits)
from app.services.paired_cut_table import add_unread_rows, read_cut_rows


CUT_TABLE_REVIEW = '图纸切管表未能完整核对，平台和导出表暂按 IDF 的各段净长列出。'


def record_event(job, message):
    job['events'].append({'time': timestamp(), 'message': message})


def restore_job(service, job, engine, *, project=None):
    directory = service.store.directory(job['id'])
    engine_directory = engine_workspace_root()/job['id']/uuid.uuid4().hex
    job = service.store.mutate(job['id'], lambda row: row.update(engine_run_dir=str(engine_directory), engine_attempted=True))
    service.rebuild(job)
    previous_audit = job.get('engine_audit', {})
    previous_width = material_code_column_width(previous_audit.get('effective_options', ()))
    settings, password = drawing_credentials(service, job, project=project)
    options = {'template_id': job.get('drawing_template', 'source')}
    if is_synced_idf(job):
        options.update(template_id='source', source_options=synchronized_options(service.store, job))
    source = (directory/'source.idf').read_bytes()
    if job.get('idf_sections'):
        audit = restore_sections(source, parse_idf(source), job, engine, settings, password, engine_directory, options)
    else:
        welds = model_rows(job['welds'])
        objects = [row for row in job.get('component_objects', []) if row.get('enabled')]
        if not welds and not model_rows(objects) and (job['welds'] or objects):
            options['allow_empty_hits'] = True
        _, audit = engine(source, job['name'], settings, password, engine_directory,
                          welds=deepcopy(welds), **options)
    audit['end_weld_ids'] = sorted(end_weld_ids(job))
    generated = directory/'generated'/engine_directory.name
    generated.mkdir(parents=True)
    for path in engine_directory.iterdir():
        if path.is_file() and path.suffix.lower() in {'.idf', '.plt', '.hit', '.pdf', '.dxf', '.log', '.txt', '.json'}:
            shutil.copy2(path, generated/path.name)
    material_layout_changed = (audit.get('material_code_column_width', previous_width) != previous_width
                               or (audit.get('material_code_records_reflowed')
                                   and not previous_audit.get('material_code_records_reflowed')))
    if job['pages'] and material_layout_changed:
        manual = [row for row in [*job['welds'], *job.get('component_objects', [])]
                  if row.get('location_status') == 'manual']
        for row in manual:
            row.update(location=None, location_status='unresolved', location_candidates=[])
        if manual:
            record_event(job, f'材料代码调整后底图已重新排版，已清除 {len(manual)} 个旧图人工落点。')
    job.update(bundle_dir=str(generated), engine_audit=audit)
    job['generated_inputs'] = [{'name': path.name, 'size': path.stat().st_size,
                                'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
                               for path in generated.iterdir() if path.suffix.lower() in {'.idf', '.plt', '.hit', '.pdf', '.dxf'}]
    service.rebuild(job)
    job['revision'] += 1
    job['status'] = 'ready'
    record_event(job, f'已准备 {len(job["pages"])} 页图纸底图，人工编号与分类保留。')
    return job


def verified_native_cut_table(model, job, sheets):
    inch_bore = model.bore_unit == 'inch-sixteenths'
    sections = job.get('idf_sections', [])
    pages = job.get('engine_audit', {}).get('section_pages', {})
    measured = []
    if sections:
        owners = section_owners(sections)
        measured = [[] for _ in sections]
        for row in measured_pieces(model, job):
            measured[owners[row[0].part.id]].append(row)

    def read(sheet):
        try:
            return read_cut_rows(sheet, [], inch_hint=inch_bore)
        except InputError:
            # A continuation sheet can have no cut list.
            return []

    def verify(readings):
        rows = [row.published(page) for page, group in readings.items() for row in group]
        if not sections:
            return verified_printed_table(model, job, rows)
        verified = []
        for section, pieces in enumerate(measured, 1):
            group = [row for row in rows if pages.get(str(row['page'])) == section]
            if not group and not pieces:
                continue
            if not (matched := verified_printed_table(model, job, group, measured=pieces)):
                return []
            verified.extend(matched)
        return verified

    pdf_rows = {sheet.number: read(sheet) for sheet in sheets}
    verified = verify(pdf_rows)
    if verified or not any(sheet.base_pdf for sheet in sheets):
        return verified

    # The matching PLT preserves the printed digit strokes when a PDF text
    # reading attaches digits to another row or misreads a nominal size.
    plot_rows = {sheet.number: read(replace(sheet, base_pdf='')) if sheet.base_pdf else pdf_rows[sheet.number]
                 for sheet in sheets}
    if verified := verify(plot_rows):
        return verified
    for page, rows in plot_rows.items():
        by_piece = {row.number: row for row in rows}
        add_unread_rows(by_piece, pdf_rows[page])
        plot_rows[page] = list(by_piece.values())
    return verify(plot_rows)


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
    if enabled and not active_welds and not any(row.get('location') for row in enabled):
        raise InputError('启用的专项标注全部未定位，请先在元件表中核对定位。')
    directory = service.store.directory(job['id'])
    model, sheets = service.load(job)
    destination = directory/'outputs'/f'r{job["revision"]}-{uuid.uuid4().hex[:8]}'
    cut_rows = pipe_cut_rows(job['welds'])
    edited_files, drawing_pieces, printed_rows, omitted_rows = {}, [], [], []
    cut_review = ''
    job['warnings'] = [warning for warning in job['warnings']
                       if warning not in {OLD_PAIRED_CUT_WARNING, CUT_TABLE_REVIEW, AUXILIARY_TABLE_WARNING}
                       and not warning.startswith(CUT_REVIEW_PREFIX)]
    if job['mode'] == 'paired' and cut_rows:
        try:
            sheets, edited_files, drawing_pieces, printed_rows, omitted_rows = build_paired_cut_edits(
                model, sheets, model_rows(job['welds']), cut_rows, job['bundle_dir'])
        except InputError as error:
            cut_review = CUT_REVIEW_PREFIX + str(error)
            job['warnings'].append(cut_review)
            record_event(job, cut_review)
        if omitted_rows and AUXILIARY_TABLE_WARNING not in job['warnings']:
            job['warnings'].append(AUXILIARY_TABLE_WARNING)
            record_event(job, AUXILIARY_TABLE_WARNING)
        printed_rows = verified_printed_table(model, job, printed_rows) if printed_rows else []
    elif (cut_rows or job.get('idf_sections')) and native_cuts_match(job):
        printed_rows = verified_native_cut_table(model, job, sheets)
    if cut_rows and not cut_review and not printed_rows:
        job['warnings'].append(CUT_TABLE_REVIEW)
        record_event(job, CUT_TABLE_REVIEW)
        if job['mode'] == 'paired':
            cut_review = CUT_TABLE_REVIEW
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
    if cut_review:
        snapshot['cut_drawing_review'] = cut_review
    result = renderer(sheets, deepcopy(job['welds']), destination, snapshot)
    result['incomplete'] = (bool(cut_review) or result['annotated'] < len(active_welds)
                            or result.get('component_annotations', 0) < len(enabled))
    if active_welds and not result['annotated']:
        raise InputError('焊口未能排布到图纸上，未发布空标注结果，请检查图幅和定位。')
    source = (directory/'source.idf').read_bytes()
    modified, _, _, _ = embed_pipe_cuts(source, parse_idf(source), job['welds'])
    if not is_synced_idf(job):
        modified, _ = normalize_working_geometry(modified)
    (destination/'drawing.idf').write_bytes(modified)
    if edited_files:
        edited_bundle = destination/'paired-cuts'
        edited_bundle.mkdir()
        for name, contents in edited_files.items():
            (edited_bundle/name).write_bytes(contents)
    cuts = [dict(weld_id=row['weld_id'], number=row['number'], classification=row['classification'],
                 xyz_mm=row['xyz_mm'], reference='WELD_'+row['weld_id']) for row in cut_rows]
    cut_report = {'protocol':CUT_PROTOCOL, 'welds':cuts,
                  'native_files_contain_cuts': bool(edited_files) or not cuts or
                  (job['mode'] == 'restore' and native_cuts_match(job))}
    if drawing_pieces:
        cut_report['drawing_pieces'] = drawing_pieces
    if printed_rows:
        cut_report['table_rows'] = printed_rows
    if omitted_rows:
        cut_report['omitted_auxiliary_rows'] = omitted_rows
    (destination/'pipe-cuts.json').write_text(json.dumps(cut_report, ensure_ascii=False, indent=2),encoding='utf-8')
    result['files'].extend(['drawing.idf','pipe-cuts.json','delivery.zip'])
    result['pipe_cuts'] = {'count':len(cuts),'native':cut_report['native_files_contain_cuts']}
    if printed_rows:
        result['pipe_cuts']['verified_table'] = True
    write_delivery(service.store.root, destination/'delivery.zip', [dict(job, artifact_dir=str(destination))])
    result['delivery_format'] = DELIVERY_FORMAT
    job.update(artifact_dir=str(destination), artifacts=result['files'], result=result,
               status='review' if result['issues'] or job['warnings'] else 'completed')
    record_event(job, f'已生成 {result["pages"]} 页图纸，标注 {result["annotated"]} 个焊口、{result.get("component_annotations",0)} 个专项标注。')
    return job
