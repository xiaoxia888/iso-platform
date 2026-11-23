from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import create_app
from app.services.projects import ProjectInput


class ManagementQueryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.client = TestClient(create_app(Path(temporary.name), start_worker=False))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.jobs = self.client.app.state.jobs

    def seed_native(self):
        records = [{'catalogue':'/PDMSPIPE.CATA', 'name':f'/N{i:02}', 'xtext':f'UNMAPPED-GRADE-{i:02}', 'codes':['X'+str(i)]*100} for i in range(25)]
        records += [{'catalogue':'/CABLECAT', 'name':'/ZINC', 'xtext':'HOT DIP GALVANISED', 'codes':['CABLE']},
                    {'catalogue':'/PDMSPIPE.CATA', 'name':'/COPPER', 'xtext':'COPPER', 'codes':[]}]
        self.jobs.materials.merge_native(records, {})

    def test_native_query_uses_sql_page_and_filters_before_paging(self):
        self.seed_native()
        with patch.object(self.jobs.store, 'entities', side_effect=AssertionError('Do not load all entities for a page')):
            first = self.jobs.materials.native_list(scope='piping', page=1, limit=10)
            second = self.jobs.materials.native_list(scope='piping', page=2, limit=10)
        self.assertEqual((first['total'], first['filtered'], first['counts']['other']), (27, 26, 1))
        self.assertEqual(len(first['items']), 10)
        self.assertFalse({r['id'] for r in first['items']} & {r['id'] for r in second['items']})
        self.assertNotIn('codes', second['items'][0])
        self.assertEqual(second['items'][0]['code_count'], 100)
        result = self.client.get('/api/materials/native', params={'scope':'piping','search':'GRADE-24','limit':10,'page':9}).json()
        self.assertEqual((result['filtered'], result['page'], result['pages']), (1, 1, 1))
        self.assertEqual(result['items'][0]['name'], '/N24')

    def test_native_explanations_distinguish_missing_rule_surface_finish_and_other_metal(self):
        self.seed_native()
        zinc = self.jobs.materials.native_list(scope='other')['items'][0]
        copper = self.jobs.materials.native_list(search='COPPER')['items'][0]
        self.assertIn('表面处理', zinc['explanation'])
        self.assertIn('不能直接按 CS／SS', copper['explanation'])
        self.assertEqual(copper['recognition'], 'needs_rule')
        detail = self.client.get('/api/materials/native/'+zinc['id']).json()
        self.assertEqual(detail['code_examples'], ['CABLE'])

    def test_creating_one_material_from_native_relinks_the_same_description(self):
        self.jobs.materials.merge_native([{'catalogue':'/PDMSPIPE.CATA','name':'/ONE','xtext':'ASTM TEST-GRADE','codes':['P1']},
            {'catalogue':'/PDMSPIPE.CATA','name':'/TWO','xtext':'ASTM TEST-GRADE','codes':['P2']}], {})
        row = self.jobs.materials.native_list()['items'][0]
        response = self.client.post('/api/materials/native/'+row['id']+'/material', json={'name':'TEST-GRADE','group':'CS','aliases':['ASTM TEST-GRADE']})
        self.assertEqual(response.status_code, 201, response.text)
        records = self.jobs.materials.native_list()['items']
        self.assertTrue(all(r['recognition']=='matched' and r['group']=='CS' for r in records))
        self.assertEqual(self.jobs.materials.resolver().resolve(code='P2')['name'], 'TEST-GRADE')
        self.assertEqual(self.jobs.materials.native_list(state='needs_rule')['filtered'], 0)

    def test_project_search_status_and_paging_keep_the_original_config(self):
        for i in range(23):
            self.jobs.projects.save(ProjectInput(name=f'Project-{i:02}', enabled=i%2==0))
        original = self.jobs.projects.list()
        result = self.client.get('/api/projects', params={'page':1,'limit':10,'status':'disabled','search':'Project-'}).json()
        self.assertEqual(result['filtered'], 11)
        self.assertEqual(len(result['items']), 10)
        last = self.client.get('/api/projects', params={'page':2,'limit':10,'status':'disabled','search':'Project-'}).json()
        self.assertEqual(len(last['items']), 1)
        self.assertNotEqual(result['items'][0]['id'], last['items'][0]['id'])
        self.assertEqual(original, self.jobs.projects.list())

    def test_material_and_dimension_queries_page_search_and_escape_literal_wildcards(self):
        standard = self.client.get('/api/materials', params={'page':2,'limit':10}).json()
        self.assertEqual((standard['filtered'],len(standard['items'])), (14,4))
        result = self.client.get('/api/materials', params={'page':1,'search':'A 105'}).json()
        self.assertTrue(any(row['name']=='A105' for row in result['items']))
        self.assertEqual(self.client.get('/api/materials', params={'page':1,'search':'%'}).json()['filtered'], 0)
        first = self.client.get('/api/materials/dimensions', params={'page':1,'limit':10}).json()
        last = self.client.get('/api/materials/dimensions', params={'page':3,'limit':10}).json()
        self.assertEqual((len(first['items']),len(last['items'])), (10,3))
        self.assertEqual(first['items'][0]['dn'], 6)

    def test_invalid_page_and_filter_values_are_rejected(self):
        for path in ('/api/projects?page=0', '/api/materials?page=1&limit=10000', '/api/materials/native?scope=bad'):
            self.assertEqual(self.client.get(path).status_code, 422)


if __name__ == '__main__':
    unittest.main()
