import csv
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import json,zipfile

from fastapi.testclient import TestClient
from app.main import create_app
from app.domain.models import Hit,Plot,Sheet
from app.parsers.idf import parse_idf
from app.services.components.editing import renumber_objects
from app.services.components.tables import NUMBER_COLUMNS
from tests.test_component_numbering import joint_source
from tests.fixtures import plt

OPTIONS={kind:{'prefix':prefix,'start':1} for kind,prefix in [('valve','V'),('flange','FL'),('support','SP')]}

def number_all(jobs,key):
    for kind in OPTIONS:renumber_objects(jobs,key,jobs.store.get(key)['revision'],kind)


class ComponentWorkflowTests(TestCase):
    def test_component_exports_include_unnumbered_objects_and_keep_disabled_numbers(self):
        with TemporaryDirectory() as temp, TestClient(create_app(Path(temp), start_worker=False)) as client:
            response = client.post('/api/tasks', data={'mode': 'restore'}, files={
                'files': ('TEST.idf', joint_source()),
            })
            self.assertEqual(response.status_code, 201, response.text)
            task = response.json()
            jobs = client.app.state.jobs
            key = task['pipelines'][0]['id']
            scope = {'project_id': task['project_id'], 'kind': 'pipelines', 'job_ids': [key]}

            for has_numbers in (False, True):
                if has_numbers:
                    number_all(jobs, key)
                    for kind in NUMBER_COLUMNS:
                        renumber_objects(jobs, key, jobs.store.get(key)['revision'], kind, enabled=False)
                job = jobs.store.get(key)
                for kind, column in NUMBER_COLUMNS.items():
                    with self.subTest(kind=kind, has_numbers=has_numbers):
                        stored = [row for row in job['component_objects'] if row['object_type'] == kind]
                        self.assertTrue(stored)
                        self.assertTrue(all(not row['enabled'] for row in stored))
                        self.assertTrue(all(bool(row['number']) == has_numbers for row in stored))
                        exported = [
                            client.post('/api/workspace/export', json={'scope': scope, 'kind': kind}),
                            client.get(f'/api/jobs/{key}/components/{kind}.csv'),
                            client.get(f'/api/tasks/{task["id"]}/components/{kind}.csv'),
                        ]
                        for result in exported:
                            self.assertEqual(result.status_code, 200, result.text)
                            rows = list(csv.DictReader(io.StringIO(result.content.decode('utf-8-sig'))))
                            self.assertEqual([row[column] for row in rows], [row['number'] for row in stored])
                            self.assertEqual([row['材料代码'] for row in rows],
                                             [row['cells']['材料代码'] for row in stored])
                        scope_rows = list(csv.DictReader(io.StringIO(exported[0].content.decode('utf-8-sig'))))
                        self.assertEqual([row['匹配标识'] for row in scope_rows], [row['object_id'] for row in stored])

    def test_native_component_locator_protocol_preserves_geometry_and_maps_all_targets(self):
        from app.engines.pdms import prepare_transfer
        with TemporaryDirectory() as temp:
            audit={};path=prepare_transfer(joint_source(),Path(temp),Path(temp),audit)
            model=parse_idf(path.read_bytes())
        self.assertEqual(audit['component_locator_protocol'],'component-context-v1')
        original=parse_idf(joint_source())
        required=[c for c in original.components if c.kind in {'valve','gasket','flange','support'}]
        self.assertEqual(set(audit['component_references']),{c.id for c in required})
        self.assertTrue(all(reference in model.locators for reference in audit['component_references'].values()))

    def test_component_hit_matching_keeps_multi_page_ambiguity_and_merges_support_members(self):
        from app.services.components.build import build_objects
        from app.services.components.locating import locate_objects
        model=parse_idf(joint_source());rows=build_objects(model,OPTIONS)
        plot=Plot(100,100,[],[],0)
        sheets=[Sheet(1,'one',plot,[Hit('V1','VALVE',(40,50)),Hit('S1','SUPPORT',(20,20)),Hit('S3','SUPPORT',(20,20))]),
                Sheet(2,'two',plot,[Hit('V1','VALVE',(40,50))])]
        locate_objects(model,sheets,rows)
        valve=next(r for r in rows if r['object_type']=='valve')
        self.assertEqual(valve['location_status'],'ambiguous')
        self.assertIsNone(valve['location'])
        support=next(r for r in rows if r['object_type']=='support' and len(r['members'])==2)
        self.assertEqual(support['location']['x_mm'],20)
        self.assertEqual(len(support['location_candidates']),1)

    def test_tables_pagination_edit_reparse_output_and_batch_export(self):
        with TemporaryDirectory() as temp,TestClient(create_app(Path(temp),start_worker=False)) as client:
            project=client.post('/api/projects',json={'name':'Components','component_numbering':OPTIONS}).json()
            self.assertIn('id',project,project)
            files=[('files',('TEST.idf',joint_source())),('files',('TEST_Sht_1.plt',plt())),
                   ('files',('TEST_Sht_1.hit',b"30 30 =F1 'FLANGE'\n40 30 =G2 'GASKET'\n50 30 =G3 'GASKET'\n45 40 =V1 'VALVE'\n20 20 =S1 'SUPPORT'\n20 20 =S3 'SUPPORT'\n30 20 =S2 'SUPPORT'\n10 10 =1/1 'WELD'\n"))]
            response=client.post('/api/tasks',data={'mode':'paired','project_id':project['id']},files=files)
            self.assertEqual(response.status_code,201,response.text)
            task=response.json();key=task['pipelines'][0]['id']
            number_all(client.app.state.jobs,key)
            page=client.get(f'/api/jobs/{key}/components?object_type=support&limit=1&page=2').json()
            self.assertEqual(page['filtered'],2);self.assertEqual(len(page['items']),1)
            valves=client.get(f'/api/jobs/{key}/components?object_type=valve').json()
            valve=valves['items'][0];job=client.get(f'/api/jobs/{key}').json()
            edit=client.patch(f'/api/jobs/{key}/components/{valve["object_id"]}',json={'revision':job['revision'],'number':'V-MANUAL'})
            self.assertEqual(edit.status_code,200,edit.text)
            jobs=client.app.state.jobs
            jobs.execute(key,'parse')
            saved=jobs.store.get(key)
            self.assertEqual(next(r for r in saved['component_objects'] if r['object_type']=='valve')['number'],'V-MANUAL')
            jobs.execute(key,'render')
            saved=jobs.store.get(key)
            self.assertNotEqual(saved['status'],'failed',saved['error'])
            self.assertEqual(saved['result']['component_annotations'],6)
            csv=client.get(f'/api/tasks/{task["id"]}/components/valve.csv')
            self.assertEqual(csv.status_code,200);self.assertIn('V-MANUAL',csv.text)
            self.assertEqual(len(csv.text.splitlines()[0].lstrip('\ufeff').split(',')),8)
            with zipfile.ZipFile(jobs.artifact(key,'delivery.zip')) as archive:
                self.assertEqual(set(archive.namelist()), {'TEST/TEST.idf', 'TEST/TEST_Sht_1.plt', 'TEST/TEST_Sht_1.hit', 'TEST/TEST.pdf'})
            issue=client.get(f'/api/tasks/{task["id"]}/annotation-issues?object_type=valve&code=unlocated').json()
            self.assertEqual(issue['filtered'],0)

    def test_refresh_numbering_uses_project_options_and_keeps_manual_fields(self):
        from app.services.jobs import Jobs
        from app.services.projects import ProjectInput
        from app.services.components.editing import renumber_objects,edit_object
        with TemporaryDirectory() as temp:
            jobs=Jobs(Path(temp),start_worker=False);self.addCleanup(jobs.close)
            project=jobs.projects.save(ProjectInput(name='Numbering',component_numbering=OPTIONS))
            public=jobs.create('restore',[('x.idf',joint_source())],project_id=project['id'])
            number_all(jobs,public['id'])
            job=jobs.store.get(public['id']);valve=next(r for r in job['component_objects'] if r['object_type']=='valve')
            edited=edit_object(jobs,job['id'],valve['object_id'],{'number':'KEEP'},job['revision'])
            updated=dict(OPTIONS,support={'enabled':True,'prefix':'SUP-','start':10})
            jobs.projects.save(ProjectInput(name='Numbering',component_numbering=updated,revision=project['revision']),key=project['id'])
            renumber_objects(jobs,job['id'],edited['revision'],'support')
            saved=jobs.store.get(job['id'])
            self.assertEqual(next(r for r in saved['component_objects'] if r['object_type']=='valve')['number'],'KEEP')
            self.assertEqual([r['number'] for r in saved['component_objects'] if r['object_type']=='support'],['SUP-10','SUP-11'])

    def test_object_issues_are_scoped_repairable_and_render_audits_detect_missing_labels(self):
        from app.services.jobs import Jobs
        from app.services.projects import ProjectInput
        from app.services.components.editing import edit_object
        from app.services.annotations.query import AnnotationQueries
        with TemporaryDirectory() as temp:
            jobs=Jobs(Path(temp),start_worker=False);self.addCleanup(jobs.close)
            project=jobs.projects.save(ProjectInput(name='Issues',component_numbering=OPTIONS))
            public=jobs.create('paired',[('TEST.idf',joint_source()),('TEST_Sht_1.plt',plt()),('TEST_Sht_1.hit',b'')],project_id=project['id'])
            number_all(jobs,public['id'])
            saved=jobs.store.get(public['id']);valve=next(r for r in saved['component_objects'] if r['object_type']=='valve')
            query=AnnotationQueries(jobs.store)
            self.assertEqual(query.page(job_id=saved['id'],object_type='valve',code='unlocated')['filtered'],1)
            edit_object(jobs,saved['id'],valve['object_id'],{'location':{'page':1,'x_mm':20,'y_mm':30}},saved['revision'])
            self.assertEqual(query.page(job_id=saved['id'],object_type='valve',code='unlocated')['filtered'],0)
            def failed(row):
                row['result']={'annotated':0,'rendered_weld_ids':[],'rendered_objects':[],'annotation_issues':[]}
            jobs.store.mutate(saved['id'],failed)
            self.assertEqual(query.page(job_id=saved['id'],object_type='valve',code='label_failed')['filtered'],1)
            jobs.store.mutate(saved['id'],lambda row:row['result'].update(rendered_objects=[{'object_type':'valve','object_id':valve['object_id']}]))
            self.assertEqual(query.page(job_id=saved['id'],object_type='valve')['filtered'],0)

    def test_native_objects_require_fresh_locator_protocol_when_enabled(self):
        from app.services.jobs import Jobs
        from app.services.projects import ProjectInput
        from app.engines.pipe_cuts import cut_signature
        with TemporaryDirectory() as temp:
            jobs=Jobs(Path(temp),start_worker=False);self.addCleanup(jobs.close)
            project=jobs.projects.save(ProjectInput(name='Cache',component_numbering=OPTIONS))
            public=jobs.create('restore',[('TEST.idf',joint_source())],project_id=project['id'])
            number_all(jobs,public['id'])
            job=jobs.store.get(public['id']);job.update(bundle_dir='old',engine_audit={'cut_signature':cut_signature(job['welds'])})
            self.assertTrue(jobs.needs_native(job))
            job['engine_audit']['component_locator_protocol']='component-context-v1'
            self.assertFalse(jobs.needs_native(job))

    def test_standalone_flange_source_gap_is_reported_for_review(self):
        from app.services.jobs import Jobs
        from app.services.projects import ProjectInput
        from app.services.annotations.query import AnnotationQueries
        source=joint_source()+b''
        with TemporaryDirectory() as temp:
            jobs=Jobs(Path(temp),start_worker=False);self.addCleanup(jobs.close)
            project=jobs.projects.save(ProjectInput(name='Review',component_numbering=OPTIONS))
            public=jobs.create('restore',[('x.idf',source)],project_id=project['id'])
            number_all(jobs,public['id'])
            def gap(job):
                row=next(r for r in job['component_objects'] if r['object_type']=='flange')
                row.update(location={'page':1,'x_mm':20,'y_mm':30},location_status='manual',
                           review_notes=['未找到垫片记录，连接副信息不完整。'])
                job.update(mode='paired',pages=[{'number':1}])
            jobs.store.mutate(public['id'],gap)
            result=AnnotationQueries(jobs.store).page(job_id=public['id'],object_type='flange',code='source_review')
            self.assertEqual(result['filtered'],1)
            self.assertEqual(result['items'][0]['severity'],'warning')
