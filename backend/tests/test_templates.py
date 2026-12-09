from pathlib import Path
import tempfile
from unittest import TestCase

from fastapi.testclient import TestClient

from app.domain.models import ConflictError, InputError
from app.engines.pdms import prepare_transfer
from app.main import create_app
from app.parsers.idf import parse_idf
from app.services.jobs import Jobs
from tests.fixtures import bundle, idf
from tests.test_e3d import e3d_source


class TemplateTests(TestCase):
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
