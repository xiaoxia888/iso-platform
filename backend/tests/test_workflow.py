from tests.fixtures import numbered_job
from collections import Counter
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from fastapi.testclient import TestClient
import pymupdf

from app.domain.models import ConflictError, InputError
from app.domain.rules import WeldRules
from app.engines.pdms import prepare_transfer, replace_text_record, transfer_failure_message
from app.main import create_app
from app.parsers.idf import parse_idf
from app.parsers.plt import parse_plt
from app.rendering.native_pdf import PT, attach_pdf
from app.rendering.plt_pdf import draw_plt_base
from app.services.jobs import Jobs
from tests.fixtures import bundle, idf


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.service = Jobs(self.root, start_worker=False)
        self.addCleanup(self.service.close)

    def test_pdf_and_table_use_the_same_revision_and_the_proven_sheet(self):
        job = numbered_job(self.service,'paired', bundle())
        self.service.execute(job['id'], 'render')
        saved = self.service.store.get(job['id'])
        self.assertEqual(saved['result']['annotated'], 1)
        with pymupdf.open(self.service.artifact(job['id'], 'drawing.pdf')) as pdf:
            self.assertEqual(pdf[0].get_text().strip(), '1')
            self.assertEqual(pdf[1].get_text().strip(), '')
            self.assertTrue(pdf[1].get_drawings())
        snapshot = json.loads(self.service.artifact(job['id'], 'snapshot.json').read_text(encoding='utf-8'))
        self.assertEqual(snapshot['revision'], job['revision'])
        self.assertEqual(snapshot['inputs'][0]['sha256'], job['inputs'][0]['sha256'])
        with zipfile.ZipFile(self.service.artifact(job['id'], 'delivery.zip')) as archive:
            self.assertEqual(set(archive.namelist()), {'TEST/TEST.idf', 'TEST/TEST.pdf'} | {
                f'TEST/TEST_Sht_{page}.{extension}' for page in (1, 2) for extension in ('plt', 'hit')
            })
            self.assertEqual(archive.read('TEST/TEST.idf'), idf())
            with pymupdf.open(stream=archive.read('TEST/TEST.pdf'), filetype='pdf') as pdf:
                self.assertEqual([page.get_text().strip() for page in pdf], ['1', ''])

    def test_cross_sheet_ambiguity_does_not_create_a_guessed_label(self):
        job = numbered_job(self.service,'paired', bundle(duplicate=True))
        self.assertEqual(job['welds'][0]['location_status'], 'ambiguous')
        self.service.execute(job['id'], 'render')
        saved = self.service.store.get(job['id'])
        self.assertEqual(saved['status'],'failed')
        self.assertIsNone(saved['result'])
        self.assertIn('未定位',saved['error'])
        self.assertFalse(saved['artifacts'])

    def test_long_ascii_and_chinese_number_labels_are_not_lost_in_pdf(self):
        for prefix in ('BW', '焊口'):
            with self.subTest(prefix=prefix):
                job = numbered_job(self.service,'paired', bundle(), WeldRules(prefixes={'bw': prefix}))
                job = self.service.edit_weld(job['id'], job['welds'][0]['weld_id'], {'classification': 'field'}, job['revision'])
                self.service.execute(job['id'], 'render')
                saved = self.service.store.get(job['id'])
                self.assertNotEqual(saved['status'], 'failed', saved['error'])
                with pymupdf.open(self.service.artifact(job['id'], 'drawing.pdf')) as pdf:
                    self.assertEqual(pdf[0].get_text().strip(), prefix+'1F')

    def test_manual_location_resolves_ambiguity_and_invalidates_previous_artifact(self):
        job = numbered_job(self.service,'paired', bundle(duplicate=True))
        self.service.execute(job['id'], 'render')
        updated = self.service.edit_weld(job['id'], job['welds'][0]['weld_id'],
                                         {'location': {'page': 2, 'x_mm': 25, 'y_mm': 35}}, job['revision'])
        with self.assertRaises(InputError):
            self.service.artifact(job['id'], 'drawing.pdf')
        self.service.execute(job['id'], 'render')
        with pymupdf.open(self.service.artifact(job['id'], 'drawing.pdf')) as pdf:
            self.assertEqual(pdf[0].get_text().strip(), '')
            self.assertEqual(pdf[1].get_text().strip(), '1')
        self.assertEqual(updated['revision'], job['revision']+1)

    def test_stale_edit_is_rejected_and_manual_classification_survives_rules(self):
        job = numbered_job(self.service,'paired', bundle())
        changed = self.service.edit_weld(job['id'], job['welds'][0]['weld_id'], {'classification': 'field'}, job['revision'])
        with self.assertRaises(ConflictError):
            self.service.rules(job['id'], WeldRules(), job['revision'])
        changed = self.service.rules(job['id'], WeldRules(prefixes={'bw': 'B'}), changed['revision'])
        changed = self.service.number_welds_batch([job['id']])[0]
        self.assertEqual(changed['welds'][0]['number'], 'B1F')

    def test_restore_path_requires_no_legacy_modules_and_is_not_drawable_before_engine(self):
        job = numbered_job(self.service,'restore', [('only.idf', idf())])
        self.assertEqual(job['status'], 'needs_engine')
        with self.assertRaises(InputError):
            self.service.submit(job['id'], 'render', job['revision'])

    def test_missing_partner_wrong_extension_and_traversal_rejected(self):
        for files in (bundle()[:-1], [('x.pcf', b'PCF')], [('../bad.idf', idf())]):
            with self.subTest(names=[name for name, _ in files]), self.assertRaises(InputError):
                numbered_job(self.service,'paired', files)

    def test_engine_wrapper_preserves_all_geometry_and_fixed_switches(self):
        original = idf(adjacent=True)
        path = prepare_transfer(original, Path('C:/PDMS'), self.root)
        before, after = parse_idf(original), parse_idf(path.read_bytes())
        expected_options=before.options.copy()
        expected_options[70],expected_options[73]=17,1
        self.assertEqual(expected_options, after.options)
        self.assertEqual([(record.code, record.start, record.end) for record in before.records if record.code >= 0],
                         [(record.code, record.start, record.end) for record in after.records if record.code >= 0])

    def test_e3d_reader_incompatibility_is_explained_only_when_the_engine_reports_it(self):
        lines = idf().splitlines()
        replace_text_record(lines, -5, 'AVEVA E3D Design IsodraftMk3.1.8.1')
        source = b'\n'.join(lines)
        diagnostic = '(33:485) Error reading ASCII IDF format'
        self.assertIn('E3D', transfer_failure_message(source, diagnostic))
        self.assertIn('PLT', transfer_failure_message(source, diagnostic))
        self.assertNotIn('E3D', transfer_failure_message(source, 'login failed'))
        self.assertNotIn('E3D', transfer_failure_message(idf(), diagnostic))

    def test_restart_marks_active_job_interrupted(self):
        job = numbered_job(self.service,'paired', bundle())
        self.service.store.mutate(job['id'], lambda row: row.update(status='rendering'))
        restarted = Jobs(self.root, start_worker=False)
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.store.get(job['id'])['status'], 'interrupted')

    def test_restore_refreshes_stored_welds_before_native_point_generation(self):
        job = numbered_job(self.service,'restore', [('TEST.idf', idf())])
        self.service.store.mutate(job['id'], lambda row: row.update(welds=[]))
        captured = []

        def engine(data, pipeline, settings, password, directory, *, welds, template_id):
            captured.extend(welds)
            directory.mkdir(parents=True)
            for name, data in bundle():
                if not name.endswith('.idf'):
                    (directory/name).write_bytes(data)
            return [], {}

        with patch('app.services.jobs.restore_idf', side_effect=engine), \
                patch.object(self.service.settings, 'password', return_value='test-secret'), \
                patch.dict('os.environ', {'PDMS_ISO_ENGINE_ROOT': str(self.root/'engine')}):
            self.service.execute(job['id'], 'restore')
        self.assertEqual(len(captured), 1)
        self.assertEqual(self.service.store.get(job['id'])['status'], 'ready')

    def test_external_classification_mapping_is_atomic_and_survives_renumbering(self):
        job = numbered_job(self.service,'paired', bundle())
        weld_id = job['welds'][0]['weld_id']
        with self.assertRaises(InputError):
            self.service.classifications(job['id'], {'missing': 'shop'}, job['revision'])
        changed = self.service.classifications(job['id'], {weld_id: 'shop'}, job['revision'], 'future-algorithm-v1')
        changed = self.service.rules(job['id'], WeldRules(prefixes={'bw': 'B'}), changed['revision'])
        changed = self.service.number_welds_batch([job['id']])[0]
        self.assertEqual(changed['welds'][0]['number'], 'B1S')

    def test_native_drawing_with_unicode_user_temp_and_workspace(self):
        user_temp = self.root / '中文用户名' / 'Temp'
        shared_data = self.root / 'ProgramData'
        user_temp.mkdir(parents=True)
        shared_data.mkdir()
        service = Jobs(self.root / '出图工作区', start_worker=False)
        self.addCleanup(service.close)
        job = numbered_job(service, 'restore', [('TEST.idf', idf())])

        def engine(data, pipeline, settings, password, directory, *, welds, template_id):
            self.assertTrue(directory.is_relative_to(shared_data), directory)
            directory.mkdir(parents=True)
            prepare_transfer(data, Path('C:/PDMS'), directory)
            for name, content in bundle():
                if not name.endswith('.idf'):
                    (directory / name).write_bytes(content)
            return [], {}

        with (patch.dict('os.environ', {'PDMS_ISO_ENGINE_ROOT': '', 'PROGRAMDATA': str(shared_data)}),
              patch('tempfile.tempdir', str(user_temp)),
              patch('app.services.jobs.restore_idf', side_effect=engine),
              patch.object(service.settings, 'password', return_value='test-secret')):
            service.execute(job['id'], 'restore')
        saved = service.store.get(job['id'])
        self.assertEqual(saved['status'], 'ready', saved['error'])
        self.assertTrue(Path(saved['bundle_dir']).is_relative_to(service.store.root))


