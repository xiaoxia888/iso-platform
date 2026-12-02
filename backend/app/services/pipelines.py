"""Current pipeline replacement, including safe retirement of owned files."""
from copy import deepcopy
import json
import logging
from pathlib import Path
from app.domain.models import ConflictError
from app.services.storage import timestamp

WHOLE_PIPELINE_TASK = "COALESCE(json_extract(payload,'$.native_branch_count'),0)=0"


def whole_pipeline_filter(payload='payload'):
    return f"COALESCE(json_type({payload},'$.source_origin.branch'),'null')<>'object'"


def duplicates(store, project_id, name, zone_id, *, include_native_branches=False):
    names = "json_extract(payload,'$.name')=? COLLATE NOCASE"
    values = [project_id, zone_id or '', name]
    if include_native_branches and zone_id:
        names += """ OR (json_extract(payload,'$.source_origin.kind')='pdms'
                       AND json_type(payload,'$.source_origin.branch')='object'
                       AND ltrim(json_extract(payload,'$.source_origin.name'),'/')=? COLLATE NOCASE)"""
        values.append(name)
    with store.connection() as db:
        rows = db.execute(f"""
            SELECT payload FROM jobs WHERE json_extract(payload,'$.project_id')=?
              AND COALESCE(json_extract(payload,'$.zone_id'),'')=? AND ({names})
            ORDER BY json_extract(payload,'$.created_at'),id
        """, values).fetchall()
    return [json.loads(r[0]) for r in rows]

def inherit(new,old):
    for key in ['welds','component_objects','component_selection','imported_rows','table_import_id','weld_table_authoritative','component_table_overrides','weld_numbering','numbering_start_weld_id','weld_location_recovery','material_piece_numbers','fabrication_numbers']:
        if key in old:new[key]=deepcopy(old[key])
    def idf_hashes(row):
        return sorted(item['sha256'] for item in row['inputs'] if Path(item['name']).suffix.lower()=='.idf')
    previous=old.get('segmentation') or {'status':'completed','cuts':[r for r in old['welds'] if r['source']=='split'],'issues':[]}
    warnings=[]
    if idf_hashes(old)==idf_hashes(new):
        new['segmentation']=deepcopy(previous)
    elif previous.get('cuts') or previous.get('status') in {'completed','failed'}:
        warnings.append('源 IDF 已变化，原分段方案已清除，请重新执行管线分段；可匹配的人工编号和分类保留。')
    def plots(row):
        files=row['inputs'] if row['mode']=='paired' else row.get('generated_inputs',[])
        return sorted((item['name'],item['sha256']) for item in files if Path(item['name']).suffix.lower() in {'.plt','.hit','.pdf'})
    changed=old['mode']!=new['mode'] or (old.get('source_origin',{}).get('kind')=='pdms' and plots(old)!=plots(new))
    cleared=False
    if changed:
        for row in [*new['welds'],*new.get('component_objects',[])]:
            if row.get('location_status')=='manual':
                row.update(location=None,location_status='unresolved');cleared=True
    if cleared:
        warnings.append('源图纸已更新，旧图纸上的人工纸面定位已清除；编号和预制／安装分类保留，请复核新图位置。')
    if warnings:new['reimport_warnings']=warnings

def require_retirable(store,ids):
    from app.services.tasks import TASK_BUSY
    from app.services.jobs import require_idle
    jobs=[store.get(key) for key in set(ids)]
    for row in jobs:require_idle(row)
    for task_id in {r['task_id'] for r in jobs if r.get('task_id')}:
        task=store.entity('drawing-task',task_id,{})
        if task and task['state'] in TASK_BUSY:raise ConflictError('所属批次正在运行，请等待完成。')
        for child in store.task_jobs(task_id,detail=False):require_idle(child)
    return jobs


def cleanup(path,root):
    from app.services.task_inputs import remove_owned_directory
    try:remove_owned_directory(path,root)
    except OSError:logging.getLogger(__name__).exception('无法清理已移除管线的工作目录：%s',path)


def retire(store,ids):
    from app.services.pdms_sync_state import cleanup_attempt_logs, detach_pipeline_attempts

    if not ids:return
    with store.lock:
        jobs=require_retirable(store,ids)
        with store.connection() as db:
            retire_records(store, db, jobs)
            attempts = detach_pipeline_attempts(db, jobs)
        cleanup_retired(store, jobs)
        cleanup_attempt_logs(store, attempts)


def retire_records(store, database, jobs):
    ids = {job['id'] for job in jobs}
    for task_id in {job['task_id'] for job in jobs if job.get('task_id')}:
        row = database.execute("SELECT payload FROM entities WHERE kind='drawing-task' AND id=?", (task_id,)).fetchone()
        if not row:
            continue
        task = json.loads(row['payload'])
        task['job_ids'] = [key for key in task['job_ids'] if key not in ids]
        if task['job_ids']:
            task.update(result=None, artifacts=[], artifact_dir='', versions={},
                        revision=task['revision']+1, updated_at=timestamp())
            store.write_entity(database, 'drawing-task', task_id, task)
        else:
            database.execute("DELETE FROM entities WHERE kind='drawing-task' AND id=?", (task_id,))
    database.executemany('DELETE FROM jobs WHERE id=?', [(key,) for key in ids])


def cleanup_retired(store, jobs):
    for job in jobs:
        cleanup(store.directory(job['id']), store.root/'jobs')
    for task_id in {job['task_id'] for job in jobs if job.get('task_id')}:
        cleanup(store.root/'tasks'/task_id, store.root/'tasks')
    if jobs:
        remove_scope_results(store, {job['id'] for job in jobs})


def remove_scope_results(store,ids):
    categories={'workspace-operation':'workspace-operations','workspace-export':'workspace-exports','workspace-table-import':'workspace-table-imports'}
    for kind,category in categories.items():
        for record in store.entities(kind):
            references=set(record.get('job_ids',[]))|set(record.get('versions',{}))|{p['id'] for p in record.get('plans',[])}
            if not references.intersection(ids):continue
            with store.connection() as db:db.execute('DELETE FROM entities WHERE kind=? AND id=?',(kind,record['id']))
            store.directory(record['id'])
            cleanup(store.root/category/record['id'],store.root/category)

def delete(service,key,revision):
    from app.services.jobs import require_idle
    with service.store.lock:
        job=service.store.get(key);require_idle(job,revision);retire(service.store,[key])
    return {'deleted':True,'project_id':job['project_id'],'zone_id':job.get('zone_id')}

def prune(store,job):
    from app.services.task_inputs import remove_owned_directory
    directory=store.directory(job['id'])
    for folder,current in [('outputs',job.get('artifact_dir')),('generated',job.get('bundle_dir'))]:
        root=directory/folder
        if not root.exists():continue
        keep=Path(current).resolve() if current else None
        for child in root.iterdir():
            if child.is_dir() and child.resolve()!=keep:remove_owned_directory(child,root)


def prune_task(store,task):
    root=store.root/'tasks'/task['id']/'outputs'
    keep=Path(task['artifact_dir']).resolve() if task.get('artifact_dir') else None
    if root.is_dir():
        for child in root.iterdir():
            if child.is_dir() and child.resolve()!=keep:cleanup(child,root)
