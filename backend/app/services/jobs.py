from __future__ import annotations

from copy import deepcopy
import hashlib
import logging
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
from threading import Event, Thread
import uuid

from app.domain.models import ConflictError, InputError
from app.domain.rules import NUMBER_RULES, WeldRules, display_number
from app.domain.templates import drawing_template, template_catalog
from app.domain.prefabrication import PrefabricationSettings
from app.domain.component_numbering import ComponentNumbering
from app.domain.location_state import end_weld_ids, ends_missing_from_native_base
from app.services.components.build import build_objects
from app.services.components.locating import locate_objects
from app.services.components.tables import COLUMNS
from app.services.components.state import selection,job_unit
from app.domain.weld_table import FIELDS, is_cross_line_supplement, local_weld_materials, table_cells
from app.engines.catalogue import export_catalogue
from app.engines.idf_format import longest_material_code, material_code_column_width, oversized_material_code_records
from app.engines.pdms import restore_idf, validate_connection, validate_settings
from app.engines.pipe_cuts import native_cuts_match, pipe_cut_rows
from app.engines.weld_locators import needs_locator_update
from app.engines.workspace import engine_workspace_root
from app.parsers.idf import parse_idf
from app.parsers.idf_fields import TEXT_RECORD_WIDTH
from app.rendering.export import render_drawings
from app.services.bundles import pair_sheets
from app.services.desktop_configuration import seed_configuration
from app.services.locating import locate_welds
from app.services.native_axis_anchors import support_controls
from app.services.settings import Settings
from app.services.storage import Store, timestamp
from app.services.welds import build_welds
from app.services.end_welds import discard_unconfirmed_automatic_ends, named, remove_adjacent_duplicates
from app.services.materials import Materials
from app.services.material_numbering import bind_material_numbers
from app.services.material_pieces import material_pieces
from app.services.projects import Projects
from app.services.profiles import profile_changed, profile_snapshot, project_drawing_template
from app.services.weld_imports import WeldImports, compare_import, reconcile, overlay_imported_fields
from app.services.weld_details import enrich_welds
from app.services.weld_checks import branch_location_conflicts
from app.services.numbering import validate_numbers,refresh_number_labels
from app.services.paired_inputs import paired_input_report,paired_input_warnings,with_location_counts
from app.services.paired_files import staged_paired_files, restore_source_underlay
from app.services.paired_weld_recovery import apply_recovery, recover_pipeline
from app.services.job_execution import restore_job, render_job
from app.services.idf_sections import find_sections
from app.services.idf_section_drawings import locate_sections
from app.services.prefabrication import classify_job,classify_jobs,public_report,refresh_segments
from app.services.annotations.catalog import project_objects
from app.services.pdms_sync_state import disconnected_source_error, recover_syncs
from app.services.pdms_templates import drawing_credentials, is_synced_idf, migrate_template_files

BUSY = {'queued', 'parsing', 'restoring', 'rendering', 'classifying', 'segmenting', 'numbering'}
ANALYSIS_VERSION = 'idf-connection-v16'


def event(job, text):
    job['events'] = (job.get('events', [])+[{'time': timestamp(), 'message': text}])[-100:]


def record_idf_sections(job, model):
    sections = find_sections(model)
    job.update(idf_sections=sections, idf_section_count=len(sections))
    if sections:
        event(job, f'已识别 {len(sections)} 个连通段，生成图纸时会分别出图。')


def display_event(message):
    """Keep older job logs readable after removing revision labels from the UI."""
    message = re.sub(r'^(已应用出图配置「.*」)v\d+。$', r'\1。', message)
    message = re.sub(r'^管线分段完成：使用材质库 v\d+，生成', '管线分段完成，已生成', message)
    message = re.sub(r'^材质识别已更新至全局库版本 \d+。$', '已用当前材质库重新识别材质。', message)
    message = re.sub(r'^焊口规则已更新为版本 \d+；', '焊口规则已更新。', message)
    return re.sub(r'^(已更新焊口 .*)，焊口表版本 \d+。$', r'\1。', message)


def require_idle(job, revision=None):
    if job['status'] in BUSY or job.get('scope_busy'):
        raise ConflictError('任务正在运行，请等待完成后再修改。')
    if revision is not None and revision != job['revision']:
        raise ConflictError('任务已更新，请刷新后再操作。')