class APITests(unittest.TestCase):
    def test_native_multipage_pdf_registers_and_previews_only_the_requested_sheet(self):
        with tempfile.TemporaryDirectory() as temporary, TestClient(create_app(temporary, start_worker=False)) as client:
            words = (11, 4202, 5942, 3, 100, 300, 4, 900, 300, 4, 900, 800, 4, 100, 800, 4, 100, 300, 1)
            plot = b'PDMS TEST PLOT  ' + struct.pack(f'>{len(words)}H', *words)
            with pymupdf.open() as source:
                for number in (1, 2):
                    sheet = parse_plt(plot)
                    page = source.new_page(width=sheet.width_mm*PT, height=sheet.height_mm*PT)
                    draw_plt_base(page, sheet)
                    page.insert_text((100, 100), f'Native page {number}')
                merged = source.tobytes()
            files = [('drawing.idf', idf()), ('drawing001.pdf', merged),
                     ('drawing001.plt', plot), ('drawing001.hit', b"20 30 =1/1 'WELD'\n"),
                     ('drawing002.plt', plot), ('drawing002.hit', b'')]
            response = client.post('/api/tasks', data={'mode': 'paired'}, files=[('files', file) for file in files])
            self.assertEqual(response.status_code, 201, response.text)
            key = response.json()['pipelines'][0]['id']
            service = client.app.state.jobs
            saved = service.store.get(key)
            self.assertEqual(saved['summary']['pages'], 2)
            self.assertEqual((Path(saved['bundle_dir'])/'drawing001.pdf').read_bytes(), merged)

            url = f'/api/jobs/{key}/preview/2/image'
            with patch('app.services.bundles.attach_pdf', wraps=attach_pdf) as alignment:
                first = client.get(url)
                self.assertEqual(first.status_code, 200)
                self.assertEqual(first.headers['content-type'], 'image/png')
                self.assertEqual(client.get(url).content, first.content)
                alignment.assert_called_once()
                self.assertEqual(alignment.call_args.args[2], 1)

            service.number_welds_batch([key])
            service.execute(key, 'draw')
            result = client.get(f'/api/jobs/{key}/files/drawing.pdf')
            self.assertEqual(result.status_code, 200)
            self.assertIn('TEST.pdf', result.headers['content-disposition'])
            with pymupdf.open(stream=result.content, filetype='pdf') as exported:
                self.assertIn('Native page 1', exported[0].get_text())
                self.assertIn('Native page 2', exported[1].get_text())
            enlarged = client.get(url, params={'annotated': True, 'detail': True})
            self.assertEqual(enlarged.headers['content-type'], 'image/png')
            self.assertGreater(pymupdf.Pixmap(enlarged.content).width, pymupdf.Pixmap(first.content).width)
            with zipfile.ZipFile(service.artifact(key, 'delivery.zip')) as archive:
                self.assertEqual(archive.read('TEST/TEST_Sht_2.plt'), plot)
                self.assertEqual(archive.read('TEST/TEST_Sht_1.hit'), files[3][1])
                self.assertEqual(archive.read('TEST/TEST.pdf'), result.content)

    def test_download_full_pipeline_pdf_and_repackage_saved_drawings(self):
        with tempfile.TemporaryDirectory() as temporary, TestClient(create_app(temporary, start_worker=False)) as client:
            service = client.app.state.jobs
            files = [(name.replace('_Sht_', '_'), data) for name, data in bundle()]
            job = numbered_job(service, 'paired', files)
            key = job['id']
            service.execute(key, 'draw')
            current = service.store.get(key)
            self.assertIsNotNone(current['result'], current['error'])
            path = Path(current['artifact_dir']) / 'delivery.zip'
            with zipfile.ZipFile(path, 'a') as archive:
                archive.writestr('legacy-process-file.svg', '<svg/>')
            current['result']['delivery_format'] = 3
            with zipfile.ZipFile(path.with_name('pipeline-delivery.zip'), 'w') as archive:
                archive.writestr('TEST/TEST_1.plt', b'legacy format')
            service.store.save(current)

            response = client.get(f'/api/jobs/{key}/files/drawing.pdf')
            self.assertEqual(response.status_code, 200)
            self.assertIn('TEST.pdf', response.headers['content-disposition'])
            self.assertEqual(client.get(f'/api/jobs/{key}/pages/2/pdf').status_code, 200)
            self.assertEqual(client.get(f'/api/jobs/{key}/pages/3/pdf').status_code, 400)
            package = client.get(f'/api/jobs/{key}/files/delivery.zip')
            self.assertEqual(package.status_code, 200)
            with zipfile.ZipFile(io.BytesIO(package.content)) as archive:
                self.assertNotIn('legacy-process-file.svg', archive.namelist())
                self.assertIn('TEST/TEST_Sht_1.plt', archive.namelist())
                self.assertEqual(archive.read('TEST/TEST.pdf'), response.content)
                with pymupdf.open(stream=response.content, filetype='pdf') as pdf:
                    self.assertEqual(len(pdf), 2)
                    self.assertEqual(pdf[1].get_text().strip(), '')
                    self.assertTrue(pdf[1].get_drawings())

    def test_static_javascript_uses_module_mime_even_on_windows(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            assets = root/'frontend'
            assets.mkdir()
            (assets/'index.html').write_text('<html>workbench</html>')
            (assets/'main.js').write_text('export const ready = true;')
            with TestClient(create_app(root/'data', start_worker=False, frontend_root=assets)) as client:
                response = client.get('/main.js')
                self.assertEqual(response.status_code, 200)
                self.assertIn('text/javascript', response.headers['content-type'])

    def test_bundled_example_is_independent_and_serves_two_native_sheets(self):
        with tempfile.TemporaryDirectory() as temporary, TestClient(create_app(temporary, start_worker=False)) as client:
            response = client.post('/api/jobs/example')
            self.assertEqual(response.status_code, 201, response.text)
            job = response.json()
            self.assertEqual((job['name'], job['summary']['pages'], job['summary']['welds']), ('100-B-2', 2, 14))

    def test_upload_edit_export_and_explicit_pcf_deferral(self):
        with tempfile.TemporaryDirectory() as temporary, TestClient(create_app(temporary, start_worker=False)) as client:
            files = [('files', (name, data, 'application/octet-stream')) for name, data in bundle()]
            response = client.post('/api/jobs', data={'mode': 'paired'}, files=files)
            self.assertEqual(response.status_code, 201, response.text)
            job = response.json()
            self.assertNotIn('bundle_dir', job)
            self.assertEqual(client.get('/api/jobs').status_code, 200)
            self.assertEqual(client.get(f'/api/jobs/{job["id"]}/preview/1').headers['content-type'], 'image/svg+xml')
            from app.domain.weld_table import FIELDS
            import csv, io
            exported = client.get(f'/api/jobs/{job["id"]}/welds.csv').content.decode('utf-8-sig')
            self.assertEqual(next(csv.reader(io.StringIO(exported))), [*FIELDS, '接口类型', '相邻管线号'])
            self.assertEqual(client.post('/api/jobs', data={'mode': 'restore'}, files={'files': ('test.pcf', b'PCF')}).status_code, 400)
            rejected = client.patch(f'/api/jobs/{job["id"]}/welds/{job["welds"][0]["weld_id"]}',
                                    json={'revision': 99, 'classification': 'shop'})
            self.assertEqual(rejected.status_code, 409)

    def test_cross_origin_write_and_path_escape_rejected(self):
        with tempfile.TemporaryDirectory() as temporary, TestClient(create_app(temporary, start_worker=False)) as client:
            self.assertEqual(client.post('/api/jobs/example', headers={'Origin': 'https://unrelated.example'}).status_code, 403)
            self.assertEqual(client.get('/api/jobs/not-a-valid-id').status_code, 400)
            self.assertNotIn('password_encrypted', client.get('/api/settings').text)


if __name__ == '__main__':
    unittest.main()
