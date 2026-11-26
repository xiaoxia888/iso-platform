"""Resolve the imported pipes' connections before creating any weld tables."""
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
import json
import logging

from app.domain.models import InputError, Pipeline
from app.services.end_welds import apply_end_plan, build_end_plans, can_pair_zones, end_plan_state, named, pipeline_context
from app.services.pipelines import cleanup_retired, duplicates, inherit, require_retirable, retire_records, whole_pipeline_filter
from app.services.storage import timestamp


logger = logging.getLogger(__name__)


@dataclass
class ImportDraft:
    job: dict
    model: Pipeline
    replaces: tuple[str, ...] = ()


def stage_pipeline(service, inputs, plan, project_id, task_id, job_id, hierarchy):
    previous = duplicates(service.store, project_id, plan['pipeline'], hierarchy.get('zone_id'),
                          include_native_branches=True)
    replaces = tuple(row['id'] for row in previous)
    require_retirable(service.store, replaces)
    job, model = service.prepare_import(
        inputs.mode, [(name, path.read_bytes()) for name, path in plan['uploads']],
        project_id=project_id, job_id=job_id, task_id=task_id, model=plan['model'],
        source_path=str(plan['source'].relative), hierarchy=hierarchy,
    )
    job['source_files'] = plan['source_files']
    same_name = next((row for row in reversed(previous) if row['name'].casefold() == model.name.casefold()), None)
    if same_name:
        inherit(job, same_name)
    return ImportDraft(job, model, replaces)


def targets(model):
    return {named(boundary['other_pipeline']) for boundary in model.boundaries}


def pipeline_references(store, project_id):
    with store.connection() as database:
        return database.execute(f"""
            SELECT j.id, json_extract(j.payload,'$.name') name,
                   json_extract(j.payload,'$.zone_id') zone_id,
                   json_extract(j.payload,'$.end_targets') targets
            FROM jobs j LEFT JOIN entities t
              ON t.kind='drawing-task' AND t.id=json_extract(j.payload,'$.task_id')
            WHERE json_extract(j.payload,'$.project_id')=? AND json_extract(t.payload,'$.deleted_at') IS NULL
              AND {whole_pipeline_filter('j.payload')}
        """, (project_id,)).fetchall()


def related_entries(service, drafts, retired):
    """Load named and reverse references that resolve to the imports' ZONEs."""
    project = drafts[0].job['project_id']
    requested = {}
    previous_peers = defaultdict(set)
    for draft in drafts:
        context = pipeline_context(draft.job, draft.model.name)
        referenced = requested.setdefault(context, set())
        referenced.update(targets(draft.model))
        for old in (draft.job, *(service.store.get(key) for key in draft.replaces)):
            referenced.update(old.get('end_targets', []))
            peers = set(old.get('suppressed_end_links', {}).values())
            peers.update(port['peer_job_id'] for port in old.get('suppressed_end_ports', []))
            for record in old.get('end_weld_plan', []):
                referenced.add(named(record['other_pipeline']))
                if record.get('peer'):
                    peers.add(record['peer']['job_id'])
            for key in peers:
                previous_peers[key].add(named(old['name']))
    candidates = [row for row in pipeline_references(service.store, project) if row['id'] not in retired]
    contexts = set(requested).union((project, row['zone_id'], named(row['name'])) for row in candidates)
    by_name, by_target = defaultdict(set), defaultdict(set)
    for local, references in requested.items():
        by_name[local[2]].add(local)
        for reference in references:
            by_target[reference].add(local)
    related = []
    for candidate in candidates:
        name = named(candidate['name'])
        declared = set(json.loads(candidate['targets'])) if candidate['targets'] is not None else None
        context = (project, candidate['zone_id'], name)
        possible = set(requested) if declared is None else by_target[name].union(*(by_name[ref] for ref in declared))
        scoped = [local for local in possible if can_pair_zones(local, context, contexts)]
        known = previous_peers.get(candidate['id'], set())
        if not scoped and not known:
            continue
        job = service.store.get(candidate['id'])
        try:
            model = service.load_model(job)
        except (InputError, OSError):
            continue  # Unavailable saved sources cannot confirm a new interface.
        actual = targets(model)
        names = known | {local[2] for local in scoped if name in requested[local] or local[2] in actual}
        if names:
            related.append(((job, model, job['welds']), names))
    return related, contexts, {row['id'] for row in candidates}


