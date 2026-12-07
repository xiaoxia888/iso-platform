from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import create_app
from tests.fixtures import bundle, idf, geometry, numbered_job


class ProjectProfileTests(TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.client=TestClient(create_app(Path(self.temp.name),start_worker=False));self.client.__enter__()
        self.addCleanup(self.client.__exit__,None,None,None)
        response=self.client.post('/api/profiles',json={'name':'共用出图配置','rules':{'cs_length_m':12}})
        self.assertEqual(response.status_code,201,response.text);self.profile=response.json()

    def project(self,name,profile=None):
        response=self.client.post('/api/projects',json={'name':name,'profile_id':(profile or self.profile)['id']})
        self.assertEqual(response.status_code,201,response.text);return response.json()

    def job(self,project):
        response=self.client.post('/api/jobs',data={'mode':'restore','project_id':project['id']},files=[('files',('x.idf',idf([geometry(100,(0,0,0),(25000,0,0))])))])
        self.assertEqual(response.status_code,201,response.text);return response.json()

    def test_two_real_projects_share_one_profile_without_storing_rules_in_project_records(self):
        one=self.project('北海项目');two=self.project('金陵项目')
        self.assertNotEqual(one['id'],two['id']);self.assertEqual(one['profile_id'],two['profile_id'])
        for project in [one,two]:
            raw=self.client.app.state.jobs.store.entity('project',project['id'])
            self.assertNotIn('rules',raw);self.assertNotIn('drawing_template',raw)
            self.assertEqual(raw['profile_id'],self.profile['id'])
        page=self.client.get('/api/profiles?page=1&search=共用').json()
        self.assertEqual(page['items'][0]['project_count'],2)

    def test_profile_update_keeps_frozen_jobs_until_explicit_reparse(self):
        one=self.project('A');two=self.project('B');first=self.job(one);second=self.job(two)
        changed=self.client.put('/api/profiles/'+self.profile['id'],json={'name':self.profile['name'],'revision':self.profile['revision'],'rules':{'cs_length_m':5}})
        self.assertEqual(changed.status_code,200,changed.text)
        before=self.client.get('/api/jobs/'+first['id']).json()
        self.assertEqual(before['rules']['cs_length_m'],12);self.assertEqual(before['profile_revision'],1)
        self.client.app.state.jobs.execute(first['id'],'parse')
        parsed=self.client.get('/api/jobs/'+first['id']).json();untouched=self.client.get('/api/jobs/'+second['id']).json()
        self.assertEqual(parsed['rules']['cs_length_m'],5);self.assertEqual(parsed['profile_revision'],2)
        self.assertEqual(untouched['rules']['cs_length_m'],12);self.assertEqual(untouched['profile_revision'],1)
        self.assertEqual(self.client.get('/api/projects').json()['items'][0]['revision'],1)

    def test_draw_reads_the_latest_profile_at_start_without_rewriting_a_saved_drawing_on_read(self):
        project = self.project('出图项目')
        service = self.client.app.state.jobs
        job = numbered_job(service, 'restore', [('TEST.idf', idf())], project_id=project['id'])
        weld_id = job['welds'][0]['weld_id']
        service.edit_weld(job['id'], weld_id, {'number': 'W-07', 'classification': 'field'}, job['revision'])
        templates = []

        def engine(source, pipeline, settings, password, directory, *, welds, template_id):
            templates.append(template_id)
            directory.mkdir(parents=True)
            for name, contents in bundle():
                if not name.endswith('.idf'):
                    (directory/name).write_bytes(contents)
            return [], {}

        job_url = f'/api/jobs/{job["id"]}'
        profile_url = '/api/profiles/' + self.profile['id']
        with (patch('app.services.jobs.restore_idf', side_effect=engine),
              patch.object(service.settings, 'password', return_value='test'),
              patch.dict('os.environ', {'PDMS_ISO_ENGINE_ROOT': str(Path(self.temp.name)/'engine')})):
            service.execute(job['id'], 'draw')
            original = self.client.get(job_url).json()
            self.assertIsNotNone(original['result'], original['error'])
            saved_pdf = self.client.get(job_url+'/files/drawing.pdf').content
            updated = self.client.put(profile_url, json={
                'name': self.profile['name'], 'revision': 1, 'rules': {'cs_length_m': 5},
                'drawing_template': 'standard-a3',
            })
            self.assertEqual(updated.status_code, 200, updated.text)
            self.assertEqual(self.client.get(job_url).json()['revision'], original['revision'])
            self.assertEqual(self.client.get(job_url+'/files/drawing.pdf').content, saved_pdf)

            queued = self.client.post('/api/workspace/operations', json={
                'action': 'draw', 'scope': {'project_id': project['id']},
            })
            self.assertEqual(queued.status_code, 202, queued.text)
            updated = self.client.put(profile_url, json={
                'name': self.profile['name'], 'revision': 2, 'rules': {'cs_length_m': 6},
                'drawing_template': 'standard-a2',
            })
            self.assertEqual(updated.status_code, 200, updated.text)
            self.client.app.state.workspace.execute(queued.json()['id'], 'draw')

        drawn = self.client.get(job_url).json()
        self.assertEqual(drawn['status'], 'completed', drawn['error'])
        self.assertEqual(templates, ['source', 'standard-a2'])
        self.assertEqual(drawn['profile_revision'], 3)
        self.assertEqual(drawn['rules']['cs_length_m'], 6)
        self.assertEqual((drawn['welds'][0]['weld_id'], drawn['welds'][0]['number'],
                          drawn['welds'][0]['classification']), (weld_id, 'W-07', 'field'))

    def test_new_profile_clearance_defaults_allow_explicit_overrides(self):
        keys = ('support_clearance_mm', 'branch_clearance_mm', 'joint_clearance_mm')
        self.assertEqual(tuple(self.profile['rules'][key] for key in keys), (250, 150, 150))
        url = '/api/profiles/' + self.profile['id']
        changed = self.client.put(url, json={
            'name': self.profile['name'], 'revision': self.profile['revision'],
            'rules': {'cs_length_m': 6, 'support_clearance_mm': 0, 'branch_clearance_mm': None},
        })
        self.assertEqual(changed.status_code, 200, changed.text)
        saved = self.client.get(url).json()['rules']
        self.assertEqual(tuple(saved[key] for key in keys), (0, None, 150))

    def test_project_rebind_changes_only_its_own_future_settings_and_preserves_tree(self):
        one=self.project('A');two=self.project('B')
        site=self.client.post('/api/drawing-tree/sites',json={'project_id':one['id'],'name':'SITE'}).json()
        zone=self.client.post('/api/drawing-tree/zones',json={'site_id':site['id'],'name':'PD20'}).json()
        old=self.job(one)
        other=self.client.post('/api/profiles',json={'name':'短管配置','rules':{'cs_length_m':6}}).json()
        response=self.client.put('/api/projects/'+one['id'],json={'name':'A','profile_id':other['id'],'revision':one['revision']})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.job(one)['profile_id'],other['id'])
        self.assertEqual(self.job(two)['profile_id'],self.profile['id'])
        self.assertEqual(self.client.get('/api/jobs/'+old['id']).json()['profile_id'],self.profile['id'])
        self.assertEqual(self.client.get('/api/drawing-tree/zones/'+zone['id']).json()['project_id'],one['id'])

    def test_deleting_project_preserves_shared_profile_and_other_project(self):
        one=self.project('A');two=self.project('B')
        response=self.client.request('DELETE','/api/projects/'+one['id'],json={'revision':one['revision']})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.client.get('/api/profiles/'+self.profile['id']).status_code,200)
        self.assertEqual(self.job(two)['profile_id'],self.profile['id'])

    def test_bound_profile_cannot_be_deleted_or_modified_through_project_api(self):
        one=self.project('A');self.project('B')
        deleted=self.client.request('DELETE','/api/profiles/'+self.profile['id'],json={'revision':1})
        self.assertEqual(deleted.status_code,400)
        inline=self.client.put('/api/projects/'+one['id'],json={'name':'A','revision':1,'rules':{'cs_length_m':3}})
        self.assertEqual(inline.status_code,400)
        self.assertEqual(self.client.get('/api/profiles/'+self.profile['id']).json()['rules']['cs_length_m'],12)

    def test_migration_is_idempotent_and_retains_original_ids(self):
        from app.services.storage import Store
        from app.services.projects import Projects
        with TemporaryDirectory() as temp:
            store=Store(Path(temp));key='a'*32
            old=dict(name='旧项目',description='old',id=key,revision=7,enabled=True,created_at='2020-01-01',updated_at='2020-01-01')
            store.put_entity('project',key,dict(old,rules={'cs_length_m':9},drawing_template='source'))
            service=Projects(store)
            self.assertEqual(service.get(key)['rules']['cs_length_m'],9)
            self.assertEqual(store.entity('project',key)['revision'],7)
            self.assertEqual(Projects(store).get(key)['profile_id'],key)
