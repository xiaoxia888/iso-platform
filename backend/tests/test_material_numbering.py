import csv
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi.testclient import TestClient

from app.main import create_app
from tests.fixtures import connected_idfs, geometry, idf, segment, text


class MaterialNumberingTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.client = TestClient(create_app(Path(directory.name), start_worker=False))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.service = self.client.app.state.jobs
        tree = self.client.app.state.tree
        site = tree.create('site', 'SITE', project_id='default')
        self.zone = tree.create('zone', 'FIRST', site_id=site['id'])
        self.other_zone = tree.create('zone', 'SECOND', site_id=site['id'])

    def import_idf(self, name, data, zone=None):
        task = self.client.app.state.tasks.create('restore', [(name + '.idf', data)],
                                                  zone_id=(zone or self.zone)['id'])
        return task['pipelines'][0]['id']

    def number(self, *job_ids):
        response = self.client.post('/api/workspace/operations', json={
            'scope': {'project_id': 'default', 'kind': 'pipelines', 'job_ids': job_ids},
            'action': 'material-number',
        })
        self.assertEqual(response.status_code, 202, response.text)
        operation = response.json()
        self.client.app.state.workspace.execute(operation['id'], 'material-number')
        result = self.client.get('/api/workspace/operations/' + operation['id']).json()
        self.assertEqual(result['status'], 'completed', result)

    def test_numbering_uses_project_sequence_and_keeps_the_same_physical_piece_number(self):
        source, pipe_without_welds = connected_idfs()
        a = self.import_idf('A', source)
        self.number(a)
        fields = ('元件编号1', '元件编号2')
        displayed = self.client.get(f'/api/jobs/{a}').json()
        first_ids = [row['cells'][field] for row in displayed['welds'] for field in fields if row['cells'][field]]
        # The same pipe appears in both weld rows, including the row next to an unnumbered cap.
        self.assertGreater(len(first_ids), len(set(first_ids)))
        self.assertEqual(set(first_ids), {'P-CS-1', 'P-CS-2'})
        csv_output = self.client.get(f'/api/jobs/{a}/welds.csv').content.decode('utf-8-sig')
        self.assertEqual([row[field] for row in csv.DictReader(io.StringIO(csv_output)) for field in fields if row[field]],
                         first_ids)
        # A copy in another ZONE needs fresh numbers. An unconnected tube is still material.
        b = self.import_idf('A', source, self.other_zone)
        c = self.import_idf('B', pipe_without_welds, self.other_zone)
        self.number(b, c)
        current = self.service.store.get(b)['material_piece_numbers']
        free = self.service.store.get(c)['material_piece_numbers']
        self.assertEqual(set(current.values()) | set(free.values()), {'P-CS-3', 'P-CS-4', 'P-CS-5'})
        self.assertEqual(len(free), 1)
        # Re-exporting the same IDF with different line offsets keeps the original numbers.
        shifted = source.replace(text(-6, 'A').encode(), b'\n' + text(-6, 'A').encode())
        new_a = self.import_idf('A', shifted)
        prior = self.service.store.get(new_a)['material_piece_numbers']
        self.assertEqual(set(prior.values()), set(first_ids))
        self.number(new_a)
        self.assertEqual(self.service.store.get(new_a)['material_piece_numbers'], prior)

    def test_cut_spans_get_distinct_numbers_and_a_piece_shares_one_number(self):
        key = self.import_idf('TEST', idf(length=25000))
        initial = self.service.store.get(key)
        self.number(key)
        self.assertEqual(set(self.service.store.get(key)['material_piece_numbers'].values()), {'P-CS-1'})
        self.assertEqual(self.service.store.get(key)['status'], initial['status'])
        segment(self.service, key)
        segmented = self.client.get(f'/api/jobs/{key}').json()
        self.assertTrue(all(not row['cells']['元件编号1'] for row in segmented['welds']))
        self.number(key)
        job = self.client.get(f'/api/jobs/{key}').json()
        cuts = [row['cells'] for row in job['welds'] if row['source'] == 'split']
        self.assertEqual(len(cuts), 2)
        first = {cuts[0]['元件编号1'], cuts[0]['元件编号2']}
        second = {cuts[1]['元件编号1'], cuts[1]['元件编号2']}
        self.assertEqual(len(first & second), 1)
        self.assertEqual(first | second, {'P-CS-2', 'P-CS-3', 'P-CS-4'})
        table = self.client.get(f'/api/jobs/{key}/material-table?view=detail')
        self.assertEqual(table.status_code, 200, table.text)
        rows = [item['cells'] for item in table.json()['items']]
        self.assertEqual({row['元件编号'] for row in rows}, first | second)
        self.assertEqual(sum(row['数量'] for row in rows), 25)

    def test_material_table_and_numbering_share_the_same_billable_pieces(self):
        def with_flags(record, value):
            return record.replace(',       0 ,', f',{value:8d} ,')

        source = idf([
            with_flags(geometry(100, (1000, 0, 0), (1600, 0, 0), material=1), 1200000),
            text(-39, 'LSTU_1/1'),
            geometry(125, (1000, 0, 0), (1010, 0, 0), material=2, skey='CABW'),
            text(-39, '23584/5911'),
            geometry(125, (1000, 0, 0), (1010, 0, 0), material=2, skey='CABW'),
            text(-39, '23584/5911'),
            geometry(125, (0, 200, 0), (10, 200, 0), material=2, skey='CABW'),
            geometry(125, (0, 300, 0), (10, 300, 0), material=2, skey='CABW'),
            text(-37, 'NEEDBOM=FALSE'),
            geometry(150, (100, 0, 0), material=2),
            with_flags(geometry(90, (0, 400, 0), material=2, skey='CVFL'), 1000000),
            geometry(110, (10, 500, 0), (13, 500, 0), material=3),
            with_flags(geometry(115, bore=16, material=4), 8),
            with_flags(geometry(110, (10, 600, 0), (13, 600, 0), material=3), 1200000),
            with_flags(geometry(115, bore=16, material=4), 8),
            geometry(130, (0, 800, 0), (10, 800, 0), material=5, skey='VBFL'),
            text(-39, '23584/8601'),
            geometry(100, (10, 800, 0), (60, 800, 0), material=1, skey='NONE'),
            text(-39, 'LSTU_23584/8601'),
            geometry(150, (60, 800, 0), material=2),
            text(-39, '23584/8602'),
            geometry(100, (60, 800, 0), (10, 800, 0), material=5, skey='VBFL'),
            text(-39, 'LSTU_23584/8602'),
        ], length=1000)
        materials = [text(-20, 'C-CAP'), text(-21, 'CAP'), text(-20, 'GASKET'), text(-21, 'GASKET'),
                     text(-20, 'STUD'), text(-21, 'STUD BOLT'), text(-20, 'VALVE'), text(-21, 'BALL VALVE'),
                     geometry(999)]
        source = source.replace(geometry(999).encode(), '\n'.join(materials).encode())
        key = self.import_idf('TEST', source)
        table = self.client.get(f'/api/jobs/{key}/material-table')
        self.assertEqual(table.status_code, 200, table.text)
        displayed = {item['cells']['材料编码']: (item['cells']['数量'], item['cells']['单位'])
                     for item in table.json()['items']}
        self.assertEqual(displayed, {'P-CS': (1.0, '米'), 'C-CAP': (2, '个'), 'GASKET': (1, '个'),
                                     'STUD': (8, '个'), 'VALVE': (1, '个')})

        self.number(key)
        numbers = self.service.store.get(key)['material_piece_numbers']
        self.assertEqual(set(numbers.values()), {'P-CS-1', 'C-CAP-1', 'C-CAP-2', 'GASKET-1', 'STUD-1', 'VALVE-1'})
        detail = self.client.get(f'/api/jobs/{key}/material-table?view=detail&search=C-CAP')
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual({row['cells']['元件编号'] for row in detail.json()['items']}, {'C-CAP-1', 'C-CAP-2'})
        scope = {'project_id': 'default', 'kind': 'pipelines', 'job_ids': [key]}
        csv_response = self.client.post('/api/workspace/export', json={'scope': scope, 'kind': 'materials'})
        self.assertEqual(csv_response.status_code, 200, csv_response.text)
        csv_rows = list(csv.DictReader(io.StringIO(csv_response.content.decode('utf-8-sig'))))
        self.assertEqual({row['材料编码']: (float(row['数量']), row['单位']) for row in csv_rows}, displayed)
        detail = self.client.get(f'/api/jobs/{key}/material-table.csv?view=detail&search=C-CAP')
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertIn("filename*=UTF-8''", detail.headers['content-disposition'])
        self.assertTrue(detail.headers['content-disposition'].endswith('.csv'))
        detail_rows = list(csv.DictReader(io.StringIO(detail.content.decode('utf-8-sig'))))
        self.assertEqual({row['元件编号'] for row in detail_rows}, {'C-CAP-1', 'C-CAP-2'})
        self.assertEqual(self.client.get(f'/api/jobs/{key}/material-table.xlsx').status_code, 404)
        self.assertEqual(self.client.post('/api/workspace/export', json={'scope': scope, 'kind': 'materials-xlsx'}).status_code, 422)

    def test_material_table_uses_catalogue_size_and_the_tag_of_an_angled_fitting(self):
        source = idf([geometry(136, (5000, 0, 0), (5100, 0, 0), material=2, skey='FAFL'),
                      geometry(137, (5100, 0, 0), (5100, 100, 0), material=2, skey='FAFL'),
                      text(-22, 'SRB-21201')]).replace(b'PIPE CS BW', b'PIPE CS DN25')
        material = [text(-20, 'FILTER'), text(-21, 'ANGLE FILTER'), geometry(999)]
        source = source.replace(geometry(999).encode(), '\n'.join(material).encode())
        key = self.import_idf('TEST', source)
        response = self.client.get(f'/api/jobs/{key}/material-table')
        self.assertEqual(response.status_code, 200, response.text)
        rows = {row['cells']['材料编码']: row['cells'] for row in response.json()['items']}
        self.assertEqual(set(rows), {'P-CS', 'SRB-21201'})
        self.assertEqual(rows['P-CS']['公称直径'], 25)
        self.assertEqual(rows['SRB-21201']['数量'], 1)