def assemble_import(service, drafts, *, on_error=None, on_progress=None, on_locating=None):
    """Build unpublished rows and retry plans if a partial import drops a pipe."""
    from app.services.jobs import event

    pending = list(drafts)
    resolver = service.materials.resolver()
    while pending:
        new_ids = {draft.job['id'] for draft in pending}
        retired = {key for draft in pending for key in draft.replaces}
        neighbours, contexts, active_job_ids = related_entries(service, pending, retired | new_ids)
        entries = [(d.job, d.model, d.job['welds']) for d in pending]
        plans = build_end_plans([*entries, *(entry for entry, _ in neighbours)], subjects=new_ids,
                                known_contexts=contexts, active_job_ids=active_job_ids)
        new_jobs, changed, failures = [], [], {}
        for draft in pending:
            job = deepcopy(draft.job)
            if on_progress:
                on_progress(job['name'], len(new_jobs), len(failures))
            try:
                apply_end_plan(job, plans[job['id']], new_ids)
                service.rebuild(job, model=draft.model, material_resolver=resolver)
                event(job, '已解析 IDF、核对跨管线接口并识别焊口。')
                new_jobs.append(job)
            except Exception as error:
                failures[job['id']] = error
        if not failures:
            for (prior, model, _), names in neighbours:
                job = deepcopy(prior)
                apply_end_plan(job, plans[job['id']], new_ids | retired, related_names=names)
                if end_plan_state(job) == end_plan_state(prior):
                    continue
                try:
                    require_retirable(service.store, [job['id']])
                    if end_plan_state(job, diagnostics=False) != end_plan_state(prior, diagnostics=False):
                        service.rebuild(job, model=model, material_resolver=resolver)
                        job.update(revision=job['revision']+1, status='ready' if job['pages'] else 'needs_engine', error='')
                    event(job, '已根据导入的相邻管线更新跨线接口。')
                    changed.append(job)
                except Exception as error:
                    local_targets = targets(model)
                    dependencies = [d for d in pending if named(model.name) in targets(d.model) or
                                    named(d.model.name) in local_targets]
                    for draft in dependencies or pending:
                        failures[draft.job['id']] = error
        if not failures:
            if len(new_jobs) == 1:
                from app.services.paired_weld_recovery import recover_pipeline
                job = new_jobs[0]
                on_start = (lambda: on_locating(job['name'], 0, 1)) if on_locating else None
                recover_pipeline(service, job, on_start)
            else:
                # Drawing already verifies unresolved welds on demand with the configured engine.
                for job in new_jobs:
                    if job['mode'] == 'paired' and job['summary']['located'] < job['summary']['welds']:
                        event(job, '已使用原图定位，未定位焊口将在生成图纸时尝试校核。')
            return new_jobs, changed
        if on_error is None:
            raise next(iter(failures.values()))
        for draft in pending:
            if draft.job['id'] in failures:
                on_error(draft, failures[draft.job['id']])
        pending = [draft for draft in pending if draft.job['id'] not in failures]
    return [], []


def recheck_pipeline_interfaces(service, job_id, revision):
    """Re-evaluate the selected pipe and its referenced interfaces without renumbering."""
    from app.services.jobs import event, public_job, require_idle

    with service.store.lock:
        original = service.store.get(job_id)
        require_idle(original, revision)
        try:
            model = service.load_model(original)
        except OSError as error:
            raise InputError('当前管线的 IDF 源文件无法读取，请补导该管线。') from error
        related, contexts, active_job_ids = related_entries(service, [ImportDraft(original, model)], {job_id})
        neighbours = [entry for entry, _ in related]
        entries = [(original, model, original['welds']), *neighbours]
        plans = build_end_plans(entries, subjects={job_id}, known_contexts=contexts, active_job_ids=active_job_ids)
        local_name = named(model.name)
        available_names = {named(peer.name) for _, peer, _ in neighbours}
        declared_names = targets(model)
        checked_names = declared_names | available_names
        for issue in original.get('end_weld_report', {}).get('issues', []):
            if named(issue['other_pipeline']) in declared_names - available_names:
                plans[job_id]['issues'].append({
                    **{key: value for key, value in issue.items() if key not in {'other_port', 'distance_mm'}},
                    'reason': '当前项目内未读取到相邻管线的 IDF，暂时无法核对对端。',
                })
        checked_ids = set(plans) - {job_id}
        resolver = service.materials.resolver()
        updated = []
        for prior, current_model, _ in entries:
            key = prior['id']
            primary = key == job_id
            job = deepcopy(prior)
            apply_end_plan(job, plans[key], checked_ids if primary else {job_id},
                           related_names=checked_names if primary else {local_name})
            if end_plan_state(job) == end_plan_state(prior):
                continue
            require_idle(prior)
            if end_plan_state(job, diagnostics=False) != end_plan_state(prior, diagnostics=False):
                service.rebuild(job, model=current_model, material_resolver=resolver)
                job['revision'] += 1
                if job['status'] in {'completed', 'review'}:
                    job['status'] = 'ready' if job['pages'] else 'needs_engine'
            event(job, '已根据两侧 IDF 重新核对跨管线接口。')
            updated.append(job)
        if updated:
            service.store.save_many(updated)
        return public_job(next((job for job in updated if job['id'] == job_id), original))


def publish_import(store, task, created, neighbours, drafts):
    imported_ids = {job['id'] for job in created}
    retired = require_retirable(store, [key for draft in drafts if draft.job['id'] in imported_ids for key in draft.replaces])
    task.update(job_ids=[job['id'] for job in created], updated_at=timestamp())
    with store.connection() as database:
        store.write_jobs(database, [*created, *neighbours])
        store.write_entity(database, 'drawing-task', task['id'], task)
        retire_records(store, database, retired)
    try:
        cleanup_retired(store, retired)
    except Exception:
        logger.exception('导入已保存，旧管线的文件或导出结果未能清理。')
