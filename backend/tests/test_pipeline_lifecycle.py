from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from fastapi.testclient import TestClient
from app.main import create_app
from tests.fixtures import idf,geometry,bundle

class PipelineTests(TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.client=TestClient(create_app(Path(self.temp.name),start_worker=False));self.client.__enter__();self.addCleanup(self.client.__exit__,None,None,None)
        site=self.client.post('/api/drawing-tree/sites',json={'project_id':'default','name':'S'}).json()
        self.zone=self.client.post('/api/drawing-tree/zones',json={'site_id':site['id'],'name':'Z'}).json()

    def upload(self,name='TEST',zone_id=None):
        response=self.client.post('/api/tasks',data={'mode':'restore','project_id':'default','zone_id':zone_id or self.zone['id']},files=[('files',('x.idf',idf([geometry(100,(0,0,0),(1000,0,0))]).replace(b'TEST',name.encode())))])
        self.assertEqual(response.status_code,201,response.text)
        return response.json()

    def test_reimport_replaces_old_job_and_files_but_keeps_manual_edits(self):
        old=self.upload();key=old['pipelines'][0]['id']
        jobs=self.client.app.state.jobs
        weld=jobs.store.get(key)['welds'][0]
        self.client.patch(f'/api/jobs/{key}/welds/{weld["weld_id"]}',json={'revision':1,'number':'KEEP'})
        new=self.upload()
        self.assertNotEqual(key,new['pipelines'][0]['id'])
        self.assertEqual(jobs.store.task_jobs(old['id']),[])
        self.assertEqual(self.client.get('/api/tasks/'+old['id']).status_code,400)
        self.assertFalse(jobs.store.directory(key).exists())
        self.assertEqual(jobs.store.get(new['pipelines'][0]['id'])['welds'][0]['number'],'KEEP')

    def test_delete_cascades_annotations_and_current_task(self):
        task=self.upload();key=task['pipelines'][0]['id']
        response=self.client.request('DELETE',f'/api/jobs/{key}',json={'revision':1})
        self.assertEqual(response.status_code,200)
        with self.client.app.state.jobs.store.connection() as db:
            self.assertEqual(db.execute('select count(*) from annotation_objects').fetchone()[0],0)
        self.assertEqual(self.client.get('/api/tasks/'+task['id']).status_code,400)

    def test_reimport_keeps_segmentation_only_for_identical_idf(self):
        from tests.fixtures import segment
        tasks=self.client.app.state.tasks;service=self.client.app.state.jobs
        def upload(length):
            files=[(name,idf(length=length) if name.endswith('.idf') else data) for name,data in bundle()]
            return tasks.create('paired',files,zone_id=self.zone['id'])['pipelines'][0]['id']
        first=upload(25000)
        job=segment(service,first)
        self.assertEqual(len(job['segmentation']['cuts']),2)
        cut=next(row for row in job['welds'] if row['source']=='split')
        service.edit_weld(first,cut['weld_id'],{'number':'CUT-KEEP','classification':'field'},job['revision'])
        same=service.store.get(upload(25000))
        self.assertEqual(len(same['segmentation']['cuts']),2)
        retained=next(row for row in same['welds'] if row['weld_id']==cut['weld_id'])
        self.assertEqual((retained['number'],retained['classification']),('CUT-KEEP','field'))
        changed=service.store.get(upload(26000))
        self.assertEqual(changed['segmentation']['status'],'not_run')
        self.assertFalse(any(row['source']=='split' for row in changed['welds']))
        self.assertTrue(changed['reimport_warnings'])

    def test_busy_pipeline_cannot_be_replaced(self):
        old=self.upload();key=old['pipelines'][0]['id']
        self.client.app.state.jobs.store.mutate(key,lambda j:j.update(status='queued'))
        response=self.client.post('/api/tasks',data={'mode':'restore','project_id':'default','zone_id':self.zone['id']},files=[('files',('x.idf',idf([geometry(100,(0,0,0),(1000,0,0))])))])
        self.assertEqual(response.status_code,409)

    def test_replacement_and_delete_are_scoped_to_zone_and_revision(self):
        other_zone=self.client.post('/api/drawing-tree/zones',json={'site_id':self.zone['site_id'],'name':'OTHER'}).json()
        first=self.upload();other=self.upload(zone_id=other_zone['id']);new=self.upload()
        jobs=self.client.app.state.jobs.store
        self.assertEqual(len(jobs.list()),2)
        self.assertEqual(self.client.get('/api/jobs/'+other['pipelines'][0]['id']).status_code,200)
        key=new['pipelines'][0]['id']
        self.assertEqual(self.client.request('DELETE','/api/jobs/'+key,json={'revision':100}).status_code,409)
        self.assertEqual(len(jobs.list()),2)
        self.assertEqual(self.client.get('/api/jobs/'+first['pipelines'][0]['id']).status_code,400)

    def test_bad_replacement_keeps_current_data_and_cleans_incomplete_batch(self):
        old=self.upload();before=self.client.app.state.jobs.store.get(old['pipelines'][0]['id'])
        response=self.client.post('/api/tasks',data={'mode':'paired','project_id':'default','zone_id':self.zone['id']},files=[('files',(name,b'INVALID' if name.endswith('.plt') else data)) for name,data in bundle()])
        self.assertEqual(response.status_code,400,response.text)
        store=self.client.app.state.jobs.store
        self.assertEqual(store.list(),[before])
        self.assertEqual(len(store.entities('drawing-task')),1)

    def test_redraw_keeps_only_current_pipeline_and_batch_outputs(self):
        tasks=self.client.app.state.tasks;store=self.client.app.state.jobs.store
        task=tasks.create('paired',bundle(),zone_id=self.zone['id'])
        for _ in range(2):
            task=tasks.submit(task['id'],'draw',task['revision']);tasks.execute(task['id'],'draw');task=tasks.get(task['id'])
            self.assertIsNotNone(task['result'])
        key=task['pipelines'][0]['id']
        self.assertEqual(len(list((store.directory(key)/'outputs').iterdir())),1)
        self.assertEqual(len(list((store.root/'tasks'/task['id']/'outputs').iterdir())),1)

    def test_switching_from_reconstructed_to_native_pages_preserves_numbers_not_old_paper_points(self):
        tasks=self.client.app.state.tasks;service=self.client.app.state.jobs
        first=tasks.create('paired',bundle(),zone_id=self.zone['id'])
        key=first['pipelines'][0]['id'];job=service.store.get(key)
        service.edit_weld(key,job['welds'][0]['weld_id'],{'number':'KEEP','classification':'field','location':{'page':1,'x_mm':40,'y_mm':40}},job['revision'])
        service.store.mutate(key,lambda row:row.update(mode='restore',generated_inputs=row['inputs']))
        current=tasks.create('paired',bundle(),zone_id=self.zone['id'])
        job=service.store.get(current['pipelines'][0]['id']);weld=job['welds'][0]
        self.assertEqual(weld['number'],'KEEP');self.assertEqual(weld['classification'],'field')
        self.assertNotEqual(weld['location_status'],'manual')
        self.assertNotEqual((weld['location']['x_mm'],weld['location']['y_mm']),(40,40))
        self.assertTrue(job['reimport_warnings'])