def public_job(job, detail=True):
    result = {key: value for key, value in job.items() if key not in {'bundle_dir', 'artifact_dir', 'engine_run_dir', 'imported_rows','component_objects','native_source_bundle_dir','component_table_overrides','weld_location_recovery','material_piece_numbers','idf_sections'}}
    result['component_imports']={kind:{'count':len(value['rows']),'filename':value['filename']} for kind,value in job.get('component_table_overrides',{}).items()}
    numbered=sum(bool(row.get('number')) for row in job.get('welds',[]))
    result['weld_numbering']={**job.get('weld_numbering',{'enabled':True}), 'numbered':numbered,
                              'pending':len(job.get('welds',[]))-numbered}
    if saved_number_rules := result['weld_numbering'].get('rules'):
        result['weld_numbering']['rules'] = WeldRules.model_validate(saved_number_rules).model_dump(include=NUMBER_RULES)
    result.update(profile_id=job.get('profile_id',job.get('project_id')),profile_name=job.get('profile_name',job.get('project_name','')),
                  profile_revision=job.get('profile_revision',job.get('project_revision',1)))
    result['drawing_template'] = job.get('drawing_template', 'source')
    result['rules'] = WeldRules.model_validate(job['rules']).model_dump()
    result['prefabrication'] = PrefabricationSettings.model_validate(job.get('prefabrication',{})).model_dump()
    result['prefabrication_result'] = public_report(job)
    result['component_numbering']=ComponentNumbering.model_validate(job.get('component_numbering',{})).model_dump()
    result['component_summary']={kind:sum(r['object_type']==kind for r in job.get('component_objects',[])) for kind in COLUMNS}
    result['component_selection']=selection(job)
    result['component_numbered']={kind:sum(r['object_type']==kind and bool(r['number']) for r in job.get('component_objects',[])) for kind in COLUMNS}
    result['unit_no']=job_unit(job)
    segmentation=job.get('segmentation',{})
    result['segmentation']={k:v for k,v in segmentation.items() if k not in {'cuts','issues'}}
    if saved_stock_rules := segmentation.get('rules'):
        result['segmentation']['rules'] = WeldRules.model_validate(saved_stock_rules).model_dump()
    result['segmentation']['issue_count']=len(segmentation.get('issues',[]))
    objects,annotation_summary=project_objects(job)
    result['annotation_summary']=annotation_summary
    result['drawing_templates'] = template_catalog()
    result['weld_columns'] = FIELDS
    result['location_update_required'] = bool(ends_missing_from_native_base(job) or branch_location_conflicts(job.get('welds', [])))
    cuts=pipe_cut_rows(job.get('welds',[]));located_cuts=sum(bool(row.get('location')) for row in cuts)
    saved_cuts = (job.get('result') or {}).get('pipe_cuts', {})
    result['pipe_cuts'] = {'count':len(cuts),'located':located_cuts,'unlocated':len(cuts)-located_cuts,
                          'native':not cuts or (native_cuts_match(job) if job['mode']=='restore' else bool(saved_cuts.get('native'))),
                          'verified_table':bool(saved_cuts.get('verified_table')),
                          'pending':job['mode']=='restore' and not native_cuts_match(job)}
    if job.get('paired_input'):
        result['paired_input']=with_location_counts(job['paired_input'],job['welds'])
    if detail:
        annotations = {row['object_id']: row for row in objects if row['object_type'] == 'weld'}
        result['welds'] = []
        for source in job.get('welds', []):
            row = local_weld_materials(source)
            annotation = annotations[row['weld_id']]
            result['welds'].append(dict(row, location_status=annotation['location_status'],
                                        cross_line_supplement=is_cross_line_supplement(row),
                                        review_notes=annotation['notes'], cells=table_cells(row), annotation=annotation))
        result['events'] = [dict(entry, message=display_event(entry['message'])) for entry in job.get('events', [])]
    if not detail:
        for key in ('welds', 'events', 'materials'):
            result.pop(key, None)
    return result


