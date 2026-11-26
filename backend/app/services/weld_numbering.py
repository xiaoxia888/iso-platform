"""Resolve cross-pipeline ends, rebuild the weld tables and number each once."""
from collections import defaultdict, deque
import hashlib
import logging
from pathlib import Path

from app.domain.models import InputError
from app.domain.rules import NUMBER_RULES, WeldRules
from app.services.end_welds import PROTOCOL, apply_end_plan, build_end_plans, end_plan_state, named
from app.services.jobs import ANALYSIS_VERSION
from app.services.numbering import renumber_welds
from app.services.numbering_order import BRANCH_REVIEW, REVIEW, START_REVIEW
from app.services.pipeline_imports import pipeline_references
from app.services.prefabrication import weld_signature
from app.services.storage import timestamp
from app.services.welds import order_welds

END_STAGE = '读取 IDF 并识别跨管线焊口'
NUMBER_STAGE = '识别管线内焊口并统一编号'


def can_reuse_welds(service, job, resolver, prior_plan):
    if (job.get('analysis_version') != ANALYSIS_VERSION or job.get('material_revision') != resolver.version
            or end_plan_state(job) != prior_plan):
        return False
    source = next((f['sha256'] for f in job['inputs'] if Path(f['name']).suffix.lower()=='.idf'), None)
    return source == hashlib.sha256((service.store.directory(job['id'])/'source.idf').read_bytes()).hexdigest()


def refresh_welds_for_numbering(service, job, model, resolver, rules, plan, selected, *, recognition_changed):
    prior_plan = end_plan_state(job)
    previous_report = job.get('end_weld_report', {})
    apply_end_plan(job, plan, selected)
    if recognition_changed or not can_reuse_welds(service, job, resolver, prior_plan):
        service.rebuild(job, material_resolver=resolver, model=model)
        return

    if not job.get('imported_rows'):
        report = job.get('prefabrication_result')
        classified = report and report.get('weld_signature') == weld_signature(job['welds'])
        job['welds'], warnings = order_welds(model, job['welds'], rules, start_weld_id=job.get('numbering_start_weld_id'))
        job['warnings'] = [w for w in job['warnings'] if w not in {REVIEW, BRANCH_REVIEW, START_REVIEW}] + warnings
        if classified:
            report['weld_signature'] = weld_signature(job['welds'])
    job['end_weld_report'].update({key: previous_report.get(key, 0) for key in ('added', 'suppressed', 'reused')})
    job.update(artifacts=[], artifact_dir='', result=None)


def number_jobs(service, job_ids, progress=None):
    service.store.save_many(calculate_numbered_jobs(service, job_ids, progress))
    return [service.store.get(key) for key in job_ids]


def calculate_numbered_jobs(service, job_ids, progress=None):
    entries, failed, updated = [], {}, {}
    resolver = service.materials.resolver()
    projects = {}
    changed_recognition = set()
    scope_hash = hashlib.sha256('|'.join(sorted(job_ids)).encode()).hexdigest()

    def report(stage, step, done, total, pipeline=''):
        if progress:
            progress(stage, step, done, total, pipeline)

    def reject(key, error):
        prior = service.store.get(key)
        if not isinstance(error, InputError):
            logging.getLogger(__name__).exception('焊口编号失败：%s', prior['name'])
        detail = str(error) if isinstance(error, InputError) else '焊口编号未完成：' + type(error).__name__
        prior.update(status='failed', error=detail)
        prior['events'].append({'time': timestamp(), 'message': detail})
        failed[key] = prior

    for index, key in enumerate(job_ids):
        job = service.store.get(key)
        report(END_STAGE, 1, index, len(job_ids), job['name'])
        try:
            if job['project_id'] not in projects:
                projects[job['project_id']] = service.projects.get(job['project_id'])
            current = projects[job['project_id']]
            if not current['enabled'] or not current['profile_enabled'] or current.get('profile_deleted'):
                raise InputError('项目或出图配置未启用，不能执行焊口编号。')
            job['rules'] = WeldRules.model_validate(job['rules']).model_dump()
            if not job.get('rules_overridden'):
                numbering_rules = WeldRules.model_validate(current['rules']).model_dump(include=NUMBER_RULES)
                if job['rules']['threaded_weld_mode'] != numbering_rules['threaded_weld_mode']:
                    changed_recognition.add(key)
                job['rules'].update(numbering_rules)
            model = service.load_model(job)
            entries.append((job, model, job['welds']))
        except Exception as error:
            reject(key, error)

    references = [(project, row) for project in projects for row in pipeline_references(service.store, project)]
    contexts = {(project, row['zone_id'], named(row['name'])) for project, row in references}
    plans = build_end_plans(entries, known_contexts=contexts, active_job_ids={row['id'] for _, row in references})
    selected = set(plans)
    neighbours = defaultdict(set)
    for key, plan in plans.items():
        peers = {port['peer_job_id'] for port in plan['suppressed_ports']}
        peers.update(row['peer']['job_id'] for row in plan['additions'] if row.get('peer'))
        for peer in peers & selected - {key}:
            neighbours[key].add(peer)
            neighbours[peer].add(key)

    for index, (job, model, _) in enumerate(entries):
        key = job['id']
        report(NUMBER_STAGE, 2, index, len(entries), job['name'])
        try:
            rules = WeldRules.model_validate(job['rules'])
            refresh_welds_for_numbering(service, job, model, resolver, rules, plans[key], selected,
                                        recognition_changed=key in changed_recognition)
            warnings = renumber_welds(job['welds'], rules, preserve_manual=True)
            for row in job['welds']:
                if row.get('number_source') not in {'manual', 'imported'}:
                    row['number_source'] = 'auto'
            job['warnings'] = list(dict.fromkeys([*job['warnings'], *warnings]))
            job['weld_numbering'] = {
                'enabled': True, 'pending': 0, 'numbered_at': timestamp(), 'protocol': PROTOCOL,
                'scope_count': len(job_ids), 'scope_hash': scope_hash,
                'rules': rules.model_dump(include=NUMBER_RULES),
            }
            job.update(revision=job['revision'] + 1, status='ready' if job['pages'] else 'needs_engine', error='')
            ends = job['end_weld_report']
            job['events'].extend([
                {'time': timestamp(), 'message': f'已核对 {ends["added"]} 个跨管线接口，处理 {ends["suppressed"]} 个相邻侧重复口。'},
                {'time': timestamp(), 'message': f'已对 {len(job["welds"])} 个焊口应用编号规则。'},
            ])
            updated[key] = job
        except Exception as error:
            reject(key, error)

    # Keep both sides of an interface at their previous version if either
    # side cannot be rebuilt. Independent pipelines can still succeed.
    rejected = deque(failed)
    while rejected:
        key = rejected.popleft()
        for peer in neighbours[key].intersection(updated):
            reject(peer, InputError(f'相邻管线 {failed[key]["name"]} 编号失败，已保留原焊口表，请一起重试。'))
            updated.pop(peer)
            rejected.append(peer)
    report('保存焊口编号', 2, len(entries), len(entries))
    return [updated.get(key) or failed[key] for key in job_ids]
