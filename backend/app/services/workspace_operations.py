"""Queued tree-scoped operations without changing the pipelines' ownership."""
import json
import logging
from pathlib import Path
from shutil import copyfileobj
from threading import Event
from time import monotonic
import uuid

from app.domain.models import ConflictError, InputError
from app.services.jobs import BUSY
from app.services.material_numbering import save_material_numbering
from app.services.pipelines import cleanup, require_retirable
from app.services.scope_calculations import CALCULATIONS, INACTIVITY_SECONDS, CalculationStopped, CalculationTimedOut, run_calculation
from app.services.storage import timestamp
from app.services.workspace_scope import selected_ids
from app.services.task_exports import export_task, result_versions

ACTIONS={'parse':'解析 IDF','draw':'生成图纸','fabrication':'生成预制管段图','classify':'划分 S/F 口','segment':'管线分段','number':'专项标注','weld-number':'焊口编号','material-number':'元件编号'}
ACTIVE = {'queued', 'running', 'stopping'}
STOPPABLE = {*CALCULATIONS, 'fabrication'}
RESTARTED = '服务关闭中断了范围操作，可重新执行。'


class WorkspaceOperations:
    def __init__(self,service):
        self.jobs,self.store=service,service.store
        self.stop_requests = {}
        service.scope_executor=self.execute
        for row in self.store.entities('workspace-operation'):
            if row['status'] in ACTIVE:
                self.finish(row, 'interrupted', RESTARTED)

    def save(self,row,database=None):
        row['updated_at']=timestamp()
        if database is None:
            self.store.put_entity('workspace-operation',row['id'],row)
        else:
            self.store.write_entity(database,'workspace-operation',row['id'],row)

    def get(self,key):
        self.store.directory(key)
        return self.store.entity('workspace-operation',key)

    def public(self,row):
        data = {k:v for k,v in row.items() if k not in {'job_ids','rows','artifact_dir','versions','previous_states'}}
        data['can_stop'] = (row['action'] in STOPPABLE and row['status'] in {'queued','running'}
                            and row['progress']['done'] < row['progress']['total'])
        return data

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
            if action in STOPPABLE:
                row['previous_states'] = {job['id']: {'status':job['status'], 'error':job.get('error','')} for job in jobs}
            for job in jobs:
                job.update(status='queued', scope_busy=True, bulk_operation_id=key, error='')
            with self.store.connection() as database:
                write_pipeline_states(database, jobs)
                self.save(row,database)
            for old in self.store.entities('workspace-operation'):
                if old['id']!=key and old['project_id']==scope.project_id and old['status'] not in ACTIVE:
                    with self.store.connection() as db:db.execute("DELETE FROM entities WHERE kind='workspace-operation' AND id=?",(old['id'],))
                    cleanup(self.store.root/'workspace-operations'/old['id'],self.store.root/'workspace-operations')
            self.jobs.queue.put((key,'scope-'+action))
            return self.public(row)

    def stop(self,key):
        with self.store.lock:
            operation = self.get(key)
            if operation['status'] not in ACTIVE or operation['status'] == 'stopping':
                return self.public(operation)
            if operation['action'] not in STOPPABLE:
                raise ConflictError('此操作暂不支持停止。')
            if operation['status'] == 'queued':
                self.finish(operation, 'stopped')
            elif operation['progress']['done'] < operation['progress']['total']:
                operation['status'] = 'stopping'
                self.save(operation)
                self.stop_requests[key].set()
            return self.public(operation)

    def execute(self,key,action):
        with self.store.lock:
            operation = self.store.entity('workspace-operation', key, {})
            if operation.get('status') != 'queued':
                return
            operation['status'] = 'running'
            self.save(operation)
            stop = None
            if action in STOPPABLE:
                stop = self.stop_requests[key] = Event()
        status = 'failed'
        error_message = ''
        try:
            if action == 'fabrication':
                self.execute_fabrication(operation, stop)
            elif stop is not None:
                self.execute_calculation(operation, stop)
            else:
                project = self.jobs.projects.get(operation['project_id']) if action == 'draw' else None
                for job_id in operation['job_ids']:
                    job=self.store.get(job_id)
                    operation['current_pipeline']=job['name'];self.save(operation)
                    try:
                        self.jobs.execute(job_id, action, project=project)
                        job=self.store.get(job_id)
                    except Exception as error:
                        message=str(error) if isinstance(error,(InputError,ConflictError)) else '操作未完成：'+type(error).__name__
                        job=self.store.mutate(job_id,lambda row:row.update(status='failed',error=message))
                    self.record_result(operation,job)
                if action=='draw':
                    jobs=[self.store.get(job_id) for job_id in operation['job_ids']]
                    operation.update(export_task(self.store.root,operation,jobs,category='workspace-operations'))
            progress = operation['progress']
            if progress['done'] != progress['total']:
                raise InputError('部分管线没有返回计算结果，可重新运行。')
            status = 'partial' if progress['failed'] and progress['success'] else 'failed' if progress['failed'] else 'completed'
            if action == 'fabrication' and operation.get('result', {}).get('failed'):
                status = 'partial'
        except CalculationStopped:
            status = 'stopped' if stop.is_set() else 'interrupted'
            error_message = RESTARTED if status == 'interrupted' else ''
        except CalculationTimedOut:
            status = 'timed_out'
            error_message = f'计算连续 {INACTIVITY_SECONDS // 60} 分钟没有进展，已停止。可重新运行。'
        except Exception as error:
            status = 'failed'
            error_message = str(error) if isinstance(error,(InputError,ConflictError)) else '范围操作中断：'+type(error).__name__
            logging.getLogger(__name__).exception('范围操作异常：%s %s', action, key)
        finally:
            with self.store.lock:
                if stop is not None and stop.is_set():
                    status, error_message = 'stopped', ''
                self.finish(operation,status,error_message)
                self.stop_requests.pop(key,None)

    def execute_fabrication(self, operation, stop):
        from app.services.fabrication_delivery import export_fabrication_details

        jobs = [self.store.get(job_id) for job_id in operation['job_ids']]

        def check_cancel():
            if stop.is_set() or self.jobs.stopped.is_set():
                raise CalculationStopped()

        def progress(job, number, index, total):
            with self.store.lock:
                check_cancel()
                operation['current_pipeline'] = job['name']
                operation['phase'] = f'管段 {number} 出图' if number else '划分预制管段'
                operation['phase_progress'] = {'step': 1, 'steps': 1, 'done': max(0, index - 1), 'total': total,
                                               'offset': operation['progress']['done'], 'pipelines': 1}
                self.save(operation)

        def finished(job, success, reason):
            with self.store.lock:
                check_cancel()
                operation['rows'].append({'job_id': job['id'], 'pipeline': job['name'],
                                          'status': 'success' if success else 'failed', 'reason': reason})
                operation['progress']['done'] += 1
                operation['progress']['success' if success else 'failed'] += 1
                self.save(operation)

        package, failed = export_fabrication_details(self.jobs, jobs, operation_id=operation['id'],
                                                    progress=progress, finished=finished, check_cancel=check_cancel)
        with package:
            check_cancel()
            folder = self.store.root/'workspace-operations'/operation['id']
            folder.mkdir(parents=True, exist_ok=True)
            with (folder/'fabrication.zip').open('wb') as output:
                copyfileobj(package, output)
        operation.update(artifact_dir=str(folder), artifacts=['fabrication.zip'],
                         versions={job['id']: job['revision'] for job in jobs}, result={'failed': failed})

    def execute_calculation(self,operation,stop):
        last_report = 0

        def should_stop():
            return stop.is_set() or self.jobs.stopped.is_set()

        def report(state):
            nonlocal last_report
            now = monotonic()
            if (now - last_report < .25 and state['phase'] == operation.get('phase')
                    and state['current_pipeline'] == operation['current_pipeline']):
                return
            with self.store.lock:
                if should_stop():raise CalculationStopped
                operation.pop('phase_progress',None)
                operation.update(state)
                self.save(operation)
                last_report = now

        def publish(jobs):
            with self.store.lock:
                if should_stop():raise CalculationStopped
                updated = dict(operation,progress=operation['progress'].copy(),rows=operation['rows'][:])
                with self.store.connection() as database:
                    for job in jobs:
                        pieces = job.pop('_material_pieces', None)
                        if pieces is not None:
                            save_material_numbering(database, job, pieces)
                        self.record_result(updated, job, save=False)
                        if pieces is not None:
                            job.update(operation['previous_states'][job['id']])
                    self.store.write_jobs(database,jobs)
                    self.save(updated,database)
                operation.update(updated)

        run_calculation(self.store.root,operation,report,publish,should_stop)

    def finish(self,operation,status,error=''):
        operation.update(status=status,error=error)
        if status in {'completed','partial'}:
            operation.update(current_pipeline='')
            operation.pop('phase',None)
            operation.pop('phase_progress',None)
        previous = operation.pop('previous_states',{})
        fabrication = operation['action'] == 'fabrication'
        processed = {row['job_id'] for row in operation['rows']}
        fields = ('status','error','task_id','bulk_operation_id','scope_busy')
        columns = ','.join(f"json_extract(payload,'$.{field}') AS {field}" for field in fields)
        ids = operation['job_ids']
        with self.store.lock, self.store.connection() as database:
            jobs = [dict(row) for row in database.execute(
                f"SELECT id,{columns} FROM jobs WHERE id IN ({','.join('?' for _ in ids)})", ids)
                if row['bulk_operation_id'] in {None,operation['id']} and row['scope_busy']]
            for job in jobs:
                job['scope_busy'] = False
                if (fabrication or job['id'] not in processed) and job['id'] in previous:
                    job.update(previous[job['id']])
                elif job['status'] in BUSY:
                    job.update(status='interrupted',error='范围操作中断，可重新运行。')
            if not fabrication:
                invalidate_parents(self.store,(job for job in jobs if job['id'] in processed),database=database)
            write_pipeline_states(database,jobs)
            self.save(operation,database)

    def record_result(self,operation,job,*,save=True):
        failed=job['status']=='failed' or operation['action']=='segment' and job.get('segmentation',{}).get('status')=='failed'
        reason=job.get('error','')
        if operation['action']=='segment' and failed and not reason:
            reason=f"{len(job.get('segmentation',{}).get('issues',[]))} 个直管元件的材质需要维护"
        operation['rows'].append({'job_id':job['id'],'pipeline':job['name'],'status':'failed' if failed else 'success','reason':reason})
        operation['progress']['done']+=1;operation['progress']['failed' if failed else 'success']+=1
        if save:self.save(operation)

    def artifact(self,key,name):
        row=self.get(key)
        if name not in row['artifacts'] or not row.get('artifact_dir'):raise InputError('当前操作尚未生成此文件。')
        jobs=[self.store.get(key) for key in row['job_ids']]
        versions = {job['id']: job['revision'] for job in jobs} if row['action'] == 'fabrication' else result_versions(jobs)
        if row.get('versions') != versions:
            raise InputError('所选管线已变化，请重新生成图纸。')
        if name == 'delivery.zip':
            from app.services.drawing_delivery import archive_path, delivery_jobs
            return archive_path(self.store.root, row['artifact_dir'], delivery_jobs(jobs), row['result'])
        return Path(row['artifact_dir'])/name


def write_pipeline_states(database,jobs):
    # Queue ownership changes no welds or annotations.
    now = timestamp()
    database.executemany("""
        UPDATE jobs SET updated=?,payload=json_set(payload,'$.updated_at',?,'$.status',?,'$.error',?,
                                                   '$.scope_busy',json(?),'$.bulk_operation_id',?) WHERE id=?
    """, [(now,now,job['status'],job['error'],json.dumps(job['scope_busy']),job['bulk_operation_id'],job['id']) for job in jobs])


def invalidate_parents(store,jobs,*,database=None):
    if database is None:
        with store.lock,store.connection() as database:
            invalidate_parents(store,jobs,database=database)
        return
    for task_id in {job.get('task_id') for job in jobs if job.get('task_id')}:
        row=database.execute("SELECT payload FROM entities WHERE kind='drawing-task' AND id=?",(task_id,)).fetchone()
        if row is None:continue
        task=json.loads(row[0])
        task.update(result=None,artifacts=[],artifact_dir='',revision=task['revision']+1,updated_at=timestamp())
        store.write_entity(database,'drawing-task',task_id,task)
