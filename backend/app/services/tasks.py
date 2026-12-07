"""User-facing drawing tasks, each owning one or many independent pipeline jobs."""
import json
from pathlib import Path
import uuid

from app.domain.models import ConflictError, InputError
from app.domain.weld_table import confirmed_interface, counted_welds
from app.services.jobs import BUSY
from app.services.paging import entity_page
from app.services.pipelines import WHOLE_PIPELINE_TASK
from app.services.storage import timestamp
from app.services.task_exports import export_task, result_versions
from app.services.task_inputs import TaskInputs, remove_owned_directory
from app.services.annotations.query import AnnotationQueries

TASK_BUSY = {'queued', 'parsing', 'drawing','classifying'}


class DrawingTasks:
    def __init__(self, jobs):
        self.jobs, self.store = jobs, jobs.store
        self.jobs.task_executor = self.execute
        # Adopt existing single-pipeline work without changing its revision or edits.
        with self.store.connection() as database:
            orphans = [row['id'] for row in database.execute("SELECT id FROM jobs WHERE json_extract(payload,'$.task_id') IS NULL")]
        for job_id in orphans:self.register(job_id)
        for task in self.store.entities('drawing-task'):
            if task['state'] in TASK_BUSY:
                task.update(state='interrupted', error='服务重启中断了任务，可重新解析或生成图纸。')
                self.save(task)

    def save(self, task):
        task['updated_at'] = timestamp()
        return self.store.put_entity('drawing-task', task['id'], task)

    def record(self, key, include_deleted=False):
        self.store.directory(key)  # Reuse the UUID validation without creating a job.
        task = self.store.entity('drawing-task', key)
        if task.get('deleted_at') and not include_deleted:
            raise InputError('出图任务已删除，可到出图任务菜单恢复。')
        return task

    def register(self, job_id):
        job = self.store.get(job_id)
        key = job.get('task_id') or job['id']
        if self.store.entity('drawing-task', key, {}):
            return key
        if job.get('task_id') != key:
            self.store.attach_task(job_id, key)
        self.save({'id':key,'title':'','created_at':job['created_at'],'revision':1,'state':'idle',
                   'project_id':job['project_id'],'project_name':job.get('project_name',''),
                   'mode':job['mode'],'job_ids':[job_id],'result':None,'artifacts':[],'error':''})
        return key

    def inputs(self, mode):
        key = uuid.uuid4().hex
        return key, TaskInputs(self.store.root, key, mode)

    def create(self, mode, files, project_id=None, title='',zone_id=None, *, source_origin=None, on_locating=None):
        key, inputs = self.inputs(mode)
        try:
            for name, data in files:inputs.add_bytes(name, data)
            return self.create_staged(key, inputs, project_id, title,zone_id,source_origin=source_origin, on_locating=on_locating)
        except Exception:
            remove_owned_directory(inputs.directory.parent, self.store.root/'tasks')
            raise

    def create_staged(self, key, inputs, project_id=None, title='',zone_id=None, *, source_origin=None, on_locating=None):
        with self.store.lock:
            return self._create_staged(key,inputs,project_id,title,zone_id,source_origin=source_origin, on_locating=on_locating)

    def create_native(self, files, origin, project_id, zone_id, *, replaces=(), on_locating=None):
        if origin.get('branch'):
            raise InputError('同步需要整条管线的原生 IDF。')
        key, inputs = self.inputs('restore' if origin.get('format') == 'idf' else 'paired')
        try:
            for name, data in files:
                inputs.add_bytes(name, data)
            plans = inputs.groups()
            if len(plans) != 1:
                raise InputError('每次同步需要一份整条管线的 IDF。')
            with self.store.lock:
                return self._create_staged(key, inputs, project_id, zone_id=zone_id, source_origin=origin,
                                           plans=plans, replaces=replaces, on_locating=on_locating)
        except Exception:
            remove_owned_directory(inputs.directory.parent, self.store.root/'tasks')
            raise

    def _create_staged(self, key, inputs, project_id=None, title='',zone_id=None, *, source_origin=None, on_locating=None,
                       plans=None, replaces=()):
        project = self.jobs.projects.get(project_id or 'default')
        if not project['enabled']:raise InputError('项目已停用。')
        from app.services.drawing_tree import DrawingTree
        hierarchy=DrawingTree(self.store,self.jobs.projects).binding(zone_id,project['id'])
        title = title.strip()
        if len(title)>100 or any(ord(char)<32 for char in title):raise InputError('任务名称最多 100 个单行字符。')
        plans = inputs.groups() if plans is None else plans
        from app.services.pipeline_imports import assemble_import, publish_import, stage_pipeline
        from app.services.pipelines import require_retirable
        drafts, staged_ids = [], []
        try:
            require_retirable(self.store, replaces)
            for plan in plans:
                job_id = key if len(plans)==1 else uuid.uuid4().hex
                staged_ids.append(job_id)
                draft = stage_pipeline(self.jobs, inputs, plan, project['id'], key, job_id, hierarchy)
                if source_origin:
                    path = f'PDMS {source_origin["project"]} {source_origin["mdb"]} {source_origin["name"]}'
                    draft.job.update(source_origin=source_origin, source_path=path,
                                     source_warnings=source_origin['bundle']['warnings'])
                    if source_origin.get('format') == 'idf':
                        draft.job['drawing_template'] = 'source'
                drafts.append(draft)
            if replaces:
                drafts[0].replaces = tuple(dict.fromkeys((*drafts[0].replaces, *replaces)))
            created, neighbours = assemble_import(self.jobs, drafts, on_locating=on_locating)
            task = {'id':key,'title':title,'created_at':timestamp(),'revision':1,'state':'idle',
                    'project_id':project['id'],'project_name':project['name'],'mode':inputs.mode,
                    'result':None,'artifacts':[],'error':''}
            manifest = [{'path':str(source.relative),'size':source.size,'sha256':source.sha256} for source in inputs.files]
            (inputs.directory.parent/'inputs.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
            publish_import(self.store, task, created, neighbours, drafts)
        except Exception:
            for child_id in staged_ids:
                remove_owned_directory(self.store.directory(child_id), self.store.root/'jobs')
            raise
        finally:
            remove_owned_directory(inputs.directory, self.store.root/'tasks')
        return self.get(key)

    def get(self, key):
        return self.present(self.record(key), detail=True)

    def page(self, search='', project_id='', status='active', page=1, limit=10):
        condition = "json_extract(payload,'$.deleted_at') IS "+('NOT NULL' if status=='deleted' else 'NULL')
        condition += ' AND ' + WHOLE_PIPELINE_TASK
        values = []
        if project_id:
            condition += " AND json_extract(payload,'$.project_id')=?"
            values.append(project_id)
        result = entity_page(self.store, 'drawing-task', search=search, fields=('title','created_at','project_name'),
                  condition=condition, values=values, page=page, limit=limit,
                  order="json_extract(payload,'$.created_at') DESC,id DESC")
        result['items'] = [self.present(task, detail=False) for task in result['items']]
        return result

    def present(self, task, detail=False):
        children = self.store.task_jobs(task['id'], detail=False)
        annotations=AnnotationQueries(self.store).summaries([child['id'] for child in children])
        from app.services.annotations.catalog import combine_summaries
        busy = task['state'] in TASK_BUSY or any(child['status'] in BUSY for child in children)
        done = [child for child in children if child.get('result') and child['status'] in {'completed','review'}]
        failed = [child for child in children if child['status']=='failed']
        if busy:status = task['state'] if task['state'] in TASK_BUSY else 'drawing'
        elif task['state']=='interrupted':status = 'interrupted'
        elif done and task.get('native_branch_count', 0) > len(children):status = 'partial'
        elif len(done)==len(children) and children:status = 'review' if any(child['status']=='review' for child in children) else 'completed'
        elif done:status = 'partial'
        elif failed:status = 'failed'
        else:status = 'parsed'
        result, artifacts = None, []
        if task.get('result') and task.get('versions')==result_versions(children):
            result, artifacts = task['result'], task.get('artifacts',[])
        elif len(children)==1 and children[0].get('result') and children[0]['status'] in {'completed','review'}:
            result = dict(children[0]['result'],pipelines=1,total=1,failed=0)
            artifacts = children[0].get('artifacts',[])
        if result and task.get('native_branch_count', 0) > len(children):
            result = dict(result, incomplete=True)
        public = {key:task.get(key) for key in ('id','title','created_at','updated_at','revision','project_id','project_name','mode','deleted_at','error')}
        if task.get('source_error'):
            public['error'] = '\n'.join(filter(None, (public['error'], task['source_error'])))
        public.update(status=status, result=result, artifacts=artifacts, import_report=task.get('import_report'),
                      summary={'pipelines':len(children),'completed':len(done),'failed':len(failed),
                               'busy':sum(child['status'] in BUSY for child in children),
                               'welds':self.count_welds(task['id'], children),
                               'pages':sum(child['summary']['pages'] for child in children)},
                      progress=task.get('progress'))
        public['summary']['annotation']=combine_summaries(annotations.values())
        if detail:
            public['pipelines'] = [dict({key:child.get(key) for key in ('id','name','source_path','status','revision','summary','error','updated_at')},annotation_summary=annotations.get(child['id'],{}))
                                   for child in children]
        return public

    def count_welds(self, task_id, children):
        interfaces = set()
        for child in children:
            for record in child.get('end_weld_plan', ()):
                key = confirmed_interface(child['id'], record)
                if key is None:
                    continue
                if key in interfaces:
                    return len(counted_welds(self.store.task_jobs(task_id)))
                interfaces.add(key)
        return sum(child['summary']['welds'] for child in children)

    def require_idle(self, task, revision):
        if task['revision']!=revision:raise ConflictError('出图任务已变化，请刷新后再操作。')
        if task['state'] in TASK_BUSY or any(child['status'] in BUSY or child.get('scope_busy') for child in self.store.task_jobs(task['id'],detail=False)):
            raise ConflictError('出图任务正在运行，请等待完成。')

    def delete(self, key, revision):
        from app.services.pdms_sync_state import cleanup_attempt_logs, detach_pipeline_attempts

        with self.store.lock:
            task = self.record(key)
            self.require_idle(task, revision)
            children = self.store.task_jobs(key, detail=False)
            now = timestamp()
            task.update(deleted_at=now, updated_at=now, revision=task['revision']+1)
            with self.store.connection() as db:
                self.store.write_entity(db, 'drawing-task', key, task)
                attempts = detach_pipeline_attempts(db, children)
            cleanup_attempt_logs(self.store, attempts)
        return self.present(task)

    def restore(self, key, revision):
        with self.store.lock:
            task = self.record(key, include_deleted=True)
            self.require_idle(task, revision)
            if not task.get('deleted_at'):raise InputError('出图任务未删除。')
            task.pop('deleted_at')
            task['revision'] += 1
            self.save(task)
        return self.present(task)

    def submit(self, key, action, revision, job_ids=None):
        if action not in {'parse','draw','classify'}:raise InputError('仅支持解析 IDF、划分 S/F 口或生成图纸。')
        with self.store.lock:
            task = self.record(key)
            self.require_idle(task, revision)
            selected = job_ids if job_ids is not None else task['job_ids']
            if not selected or len(set(selected))!=len(selected) or set(selected)-set(task['job_ids']):
                raise InputError('请选择当前任务内的管线。')
            children = [self.store.get(job_id) for job_id in selected]
            if action == 'draw':
                native = next((child for child in children if self.jobs.needs_native(child)), None)
                if native is not None:
                    self.jobs.require_drawing_engine(native)
            task.update(state='queued',operation=action,target_job_ids=selected,revision=task['revision']+1,
                        progress={'done':0,'total':len(selected)},result=None,artifacts=[],error='')
            for child in children:
                self.store.mutate(child['id'],lambda row:row.update(status='queued',operation=action,error=''))
            self.save(task)
            self.jobs.queue.put((key,'task-'+action))
        return self.get(key)

    def number_components(self,key,revision,object_type,enabled,job_ids=None):
        from app.services.components.editing import update_numbering
        with self.store.lock:
            task=self.record(key);self.require_idle(task,revision)
            selected=task['job_ids'] if job_ids is None else job_ids
            if not selected or len(set(selected))!=len(selected) or set(selected)-set(task['job_ids']):
                raise InputError('请选择当前任务内的管线。')
            staged=[]
            for job_id in selected:
                job=self.store.get(job_id)
                update_numbering(self.jobs,job,object_type,enabled);staged.append(job)
            self.store.save_many(staged)
            task.update(revision=task['revision']+1,result=None,artifacts=[],error='')
            self.save(task)
        return self.get(key)

    def execute(self, key, action):
        task = self.record(key)
        task['state'] = 'parsing' if action=='parse' else 'classifying' if action=='classify' else 'drawing'
        self.save(task)
        try:
            if action=='classify':
                self.jobs.classify_batch(task['target_job_ids'])
                task['progress']['done']=len(task['target_job_ids'])
            else:
                project = self.jobs.projects.get(task['project_id']) if action == 'draw' else None
                for index, child_id in enumerate(task['target_job_ids'], 1):
                    self.jobs.execute(child_id, action, project=project)
                    task['progress']['done'] = index
                    self.save(task)
            children = self.store.task_jobs(key)
            if action=='draw':task.update(export_task(self.store.root,task,children))
            errors = [child for child in children if child['status']=='failed']
            task.update(state='idle',error='；'.join(child['name']+'：'+child['error'] for child in errors[:8]))
            self.save(task)
            from app.services.pipelines import prune_task
            prune_task(self.store,task)
        except Exception as error:
            for child in self.store.task_jobs(key,detail=False):
                if child['status'] in BUSY:self.store.mutate(child['id'],lambda row:row.update(status='interrupted',error='批次操作中断，可重新运行。'))
            task.update(state='idle',error=str(error) if isinstance(error,InputError) else '批次结果整理未完成，请重试。')
            self.save(task)

    def artifact(self, key, name):
        task = self.record(key)
        public = self.present(task)
        if not public['result'] or name not in public['artifacts']:
            raise InputError('任务结果已变化，请重新生成图纸后下载。')
        if task.get('result') and task.get('versions')==result_versions(self.store.task_jobs(key,detail=False)):
            if name == 'delivery.zip':
                from app.services.drawing_delivery import archive_path, delivery_jobs
                return archive_path(self.store.root, task['artifact_dir'],
                                    delivery_jobs(self.store.task_jobs(key, detail=False)), task['result'])
            return Path(task['artifact_dir'])/name
        return self.jobs.artifact(task['job_ids'][0],name)