class Jobs:
    def __init__(self, root: Path, start_worker=True, *, initial_configuration=None, read_only=False):
        self.store, self.queue, self.stopped = Store(root, read_only=read_only), Queue(), Event()
        self.thread = None
        if read_only:
            self.projects, self.materials = Projects(self.store), Materials(self.store)
            return
        if initial_configuration is not None:
            seed_configuration(self.store, initial_configuration)
        migrate_template_files(self.store)
        self.settings = Settings(self.store.root)
        self.projects = Projects(self.store, self.settings)
        self.profiles = self.projects.profiles
        self.materials = Materials(self.store)
        self.imports = WeldImports(self.store)
        self.task_executor = None
        self.scope_executor = None
        self.projects.migrate()
        recover_syncs(self.store)
        sync = self.store.entity('meta', 'catalogue-sync', {})
        if sync.get('status') in {'queued','running'}:
            self.store.put_entity('meta', 'catalogue-sync', dict(sync,status='interrupted',error='服务重启中断了材质同步，请重试。'))
        for job in self.store.list():
            if source_error := disconnected_source_error(job.get('source_origin')):
                if job['status'] != 'failed' or job.get('error') != source_error or job.get('bundle_dir'):
                    job.update(status='failed', error=source_error, pages=[], result=None, artifacts=[], artifact_dir='',
                               bundle_dir='', generated_inputs=[], engine_audit={})
                    job['summary']['pages'] = 0
                    job.pop('idf_sections', None)
                    job.pop('idf_section_count', None)
                    job['revision'] += 1
                    event(job, source_error)
                    self.store.save(job)
                continue
            try:
                if restore_source_underlay(self,job):self.store.save(job)
            except (InputError,OSError):
                job.update(status='failed',error='原始同步图页不可用，请重新同步后出图。',pages=[],result=None,artifacts=[],artifact_dir='')
                self.store.save(job)
            if job['status'] in BUSY:
                job.update(status='interrupted', error='服务重启中断了任务，请检查引擎后重试。')
                event(job, job['error'])
                self.store.save(job)
        self.thread = Thread(target=self.worker, daemon=True) if start_worker else None
        if self.thread:
            self.thread.start()

    def close(self):
        self.stopped.set()
        if self.thread:
            self.thread.join(timeout=2)

    def create(self, mode, files: list[tuple[str, bytes]], rules=None, project_id=None, *, job_id=None, task_id=None, source_path=None,hierarchy=None):
        from app.services.pipeline_imports import ImportDraft, assemble_import
        from app.services.task_inputs import remove_owned_directory

        with self.store.lock:
            job, model = self.prepare_import(mode, files, rules, project_id, job_id=job_id,
                                            task_id=task_id, source_path=source_path, hierarchy=hierarchy)
            try:
                created, neighbours = assemble_import(self, [ImportDraft(job, model)])
                self.store.save_many([*created, *neighbours])
            except Exception:
                remove_owned_directory(self.store.directory(job['id']), self.store.root/'jobs')
                raise
        return public_job(created[0])

    def prepare_import(self, mode, files, rules=None, project_id=None, *, job_id=None, task_id=None, source_path=None, hierarchy=None, model=None):
        """Write source files and parse IDF metadata before making weld rows."""
        if mode not in {'paired', 'restore'}:
            raise InputError('请选择配套文件或单 IDF 模式。')
        if not files or len(files) > 101 or sum(len(data) for _, data in files) > 150*1024*1024:
            raise InputError('请选择文件；单个任务最多 101 份文件、合计 150 MB。')
        names = set()
        for name, data in files:
            if (not name or Path(name).name != name or '/' in name or '\\' in name or len(name) > 150
                    or Path(name).suffix.lower() not in {'.idf', '.plt', '.hit', '.pdf'}):
                raise InputError('当前阶段接收 IDF、PLT、HIT 及可选的原始 PDF 底图；PCF 将在后续完善。')
            if name.casefold() in names:
                raise InputError('同一任务包含重名文件。')
            if len(data) > 80*1024*1024:
                raise InputError(f'{name} 超过 80 MB。')
            names.add(name.casefold())
        sources = [(name, data) for name, data in files if Path(name).suffix.lower() == '.idf']
        if len(sources) != 1:
            raise InputError('每个任务需要且仅需要一份 IDF；多条管线请分别创建任务。')
        if mode == 'restore' and len(files) != 1:
            raise InputError('单 IDF 模式仅上传 IDF；已有 PLT／HIT 请选择配套文件模式。')
        model = model if model is not None else parse_idf(sources[0][1])
        project = self.projects.get(project_id or 'default')
        if not project['enabled']:
            raise InputError('该项目已停用，请选择启用的项目。')
        if not project['profile_enabled'] or project['profile_deleted']:raise InputError('项目绑定的出图配置不可用，请先更换或启用配置。')
        job_id = job_id or uuid.uuid4().hex
        directory = self.store.directory(job_id)
        if directory.exists():
            raise InputError('任务工作目录已存在，未覆盖任何文件。')
        uploads = directory/'uploads'
        uploads.mkdir(parents=True)
        try:
            for name, data in files:
                (uploads/name).write_bytes(data)
            (directory/'source.idf').write_bytes(sources[0][1])
        except OSError:
            from app.services.task_inputs import remove_owned_directory
            remove_owned_directory(directory, self.store.root/'jobs')
            raise
        job = {'id': job_id, 'name': model.name, 'mode': mode, 'status': 'needs_engine' if mode == 'restore' else 'ready',
               'task_id': task_id, 'source_path': source_path or sources[0][0],
               'hierarchy':deepcopy(hierarchy or {}),'site_id':(hierarchy or {}).get('site_id'),'zone_id':(hierarchy or {}).get('zone_id'),
               'created_at': timestamp(), 'revision': 1, 'rules': (rules.model_dump() if rules else deepcopy(project['rules'])),
               'rules_overridden':rules is not None,
               'drawing_template': project['drawing_template'] if mode=='restore' else 'source',
               'prefabrication':deepcopy(project['prefabrication']),
               'component_numbering':deepcopy(project.get('component_numbering',{})), 'component_selection':selection({}),
               'project_id': project['id'], 'project_name': project['name'], 'project_revision': project['revision'],
               **profile_snapshot(project),
               'imported_rows': [], 'table_import_id': None,
               'inputs': [{'name': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()} for name, data in files],
               'bundle_dir': str(uploads) if mode == 'paired' else '', 'artifact_dir': '', 'artifacts': [],
               'welds': [], 'weld_numbering':{'enabled':False},'end_weld_plan':[], 'segmentation':{'status':'not_run','cuts':[],'issues':[]}, 'pages': [], 'materials': model.materials, 'warnings': [], 'events': [], 'error': '', 'result': None}
        return job, model

    def load_model(self, job):
        if error := disconnected_source_error(job.get('source_origin')):
            raise InputError(error)
        directory = self.store.directory(job['id'])
        model = parse_idf((directory/'source.idf').read_bytes())
        engine_audit = job.get('engine_audit', {})
        model.options = engine_audit.get('effective_options', model.options).copy()
        model.locators.update({key: tuple(value) for key, value in engine_audit.get('locators', {}).items()})
        for component in model.components:
            component.reference = engine_audit.get('references', {}).get(component.id, component.reference)
        return model

    def load(self, job, *, model=None):
        if model is None:
            model = self.load_model(job)
        engine_audit = job.get('engine_audit', {})
        sheets = pair_sheets(Path(job['bundle_dir']), model.name) if job['bundle_dir'] else []
        if sheets:
            refs = {component.reference for component in model.components if component.reference}
            hit_refs = {hit.reference for sheet in sheets for hit in sheet.hits}
            accepted=refs|set(model.locators)|set(engine_audit.get('weld_references',{}).values())|set(engine_audit.get('component_references',{}).values())
            unknown_sheets=[sheet for sheet in sheets if sheet.hits and accepted and
                            not accepted.intersection(hit.reference for hit in sheet.hits)]
            if unknown_sheets:
                expected = set()
                if any(reference.startswith('WELD_') for reference in hit_refs):
                    cuts=job.get('segmentation',{}).get('cuts',pipe_cut_rows(job.get('welds',[])))
                    # A saved plot can carry a locator from the broader recognition mode.
                    match_rules = WeldRules.model_validate(dict(job['rules'], threaded_weld_mode='ports'))
                    rows, _ = build_welds(model, match_rules, split_plan=cuts, number=False,
                                          boundaries=job.get('end_weld_plan', []))
                    expected = {'WELD_'+key for row in rows for key in (row['weld_id'], row.get('legacy_weld_id', row['weld_id']))}
                    expected.update('WELD_'+row['weld_id'] for row in job.get('welds', []))
                for sheet in unknown_sheets:
                    if not expected.intersection(hit.reference for hit in sheet.hits):
                        raise InputError(f'第 {sheet.number} 页 HIT 没有当前管线的共同元件引用，请检查是否属于同一管线、同一批次。')
            if model.exporter.startswith('AVEVA E3D') and any(reference.startswith('WELD_') for reference in hit_refs) and any(not sheet.base_pdf for sheet in sheets):
                raise InputError('这组 PLT 使用 TrueType 文字，请同时附上与各页 PLT 同名的原始 PDF 底图。')
        return model, sheets

    def paired_files(self,job_id,files,revision):
        initial=self.store.get(job_id)
        require_idle(initial,revision)
        if initial['mode']!='paired':raise InputError('只有配套文件任务可以补充图页。')
        with staged_paired_files(self.store.directory(job_id),initial['bundle_dir'],files) as (stage,manifest,changed):
            def update(job):
                require_idle(job,revision)
                changed_pages={p['number'] for p in job['pages'] if p['stem'].casefold() in changed}
                cleared=0
                for row in [*job['welds'],*job.get('component_objects',[])]:
                    if row.get('location') and row['location']['page'] in changed_pages:
                        row['location'],row['location_status']=None,'unresolved'
                        cleared+=1
                job['bundle_dir']=str(stage)
                job['inputs']=[i for i in job['inputs'] if Path(i['name']).suffix.lower()=='.idf']+manifest
                self.rebuild(job)
                recover_pipeline(self, job)
                job['revision']+=1
                job['status'],job['error']='ready',''
                event(job,f'已更新 {len(job["pages"])} 页配套图纸，保留焊口编号与分类。'+
                      (f'替换图页上的 {cleared} 个旧定位已重新核对。' if cleared else ''))
            return public_job(self.store.mutate(job_id,update))

    def rebuild(self, job, *, renumber_types=(), material_resolver=None, model=None):
        rules = WeldRules.model_validate(job['rules'])
        job['rules'] = rules.model_dump()
        discard_unconfirmed_automatic_ends(job)
        model, sheets = self.load(job, model=model)
        audit = job.get('engine_audit', {})
        if job['mode'] == 'restore' and not is_synced_idf(job) and 'idf_sections' not in job:
            record_idf_sections(job, model)
        if sheets and job.get('idf_sections') and not audit.get('section_pages'):
            sheets, audit = [], {}
            job.update(bundle_dir='', generated_inputs=[], engine_audit=audit)
            for row in [*job['welds'], *job.get('component_objects', [])]:
                row.update(location=None, location_status='unresolved', location_candidates=[])
        resolver = material_resolver or self.materials.resolver()
        cuts = job.get('segmentation', {}).get('cuts', pipe_cut_rows(job['welds']))
        welds, warnings = build_welds(model, rules, job['welds'], resolver=resolver, split_plan=cuts,
                                       number=False,boundaries=job.get('end_weld_plan', []),start_weld_id=job.get('numbering_start_weld_id'))
        unique_welds = remove_adjacent_duplicates(job, welds)
        if 'end_weld_report' in job:
            boundaries = [row['boundary_evidence'] for row in unique_welds if 'boundary_evidence' in row]
            job['end_weld_report'].update(added=len(boundaries), suppressed=len(welds) - len(unique_welds),
                                          reused=sum(record.get('reused', False) for record in boundaries))
        welds = unique_welds
        warnings.extend(audit.get('warnings', []))
        warnings.extend(job.get('source_warnings', []))
        warnings.extend(job.get('reimport_warnings', []))
        job['table_errors'], job['import_comparison'] = [], None
        if job.get('imported_rows'):
            comparison = reconcile(model, welds, job['imported_rows'], previous=job['welds'],authoritative=job.get('weld_table_authoritative',False))
            welds = comparison.pop('rows')
            comparison.pop('resolved_rows')
            job['table_errors'] = comparison['errors']
            job['import_comparison'] = comparison
        enrich_welds(model, welds, resolver, self.materials.dimensions(), cuts=cuts)
        overlay_imported_fields(welds)
        if numbers := job.get('material_piece_numbers'):
            bind_material_numbers(welds, material_pieces(model, welds, cuts=cuts), numbers)
        job['material_issues'] = []
        job['material_revision'] = resolver.version
        if 'component_selection' not in job:
            # Earlier versions assigned all auto numbers during extraction.
            for row in job.get('component_objects',[]):
                if row.get('number_source')!='manual':row.update(number='',number_source='none')
        job['component_selection']=selection(job)
        objects=build_objects(model,job.get('component_numbering',{}),job.get('component_objects',[]),
                   active_types=[k for k,v in job['component_selection'].items() if v],renumber_types=renumber_types,unit_no=job_unit(job))
        from app.services.components.imports import apply_overrides
        job['component_objects']=apply_overrides(job,objects)
        section_pages = audit.get('section_pages', {})
        if sheets:
            if section_pages:
                locate_sections(model, sheets, welds, job['component_objects'], job['idf_sections'], audit)
            else:
                support_points = support_controls(model, sheets)
                locate_welds(model, sheets, welds, audit.get('weld_references'), support_points=support_points)
                locate_objects(model, sheets, job['component_objects'], audit, support_points=support_points)
        apply_recovery(job, welds)
        unanchored = set(audit.get('unanchored_welds', []))
        if unanchored:
            numbers = [row['number'] for row in welds if row['weld_id'] in unanchored]
            warnings.append('部分焊口缺少可靠的原生定位上下文，请复核图上位置：'+'、'.join(numbers[:12]))
        if job['mode']=='paired':
            job['paired_input']=paired_input_report(model,sheets,welds)
            warnings.extend(paired_input_warnings(job['paired_input']))
        else:job.pop('paired_input',None)
        job['welds'], job['warnings'] = welds, warnings
        job.setdefault('weld_numbering',{'enabled':True})['pending']=sum(not row.get('number') for row in welds)
        job['pages'] = [{'number': sheet.number, 'stem': sheet.stem, 'width_mm': sheet.plot.width_mm,
                         'height_mm': sheet.plot.height_mm, 'hit_count': len(sheet.hits)} for sheet in sheets]
        for page in job['pages']:
            if section := section_pages.get(str(page['number'])):
                page['section'] = section
        job['summary'] = {'components': len(model.components), 'welds': len(welds), 'pages': len(sheets),
                          'located': sum(bool(row['location']) for row in welds),
                          'unclassified': sum(row['classification'] == 'unknown' for row in welds)}
        job['exporter'], job['origin_mm'], job['bore_unit'] = model.exporter, list(model.origin_mm), model.bore_unit
        job['artifacts'], job['artifact_dir'], job['result'] = [], '', None
        job['analysis_version'] = ANALYSIS_VERSION
        job['end_targets'] = sorted({named(boundary['other_pipeline']) for boundary in model.boundaries})

    def ensure_current_analysis(self, job):
        """Upgrade old cached topology once; keep frozen rules, cuts and edits."""
        changed = discard_unconfirmed_automatic_ends(job)
        needs_sections = job['mode'] == 'restore' and not is_synced_idf(job) and 'idf_sections' not in job
        if not changed and job.get('analysis_version') == ANALYSIS_VERSION:
            if not needs_sections:
                return
            record_idf_sections(job, self.load_model(job))
            if not job['idf_sections']:
                return True
        self.rebuild(job)
        job['revision'] += 1
        event(job,'已更新管线连接与图纸定位信息，保留当前配置、分段方案及人工修改。')
        return True

    def number_welds_batch(self,job_ids,progress=None):
        from app.services.weld_numbering import number_jobs
        return number_jobs(self,job_ids,progress)

    def set_project_configuration(self, job, project, *, reset_overrides=False):
        template = project_drawing_template(job, project, reset_override=reset_overrides)
        layout_changed = template != job.get('drawing_template', 'source')
        if reset_overrides:
            job.update(rules_overridden=False, drawing_template_overridden=False)
        if not job.get('rules_overridden'):
            job['rules'] = deepcopy(project['rules'])
        job.update(project_id=project['id'], project_name=project['name'], project_revision=project['revision'],
                   drawing_template=template, prefabrication=deepcopy(project['prefabrication']),
                   component_numbering=deepcopy(project.get('component_numbering', {})), **profile_snapshot(project))
        if layout_changed:
            job.update(bundle_dir='', generated_inputs=[], engine_audit={})
            for row in [*job['welds'], *job.get('component_objects', [])]:
                row.update(location=None, location_status='unresolved', location_candidates=[])

    def refresh_draw_configuration(self, job, project):
        if not project['enabled'] or not project['profile_enabled'] or project.get('profile_deleted'):
            raise InputError('项目或出图配置未启用，无法生成图纸。')
        if not profile_changed(job, project) and job.get('project_revision') == project['revision']:
            return False
        self.set_project_configuration(job, project)
        self.rebuild(job)
        self.refresh_native_if_needed(job)
        job['revision'] += 1
        event(job, f'本次出图已读取项目最新配置「{project["profile_name"]}」。')
        return True

    def apply_project(self, job_id, project_id, revision):
        project = self.projects.get(project_id)
        def update(job):
            require_idle(job, revision)
            if job.get('zone_id'):
                from app.services.drawing_tree import DrawingTree
                DrawingTree(self.store,self.projects).binding(job['zone_id'],project_id)
            if not project['enabled']:
                raise InputError('该项目已停用。')
            self.set_project_configuration(job, project, reset_overrides=True)
            if job['mode']=='restore':
                job.update(bundle_dir='', generated_inputs=[], engine_audit={})
            self.rebuild(job)
            job['revision']+=1
            job.update(status='ready' if job['pages'] else 'needs_engine',error='')
            event(job,f'已应用出图配置「{project["profile_name"]}」。')
        return public_job(self.store.mutate(job_id,update))

    def refresh_materials(self, job_id, revision):
        def update(job):
            require_idle(job,revision)
            previous={row['weld_id'] for row in job['welds']}
            self.rebuild(job)
            if job['mode']=='restore' and previous!={row['weld_id'] for row in job['welds']}:
                job.update(bundle_dir='',generated_inputs=[],engine_audit={})
                self.rebuild(job)
            job['revision']+=1
            job.update(status='ready' if job['pages'] else 'needs_engine',error='')
            event(job,'已用当前材质库重新识别材质。')
        return public_job(self.store.mutate(job_id,update))

    def working_idf(self, job_id):
        from app.engines.pipe_cuts import embed_pipe_cuts
        job=self.store.get(job_id)
        require_idle(job)
        data=(self.store.directory(job_id)/'source.idf').read_bytes()
        return embed_pipe_cuts(data,parse_idf(data),job['welds'])[0]

    def apply_import(self, job_id, import_id, revision):
        def update(job):
            require_idle(job,revision)
            self.projects.get(job['project_id'])
            record = self.store.entity('weld-import',import_id)
            if record['project_id']!=job['project_id']:raise InputError('导入表不属于当前项目。')
            model,_=self.load(job)
            comparison=compare_import(model, job, record['rows'], self.materials.resolver())
            if comparison['errors']:raise InputError('；'.join(comparison['errors'][:8]))
            job.update(imported_rows=comparison['resolved_rows'],weld_table_authoritative=True,table_import_id=import_id,welds=comparison['rows'])
            self.invalidate_imported_cut_base(job)
            self.rebuild(job)
            job['revision']+=1
            job.update(status='ready' if job['pages'] else 'needs_engine',error='')
            event(job,f'已应用导入焊口表，共 {comparison["count"]} 个焊口。')
        return public_job(self.store.mutate(job_id,update))

    def reset_import(self, job_id, revision):
        def update(job):
            require_idle(job,revision)
            job.update(imported_rows=[],weld_table_authoritative=False,table_import_id=None)
            for weld in job['welds']:
                if weld.get('number_source') == 'imported':
                    weld.update(number='', sequence=0)
                    for field in ('number_source', 'raw_number', 'number_format', 'endpoint_weld_ids', 'manual_number'):
                        weld.pop(field, None)
            if job['mode']=='restore':job.update(bundle_dir='',generated_inputs=[],engine_audit={})
            self.rebuild(job)
            job['revision']+=1
            job.update(status='ready' if job['pages'] else 'needs_engine',error='')
            event(job,'已恢复按项目规则自动生成焊口表。')
        return public_job(self.store.mutate(job_id,update))

    def rules(self, job_id, rules, revision):
        def update(job):
            require_idle(job, revision)
            job['rules'] = rules.model_dump()
            job['rules_overridden']=True
            self.rebuild(job)
            self.refresh_native_if_needed(job)
            job['revision'] += 1
            job['status'], job['error'] = ('ready' if job['pages'] else 'needs_engine'), ''
            event(job, '焊口规则已更新。点击焊口编号可重新应用编号规则。')
        return public_job(self.store.mutate(job_id, update))

    def template(self, job_id, template_id, revision):
        template = drawing_template(template_id)
        def update(job):
            require_idle(job, revision)
            if template_id == job.get('drawing_template', 'source'):
                return
            if is_synced_idf(job):
                raise InputError('PDMS 同步管线沿用同步时的工程出图配置。更换模板后请重新同步。')
            if job['mode'] != 'restore':
                raise InputError('配套 PLT／HIT 已完成排版；请以单 IDF 模式创建任务，再选择模板重新还原。')
            job.update(drawing_template=template_id, drawing_template_overridden=True,
                       bundle_dir='', generated_inputs=[], engine_audit={})
            # Paper locations belong to the previous layout; classifications are model based.
            for weld in [*job['welds'],*job.get('component_objects',[])]:
                weld['location'], weld['location_status'] = None, 'unresolved'
            self.rebuild(job)
            job['revision'] += 1
            job['status'], job['error'] = 'needs_engine', ''
            event(job, f'已选择{template["name"]}。请重新生成图纸；旧图页定位已清除，焊口分类保留。')
        return public_job(self.store.mutate(job_id, update))

    def edit_weld(self, job_id, weld_id, values, revision):
        def update(job):
            require_idle(job, revision)
            row = next((row for row in job['welds'] if row['weld_id'] == weld_id), None)
            if row is None:
                raise InputError('找不到该焊口，可能已因分段规则变化而重新生成。')
            if 'classification' in values:
                if values['classification'] not in {'shop', 'field', 'unknown'}:
                    raise InputError('分类需要为预制、安装或未分类。')
                row['classification'], row['classification_source'] = values['classification'], 'manual'
                if job.get('prefabrication_result'):
                    row['prefabrication_rule']='MANUAL'
                    refresh_segments(job)
                if row.get('number_source') not in {'imported', 'manual'}:
                    refresh_number_labels([row],WeldRules.model_validate(job['rules']))
            if 'number' in values:
                number = values['number']
                if not isinstance(number, str):
                    raise InputError('焊口编号需要为文本；留空可恢复自动编号。')
                if number:
                    row.update(number=number, number_source='manual', manual_number=number)
                else:
                    row.pop('manual_number', None)
                    if row.get('imported_cells'):
                        row.update(number_source='imported', number=row['imported_cells']['焊点编号'])
                    else:
                        row['number_source'] = 'auto'
            rules=WeldRules.model_validate(job['rules'])
            if values.get('numbering_start') is True:
                job['numbering_start_weld_id'] = weld_id
            elif values.get('numbering_start') is False and job.get('numbering_start_weld_id') == weld_id:
                job.pop('numbering_start_weld_id', None)
            if values.get('number'):
                validate_numbers([w for w in job['welds'] if w.get('number')],rules)
            if values.get('number')=='' and row.get('number_source')=='auto':
                row['number']=display_number(row,rules) if row.get('raw_number') else ''
            refresh_number_labels(job['welds'],rules)
            if 'location' in values:
                location = values['location']
                if recovery := job.get('weld_location_recovery'):
                    recovery['welds'].pop(weld_id, None)
                row.pop('location_recovery_issue', None)
                if location is None:
                    row['location'], row['location_status'] = None, 'unresolved'
                else:
                    page = next((page for page in job['pages'] if page['number'] == location.get('page')), None)
                    if not page or not all(isinstance(location.get(key), (int, float)) for key in ('x_mm', 'y_mm')):
                        raise InputError('请指定有效图页和图纸坐标。')
                    if not (0 <= location['x_mm'] <= page['width_mm'] and 0 <= location['y_mm'] <= page['height_mm']):
                        raise InputError('人工定位坐标超出了图幅。')
                    row['location'] = {key: location[key] for key in ('page', 'x_mm', 'y_mm')} | {'method': 'manual'}
                    row['location_status'] = 'manual'
                    if row.get('xyz_mm') is None:
                        from app.services.table_locations import bind_imported_weld
                        if bind_imported_weld(self, job, row):
                            self.rebuild(job)
            job['revision'] += 1
            job['artifacts'], job['artifact_dir'], job['result'] = [], '', None
            job['status'] = 'ready' if job['pages'] else 'needs_engine'
            job['summary']['located'] = sum(bool(row['location']) for row in job['welds'])
            job['summary']['unclassified'] = sum(row['classification'] == 'unknown' for row in job['welds'])
            job.setdefault('weld_numbering',{})['pending'] = sum(not row.get('number') for row in job['welds'])
            if values.get('numbering_start') is True:
                event(job, '已设置本管线的焊口编号起点。')
            elif values.get('numbering_start') is False:
                event(job, '已恢复按管线连接顺序选取编号起点。')
            else:
                event(job, f'已更新焊口 {row["number"]}。')
        return public_job(self.store.mutate(job_id, update))

    def submit(self, job_id, action, revision):
        def enqueue(job):
            require_idle(job, revision)
            if action not in {'parse','classify'}:
                self.require_materials(job)
            if action in {'parse', 'draw','classify'}:
                if action == 'draw' and self.needs_native(job):
                    self.require_drawing_engine(job)
            elif action == 'restore':
                if job['mode'] != 'restore':
                    raise InputError('配套文件任务不需要调用 PDMS。')
                self.require_drawing_engine(job)
            elif action == 'render':
                if branch_location_conflicts(job['welds']):
                    raise InputError('支管台根部与支管端的纸面定位重合，请先更新焊口定位。')
                if not job['pages']:
                    raise InputError('请先补齐或还原 PLT／HIT。')
            else:
                raise InputError('无效任务操作。')
            job['status'], job['operation'], job['error'] = 'queued', action, ''
            event(job, '任务已进入本机串行队列。')
        job = self.store.mutate(job_id, enqueue)
        self.queue.put((job_id, action))
        return public_job(job)

    def require_materials(self, job):
        if error := disconnected_source_error(job.get('source_origin')):
            raise InputError(error)
        if job.get('table_errors'):
            raise InputError('导入焊口表尚未通过校验：'+'；'.join(job['table_errors'][:8]))
        validate_numbers([row for row in job['welds'] if row.get('number')], WeldRules.model_validate(job['rules']))

    def require_drawing_engine(self, job):
        settings, password = drawing_credentials(self, job)
        if not password:
            raise InputError('请先在引擎设置中保存对应的 PDMS 连接和密码。')
        if is_synced_idf(job):
            validate_connection(settings)
        else:
            validate_settings(settings)

    def needs_native(self, job):
        if job['mode'] != 'restore':
            return False
        audit = job.get('engine_audit', {})
        if (not job.get('bundle_dir') or not native_cuts_match(job) or branch_location_conflicts(job['welds'])
                or ('end_weld_plan' in job and end_weld_ids(job) != set(audit.get('end_weld_ids', [])))
                or (not is_synced_idf(job) and any(row.get('enabled') for row in job.get('component_objects', []))
                    and audit.get('component_locator_protocol') != 'component-context-v1')):
            return True
        if 'material_code_column_width' not in audit:
            materials = job.get('materials', {})
            if longest_material_code(materials) > material_code_column_width(audit.get('effective_options', ())):
                return True
            if any(len(row['code']) > TEXT_RECORD_WIDTH for row in materials.values()):
                source = (self.store.directory(job['id'])/'source.idf').read_bytes()
                lines = source.removeprefix(b'\xef\xbb\xbf').splitlines()
                if any(oversized_material_code_records(lines, parse_idf(source).records)):
                    return True
        return (audit.get('weld_locator_protocol') in {'port-context-v2', 'port-context-v3'}
                and needs_locator_update(self.load_model(job), job['welds'], audit))

    def parse_current(self, job):
        project = self.projects.get(job['project_id'], include_deleted=True)
        if project['enabled'] and not project.get('deleted_at'):
            self.set_project_configuration(job, project, reset_overrides=True)
        self.rebuild(job)
        self.refresh_native_if_needed(job)
        return job

    def refresh_native_if_needed(self, job):
        if job['mode'] != 'restore' or not job.get('bundle_dir'):
            return
        known = set(job.get('engine_audit', {}).get('weld_references', {}))
        known.update(row['weld_id'] for row in job['welds'] if row.get('location'))
        if not native_cuts_match(job) or any(row['weld_id'] not in known and row.get('xyz_mm') is not None for row in job['welds']):
            job.update(bundle_dir='', generated_inputs=[], engine_audit={})
            self.rebuild(job)

    def invalidate_imported_cut_base(self, job):
        if job['mode'] == 'restore' and not native_cuts_match(job):
            job.update(bundle_dir='', generated_inputs=[], engine_audit={})

    def classifications(self, job_id, mapping, revision, version='external'):
        def update(job):
            require_idle(job, revision)
            known = {row['weld_id'] for row in job['welds']}
            if mapping.keys()-known or any(value not in {'unknown', 'shop', 'field'} for value in mapping.values()):
                raise InputError('分类结果包含未知焊口 ID 或无效分类，未写入任何结果。')
            rules = WeldRules.model_validate(job['rules'])
            for row in job['welds']:
                if row['weld_id'] in mapping:
                    row['classification'], row['classification_source'] = mapping[row['weld_id']], 'external'
            refresh_number_labels(job['welds'],rules)
            job['revision'] += 1
            job['classification_version'] = version
            job['artifacts'], job['artifact_dir'], job['result'] = [], '', None
            job['summary']['unclassified'] = sum(row['classification'] == 'unknown' for row in job['welds'])
            job['status'] = 'ready' if job['pages'] else 'needs_engine'
            event(job, f'已接收 {len(mapping)} 个焊口分类结果（{version}），原图纸需要重新生成。')
        return public_job(self.store.mutate(job_id, update))

    def worker(self):
        while not self.stopped.is_set():
            try:
                job_id, action = self.queue.get(timeout=.3)
            except Empty:
                continue
            try:
                if action.startswith('scope-') and self.scope_executor:self.scope_executor(job_id, action[6:])
                elif action.startswith('task-') and self.task_executor:self.task_executor(job_id, action[5:])
                elif action=='catalogue':self.execute_catalogue(job_id)
                else:self.execute(job_id, action)
            except Exception:
                logging.getLogger(__name__).exception('后台任务处理异常：%s %s', action, job_id)
            finally:
                self.queue.task_done()

    def calculate_classifications(self, originals, *, isolate_failures=False, progress=None):
        original_by_id = {row['id']:row for row in originals}
        rejected = []

        def reject(job,error):
            job = original_by_id[job['id']]
            message=f'管线 {job["name"]}：{error}'
            job.update(status='failed',error=message)
            event(job,message)
            rejected.append(job)

        copies = [deepcopy(row) for row in originals]
        try:
            completed=classify_jobs(self,copies,on_invalid=reject if isolate_failures else None,progress=progress)
        except Exception as error:
            message=str(error) if isinstance(error,(InputError,ValueError)) else f'预制划分未完成：{type(error).__name__}'
            for row in originals:
                row.update(status='failed',error=message)
                event(row,message)
            return originals
        for row in completed:
            report=row['prefabrication_result']
            event(row,f'预制划分完成：S 口 {report["shop"]} 个、F 口 {report["field"]} 个，保留人工／导入分类 {report["manual"]} 个。')
        results = {row['id']:row for row in [*completed,*rejected]}
        return [results[row['id']] for row in originals]

    def classify_batch(self,job_ids,*,isolate_failures=False):
        originals=[self.store.get(key) for key in job_ids]
        for row in originals:
            row['status']='classifying'
            event(row,'正在划分预制／安装口。')
        self.store.save_many(originals)
        self.store.save_many(self.calculate_classifications(originals,isolate_failures=isolate_failures))

    def execute(self, job_id, action, *, project=None):
        try:
            def begin(job):
                job['status'] = 'parsing' if action == 'parse' else 'classifying' if action == 'classify' else 'restoring' if action == 'restore' else 'rendering'
                if action in {'draw','render'}:
                    job.update(result=None,artifacts=[],artifact_dir='')
                event(job, '正在解析 IDF。' if action == 'parse' else '正在划分预制／安装口。' if action == 'classify' else '正在生成图纸。')
            self.store.mutate(job_id, begin)
            job = self.store.get(job_id)
            if action in {'draw', 'restore'}:
                project = project or self.projects.get(job['project_id'])
                if self.refresh_draw_configuration(job, project):
                    self.store.save(job)
            if action in {'draw','render'} and self.ensure_current_analysis(job):self.store.save(job)
            if action == 'parse':
                self.parse_current(job)
                job['revision'] += 1
                job.update(status='ready' if job['pages'] else 'needs_engine', error='')
                event(job, 'IDF 已重新解析，能够匹配的人工编号、分类和定位已保留。')
            elif action=='classify':
                job=classify_job(self,job)
                report=job['prefabrication_result']
                event(job,f'预制划分完成：S 口 {report["shop"]} 个、F 口 {report["field"]} 个，保留人工／导入分类 {report["manual"]} 个。')
            else:
                self.require_materials(job)
                if action == 'restore' or (action == 'draw' and self.needs_native(job)):
                    job = restore_job(self, job, restore_idf, project=project)
                    if action == 'draw':
                        job['status'] = 'rendering'
                        self.store.save(job)
                if action != 'restore':
                    if recover_pipeline(self, job):
                        self.store.save(job)
                    job = render_job(self, job, render_drawings)
            self.store.save(job)
            from app.services.pipelines import prune
            prune(self.store,job)
        except Exception as error:
            message = str(error) if isinstance(error, (InputError, ValueError)) else f'任务运行失败：{type(error).__name__}'
            try:
                _, secret = drawing_credentials(self, job)
            except InputError:
                secret = ''
            if secret:
                message = message.replace(secret, '[REDACTED]')
            def fail(job):
                job['status'], job['error'] = 'failed', message
                event(job, message)
            self.store.mutate(job_id, fail)

    def catalogue_status(self):
        return {key:value for key,value in self.store.entity('meta','catalogue-sync',{'status':'idle'}).items() if key!='directory'}

    def sync_catalogue(self):
        with self.store.lock:
            if self.catalogue_status()['status'] in {'queued','running'}:raise ConflictError('材质同步正在进行。')
            if not self.settings.public()['available'] or not self.settings.password():raise InputError('请先配置可用的 PDMS 引擎。')
            key=uuid.uuid4().hex
            self.store.put_entity('meta','catalogue-sync',{'id':key,'status':'queued','error':'','started_at':timestamp()})
            self.queue.put((key,'catalogue'))
        return self.catalogue_status()

    def execute_catalogue(self, key):
        directory = None
        secret = ''
        try:
            directory = engine_workspace_root()/'catalogues'/key
            self.store.put_entity('meta','catalogue-sync',{'id':key,'status':'running','error':'','directory':str(directory)})
            settings, secret = self.settings.credentials()
            records,source=export_catalogue(settings,secret,directory)
            report=self.materials.merge_native(records,source)
            archived=self.store.root/'catalogues'/key
            archived.mkdir(parents=True,exist_ok=True)
            for name in ('materials.xml','engine.log'):
                if (directory/name).is_file():shutil.copy2(directory/name,archived/name)
            self.store.put_entity('meta','catalogue-sync',{'id':key,'status':'completed','error':'','directory':str(archived),'report':report})
        except Exception as error:
            message=str(error) if isinstance(error,(InputError,ValueError)) else '材质同步失败：'+type(error).__name__
            self.store.put_entity('meta','catalogue-sync',{'id':key,'status':'failed','error':message.replace(secret,'[REDACTED]') if secret else message,'directory':str(directory or '')})

    def preview(self, job_id, page_number):
        from app.services.drawing_previews import source_svg
        return source_svg(self.store.get(job_id), page_number)

    def artifact(self, job_id, filename):
        job = self.store.get(job_id)
        if filename not in job['artifacts'] or not job['artifact_dir']:
            raise InputError('图纸尚未生成或已因焊口表变更而失效。')
        if filename == 'delivery.zip':
            from app.services.drawing_delivery import archive_path
            return archive_path(self.store.root, job['artifact_dir'], [job], job.get('result') or {})
        return Path(job['artifact_dir'])/filename

    def engine_log(self, job_id):
        job = self.store.get(job_id)
        path = Path(job.get('engine_run_dir') or self.store.directory(job_id))/'engine.log'
        if not path.is_file():
            raise InputError('本任务尚未生成引擎日志。')
        text = path.read_text(encoding='utf-8')
        try:
            _, secret = drawing_credentials(self, job)
        except InputError:
            secret = ''
        return text.replace(secret, '[REDACTED]') if secret else text
