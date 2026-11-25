import tempfile
import unittest
import zipfile
from pathlib import Path
from fastapi.testclient import TestClient
from app.main import create_app
from tests.fixtures import bundle, connected_idfs, geometry, idf, plt


class PartialImportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.client = TestClient(create_app(self.root, start_worker=False))
        self.client.__enter__(); self.addCleanup(self.client.__exit__, None, None, None)

    def upload(self, files, mode='paired'):
        response = self.client.post('/api/tasks', data={'mode':mode, 'allow_partial':'true'},
                                    files=[('files',(name,data)) for name,data in files])
        self.assertEqual(response.status_code,201,response.text)
        return response.json()

    def test_partial_import_ignores_metadata_reports_missing_pages_and_preserves_sources(self):
        files = [('PD20/'+name, data) for name,data in bundle()]
        files += [('PD20/._TEST.IDF',b'\x00\x05'), ('PD20/__MACOSX/ghost.idf',idf()),
                  ('PD20/MISSING.IDF',idf().replace(b'TEST',b'MISSING')),
                  ('PD20/BAD.idf',b'not an IDF')]
        files = [(name.replace('TEST_Sht_1.plt','38_TEST_Sht_1.plt'),data) for name,data in files]
        result=self.upload(files);report=result['report']
        self.assertEqual((report['total'],report['imported'],report['failed'],report['ignored']),(3,1,2,2))
        self.assertEqual(len(result['task']['pipelines']),1)
        key=result['task']['pipelines'][0]['id']
        sources=self.client.get(f'/api/jobs/{key}/source-files').json()['items']
        response=self.client.get(f'/api/jobs/{key}/source-bundle')
        import io
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertEqual(len({n.split('/')[0] for n in archive.namelist()}),1)
            self.assertIn('TEST/TEST.idf',archive.namelist())
            for item in sources:
                original=next(data for name,data in files if name==item['source_path'])
                self.assertEqual(archive.read('TEST/'+Path(item['source_path']).name),original)
        csv=self.client.get(f"/api/task-imports/{report['id']}/failures.csv").content.decode('utf-8-sig')
        self.assertIn('MISSING.IDF',csv);self.assertIn('BAD.idf',csv);self.assertNotIn('._TEST',csv)
        self.assertEqual(self.client.get(f"/api/tasks/{result['task']['id']}").json()['import_report']['failed'],2)

    def test_hit_content_overrides_filename_and_prefixed_plt_follows_its_peer(self):
        files=[('P1.idf',idf().replace(b'TEST',b'P1')),('P10.idf',idf().replace(b'TEST',b'P10')),
               ('P1_Sht_1.hit',b"20 30 =1/1 'WELD of BRANCH /P10/B1'\n"),
               ('8_P1_Sht_1.plt',plt()),('P10_Sht_1.hit',b"20 30 =1/1 'WELD of BRANCH /P1/B1'\n"),
               ('9_P10_Sht_1.plt',plt())]
        result=self.upload(files)
        self.assertEqual(result['report']['imported'],2,result['report'])
        for pipe in result['task']['pipelines']:
            sources=self.client.get(f"/api/jobs/{pipe['id']}/source-files").json()['items']
            hit=next(r for r in sources if r['name'].endswith('.hit'))
            expected='P1_Sht_1.hit' if pipe['name']=='P10' else 'P10_Sht_1.hit'
            self.assertEqual(hit['source_path'],expected)

    def test_component_references_distinguish_exported_branch_from_parent_pages(self):
        files = [
            ('MAIN.idf', idf().replace(b'TEST', b'MAIN')),
            ('BRANCH.idf', idf().replace(b'TEST', b'BRANCH').replace(b'1/1', b'2/1')),
            ('MAIN_Sht_1.hit', b"20 30 =1/1 'WELD of BRANCH /MAIN/B1'\n"),
            ('MAIN_Sht_2.hit', b''),
            ('BRANCH_Sht_1.hit', b"20 30 =2/1 'WELD of BRANCH /MAIN/B2'\n"),
            ('1_MAIN_Sht_1.plt', plt()),
            ('2_MAIN_Sht_2.plt', plt()),
            ('3_BRANCH_Sht_1.plt', plt()),
        ]
        result = self.upload(files)
        self.assertEqual((result['report']['imported'], result['report']['failed']), (2, 0), result['report'])
        store = self.client.app.state.jobs.store
        jobs = {row['name']: store.get(row['id']) for row in result['task']['pipelines']}
        self.assertEqual([(page['number'], page['hit_count']) for page in jobs['MAIN']['pages']], [(1, 1), (2, 0)])
        self.assertEqual([file['path'] for file in jobs['BRANCH']['source_files'] if file['name'].endswith('.hit')],
                         ['BRANCH_Sht_1.hit'])

    def test_actual_duplicate_reports_both_same_page_hits(self):
        result = self.upload([*bundle(), ('TEST_Sht_01.hit', b"25 30 =1/1 'WELD'\n")])
        self.assertEqual(result['report']['imported'], 0)
        file = self.client.get(f"/api/task-imports/{result['report']['id']}/failures.csv").content.decode('utf-8-sig')
        self.assertIn('第 1 页有多份 HIT', file)
        self.assertIn('TEST_Sht_1.hit', file)
        self.assertIn('TEST_Sht_01.hit', file)

    def test_all_failed_returns_report_without_new_task_or_replacing_old(self):
        good=self.upload(bundle());before=good['task']['pipelines'][0]['id']
        bad=self.upload([('TEST.idf',idf()),('TEST_Sht_1.hit',b'')])
        self.assertIsNone(bad['task']);self.assertEqual(bad['report']['failed'],1)
        self.assertEqual(self.client.get('/api/tasks').json()['filtered'],1)
        self.assertEqual(self.client.get('/api/jobs/'+before).status_code,200)
        self.assertEqual(self.client.get(f"/api/task-imports/{bad['report']['id']}/failures.csv").status_code,200)

    def test_single_idf_import_accepts_uppercase_extension_and_skips_invalid_content(self):
        result=self.upload([('A.IDF',idf()),('B.idf',b'garbage'),('._C.IDF',idf())],mode='restore')
        self.assertEqual((result['report']['total'],result['report']['imported'],result['report']['failed']),(2,1,1))

    def test_unexpected_pipeline_failure_keeps_other_imports_and_previous_pipeline(self):
        from unittest.mock import patch
        old=self.upload([('B.idf',idf().replace(b'TEST',b'B'))],mode='restore')
        old_id=old['task']['pipelines'][0]['id']
        prepare=self.client.app.state.jobs.prepare_import
        def fail_one(mode,files,**values):
            if files[0][0]=='B.idf':raise ValueError('not enough values to unpack')
            return prepare(mode,files,**values)
        with patch.object(self.client.app.state.jobs,'prepare_import',side_effect=fail_one):
            with self.assertLogs('app.services.task_imports',level='ERROR'):
                result=self.upload([('A.idf',idf().replace(b'TEST',b'A')),
                                    ('B.idf',idf().replace(b'TEST',b'B'))],mode='restore')
        self.assertEqual((result['report']['imported'],result['report']['failed']),(1,1))
        self.assertEqual(result['task']['pipelines'][0]['name'],'A')
        self.assertEqual(self.client.get('/api/jobs/'+old_id).status_code,200)
        report=result['report']
        csv=self.client.get(f"/api/task-imports/{report['id']}/failures.csv").content.decode('utf-8-sig')
        self.assertIn('B.idf',csv);self.assertIn('ValueError',csv)
        self.assertNotIn('not enough values',csv)

    def test_import_resolves_cross_line_welds_before_numbering_in_both_routes(self):
        for mode in ('restore', 'paired'):
            with self.subTest(mode=mode):
                a, b = connected_idfs()
                files = [('A.idf', a), ('B.idf', b)]
                if mode == 'paired':
                    for pipe in ('A', 'B'):
                        files.extend([(pipe+'_Sht_1.plt', plt()), (pipe+'_Sht_1.hit', b"20 30 =1/1 'OBJECT'\n")])
                result = self.upload(files, mode)
                self.assertEqual(result['report']['imported'], 2, result['report'])
                store = self.client.app.state.jobs.store
                by_name = {row['name']:store.get(row['id']) for row in result['task']['pipelines']}
                weld = by_name['A']['welds'][0]
                self.assertEqual(weld['boundary_peer']['job_id'], by_name['B']['id'])
                self.assertTrue(all(not r['number'] for r in by_name['A']['welds']))
                self.assertEqual(by_name['B']['welds'], [])

    def test_partial_import_replans_after_a_paired_source_fails(self):
        a, b = connected_idfs()
        result = self.upload([
            ('A.idf', a), ('A_Sht_1.plt', plt()), ('A_Sht_1.hit', b"20 30 =1/1 'ELBOW'\n"),
            ('B.idf', b), ('B_Sht_1.plt', b'invalid-plot'), ('B_Sht_1.hit', b"20 30 =1/1 'WELD'\n"),
        ])
        self.assertEqual((result['report']['imported'], result['report']['failed']), (1, 1))
        job = self.client.app.state.jobs.store.get(result['task']['pipelines'][0]['id'])
        self.assertEqual(job['end_weld_plan'], [])
        self.assertEqual(len(job['welds']), 2)

    def test_replacement_reconciles_reverse_reference_and_clears_old_peer(self):
        a, b = connected_idfs()
        first = self.upload([('A.idf', a)], 'restore')['task']['pipelines'][0]['id']
        old = self.upload([('B.idf', b)], 'restore')['task']['pipelines'][0]['id']
        store = self.client.app.state.jobs.store
        self.assertEqual(store.get(first)['end_weld_plan'][0]['peer']['job_id'], old)
        moved = b.replace(geometry(100, b=(-400,0,0), material=1).encode(),
                          geometry(100, (10000,0,0), (10400,0,0), material=1).encode())
        newer = self.upload([('B.idf', moved)], 'restore')['task']['pipelines'][0]['id']
        self.assertNotEqual(newer, old)
        updated = store.get(first)
        self.assertEqual(updated['end_weld_plan'], [])
        self.assertEqual(updated['end_weld_report']['issues'][0]['other_pipeline'], 'B')

    def test_interface_recheck_clears_a_saved_notice_without_renumbering(self):
        a, b = connected_idfs()
        response = self.upload([('A.idf', a), ('B.idf', b)], 'restore')
        ids = {p['name']:p['id'] for p in response['task']['pipelines']}
        jobs = self.client.app.state.jobs
        first = jobs.store.get(ids['A'])
        weld = next(row for row in first['welds'] if row.get('other_pipeline') == 'B')
        jobs.edit_weld(first['id'], weld['weld_id'], {'number':'KEEP-9'}, first['revision'])
        def legacy_issue(job):
            job['end_weld_report']['issues'] = [{'other_pipeline':'B', 'reason':'旧端口提示', 'xyz_mm':weld['xyz_mm']}]
        first = jobs.store.mutate(ids['A'], legacy_issue)
        response = self.client.post(f"/api/jobs/{ids['A']}/recheck-interfaces", json={'revision':first['revision']})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertFalse(result['end_weld_report']['issues'])
        row = next(row for row in result['welds'] if row.get('other_pipeline') == 'B')
        self.assertEqual((row['number'], row['number_source'], row['boundary_evidence']['status']),
                         ('KEEP-9', 'manual', 'confirmed'))
        self.assertEqual(result['revision'], first['revision'])

        # A saved warning remains actionable until the other IDF can be read.
        first = jobs.store.mutate(ids['A'], legacy_issue)
        source = jobs.store.directory(ids['B'])/'source.idf'
        moved = source.rename(source.with_suffix('.missing'))
        response = self.client.post(f"/api/jobs/{ids['A']}/recheck-interfaces", json={'revision':first['revision']})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        issues = result['end_weld_report']['issues']
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0]['other_pipeline'], 'B')
        self.assertIn('未读取到相邻管线的 IDF', issues[0]['reason'])
        moved.rename(source)
        response = self.client.post(f"/api/jobs/{ids['A']}/recheck-interfaces", json={'revision':result['revision']})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()['end_weld_report']['issues'])
