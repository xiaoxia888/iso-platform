"""Partial batch import with per-pipeline outcomes and a durable failure list."""
import csv
import logging
import uuid

from app.domain.models import ConflictError, InputError
from app.services.drawing_tree import DrawingTree
from app.services.input_matching import match_inputs
from app.services.pipeline_imports import assemble_import, publish_import, stage_pipeline
from app.services.storage import timestamp
from app.services.task_inputs import remove_owned_directory

logger=logging.getLogger(__name__)


def import_staged(tasks, key, inputs, project_id, title='', zone_id=None, ignored=0, progress=None):
    store, jobs = tasks.store, tasks.jobs
    with store.lock:
        project = jobs.projects.get(project_id)
        if not project['enabled']:
            raise InputError('项目已停用。')
        hierarchy = DrawingTree(store, jobs.projects).binding(zone_id, project_id)
        title = title.strip()
        if len(title) > 100 or any(ord(char) < 32 for char in title):
            raise InputError('批次名称最多 100 个单行字符。')
        plans, rows, unmatched = match_inputs(inputs,progress)
        drafts, paths_by_id, created = [], {}, []

        def reject(job_id, error):
            plan = paths_by_id[job_id]
            expected = isinstance(error, (InputError, ConflictError, OSError))
            if not expected:
                logger.error('Pipeline import failed: %s', plan['pipeline'], exc_info=error)
            remove_owned_directory(store.directory(job_id), store.root/'jobs')
            reason = str(error) if expected else f'读取管线数据未完成（{type(error).__name__}），本条未导入，请查看后台日志。'
            plan['row'].update(status='failed', reason=reason)

        def report_pipeline(name, success, failures):
            if progress:
                failed = failures + sum(row['status']=='failed' for row in rows)
                progress(phase='importing', done=success+failed, total=len(rows), current=name, success=success, failed=failed)

        try:
            for index, plan in enumerate(plans):
                if progress:
                    progress(phase='checking', done=index, total=len(plans), current=plan['pipeline'])
                job_id = uuid.uuid4().hex
                paths_by_id[job_id] = plan
                try:
                    drafts.append(stage_pipeline(jobs, inputs, plan, project_id, key, job_id, hierarchy))
                except Exception as error:
                    reject(job_id, error)
            created, neighbours = assemble_import(jobs, drafts, on_error=lambda draft,error:reject(draft.job['id'],error),
                                                   on_progress=report_pipeline,
                                                   on_locating=(lambda name, done, total: progress(
                                                       phase='locating', done=done, total=total, current=name)) if progress else None)
            for job in created:
                plan = paths_by_id[job['id']]
                plan['row'].update(status='imported', reason='', job_id=job['id'], files=plan['source_files'])
            report_id = uuid.uuid4().hex
            summary = {'id': report_id, 'total': len(rows), 'imported': len(created),
                       'failed': len(rows)-len(created), 'ignored': inputs.ignored + max(0, min(ignored, 100000))}
            report = dict(summary, project_id=project_id, task_id=key if created else None,
                          created_at=timestamp(), rows=rows, unmatched=unmatched)
            save_report(store, report)
            if created:
                task = {'id':key,'title':title,'created_at':timestamp(),'revision':1,'state':'idle','project_id':project_id,
                        'project_name':project['name'],'mode':inputs.mode,'result':None,'artifacts':[],'error':'','import_report':summary}
                publish_import(store, task, created, neighbours, drafts)
            if progress:progress(status='completed',phase='completed',done=len(rows),total=len(rows),success=len(created),failed=len(rows)-len(created),report_id=report_id,current='')
            return {'task': tasks.get(key) if created else None, 'report': report}
        except Exception:
            if not store.entity('drawing-task', key, {}):
                for job_id in paths_by_id:
                    remove_owned_directory(store.directory(job_id), store.root/'jobs')
            raise
        finally:
            remove_owned_directory(inputs.directory, store.root/'tasks')
            if not created:
                remove_owned_directory(inputs.directory.parent, store.root/'tasks')


def save_report(store, report):
    store.directory(report['id'])  # Validate ID before using it as an owned path.
    directory = store.root/'task-imports'/report['id']
    directory.mkdir(parents=True, exist_ok=True)
    with (directory/'failures.csv').open('w', encoding='utf-8-sig', newline='') as output:
        writer = csv.writer(output)
        writer.writerow(['IDF路径', '管线号', '失败原因'])
        for row in report['rows']:
            if row['status'] == 'failed':
                writer.writerow([safe_cell(row[k]) for k in ('path', 'pipeline', 'reason')])
    store.put_entity('task-import', report['id'], report)


def safe_cell(value):
    text = str(value)
    return "'"+text if text.startswith(('=', '+', '-', '@', '\t', '\r')) else text


def get_report(store, key):
    store.directory(key)
    return store.entity('task-import', key)
