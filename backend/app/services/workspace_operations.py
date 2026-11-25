"""Queued tree-scoped operations without changing the pipelines' ownership."""
from collections import defaultdict
from copy import deepcopy
import json
from pathlib import Path
import uuid

from app.domain.models import ConflictError, InputError
from app.services.jobs import require_idle
from app.services.pipelines import cleanup, require_retirable
from app.services.storage import timestamp
from app.services.workspace_scope import selected_ids
from app.services.segmentation import segment_job
from app.services.task_exports import export_task, result_versions

ACTIONS={'parse':'解析 IDF','draw':'生成图纸','classify':'划分 S/F 口','segment':'管线分段','number':'元件编号','weld-number':'焊口编号'}


class WorkspaceOperations:
    def __init__(self,service):
        self.jobs,self.store=service,service.store
        service.scope_executor=self.execute
        for row in self.store.entities('workspace-operation'):
            if row['status'] in {'queued','running'}:
                row.update(status='interrupted',error='服务重启中断了范围操作，可重新执行。')
                self.save(row)
                for key in row['job_ids']:
                    try:self.store.mutate(key,lambda job:job.update(scope_busy=False))
                    except InputError:pass

    def save(self,row):
        row['updated_at']=timestamp()
        self.store.put_entity('workspace-operation',row['id'],row)

    def get(self,key):
        self.store.directory(key)
        return self.store.entity('workspace-operation',key)

    def public(self,row):
        return {k:v for k,v in row.items() if k not in {'job_ids','rows','artifact_dir','versions'}}

    def current(self,project_id):
        with self.store.connection() as db:
            row=db.execute("SELECT payload FROM entities WHERE kind='workspace-operation' AND json_extract(payload,'$.project_id')=? ORDER BY updated DESC LIMIT 1",(project_id,)).fetchone()
        return self.public(json.loads(row[0])) if row else None

    def submit(self,scope,action,object_type='',enabled=True):
        if action not in ACTIONS:raise InputError('不支持的范围操作。')
        if action=='number' and object_type not in {'valve','flange','support'}:raise InputError('请选择需要编号的元件类型。')
        with self.store.lock:
            if not self.jobs.projects.get(scope.project_id)['enabled']:raise InputError('项目已停用。')
            ids=selected_ids(self.jobs,scope)
            if not ids:raise InputError('当前选择范围没有管线。')
            jobs=require_retirable(self.store,ids)
            key=uuid.uuid4().hex
            row={'id':key,'project_id':scope.project_id,'scope':scope.model_dump(),'action':action,'object_type':object_type,
                 'enabled':enabled,'status':'queued','created_at':timestamp(),'progress':{'done':0,'total':len(ids),'success':0,'failed':0},
                 'job_ids':ids,'rows':[],'error':'','current_pipeline':'','artifacts':[],'result':None,'revision':1}
            for job in jobs:
                job.update(status='queued', scope_busy=True, bulk_operation_id=key, error='')
            row['updated_at'] = timestamp()
            with self.store.connection() as database:
                self.store.write_jobs(database, jobs)
                self.store.write_entity(database, 'workspace-operation', key, row)
            for old in self.store.entities('workspace-operation'):
                if old['id']!=key and old['project_id']==scope.project_id and old['status'] not in {'queued','running'}:
                    with self.store.connection() as db:db.execute("DELETE FROM entities WHERE kind='workspace-operation' AND id=?",(old['id'],))
                    cleanup(self.store.root/'workspace-operations'/old['id'],self.store.root/'workspace-operations')
            self.jobs.queue.put((key,'scope-'+action))
            return self.public(row)

    def execute(self,key,action):
        operation=self.get(key);operation['status']='running';self.save(operation)
        try:
            resolver=self.jobs.materials.resolver() if action=='segment' else None
            stock_rules=None
            if resolver:
                from app.domain.rules import WeldRules
                project=self.jobs.projects.get(operation['project_id'])
                stock_rules=WeldRules.model_validate(project['rules'])
                operation.update(material_version=resolver.version,profile_revision=project['profile_revision']);self.save(operation)
            if action=='weld-number':
                def report(phase, step, done, total, pipeline):
                    operation.update(phase=phase, current_pipeline=pipeline,
                                     phase_progress={'step': step, 'steps': 2, 'done': done, 'total': total})
                    self.save(operation)
                rows=self.jobs.number_welds_batch(operation['job_ids'],report)
                for job in rows:self.record_result(operation,job,save=False)
                operation.pop('phase_progress', None)
                operation.pop('phase', None)
            elif action=='classify':
                groups=defaultdict(list)
                for job_id in operation['job_ids']:
                    job=self.store.get(job_id);groups[job.get('zone_id') or job['id']].append(job_id)
                for ids in groups.values():
                    operation['current_pipeline']=self.store.get(ids[0])['name'];self.save(operation)
                    self.jobs.classify_batch(ids,isolate_failures=True)
                    for job_id in ids:self.record_result(operation,self.store.get(job_id))
            else:
                for job_id in operation['job_ids']:
                    job=self.store.get(job_id)
                    operation['current_pipeline']=job['name'];self.save(operation)
                    try:
                        if action in {'parse','draw'}:
                            self.jobs.execute(job_id,action);job=self.store.get(job_id)
                        elif action=='segment':
                            job['status']='segmenting';self.store.save(job)
                            job=segment_job(self.jobs,job,resolver,stock_rules);self.store.save(job)
                        elif action=='number':
                            from app.services.components.editing import update_numbering
                            job['status']='numbering';self.store.save(job)
                            update_numbering(self.jobs,job,operation['object_type'],operation['enabled']);self.store.save(job)
                    except Exception as error:
                        message=str(error) if isinstance(error,(InputError,ConflictError)) else '操作未完成：'+type(error).__name__
                        job=self.store.mutate(job_id,lambda row:row.update(status='failed',error=message))
                    self.record_result(operation,job)
            jobs=[self.store.get(job_id) for job_id in operation['job_ids']]
            if action=='draw':operation.update(export_task(self.store.root,operation,jobs,category='workspace-operations'))
            self.invalidate_parents(jobs)
            operation.update(status='partial' if operation['progress']['failed'] and operation['progress']['success'] else
                             'failed' if operation['progress']['failed'] else 'completed',current_pipeline='')
        except Exception as error:
            operation.update(status='failed',error=str(error) if isinstance(error,InputError) else '范围操作中断：'+type(error).__name__)
        finally:
            for job_id in operation['job_ids']:
                def release(job):
                    job['scope_busy']=False
                    if job['status'] in {'queued','segmenting','numbering','classifying'}:job.update(status='interrupted',error='范围操作中断，可重新运行。')
                try:self.store.mutate(job_id,release)
                except InputError:pass
            # Publish completion only after every selected pipeline is editable again.
            self.save(operation)

    def record_result(self,operation,job,*,save=True):
        failed=job['status']=='failed' or operation['action']=='segment' and job.get('segmentation',{}).get('status')=='failed'
        reason=job.get('error','')
        if operation['action']=='segment' and failed and not reason:
            reason=f"{len(job.get('segmentation',{}).get('issues',[]))} 个直管元件的材质需要维护"
        operation['rows'].append({'job_id':job['id'],'pipeline':job['name'],'status':'failed' if failed else 'success','reason':reason})
        operation['progress']['done']+=1;operation['progress']['failed' if failed else 'success']+=1
        if save:self.save(operation)

    def invalidate_parents(self,jobs):
        invalidate_parents(self.store,jobs)

    def artifact(self,key,name):
        row=self.get(key)
        if name not in row['artifacts'] or not row.get('artifact_dir'):raise InputError('当前操作尚未生成此文件。')
        jobs=[self.store.get(key) for key in row['job_ids']]
        if row.get('versions')!=result_versions(jobs):raise InputError('所选管线已变化，请重新生成图纸。')
        if name == 'delivery.zip':
            from app.services.drawing_delivery import archive_path, delivery_jobs
            return archive_path(self.store.root, row['artifact_dir'], delivery_jobs(jobs), row['result'])
        return Path(row['artifact_dir'])/name


def invalidate_parents(store,jobs):
    for task_id in {job.get('task_id') for job in jobs if job.get('task_id')}:
        task=store.entity('drawing-task',task_id,{})
        if task:
            task.update(result=None,artifacts=[],artifact_dir='',revision=task['revision']+1,updated_at=timestamp())
            store.put_entity('drawing-task',task_id,task)
