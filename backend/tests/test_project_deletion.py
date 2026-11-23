from pathlib import Path
import tempfile
import unittest
from fastapi.testclient import TestClient
from app.domain.models import ConflictError, InputError
from app.main import create_app
from app.services.jobs import Jobs
from app.services.tasks import DrawingTasks
from app.services.projects import ProjectInput
from app.services.drawing_tree import DrawingTree
from tests.fixtures import bundle


class ProjectDeletionTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.jobs=Jobs(self.root,start_worker=False);self.addCleanup(self.jobs.close)

    def test_deletion_removes_owned_records_files_and_indexes_but_preserves_shared_data(self):
        service=self.jobs;store=service.store
        project=service.projects.save(ProjectInput(name='delete me'))
        other=service.projects.save(ProjectInput(name='keep me'))
        tree=DrawingTree(store,service.projects)
        site=tree.create('site','S',project_id=project['id']);zone=tree.create('zone','Z',site_id=site['id'])
        task=DrawingTasks(service).create('paired',bundle(),project_id=project['id'],zone_id=zone['id'])
        job_id=task['pipelines'][0]['id'];directory=store.directory(job_id)
        before={kind:store.entities(kind) for kind in ['material','native-material','dimension','drawing-profile']}
        report_id='a'*32
        for kind in ['weld-import','task-import','project-weld-table','pdms-pipeline-sync']:
            store.put_entity(kind,report_id,{'id':report_id,'project_id':project['id'],'status':'synced'})
        paths=[store.root/'tasks'/task['id'],store.root/'weld-imports'/report_id,
               store.root/'task-imports'/report_id,store.root/'pdms-source'/project['id']]
        for path in paths:
            path.mkdir(parents=True,exist_ok=True);(path/'file.txt').write_text('owned')
        with self.assertRaises(ConflictError):service.projects.delete(project['id'],project['revision']+1)
        self.assertTrue(directory.exists())
        self.assertTrue(service.projects.delete(project['id'],project['revision'])['deleted'])
        self.assertFalse(directory.exists());self.assertTrue(all(not p.exists() for p in paths))
        with store.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM annotation_objects WHERE job_id=?',(job_id,)).fetchone()[0],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM entities WHERE json_extract(payload,'$.project_id')=?",(project['id'],)).fetchone()[0],0)
        with self.assertRaises(InputError):store.get(job_id)
        with self.assertRaises(InputError):service.projects.get(project['id'],include_deleted=True)
        self.assertEqual(service.projects.get(other['id'])['name'],'keep me')
        self.assertEqual({kind:store.entities(kind) for kind in before},before)
        self.assertEqual(service.projects.save(ProjectInput(name='delete me'))['name'],'delete me')

    def test_running_pipelines_or_native_sync_prevent_deletion(self):
        project=self.jobs.projects.save(ProjectInput(name='busy'))
        task=DrawingTasks(self.jobs).create('paired',bundle(),project_id=project['id'])
        key=task['pipelines'][0]['id']
        self.jobs.store.mutate(key,lambda row:row.update(status='queued'))
        with self.assertRaises(ConflictError):self.jobs.projects.delete(project['id'],project['revision'])
        self.jobs.store.mutate(key,lambda row:row.update(status='ready'))
        self.jobs.store.put_entity('pdms-pipeline-sync','b'*32,{'project_id':project['id'],'status':'syncing'})
        with self.assertRaises(ConflictError):self.jobs.projects.delete(project['id'],project['revision'])

    def test_default_project_is_not_recreated_on_restart_or_stale_update(self):
        original=self.jobs.projects.get('default')
        self.jobs.projects.delete('default',original['revision'])
        with self.assertRaises(InputError):self.jobs.projects.save(ProjectInput(name='changed',revision=1),'default')
        restarted=Jobs(self.root,start_worker=False);self.addCleanup(restarted.close)
        self.assertEqual(restarted.projects.list(include_deleted=True),[])

    def test_api_has_no_recovery_and_deletion_is_not_listed(self):
        with TestClient(create_app(self.root,start_worker=False)) as client:
            created=client.post('/api/projects',json={'name':'API deletion'}).json()
            removed=client.request('DELETE','/api/projects/'+created['id'],json={'revision':created['revision']})
            self.assertEqual(removed.status_code,200,removed.text)
            self.assertNotIn(created['id'],[p['id'] for p in client.get('/api/projects?include_deleted=true').json()['items']])
            self.assertIn(client.post('/api/projects/'+created['id']+'/restore',json={'revision':1}).status_code,(404,405))
