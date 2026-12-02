import csv
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile

from fastapi.testclient import TestClient

from app.main import create_app
from app.services import pdms_sync
from app.services.cut_table import measured_pieces
from tests.fixtures import bundle, geometry, idf, text


class CutTableTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.client = TestClient(create_app(Path(directory.name), start_worker=False))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.service = self.client.app.state.jobs
        self.tasks = self.client.app.state.tasks
        tree = self.client.app.state.tree
        site = tree.create('site', 'TEST-SITE', project_id='default')
        self.zone = tree.create('zone', 'TEST-ZONE', site_id=site['id'])

    def import_files(self, mode, files):
        task = self.tasks.create(mode, files, zone_id=self.zone['id'])
        return task['pipelines'][0]['id']

    def scope(self, *job_ids):
        project = self.service.store.get(job_ids[0])['project_id']
        return {'project_id': project, 'kind': 'pipelines', 'job_ids': list(job_ids)}

    def operate(self, key, action):
        response = self.client.post('/api/workspace/operations', json={'scope': self.scope(key), 'action': action})
        self.assertEqual(response.status_code, 202, response.text)
        operation = response.json()['id']
        self.client.app.state.workspace.execute(operation, action)
        result = self.client.get(f'/api/workspace/operations/{operation}').json()
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual(result['progress']['success'], 1, result)

    def table(self, key, **params):
        response = self.client.get(f'/api/jobs/{key}/cut-table', params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def rows(self, key):
        return [row['cells'] for row in self.table(key)['items']]

    def lengths(self, key):
        return [row['切割长度(mm)'] for row in self.rows(key)]

    def source_files(self, key):
        job = self.service.store.get(key)
        source = self.service.store.directory(key) / 'source.idf'
        files = [source]
        if job['bundle_dir']:
            files.extend(path for path in Path(job['bundle_dir']).iterdir() if path.suffix.lower() in {'.hit', '.plt'})
        return {path.name: path.read_bytes() for path in files}

    def assert_stock_parts(self, key):
        sources = self.source_files(key)
        self.assertEqual(self.lengths(key), [25000])
        self.operate(key, 'segment')
        self.assertEqual(self.lengths(key), [12000, 12000, 1000])
        self.assertEqual(self.source_files(key), sources)
        rows = self.rows(key)
        self.assertEqual(rows[0]['件号'], rows[1]['件号'])
        self.assertNotEqual(rows[0]['件号'], rows[2]['件号'])
        self.assertTrue(all(row['DN(mm)'] == 100 and '分段焊口' in row['备注'] for row in rows))
        self.assertEqual(len(self.service.store.get(key)['segmentation']['cuts']), 2)

    def test_unsplit_and_segmented_reports_for_idf_and_paired_sources(self):
        for mode in ('restore', 'paired'):
            with self.subTest(mode=mode):
                name = 'TES2' if mode == 'paired' else 'TEST'
                data = idf(length=25000).replace(b'TEST', name.encode('ascii'))
                pages = [(filename.replace('TEST', name), content) for filename, content in bundle()[1:]]
                files = [(name + '.idf', data), *(pages if mode == 'paired' else [])]
                key = self.import_files(mode, files)
                self.assert_stock_parts(key)
                self.operate(key, 'weld-number')
                cuts = [row for row in self.service.store.get(key)['welds'] if row['source'] == 'split']
                numbers = {row['number'] for row in cuts}
                self.assertEqual(len(numbers), 2)
                self.assertTrue(all(numbers))
                remark = self.rows(key)[1]['备注']
                self.assertEqual(set(remark.removeprefix('分段焊口 ').split(' / ')), numbers)
                self.assertEqual(self.source_files(key)['source.idf'], data)

    def test_pdms_sync_uses_saved_cut_plan_even_if_the_displayed_welds_omit_it(self):
        project = self.client.post('/api/projects', json={
            'name': 'Native cut source', 'pdms_source': {'project': 'SAM', 'mdb': '/SAMPLE'},
        }).json()
        options = self.service.store.root / 'original.met'
        options.write_text('OPTIONS DEFAULT\nSIZE A2\n', encoding='ascii')

        def native(*args):
            module, _, directory = args[-3:]
            if module == 'Design':
                (directory / 'model.xml').write_text('<model><pipe><name>/TEST</name><ref>=1/2</ref>'
                    '<site>/SITE</site><zone>/ZONE</zone></pipe></model>', encoding='utf-8')
            else:
                self.assertEqual(module, 'IsoDraft')
                (directory / 'drawing.idf').write_bytes(idf(length=25000))
                (directory / 'engine.log').write_text('(33:194) Starting to detail PIPE /TEST\nPlotted\n', encoding='utf-8')

        with (patch.object(pdms_sync, 'validate_connection', return_value=options.parent),
              patch.object(pdms_sync, 'validate_settings', return_value=(options.parent, options)),
              patch.object(pdms_sync, 'run', side_effect=native)):
            response = self.client.post(f'/api/projects/{project["id"]}/pdms/pull', json={'refs': ['=1/2']})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['failed'], [], response.text)
        item, = response.json()['items']
        key = item['id']
        job = self.service.store.get(key)
        self.assertEqual(job['source_origin']['kind'], 'pdms')
        self.assertEqual(job['mode'], 'restore')
        self.assert_stock_parts(key)

        job = self.service.store.get(key)
        job['welds'] = [row for row in job['welds'] if row['source'] != 'split']
        self.service.store.save(job)
        self.assertEqual(self.lengths(key), [12000, 12000, 1000])
        self.assertTrue(all('分段焊口' in row['备注'] for row in self.rows(key)))

    def test_sheet_continuation_is_not_a_cut_and_existing_welds_are(self):
        origin_weld = (geometry(120) + '\n' + text(-39, '1/1') + '\n').encode('ascii')
        continuation = [text(-38, '++++'), geometry(100, (7500, 0, 0), (15000, 0, 0), material=1)]
        source = idf(continuation, length=7500).replace(origin_weld, b'', 1)
        key = self.import_files('restore', [('TEST.idf', source)])
        self.assertEqual(self.lengths(key), [15000])
        self.operate(key, 'segment')
        self.assertEqual(self.lengths(key), [12000, 3000])

        with_weld = idf([*continuation, geometry(120, (7500, 0, 0), skey='BW')], length=7500)
        next_id = self.import_files('restore', [('TEST.idf', with_weld)])
        self.assertEqual(self.lengths(next_id), [7500, 7500])
        self.assertTrue(all(not row['备注'] for row in self.rows(next_id)))

    def test_cuts_belong_to_their_stock_run_and_only_cuttable_tubes_are_listed(self):
        records = [
            geometry(100, (11500, .1, 0), (12500, .1, 0), material=1),
            geometry(101, (0, 50, 0), (600, 50, 0), material=1),
            geometry(100, (0, 100, 0), (800, 100, 0), material=1).replace(',       0 ,', ', 1200000 ,'),
            geometry(125, (0, 150, 0), (100, 150, 0), material=1, skey='CABW'),
        ]
        key = self.import_files('restore', [('TEST.idf', idf(records, length=13000))])
        self.assertEqual(self.lengths(key), [13000, 1000])
        self.operate(key, 'segment')
        self.assertEqual(self.lengths(key), [12000, 1000, 1000])
        self.assertEqual(self.rows(key)[2]['备注'], '')

    def test_paired_split_rows_keep_their_printed_numbers_during_table_review(self):
        short_pipe = geometry(100, (0, 150, 0), (1000, 150, 0), material=1)
        key = self.import_files('paired', [('TEST.idf', idf([short_pipe], length=25000)), *bundle()[1:]])
        self.operate(key, 'segment')
        job = self.service.store.get(key)
        model = self.service.load_model(job)
        printed = [{'physical_key': piece.physical_key, 'piece': f'<{number}>', 'dn_mm': bore,
                    'length_mm': round(piece.quantity)}
                   for (piece, bore, _), number in zip(measured_pieces(model, job), (1, 8, 9))]
        directory = self.service.store.directory(key) / 'drawing'
        directory.mkdir()
        (directory / 'pipe-cuts.json').write_text(json.dumps({'drawing_pieces': printed}), encoding='utf-8')
        job.update(artifact_dir=str(directory), result={'pipe_cuts': {'count': 2, 'native': True}})
        self.service.store.save(job)

        self.assertEqual([(row['件号'], row['切割长度(mm)']) for row in self.rows(key)],
                         [('1', 12000), ('8', 12000), ('9', 1000), (2, 1000)])

    def test_filter_and_excel_csv_exports_use_the_same_cut_records(self):
        first = self.import_files('restore', [('TEST.idf', idf(length=25000))])
        second = self.import_files('restore', [('OTHER.idf', idf(length=1300).replace(b'TEST', b'OTHER'))])
        self.operate(first, 'segment')
        table = self.table(first, search='12000', page=2, limit=1)
        self.assertEqual((table['total'], table['filtered'], table['page'], table['pages']), (3, 2, 2, 2))
        self.assertEqual(table['columns'], ['件号', '切割长度(mm)', 'DN(mm)', '备注'])
        response = self.client.get(f'/api/jobs/{first}/cut-table.xlsx', params={'search': '12000'})
        self.assertEqual(response.status_code, 200, response.text)
        with ZipFile(io.BytesIO(response.content)) as workbook:
            sheet = ElementTree.fromstring(workbook.read('xl/worksheets/sheet1.xml'))
        self.assertEqual([node.text for node in sheet.findall('{*}sheetData/{*}row/{*}c/{*}v')
                          if node.text == '12000'], ['12000', '12000'])

        response = self.client.post('/api/workspace/export', json={'scope': self.scope(first, second), 'kind': 'cuts'})
        self.assertEqual(response.status_code, 200, response.text)
        rows = list(csv.DictReader(io.StringIO(response.content.decode('utf-8-sig'))))
        self.assertEqual(sorted((row['管线号'], int(row['切割长度(mm)'])) for row in rows),
                         [('OTHER', 1300), ('TEST', 1000), ('TEST', 12000), ('TEST', 12000)])
        self.assertTrue(all(row['单元号'] == 'TEST-ZONE' for row in rows))
