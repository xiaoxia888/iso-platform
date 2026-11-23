from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from fastapi.testclient import TestClient
from app.main import create_app
from tests.test_component_numbering import joint_source


class DrawingTreeTests(TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.client=TestClient(create_app(Path(self.temp.name),start_worker=False))
        self.client.__enter__();self.addCleanup(self.client.__exit__,None,None,None)
        self.project=self.client.post('/api/projects',json={'name':'北海项目'}).json()
        self.site=self.client.post('/api/drawing-tree/sites',json={'name':'北海装置','project_id':self.project['id']}).json()
        self.zone=self.client.post('/api/drawing-tree/zones',json={'name':'PD20','site_id':self.site['id']}).json()

    def upload(self,zone=None,name='TEST.idf',data=None):
        response=self.client.post('/api/tasks',data={'mode':'restore','project_id':self.project['id'],'zone_id':zone or self.zone['id']},
                                  files=[('files',(name,data or joint_source()))])
        self.assertEqual(response.status_code,201,response.text)
        return response.json()

    def test_zone_parent_owns_unit_and_rule_changes_do_not_change_hierarchy(self):
        task=self.upload(name='原始文件夹/其他子目录/TEST.idf');key=task['pipelines'][0]['id']
        job=self.client.get('/api/jobs/'+key).json()
        self.assertEqual(job['unit_no'],'PD20');self.assertEqual(job['hierarchy']['site_name'],'北海装置')
        rows=self.client.get(f'/api/jobs/{key}/components?object_type=support').json()['items']
        self.assertEqual({r['cells']['单元号'] for r in rows},{'PD20'})
        self.client.app.state.jobs.execute(key,'parse')
        self.assertEqual(self.client.get('/api/jobs/'+key).json()['unit_no'],'PD20')

    def test_sibling_names_and_project_scope_are_validated(self):
        duplicate=self.client.post('/api/drawing-tree/zones',json={'name':'pd20','site_id':self.site['id']})
        self.assertEqual(duplicate.status_code,400)
        other=self.client.post('/api/projects',json={'name':'其他项目'}).json()
        response=self.client.post('/api/tasks',data={'mode':'restore','project_id':other['id'],'zone_id':self.zone['id']},files=[('files',('test.idf',joint_source()))])
        self.assertEqual(response.status_code,400)
        self.assertEqual(self.client.get(f'/api/drawing-tree/sites?project_id={other["id"]}').json()['total'],0)

    def test_pipeline_query_pages_keeps_only_latest_import(self):
        first=self.upload();second=self.upload()
        third=self.upload(name='OTHER.idf',data=joint_source().replace(b'   -6 TEST',b'   -6 OTHER'))
        url=f'/api/drawing-tree/zones/{self.zone["id"]}/pipelines'
        page=self.client.get(url+'?limit=1&page=2').json()
        self.assertEqual(page['filtered'],2);self.assertEqual(len(page['items']),1)
        current=self.client.get(url+'?search=TEST').json()['items']
        self.assertEqual(len(current),1);self.assertEqual(current[0]['task_id'],second['id'])
        selected=self.client.get(url+f'?limit=1&selected_id={second["pipelines"][0]["id"]}').json()
        self.assertEqual(selected['page'],2);self.assertEqual(selected['items'][0]['id'],second['pipelines'][0]['id'])
        self.assertEqual(self.client.get('/api/tasks/'+first['id']).status_code,400)
        self.client.request('DELETE','/api/tasks/'+second['id'],json={'revision':second['revision']})
        self.assertEqual(self.client.get(url+'?search=TEST').json()['items'],[])

    def test_nonempty_nodes_cannot_be_deleted_and_empty_nodes_can(self):
        self.assertEqual(self.client.delete('/api/drawing-tree/sites/'+self.site['id']).status_code,400)
        self.upload()
        self.assertEqual(self.client.delete('/api/drawing-tree/zones/'+self.zone['id']).status_code,400)
        empty=self.client.post('/api/drawing-tree/zones',json={'name':'EMPTY','site_id':self.site['id']}).json()
        self.assertEqual(self.client.delete('/api/drawing-tree/zones/'+empty['id']).status_code,200)

    def test_applying_another_project_cannot_break_tree_parent_ownership(self):
        task=self.upload();key=task['pipelines'][0]['id']
        other=self.client.post('/api/projects',json={'name':'Other rules'}).json()
        before=self.client.get('/api/jobs/'+key).json()
        response=self.client.put(f'/api/jobs/{key}/project',json={'revision':before['revision'],'project_id':other['id']})
        self.assertEqual(response.status_code,400)
        after=self.client.get('/api/jobs/'+key).json()
        self.assertEqual(after['project_id'],before['project_id']);self.assertEqual(after['revision'],before['revision'])
