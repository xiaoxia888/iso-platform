from tests.fixtures import numbered_job
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from app.domain.materials import MaterialInput
from app.domain.models import ConflictError, InputError
from app.domain.rules import WeldRules
from app.domain.weld_table import FIELDS, table_cells
from app.engines.catalogue import parse_catalogue
from app.main import create_app
from app.services.jobs import Jobs
from app.services.material_transfer import import_library
from app.services.projects import ProjectInput
from app.services.weld_imports import parse_csv
from tests.fixtures import bundle, geometry, idf, segment, text


def csv_bytes(rows, fields=FIELDS):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader(); writer.writerows(rows)
    return stream.getvalue().encode('utf-8-sig')


class ProjectMaterialTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.jobs = Jobs(Path(temporary.name), start_worker=False)
        self.addCleanup(self.jobs.close)
        self.materials = self.jobs.materials

    def test_terms_are_bounded_and_do_not_treat_dn_schedule_or_dimensions_as_grades(self):
        resolver = self.materials.resolver()
        self.assertEqual(resolver.resolve('FLANGE ASTM A 105 SCH20 DN20')['name'], 'A105')
        self.assertEqual(resolver.resolve('A105N')['name'], 'A105N')
        for description in ('A1050', 'DN20 SCH20 20MM GB/T20', 'UNKNOWN TUBE'):
            self.assertEqual(resolver.resolve(description)['status'], 'unknown', description)
        self.assertEqual(resolver.resolve('20 A105')['status'], 'ambiguous')
        self.assertEqual(resolver.resolve('PIPE SS SUS316L')['name'], '316L')

    def test_native_associations_survive_sync_but_changed_source_requires_review(self):
        material = next(row for row in self.materials.list() if row['name'] == '20')
        native = {'catalogue': '/CAT', 'name': '/SMTE/ONE', 'ref': '=1/2', 'xtext': 'FOO', 'codes': ['PIPE-001']}
        self.materials.merge_native([native], {})
        key = self.materials.native_list()['items'][0]['id']
        self.materials.bind([key], material['id'])
        self.materials.merge_native([native], {})
        self.assertEqual(self.materials.resolver().resolve('UNKNOWN', 'PIPE-001')['name'], '20')
        self.assertEqual(self.materials.resolver().resolve('UNKNOWN', '/PIPE-001')['name'], '20')
        self.materials.merge_native([dict(native, xtext='BAR')], {})
        self.assertEqual(self.materials.resolver().resolve('20', 'PIPE-001')['status'], 'review')
        self.materials.bind([key], material['id'])
        self.materials.save(MaterialInput.model_validate(dict({k: material[k] for k in MaterialInput.model_fields if k in material}, enabled=False)), material['id'])
        self.assertEqual(self.materials.resolver().resolve('20', 'PIPE-001')['status'], 'disabled')

    def test_reused_pdms_item_code_is_disambiguated_by_the_actual_material_description(self):
        grade=next(row for row in self.materials.list() if row['name']=='304')
        self.materials.save(MaterialInput(name='304',group='SS',aliases=['F304','ASTM A182 GR.F304'],revision=grade['revision']),grade['id'])
        self.materials.merge_native([
            {'catalogue':'/CAT','name':'/CPB','ref':'=1/2','xtext':'ASTM A182 GR.F304','codes':['PA100','PA80']},
            {'catalogue':'/CAT','name':'/ALB','ref':'=1/3','xtext':'API5L GR.B','codes':['PA100','PA80']},
        ],{})
        resolver=self.materials.resolver()
        for code in ['PA100','PA80']:
            result=resolver.resolve('PIPE SCH10S ANSI B36.10 ASTM A182 GR.F304',code)
            self.assertEqual((result['status'],result['name'],result['group']),('matched','304','SS'))
            self.assertEqual(result['source'],'material_code+description')
            self.assertEqual(resolver.resolve('PIPE API5L GR.B',code)['name'],'API5L Gr.B')
            self.assertEqual(resolver.resolve('PIPE UNKNOWN',code)['status'],'ambiguous')
            self.assertEqual(resolver.resolve('ASTM A182 GR.F304 API5L GR.B',code)['status'],'ambiguous')
        # An explicit native reference remains authoritative over a shared code.
        self.assertEqual(resolver.resolve('F304','PA100','=1/3')['name'],'API5L Gr.B')

    def test_unknown_material_only_blocks_explicit_segmentation_and_retry_uses_current_library(self):
        source = idf(length=7000).replace(b'PIPE CS BW', b'PIPE SPECIAL-X BW')
        job = numbered_job(self.jobs,'restore', [('TEST.idf', source)])
        self.assertFalse(job['material_issues'])
        self.jobs.require_materials(self.jobs.store.get(job['id']))
        job=segment(self.jobs,job['id'])
        self.assertEqual(job['segmentation']['issues'][0]['status'],'unknown')
        item = self.materials.save(MaterialInput(name='SPECIAL-X'))
        job=segment(self.jobs,job['id'])
        self.assertEqual(job['segmentation']['issues'][0]['status'],'unclassified')
        self.materials.save(MaterialInput(name='SPECIAL-X', group='SS', revision=item['revision']), item['id'])
        job=segment(self.jobs,job['id'])
        self.assertFalse(job['segmentation']['issues'])
        self.assertEqual(len(job['segmentation']['cuts']), 1)

    def test_segmentation_skips_fixed_pipes_and_stock_that_cannot_need_a_cut(self):
        long_tube = geometry(100, b=(15000,0,0), material=1)
        fixed_pipe = geometry(101, b=(15000,0,0), material=1, skey='FPPL')
        cases = {
            'short pipe': idf(length=60),
            'short remainder': idf(length=6100),
            'fixed length pipe above stock length': idf(length=15000).replace(long_tube.encode(), fixed_pipe.encode()),
        }
        for name, source in cases.items():
            with self.subTest(name=name):
                source = source.replace(b'PIPE CS BW', b'PIPE SPECIAL-X BW')
                job = self.jobs.create('restore', [('TEST.idf', source)])
                job = segment(self.jobs, job['id'])
                self.assertEqual(job['segmentation']['status'], 'completed')
                self.assertEqual(job['segmentation']['issues'], [])
                self.assertEqual(job['segmentation']['cuts'], [])

    def test_material_check_uses_the_combined_length_of_stock_continuations(self):
        source = idf([geometry(100, (3100,0,0), (6200,0,0), material=1), text(-39, 'LSTU_1/1')],
                     length=3100).replace(b'PIPE CS BW', b'PIPE SPECIAL-X BW')
        job = self.jobs.create('restore', [('TEST.idf', source)])
        job = segment(self.jobs, job['id'])
        self.assertEqual(job['segmentation']['status'], 'failed')
        self.assertEqual([issue['status'] for issue in job['segmentation']['issues']], ['unknown', 'unknown'])

    def test_project_snapshot_changes_only_when_explicitly_applied(self):
        project = self.jobs.projects.save(ProjectInput(name='Project A', drawing_template='standard-a2'))
        job = numbered_job(self.jobs,'restore', [('TEST.idf', idf())], project_id=project['id'])
        changed = self.jobs.projects.save(ProjectInput(name='Project A', drawing_template='standard-a3',
            rules=WeldRules(cs_length_m=2), revision=project['revision']), project['id'])
        saved = self.jobs.store.get(job['id'])
        self.assertEqual(saved['drawing_template'], 'standard-a2')
        self.assertEqual(saved['rules']['cs_length_m'], 12)
        job = self.jobs.apply_project(job['id'], project['id'], job['revision'])
        self.assertEqual(job['project_revision'], changed['revision'])
        self.assertEqual(job['drawing_template'], 'standard-a3')
        self.assertEqual(len(job['welds']),1)
        segmented=segment(self.jobs,job['id'])
        self.assertGreater(len(segmented['welds']),1)

    def test_legacy_migration_keeps_revision_artifacts_classification_and_manual_location(self):
        job = numbered_job(self.jobs,'paired', bundle())
        job = self.jobs.edit_weld(job['id'], job['welds'][0]['weld_id'],
            {'classification':'field', 'location':{'page':1, 'x_mm':20, 'y_mm':30}}, job['revision'])
        self.jobs.execute(job['id'], 'render')
        saved = self.jobs.store.get(job['id'])
        for key in ('project_id','project_name','project_revision'):
            saved.pop(key)
        self.jobs.store.save(saved)
        self.jobs.store.put_entity('meta','project-migration-v1',{'done':False})
        self.jobs.projects.migrate()
        migrated = self.jobs.store.get(job['id'])
        for key in ('revision','artifact_dir','artifacts','welds','result','status'):
            self.assertEqual(saved[key], migrated[key], key)
        self.assertTrue(migrated['project_id'])

    def test_import_is_authoritative_preserves_numbers_and_recomputes_page(self):
        job = numbered_job(self.jobs,'paired', bundle())
        cells = dict(job['welds'][0]['cells'], 焊点编号='W8S', 焊点类型='S', 页码='99', 焊点外径='115.0')
        imported = self.jobs.imports.stage(job['project_id'], 'welds.csv', csv_bytes([cells]))
        job = self.jobs.apply_import(job['id'], imported['id'], job['revision'])
        row = job['welds'][0]
        self.assertEqual(row['number'], 'W8S')
        self.assertEqual(row['cells']['页码'], 1)
        self.assertEqual(row['cells']['焊点外径'], '115.0')
        job = self.jobs.edit_weld(job['id'], row['weld_id'], {'classification': 'field'}, job['revision'])
        self.assertEqual(job['welds'][0]['number'], 'W8S')
        self.assertEqual(job['welds'][0]['cells']['焊点类型'], 'F')
        new = numbered_job(self.jobs,'paired', bundle(), project_id=job['project_id'])
        self.assertEqual(new['welds'][0]['number'], '1')
        self.assertIsNone(new['table_import_id'])
        self.assertFalse(self.jobs.store.entities('project-weld-table'))
        self.assertNotIn('imported_rows', job)
        self.jobs.edit_weld(job['id'],row['weld_id'],{'number':'MANUAL-8'},job['revision'])
        self.jobs.execute(job['id'],'parse')
        self.jobs.execute(job['id'],'draw')
        reparsed = self.jobs.store.get(job['id'])
        self.assertIn(reparsed['status'],{'completed','review'},reparsed['error'])
        self.assertEqual((reparsed['welds'][0]['number'],reparsed['welds'][0]['classification']),('MANUAL-8','field'))
        restored = self.jobs.edit_weld(job['id'],row['weld_id'],{'number':''},reparsed['revision'])
        self.assertEqual(restored['welds'][0]['number'],'W8S')

    def test_weld_table_separates_sf_from_connection_type_and_accepts_old_codes(self):
        classifications = (('shop', 'S', 'SC'), ('field', 'F', 'FD'), ('unknown', '', ''))
        for kind in ('bw', 'sw', 'scw', 'olet', 'seton'):
            for classification, code, legacy_code in classifications:
                with self.subTest(kind=kind, classification=classification):
                    row = {'pipeline': 'TEST', 'number': '1', 'xyz_mm': [1,2,3],
                           'kind': kind, 'classification': classification}
                    cells = table_cells(row)
                    self.assertEqual((cells['焊点类型'], cells['焊接类型']), (code, kind))
                    parsed, = parse_csv(csv_bytes([dict(cells, 焊点类型=legacy_code)]))['rows']
                    self.assertEqual(parsed['classification'], classification)
                    self.assertEqual((parsed['cells']['焊点类型'], parsed['cells']['焊接类型']), (code, kind))

    def test_archived_project_import_never_becomes_a_prerequisite_for_new_tasks(self):
        first = numbered_job(self.jobs,'paired', bundle())
        imported = self.jobs.imports.stage(first['project_id'], 'legacy.csv',
            csv_bytes([dict(first['welds'][0]['cells'], 焊点编号='LEGACY99')]))
        self.jobs.imports.commit(imported['id'], first['project_id'])
        for mode, files in [('paired', bundle()), ('restore', [('only.idf', idf())])]:
            fresh = numbered_job(self.jobs,mode, files, project_id=first['project_id'])
            self.assertIsNone(fresh['table_import_id'])
            self.assertEqual(fresh['welds'][0]['number'], '1')
        self.assertEqual(self.jobs.imports.for_pipeline(first['project_id'], first['name'])['import_id'], imported['id'])

    def test_import_preview_stale_commit_and_invalid_rows_cannot_replace_project_table(self):
        job = numbered_job(self.jobs,'paired', bundle())
        cells = job['welds'][0]['cells']
        first = self.jobs.imports.stage('default', 'one.csv', csv_bytes([cells]))
        second = self.jobs.imports.stage('default', 'two.csv', csv_bytes([dict(cells, 焊点编号='OTHER')]))
        self.jobs.imports.commit(first['id'], 'default')
        with self.assertRaises(ConflictError):
            self.jobs.imports.commit(second['id'], 'default')
        self.assertEqual(self.jobs.imports.for_pipeline('default', job['name'])['import_id'], first['id'])
        with self.assertRaises(InputError):
            self.jobs.imports.stage('default', 'bad.csv', csv_bytes([dict(cells, 焊点位置='NaN,0,0')]))
        self.assertEqual(len(self.jobs.store.entities('weld-import')), 2)

    def test_coordinate_is_not_a_unique_identity_across_connection_types(self):
        cells = dict(numbered_job(self.jobs,'paired', bundle())['welds'][0]['cells'])
        parsed = parse_csv(csv_bytes([cells, dict(cells, 焊点编号='D2', 焊接类型='olet')]))
        self.assertEqual(parsed['count'], 2)
        cross_type_same_number = parse_csv(csv_bytes([cells, dict(cells, 焊接类型='olet')]))
        self.assertEqual(cross_type_same_number['count'],2)
        with self.assertRaisesRegex(InputError,'编号重复'):
            parse_csv(csv_bytes([cells, dict(cells, 焊点位置='10,20,30')]))
        with self.assertRaises(InputError):
            parse_csv(csv_bytes([cells, dict(cells, 焊点编号='D2')]))

    def test_weld_csv_only_requires_pipeline_and_number(self):
        inputs = (
            '管线号,焊口号\nTEST,007\n',
            '管线号\t焊点编号\t焊接类型\t焊点位置\nTEST\t007\t\t\n',
        )
        for source in inputs:
            row, = parse_csv(source.encode('utf-8-sig'))['rows']
            self.assertEqual(row['cells']['焊点编号'], '007')
            self.assertEqual(row['cells']['焊接类型'], '')
            self.assertIsNone(row['xyz_mm'])
        for source, error in (
            ('管线号\nTEST\n', '缺少列.*焊点编号'),
            ('管线号,焊口号\nTEST,\n', '不能为空'),
            ('管线号,焊口号,焊接类型\nTEST,1,INVALID\n', '焊接类型'),
            ('管线号,焊口号,焊点位置\nTEST,1,"NaN,0,0"\n', '焊点位置'),
        ):
            with self.subTest(source=source), self.assertRaisesRegex(InputError, error):
                parse_csv(source.encode('utf-8'))

    def test_authoritative_import_can_omit_stock_cuts(self):
        job = numbered_job(self.jobs,'paired', bundle(), WeldRules(cs_length_m=2))
        from app.services.jobs import public_job
        job=public_job(segment(self.jobs,job['id']))
        data = csv_bytes([job['welds'][0]['cells']])
        preview = self.jobs.imports.stage('default','missing.csv',data)
        applied=self.jobs.apply_import(job['id'],preview['id'],job['revision'])
        self.assertEqual(len(applied['welds']),1)
        self.assertEqual(applied['table_import_id'],preview['id'])
        for invalid in (b'\xef\xbb\xbf', b'"unterminated'):
            with self.assertRaises(InputError):parse_csv(invalid)

    def test_legacy_duplicate_side_columns_and_unheaded_trailing_value_are_retained(self):
        header = ['管线号','焊点编号','焊接类型','焊点位置','材质1','壁厚系列2','数量','数量','单位','单位']
        header += ['原始列'+str(i) for i in range(22)]
        stream = io.StringIO(newline=''); writer = csv.writer(stream); writer.writerow(header)
        writer.writerow(['TEST','C1','sw','0,0,0','20+20','SCH40+SCH40','1','2','个','米']+['']*22+['原项目'])
        parsed = parse_csv(stream.getvalue().encode('gb18030'))
        cells = parsed['rows'][0]['cells']
        self.assertEqual((cells['材质1'], cells['材质2']), ('20', '20'))
        self.assertEqual((cells['壁厚系列1'], cells['壁厚系列2']), ('SCH40', 'SCH40'))
        self.assertEqual((cells['数量1'], cells['数量2']), (1, 2))
        self.assertEqual(parsed['rows'][0]['raw']['未命名附加列'], '原项目')

    def test_full_library_migration_restores_classification_native_bindings_and_dimensions(self):
        material = next(row for row in self.materials.list() if row['name'] == '20')
        self.materials.save(MaterialInput(name='20', group='SS', revision=material['revision']), material['id'])
        self.materials.save_dimension(100, '4', 108, 1)
        self.materials.merge_native([{'name':'/M', 'catalogue':'/C', 'xtext':'FOO', 'codes':['X']}], {})
        self.materials.bind([self.materials.native_list()['items'][0]['id']], material['id'])
        payload = json.dumps({'format':'pdms-iso-materials-v1', 'materials':self.materials.list(),
            'native':self.jobs.store.entities('native-material'), 'dimensions':self.materials.dimensions()}).encode()
        with tempfile.TemporaryDirectory() as directory:
            target = Jobs(Path(directory), start_worker=False)
            self.addCleanup(target.close)
            import_library(target.materials, payload)
            self.assertEqual(target.materials.resolver().resolve(code='X')['group'], 'SS')
            self.assertEqual(next(row for row in target.materials.dimensions() if row['dn']==100)['od_mm'], 108)
        version = self.materials.version
        invalid = json.loads(payload); invalid['dimensions'][-1]['od_mm'] = -1
        with self.assertRaises(InputError):
            import_library(self.materials, json.dumps(invalid).encode())
        self.assertEqual(self.materials.version, version)

    def test_catalogue_xml_rejects_entities_and_resolves_native_component_link(self):
        with self.assertRaises(InputError):
            parse_catalogue(b'<!DOCTYPE x><catalogue-export/>')
        records, catalogues = parse_catalogue(b'<catalogue-export><catalogue>/C</catalogue><material><name>/M</name><ref>=1/2</ref><xtext>A105</xtext></material><link><material-ref>=1/2</material-ref><component>/SPEC/X</component></link></catalogue-export>')
        self.assertEqual(records[0]['codes'], ['SPEC/X', 'X'])
        self.assertEqual(catalogues, ['/C'])

    def test_invalid_library_is_an_operator_error_not_a_server_error(self):
        with tempfile.TemporaryDirectory() as temporary, TestClient(create_app(temporary, start_worker=False)) as client:
            for data in (b'[]', b'{"format":"pdms-iso-materials-v1","materials":[{}]}'):
                response = client.post('/api/materials/import', files={'file':('bad.json', data)})
                self.assertEqual(response.status_code, 400, response.text)


if __name__ == '__main__':
    unittest.main()
