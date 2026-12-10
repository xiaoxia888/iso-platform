from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.domain.models import ConflictError, InputError
from app.engines.pdms import prepare_transfer
from app.main import create_app
from app.parsers.idf import parse_idf
from app.services.jobs import Jobs
from tests.fixtures import bundle, idf, text
from tests.test_e3d import e3d_source
from tests.test_native_bundle import native_files


class TemplateTests(TestCase):
    def test_normal_draw_replaces_an_old_narrow_base_before_using_saved_positions(self):
        code = '012345678901234567'
        source = idf().replace(text(-20, 'P-CS').encode(), text(-20, code).encode())
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            service = Jobs(root, start_worker=False)
            self.addCleanup(service.close)
            created = service.create('restore', [('TEST.idf', source)])
            job_id = created['id']

            def old_engine(data, pipeline, settings, password, directory, **options):
                directory.mkdir(parents=True)
                native_files(directory)
                header = parse_idf(data).options
                header[27] = 8
                return [], {'effective_options': header}

            def updated_engine(data, pipeline, settings, password, directory, **options):
                directory.mkdir(parents=True)
                native_files(directory)
                audit = {}
                prepare_transfer(data, Path('C:/PDMS'), directory, audit, **options)
                return [], audit

            with (patch.object(service.settings, 'password', return_value='test'),
                  patch('app.services.job_execution.engine_workspace_root', return_value=root/'engine')):
                with patch('app.services.jobs.restore_idf', side_effect=old_engine):
                    service.execute(job_id, 'restore')
                base = service.store.get(job_id)
                self.assertTrue(service.needs_native(base))
                weld, = base['welds']
                service.edit_weld(job_id, weld['weld_id'], {'number': '26', 'location': {
                    'page': 1, 'x_mm': 70, 'y_mm': 80}}, base['revision'])
                with patch('app.services.jobs.restore_idf', side_effect=updated_engine) as engine:
                    service.execute(job_id, 'draw')
                    service.execute(job_id, 'draw')
                self.assertEqual(engine.call_count, 1)
            drawn = service.store.get(job_id)
            self.assertEqual(drawn['engine_audit']['material_code_column_width'], 18)
            self.assertEqual(drawn['result']['annotated'], 1, drawn['error'])
            row, = drawn['welds']
            self.assertEqual(row['number'], '26')
            self.assertEqual(row['location_status'], 'located')
            self.assertTrue(any('旧图人工落点' in event['message'] for event in drawn['events']))

    def test_fixed_templates_preserve_transfer_options_and_enable_a_native_frame(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for size, code in [('standard-a2', 2), ('standard-a3', 3)]:
                for bore_unit in (0, 2):
                    with self.subTest(template=size, bore_unit=bore_unit):
                        rows = e3d_source().splitlines()
                        options = parse_idf(b'\n'.join(rows)).options
                        options[40] = bore_unit
                        options[71] = 2
                        rows[:10] = [''.join(f'{value:8d}' for value in options[i:i+14]).encode() for i in range(0, 140, 14)]
                        source = b'\n'.join(rows)
                        before = parse_idf(source)
                        audit = {}
                        working = prepare_transfer(source, Path('C:/PDMS'), root, audit, template_id=size).read_bytes()
                        after = parse_idf(working)
                        signature = lambda model: [(r.code, r.start, r.end, r.bore, r.material, r.skey) for r in model.records if r.code >= 0 and r.code not in {3, 149}]
                        self.assertEqual(signature(before), signature(after))
                        self.assertEqual(before.bore_unit, after.bore_unit)
                        self.assertEqual((after.options[13], after.options[17]), (code, 0))
                        self.assertEqual((after.options[70], after.options[73], after.options[78]), (17, 1, 1))
                        self.assertEqual(after.options[71], before.options[71])
                        self.assertFalse(any(r.code == 3 for r in after.records))
                        self.assertEqual(audit['effective_options'], after.options)
                        if size == 'standard-a3':
                            self.assertEqual(next(r.text for r in after.records if r.code == -410), '')
                            self.assertEqual(working.splitlines()[10][:5].strip(), b'-5')

    def test_template_switch_invalidates_old_sheets_and_manual_locations_but_keeps_classification(self):
        with tempfile.TemporaryDirectory() as temporary:
            service = Jobs(Path(temporary), start_worker=False)
            self.addCleanup(service.close)
            job = service.create('paired', bundle())
            service.store.mutate(job['id'], lambda row: row.update(mode='restore'))
            job = service.edit_weld(job['id'], job['welds'][0]['weld_id'],
                                    {'classification': 'field', 'location': {'page': 1, 'x_mm': 20, 'y_mm': 30}}, job['revision'])
            service.execute(job['id'], 'render')
            source = (service.store.directory(job['id'])/'source.idf').read_bytes()
            changed = service.template(job['id'], 'standard-a2', job['revision'])
            self.assertEqual(changed['status'], 'needs_engine')
            self.assertEqual(changed['pages'], [])
            self.assertEqual(changed['artifacts'], [])
            self.assertIsNone(changed['welds'][0]['location'])
            self.assertEqual(changed['welds'][0]['classification'], 'field')
            self.assertEqual((service.store.directory(job['id'])/'source.idf').read_bytes(), source)
            with self.assertRaises(InputError):
                service.artifact(job['id'], 'drawing.pdf')
            with self.assertRaises(ConflictError):
                service.template(job['id'], 'standard-a3', job['revision'])
            same = service.template(job['id'], 'standard-a2', changed['revision'])
            self.assertEqual(same['revision'], changed['revision'])

    def test_template_api_rejects_unknown_paired_and_busy_changes(self):
        with tempfile.TemporaryDirectory() as temporary, TestClient(create_app(temporary, start_worker=False)) as client:
            job = client.post('/api/jobs/example').json()
            endpoint = f'/api/jobs/{job["id"]}/template'
            for template in ('missing', 'standard-a2'):
                self.assertEqual(client.put(endpoint, json={'revision': job['revision'], 'template_id': template}).status_code, 400)
            job = client.post('/api/jobs', data={'mode': 'restore'}, files={'files': ('test.idf', idf())}).json()
            endpoint = f'/api/jobs/{job["id"]}/template'
            self.assertEqual(len(job['drawing_templates']), 3)
            changed = client.put(endpoint, json={'revision': job['revision'], 'template_id': 'standard-a3'})
            self.assertEqual(changed.status_code, 200, changed.text)
            job = changed.json()
            client.app.state.jobs.store.mutate(job['id'], lambda row: row.update(status='restoring'))
            self.assertEqual(client.put(endpoint, json={'revision': job['revision'], 'template_id': 'source'}).status_code, 409)
