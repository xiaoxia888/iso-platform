"""Durable, lightweight progress while the multipart import request is running."""
import uuid
from app.domain.models import InputError
from app.services.storage import timestamp


def start(store,project_id):
    key=uuid.uuid4().hex
    row={'id':key,'project_id':project_id,'status':'uploading','phase':'uploading','done':0,'total':0,
         'success':0,'failed':0,'current':'','error':'','created_at':timestamp()}
    store.put_entity('import-progress',key,row)
    return row


def get(store,key):
    store.directory(key)
    return store.entity('import-progress',key)


def update(store,key,**values):
    if not key:return
    # Import owns the store lock; readers use independent SQLite connections.
    row=get(store,key);row.update(values,updated_at=timestamp())
    store.put_entity('import-progress',key,row)


def validate(store,key,project_id):
    row=get(store,key)
    if row['project_id']!=project_id or row['status']!='uploading':raise InputError('导入进度编号无效或已使用。')


def recover(store):
    from app.services.task_inputs import remove_owned_directory
    for row in store.entities('import-progress'):
        if row['status'] not in {'uploading','running'}:continue
        batch=row.get('batch_id')
        if batch:
            store.directory(batch)
            task=store.entity('drawing-task',batch,{})
            if task:
                report=task.get('import_report',{})
                update(store,row['id'],status='completed',phase='completed',done=report.get('total',row['total']),
                       total=report.get('total',row['total']),success=report.get('imported',row['success']),
                       failed=report.get('failed',row['failed']),error='')
                continue
            else:
                with store.connection() as db:
                    ids=[r[0] for r in db.execute("SELECT id FROM jobs WHERE json_extract(payload,'$.task_id')=?",(batch,))]
                    db.execute("DELETE FROM jobs WHERE json_extract(payload,'$.task_id')=?",(batch,))
                for key in ids:remove_owned_directory(store.directory(key),store.root/'jobs')
                remove_owned_directory(store.root/'tasks'/batch,store.root/'tasks')
        update(store,row['id'],status='failed',phase='failed',error='服务重启中断了导入，未完成的新增管线已清理，请重新导入。')
