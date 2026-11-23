"""Permanently remove project-owned records/files, preserving shared profiles."""
import json
from app.domain.models import ConflictError
from app.services.pipelines import require_retirable
from app.services.task_inputs import remove_owned_directory


def delete_project(store, row):
    key = row['id']
    with store.connection() as db:
        jobs = [json.loads(r[0]) for r in db.execute(
            "SELECT payload FROM jobs WHERE json_extract(payload,'$.project_id')=?", (key,))]
        records = [(r['kind'], r['id'], json.loads(r['payload'])) for r in db.execute(
            "SELECT kind,id,payload FROM entities WHERE json_extract(payload,'$.project_id')=?", (key,))]
    require_retirable(store, [job['id'] for job in jobs])
    if any((kind == 'pdms-pipeline-sync' and value.get('status') == 'syncing') or
           (kind == 'workspace-operation' and value.get('status') in {'queued','running'}) for kind, _, value in records):
        raise ConflictError('项目正在同步 PDMS 管线，请等待完成后删除。')
    folders = [(store.directory(job['id']), store.root/'jobs') for job in jobs]
    task_ids = {job['task_id'] for job in jobs if job.get('task_id')}
    task_ids.update(rid for kind, rid, _ in records if kind == 'drawing-task')
    folders.extend((store.root/'tasks'/rid, store.root/'tasks') for rid in task_ids)
    for kind, rid, _ in records:
        if kind in {'weld-import', 'task-import'}:
            store.directory(rid)
            category = 'weld-imports' if kind == 'weld-import' else 'task-imports'
            folders.append((store.root/category/rid, store.root/category))
        elif kind in {'workspace-operation','workspace-export','workspace-table-import'}:
            store.directory(rid)
            category={'workspace-operation':'workspace-operations','workspace-export':'workspace-exports','workspace-table-import':'workspace-table-imports'}[kind]
            folders.append((store.root/category/rid,store.root/category))
    native = store.root/'pdms-source'/key
    if native.resolve().parent != (store.root/'pdms-source').resolve():
        raise ConflictError('项目文件目录无效。')
    folders.append((native, store.root/'pdms-source'))
    for path, root in folders:
        if path.resolve() == root.resolve() or not path.resolve().is_relative_to(root.resolve()):
            raise ConflictError('项目文件目录超出工作区。')
    with store.connection() as db:
        db.execute("DELETE FROM jobs WHERE json_extract(payload,'$.project_id')=?", (key,))
        db.execute("DELETE FROM entities WHERE json_extract(payload,'$.project_id')=?", (key,))
        db.execute("DELETE FROM entities WHERE kind='project' AND id=?", (key,))
        db.execute("DELETE FROM entities WHERE kind='meta' AND id=?", ('import-version:'+key,))
    for path, root in folders:
        remove_owned_directory(path, root)
    return {'id': key, 'name': row['name'], 'deleted': True, 'pipelines': len(jobs)}
