import csv
from hashlib import sha256
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile

from fastapi.testclient import TestClient

from app.domain.models import InputError
from app.engines.pdms import prepare_transfer
from app.engines.pipe_cuts import embed_pipe_cuts
from app.main import create_app
from app.parsers.idf import parse_idf
from app.rendering.workbook import NS
from app.services.fabrication_details import alphabetic_number, partition_details
from app.services.fabrication_idf import detail_transfer
from app.services.fabrication_delivery import published_cuts
from app.services.pdms_templates import source_options_path
from app.services.segmentation import segment_job
from tests.fixtures import geometry, idf, text
from tests.test_branch_locators import branched_elbow_source


def worksheet(content):
    with ZipFile(BytesIO(content)) as workbook:
        root = ElementTree.fromstring(workbook.read('xl/worksheets/sheet1.xml'))
    rows = [[cell.findtext(f'{{{NS}}}is/{{{NS}}}t') or cell.findtext(f'{{{NS}}}v') or ''
             for cell in row] for row in root.findall(f'.//{{{NS}}}row')]
    headers, *data = rows
    return [dict(zip(headers, values)) for values in data]


def welded_spool():
    return idf(length=1000, extra=(
        geometry(120, (1000, 0, 0), (1000, 0, 0)),
        geometry(100, (1000, 0, 0), (2200, 0, 0), material=1), text(-39, 'LSTU_1/2'),
        geometry(120, (2200, 0, 0), (2200, 0, 0)),
        geometry(100, (2200, 0, 0), (3600, 0, 0), material=1), text(-39, 'LSTU_1/3'),
        geometry(120, (3600, 0, 0), (3600, 0, 0))))


class FabricationDetailTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.client = TestClient(create_app(Path(directory.name), start_worker=False))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.service = self.client.app.state.jobs

    def classified(self, data, field_positions):
        created = self.service.create('restore', [('TEST.idf', data)])
        job = self.service.store.get(created['id'])
        for number, row in enumerate(job['welds'], 1):
            classification = 'field' if row['xyz_mm'][0] in field_positions else 'shop'
            row.update(classification=classification, number=str(number))
        self.service.store.save(job)
        return job

    def scope_action(self, job):
        scope = {'project_id': 'default', 'kind': 'pipelines', 'job_ids': [job['id']]}
        response = self.client.post('/api/workspace/operations', json={'scope': scope, 'action': 'fabrication'})
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()

    def test_field_shop_shop_field_is_one_spool_and_three_cut_pieces(self):
        data = welded_spool()
        job = self.classified(data, {0, 3600})
        model = self.service.load_model(job)
        detail, = partition_details(model, job, {})
        self.assertEqual(detail.number, 'A')
        self.assertEqual([weld.row['classification'] for weld in detail.welds], ['field', 'shop', 'shop', 'field'])
        self.assertEqual([cut.length for cut in detail.cuts], [1000, 1200, 1400])
        self.assertAlmostEqual(sum(row['数量'] for row in detail.materials), 3.6)
        transfer, selected, welds = detail_transfer(data, model, detail, {})
        self.assertEqual(selected.name, 'TEST-A')
        self.assertEqual(len(welds), 4)
        self.assertEqual(sum(part.kind == 'pipe' for part in selected.components), 3)
        self.assertIn(b'   -6 TEST-A', transfer)

    def test_field_only_group_has_no_fabrication_drawing(self):
        job = self.classified(welded_spool(), {0, 1000, 2200, 3600})
        self.assertEqual(list(partition_details(self.service.load_model(job), job, {})), [])

    def test_flow_arrow_is_carried_only_with_its_pipe_span(self):
        flow = '\n'.join(geometry(149, (station, 0, 0), skey='FLOW') for station in (500, 1800))
        data = welded_spool().replace(b'  300 ', flow.encode('ascii') + b'\n  300 ', 1)
        job = self.classified(data, {0, 1000, 3600})
        model = self.service.load_model(job)
        detail, = partition_details(model, job, {})
        _, selected, _ = detail_transfer(data, model, detail, {})
        self.assertEqual([record.start for record in selected.records if record.skey == 'FLOW'],
                         [(1800, 0, 0)])

    def test_tapping_point_is_owned_by_one_tube_without_bridging_field_weld(self):
        def point(x):
            return (x, 0, 0)

        data = idf(length=500, extra=(
            geometry(120, point(500), point(500)),
            geometry(100, point(500), point(1000), material=1), text(-39, 'LSTU_1/2'),
            geometry(120, point(1000), point(1000)),
            geometry(45, point(1000), point(1000), material=1), text(-39, '1/3'),
            geometry(46, point(1000), point(1000), skey='TESI'),
            geometry(47, point(1000), point(1000), skey='TESI'),
            geometry(100, point(1000), point(1500), material=1), text(-39, 'LSTU_1/3'),
            geometry(120, point(1500), point(1500)),
            geometry(100, point(1500), point(2000), material=1), text(-39, 'LSTU_1/4'),
            geometry(120, point(2000), point(2000))))
        job = self.classified(data, {0, 1000, 2000})
        model = self.service.load_model(job)
        details = list(partition_details(model, job, {}))
        self.assertEqual([detail.number for detail in details], ['A', 'B'])
        self.assertEqual([sum(item.part.tapping_point for item in detail.items) for detail in details], [0, 1])
        self.assertEqual([len(detail.materials) for detail in details], [2, 2])

    def test_drawing_and_index_use_the_original_weld_numbers(self):
        data = welded_spool()
        job = self.classified(data, {0, 3600})
        values = ('W-001F', 'S09-A', '', '042')
        for row, number in zip(job['welds'], values, strict=True):
            row['number'] = number
        self.service.store.save(job)
        model = self.service.load_model(job)
        detail, = partition_details(model, job, {})
        _, _, rows = detail_transfer(data, model, detail, {})
        self.assertEqual([row['number'] for row in rows], list(values))
        with patch.object(self.service.settings, 'password', return_value='test'), \
             patch('app.services.fabrication_delivery.draw_detail', return_value=(b'%PDF-1.4', [], 1)):
            operation = self.scope_action(job)
            workspace = self.client.app.state.workspace
            workspace.execute(operation['id'], 'fabrication')
            path = workspace.artifact(operation['id'], 'fabrication.zip')
            with ZipFile(path) as archive:
                index, = worksheet(archive.read('管段索引.xlsx'))
        self.assertEqual(index['现场焊口'], 'W-001F / 042')
        self.assertEqual(index['预制焊口'], 'S09-A')
        self.assertEqual([row['number'] for row in self.service.store.get(job['id'])['welds']], list(values))

    def test_spool_transfer_suppresses_engine_weld_number_generation(self):
        data = welded_spool()
        lines = data.splitlines()
        header = parse_idf(data).options
        header[52] = 182001
        lines[3] = ''.join(f'{value:8d}' for value in header[42:56]).encode('ascii')
        original = b'\n'.join(lines) + b'\n'
        with TemporaryDirectory() as directory:
            directory = Path(directory)
            ordinary = prepare_transfer(original, Path('C:/PDMS'), directory, preserve_native=True)
            self.assertEqual(parse_idf(ordinary.read_bytes()).options[52], 182001)
            spool = prepare_transfer(original, Path('C:/PDMS'), directory, preserve_native=True,
                                     suppress_weld_numbers=True)
            expected = header.copy()
            expected[52], expected[70], expected[73] = 0, 17, 1
            self.assertEqual(parse_idf(spool.read_bytes()).options, expected)

    def test_zero_thickness_gasket_separates_flange_assemblies(self):
        data = idf(length=1000, extra=(
            geometry(120, (1000, 0, 0), (1000, 0, 0)),
            geometry(105, (1000, 0, 0), (1050, 0, 0), material=1, skey='FLWN'),
            geometry(110, (1050, 0, 0), (1050, 0, 0), material=1, skey='GASK'),
            geometry(115, (1050, 0, 0), (1050, 0, 0), material=1),
            geometry(105, (1050, 0, 0), (1100, 0, 0), material=1, skey='FLWN'),
            geometry(120, (1100, 0, 0), (1100, 0, 0)),
            geometry(100, (1100, 0, 0), (2100, 0, 0), material=1),
            geometry(120, (2100, 0, 0), (2100, 0, 0))))
        job = self.classified(data, {0, 2100})
        model = self.service.load_model(job)
        details = list(partition_details(model, job, {}))
        self.assertEqual([detail.number for detail in details], ['A', 'B'])
        self.assertEqual([[cut.length for cut in detail.cuts] for detail in details], [[1000], [1000]])
        for detail in details:
            _, selected, _ = detail_transfer(data, model, detail, {})
            self.assertEqual(sorted(part.kind for part in selected.components if part.kind != 'weld'),
                             ['flange', 'pipe'])

    def test_isolated_branched_elbow_gets_an_inlet_weld_context(self):
        data = branched_elbow_source().replace(b'  300', b'  -31 EQUIP/N1\n  300', 1)
        job = self.classified(data, {0, 4500, 4600})
        model = self.service.load_model(job)
        for row in job['welds']:
            if tuple(row['xyz_mm']) == (4600, 100, 0):
                row['classification'] = 'shop'
        detail, = partition_details(model, job, {})
        _, selected, _ = detail_transfer(data, model, detail, {})
        opening = selected.components[0]
        self.assertEqual((opening.kind, opening.ports[0]), ('weld', (4500, 0, 0)))
        self.assertFalse(any(record.code == -31 for record in selected.records))

    def test_alphabetic_numbers_continue_past_z_without_reusing_numbers(self):
        self.assertEqual([alphabetic_number(value) for value in (1, 26, 27, 52, 53, 54)],
                         ['A', 'Z', 'AA', 'AZ', 'BA', 'BB'])

    def test_stock_welds_are_retained_as_idf_records_in_the_same_spool(self):
        data = idf(length=25000)
        job = self.classified(data, {0, 25000})
        segment_job(self.service, job, self.service.materials.resolver())
        for row in job['welds']:
            if row['source'] == 'split':
                row.update(classification='shop', number=f"S{round(row['xyz_mm'][0])}")
            else:
                row.update(classification='field')
        model = self.service.load_model(job)
        detail, = partition_details(model, job, {})
        self.assertEqual([cut.length for cut in detail.cuts], [12000, 12000, 1000])
        self.assertTrue(all('分段焊口' in cut.cells['备注'] for cut in detail.cuts))
        working, native, _, audit = embed_pipe_cuts(data, model, job['welds'])
        _, selected, welds = detail_transfer(working, native, detail, audit['_component_origins'])
        points = {round(part.ports[0][0]) for part in selected.components if part.kind == 'weld'}
        self.assertTrue({12000, 24000} <= points)
        self.assertEqual(sum(row['classification'] == 'shop' for row in welds), 2)

    def test_queue_uses_sync_template_and_keeps_group_numbers_and_source(self):
        data = welded_spool()
        job = self.classified(data, {0, 3600})
        options = b'ISOTYPE STANDARD\r\n'
        digest = sha256(options).hexdigest()
        snapshot = source_options_path(self.service.store, job['project_id'], digest)
        snapshot.parent.mkdir(parents=True)
        snapshot.write_bytes(options)
        job.update(source_origin={'kind': 'pdms', 'format': 'idf', 'project': 'SAM', 'mdb': '/SAMPLE',
                                  'user': 'TEST', 'options_sha256': digest})
        self.service.store.save(job)
        workspace = self.client.app.state.workspace
        with patch.object(self.service.settings, 'password', return_value='test'), \
             patch('app.services.fabrication_delivery.draw_detail', return_value=(b'%PDF-1.4', [], 1)) as render:
            for _ in range(2):
                operation = self.scope_action(job)
                self.assertTrue(operation['can_stop'])
                workspace.execute(operation['id'], 'fabrication')
                result = workspace.get(operation['id'])
                self.assertEqual(result['status'], 'completed', result['error'])
                package = self.client.get(f"/api/workspace/operations/{operation['id']}/files/fabrication.zip")
                self.assertEqual(package.status_code, 200, package.text)
                with ZipFile(BytesIO(package.content)) as archive:
                    self.assertEqual(archive.read('TEST/A.pdf'), b'%PDF-1.4')
                    index, = worksheet(archive.read('管段索引.xlsx'))
                    self.assertEqual(index['管段号'], 'A')
                    self.assertEqual(index['页数'], '1')
                    self.assertNotIn('TEST/材料表.xlsx', archive.namelist())
                    rows = list(csv.DictReader(StringIO(archive.read('TEST/材料表.csv').decode('utf-8-sig'))))
                    self.assertAlmostEqual(sum(float(row['数量']) for row in rows), 3.6)
                latest = self.service.store.get(job['id'])
                self.assertEqual(latest['status'], job['status'])
                self.assertEqual(latest['revision'], job['revision'])
                self.assertEqual(list(latest['fabrication_numbers'].values()), [1])
        self.assertEqual(render.call_args.args[1][2]['source_options'], options)
        self.assertEqual((self.service.store.directory(job['id'])/'source.idf').read_bytes(), data)

    def test_cut_mismatch_does_not_publish_a_spool(self):
        job = self.classified(welded_spool(), {0, 3600})
        model = self.service.load_model(job)
        detail, = partition_details(model, job, {})
        with patch('app.services.fabrication_delivery.verified_native_cut_table', return_value=[]):
            with self.assertRaisesRegex(InputError, '切管表与管段'):
                published_cuts(model, job['welds'], [], detail)

    def test_stop_queued_drawing_releases_original_pipeline(self):
        job = self.classified(welded_spool(), {0, 3600})
        operation = self.scope_action(job)
        response = self.client.post(f"/api/workspace/operations/{operation['id']}/stop")
        self.assertEqual(response.json()['status'], 'stopped')
        current = self.service.store.get(job['id'])
        self.assertEqual(current['status'], job['status'])
        self.assertFalse(current['scope_busy'])
