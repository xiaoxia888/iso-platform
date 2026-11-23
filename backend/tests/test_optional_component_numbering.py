"""Optional numbering is a user command, never a side effect of parsing."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi.testclient import TestClient
from app.main import create_app
from tests.fixtures import plt
from tests.test_component_numbering import joint_source


class OptionalComponentNumberingTests(TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.client=TestClient(create_app(Path(self.temp.name),start_worker=False))
        self.client.__enter__();self.addCleanup(self.client.__exit__,None,None,None)
        # Deprecated switches and unit fields must not activate new jobs.
        settings={'unit_no':'WRONG',**{k:{'enabled':True,'prefix':p,'start':1} for k,p in [('valve','V'),('flange','FL'),('support','SP')]}}
        self.project=self.client.post('/api/projects',json={'name':'Optional','component_numbering':settings}).json()
        self.jobs=self.client.app.state.jobs

    def create(self,folder='北海项目/PD20/',name='TEST'):
        files=[('files',(folder+name+'.idf',joint_source().replace(b'TEST',name.encode()))),('files',(folder+name+'_Sht_1.plt',plt())),
               ('files',(folder+name+'_Sht_1.hit',b"30 30 =F1 'FLANGE'\n40 30 =G2 'GASKET'\n50 30 =G3 'GASKET'\n45 40 =V1 'VALVE'\n20 20 =S1 'SUPPORT'\n20 20 =S3 'SUPPORT'\n30 20 =S2 'SUPPORT'\n10 10 =1/1 'WELD'\n"))]
        response=self.client.post('/api/tasks',data={'mode':'paired','project_id':self.project['id']},files=files)
        self.assertEqual(response.status_code,201,response.text)
        task=response.json();return task,task['pipelines'][0]['id']

    def action(self,key,kind,enabled=True):
        job=self.jobs.store.get(key)
        response=self.client.post(f'/api/jobs/{key}/components/numbering',json={'revision':job['revision'],'object_type':kind,'enabled':enabled})
        self.assertEqual(response.status_code,200,response.text);return response.json()

    def test_parse_extracts_objects_without_numbers_or_drawing_selection(self):
        task,key=self.create();job=self.jobs.store.get(key)
        self.assertTrue(job['component_objects'])
        self.assertTrue(all(not r['number'] and not r['enabled'] for r in job['component_objects']))
        self.assertFalse(any(job['component_selection'].values()))
        self.assertTrue(all(r['cells']['单元号']=='PD20' for r in job['component_objects']))
        self.assertNotIn('unit_no',self.project['component_numbering'])
        self.assertNotIn('enabled',self.project['component_numbering']['support'])
        issues=self.client.get(f'/api/tasks/{task["id"]}/annotation-issues?object_type=support').json()
        self.assertEqual(issues['filtered'],0)

    def test_explicit_commands_select_independent_types_and_cancellation_keeps_manual_fields(self):
        _,key=self.create();self.action(key,'support')
        job=self.jobs.store.get(key);supports=[r for r in job['component_objects'] if r['object_type']=='support']
        self.assertEqual([r['number'] for r in supports],['SP1','SP2'])
        self.assertTrue(all(not r['number'] for r in job['component_objects'] if r['object_type']!='support'))
        edited=self.client.patch(f'/api/jobs/{key}/components/{supports[0]["object_id"]}',json={'revision':job['revision'],'number':'SP-MANUAL'})
        self.assertEqual(edited.status_code,200,edited.text)
        self.action(key,'valve');self.action(key,'support',False)
        self.jobs.execute(key,'parse');job=self.jobs.store.get(key)
        self.assertEqual(job['component_selection'],{'valve':True,'flange':False,'support':False})
        self.assertEqual(next(r for r in job['component_objects'] if r['object_id']==supports[0]['object_id'])['number'],'SP-MANUAL')
        self.assertTrue(all(not r['enabled'] for r in job['component_objects'] if r['object_type']=='support'))
        self.action(key,'support')
        row=next(r for r in self.jobs.store.get(key)['component_objects'] if r['object_id']==supports[0]['object_id'])
        self.assertEqual(row['number'],'SP-MANUAL');self.assertTrue(row['enabled'])

    def test_unit_comes_from_immediate_source_folder_and_flat_upload_stays_blank(self):
        _,key=self.create(folder='')
        self.assertEqual({r['cells']['单元号'] for r in self.jobs.store.get(key)['component_objects']},{''})
        from app.services.components.state import source_unit
        self.assertEqual(source_unit(r'北海项目\PD21\TEST.idf'),'PD21')
        self.assertEqual(source_unit('北海项目/PD20/子目录/TEST.idf'),'子目录')

    def test_drawing_and_csv_contain_only_selected_types(self):
        _,key=self.create();self.jobs.number_welds_batch([key]);self.action(key,'support')
        self.jobs.execute(key,'render');job=self.jobs.store.get(key)
        self.assertEqual(job['result']['component_annotations'],2)
        self.assertEqual({r['object_type'] for r in job['result']['rendered_objects']},{'weld','support'})
        self.assertIn('supports.csv',job['artifacts']);self.assertNotIn('valves.csv',job['artifacts'])
        self.assertNotIn('flanges.csv',job['artifacts'])
        self.action(key,'support',False);self.jobs.execute(key,'render');job=self.jobs.store.get(key)
        self.assertEqual(job['result']['component_annotations'],0)
        self.assertFalse(any(name in job['artifacts'] for name in ['supports.csv','valves.csv','flanges.csv']))

    def test_task_numbering_scope_and_stale_requests_do_not_touch_other_jobs(self):
        task,key=self.create();task2,key2=self.create(folder='其他项目/PD99/',name='OTHER')
        response=self.client.post(f'/api/tasks/{task["id"]}/components/numbering',json={'revision':task['revision'],'object_type':'valve','enabled':True,'job_ids':[key]})
        self.assertEqual(response.status_code,200,response.text)
        self.assertTrue(self.jobs.store.get(key)['component_selection']['valve'])
        self.assertFalse(any(self.jobs.store.get(key2)['component_selection'].values()))
        stale=self.client.post(f'/api/tasks/{task["id"]}/components/numbering',json={'revision':task['revision'],'object_type':'support','enabled':True})
        self.assertEqual(stale.status_code,409)
        bad=self.client.post(f'/api/tasks/{task2["id"]}/components/numbering',json={'revision':task2['revision'],'object_type':'support','enabled':True,'job_ids':[key]})
        self.assertEqual(bad.status_code,400)

    def test_preview_positions_return_only_selected_objects_and_keep_target_identity(self):
        _,key=self.create();url=f'/api/jobs/{key}/components/positions'
        self.assertEqual(self.client.get(url).json()['items'],[])
        self.action(key,'support')
        response=self.client.get(url);self.assertEqual(response.status_code,200,response.text)
        rows=response.json()['items'];self.assertEqual(len(rows),2)
        self.assertEqual({r['object_type'] for r in rows},{'support'})
        self.assertTrue(all(r['location'] and r['number'] for r in rows))

    def test_csv_stream_can_resume_on_different_workers_without_sharing_concurrently(self):
        from concurrent.futures import ThreadPoolExecutor
        from app.services.components.queries import object_csv
        from app.services.annotations.query import AnnotationQueries
        _,key=self.create();self.jobs.number_welds_batch([key]);self.action(key,'support')
        for iterator in [object_csv(self.jobs.store,'support',job_id=key),AnnotationQueries(self.jobs.store).csv(job_id=key)]:
            chunks=[]
            with ThreadPoolExecutor(max_workers=1) as one,ThreadPoolExecutor(max_workers=1) as two:
                for index in range(100):
                    value=(one if index%2 else two).submit(next,iterator,None).result()
                    if value is None:break
                    chunks.append(value)
            self.assertGreater(len(chunks),2)
            self.assertTrue(''.join(chunks).startswith('\ufeff'))

    def test_old_parse_assigned_auto_numbers_are_retired_without_losing_manual_numbers(self):
        _,key=self.create()
        def legacy(job):
            job.pop('component_selection')
            for index,row in enumerate(job['component_objects'],1):row.update(number=f'OLD{index}',number_source='auto')
            job['component_objects'][0].update(number='KEEP',manual_number='KEEP',number_source='manual')
        self.jobs.store.mutate(key,legacy)
        self.jobs.execute(key,'parse');job=self.jobs.store.get(key)
        self.assertFalse(any(job['component_selection'].values()))
        self.assertEqual([r['number'] for r in job['component_objects'] if r['number']],['KEEP'])
