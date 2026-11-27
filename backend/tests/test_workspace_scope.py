import csv
import io
import tempfile
import zipfile
from collections import Counter
from pathlib import Path
from unittest import TestCase
from xml.etree import ElementTree as ET
from fastapi.testclient import TestClient
from app.main import create_app
from app.services.projects import ProjectInput
from app.services.task_exports import export_task
from app.services.workspace_scope import Scope, selected_ids
from app.services.segmentation import segment_job
from app.domain.models import InputError
from app.domain.materials import MaterialInput
from tests.fixtures import bundle, connected_idfs, geometry, idf, text


class WorkspaceScopeTests(TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.client=TestClient(create_app(Path(temp.name),start_worker=False))
        self.client.__enter__();self.addCleanup(self.client.__exit__,None,None,None)
        self.service=self.client.app.state.jobs;self.tasks=self.client.app.state.tasks;self.ops=self.client.app.state.workspace
        self.tree=self.client.app.state.tree
        self.site=self.tree.create('site','SITE-1',project_id='default')
        self.z1=self.tree.create('zone','ZONE-1',site_id=self.site['id'])
        self.z2=self.tree.create('zone','ZONE-2',site_id=self.site['id'])
        self.other_site=self.tree.create('site','SITE-2',project_id='default')
        self.z3=self.tree.create('zone','ZONE-3',site_id=self.other_site['id'])

    def pipe(self,name,zone=None,data=None):
        files=[(f.replace('TEST',name),data if f.endswith('.idf') and data else value.replace(b'TEST',name.encode()) if f.endswith('.idf') else value) for f,value in bundle()]
        task=self.tasks.create('paired',files,zone_id=(zone or self.z1)['id'])
        self.service.number_welds_batch([task['pipelines'][0]['id']])
        return self.service.store.get(task['pipelines'][0]['id'])

    def test_site_zone_and_explicit_selection_cross_import_batches_without_reparenting(self):
        a=self.pipe('A');b=self.pipe('B',self.z2);c=self.pipe('C',self.z3)
        site=Scope(project_id='default',kind='site',node_id=self.site['id'])
        self.assertEqual(set(selected_ids(self.service,site)),{a['id'],b['id']})
        run=self.ops.submit(site,'number','support')
        self.ops.execute(run['id'],'number')
        self.assertEqual(self.ops.get(run['id'])['progress'],{'total':2,'done':2,'success':2,'failed':0})
        for original in [a,b]:
            new=self.service.store.get(original['id'])
            self.assertTrue(new['component_selection']['support']);self.assertEqual(new['task_id'],original['task_id'])
        self.assertEqual(self.service.store.get(c['id']),c)
        response=self.client.post('/api/workspace/export',json={'scope':site.model_dump(),'kind':'welds'})
        self.assertEqual(response.status_code,200,response.text)
        rows=list(csv.DictReader(io.StringIO(response.content.decode('utf-8-sig'))))
        self.assertEqual({row['管线号'] for row in rows},{'A','B'})
        scope=Scope(project_id='default',kind='pipelines',job_ids=[a['id'],c['id']])
        self.assertEqual(set(selected_ids(self.service,scope)),{a['id'],c['id']})

    def test_page_selection_ids_cover_full_node_regardless_of_filter_and_pagination(self):
        a=self.pipe('ALPHA');b=self.pipe('BETA');other=self.pipe('OTHER',self.z2)
        response=self.client.post('/api/workspace/pipelines',json={'scope':{'project_id':'default','kind':'zone','node_id':self.z1['id']},'search':'ALPHA','limit':1})
        self.assertEqual(response.status_code,200,response.text)
        value=response.json()
        self.assertEqual({a['id'],b['id']},set(value['job_ids']))
        self.assertEqual([r['id'] for r in value['items']],[a['id']])
        self.assertNotIn(other['id'],value['job_ids'])

    def test_excel_weld_export_marks_only_cross_line_supplements(self):
        source_a, source_b = connected_idfs()
        a = self.pipe('A', data=source_a)
        b = self.pipe('B', data=source_b)
        reference = text(-30, 'B').encode()
        with_weld = source_a.replace(reference, geometry(120, skey='BW').encode() + b'\n' + reference)
        original = self.pipe('A', self.z2, data=with_weld)
        peer_job = self.pipe('B', self.z2, data=source_b)
        job_ids = [job['id'] for job in (a, b, original, peer_job)]
        self.service.number_welds_batch(job_ids)
        scope = Scope(project_id='default', kind='pipelines', job_ids=job_ids).model_dump()
        response = self.client.post('/api/workspace/export', json={'scope': scope, 'kind': 'welds-xlsx'})
        self.assertEqual(response.status_code, 200, response.text if not response.is_success else '')
        self.assertTrue(response.headers['content-type'].endswith('spreadsheetml.sheet'))
        ns = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        with zipfile.ZipFile(io.BytesIO(response.content)) as workbook:
            sheet = ET.fromstring(workbook.read('xl/worksheets/sheet1.xml'))
            styles = ET.fromstring(workbook.read('xl/styles.xml'))
        rows = [list(row) for row in sheet.findall('s:sheetData/s:row', ns)]

        def values(row):
            return [''.join(cell.itertext()) for cell in row]

        fields = values(rows[0])
        interface, peer = (fields.index(name) for name in ('接口类型', '相邻管线号'))
        supplement, = [row for row in rows[1:] if values(row)[interface] == '跨线补焊']
        cells = values(supplement)
        self.assertEqual(cells[peer], 'B')
        self.assertEqual(cells[fields.index('焊接材料1')], 'P-CS')
        self.assertEqual(cells[fields.index('焊接材料2')], '')
        self.assertEqual({cell.get('s') for cell in supplement}, {'2'})
        reused, = [row for row in rows[1:] if values(row)[peer] == 'B' and not values(row)[interface]]
        self.assertEqual({cell.get('s') for cell in reused}, {'0'})
        self.assertTrue(all({cell.get('s') for cell in row} == {'0'} for row in rows[1:] if row is not supplement))
        for job, expected in ((a, True), (original, False)):
            detail = self.client.get(f'/api/jobs/{job["id"]}').json()
            linked, = [row for row in detail['welds'] if row.get('other_pipeline') == 'B']
            self.assertIs(linked['cross_line_supplement'], expected)
        self.assertEqual(styles.find('s:fills/s:fill/s:patternFill/s:fgColor', ns).get('rgb'), 'FFEAF3FF')
        self.assertEqual(sheet.find('s:autoFilter', ns).get('ref'), f'A1:AB{len(rows)}')
        self.assertEqual(self.client.get(f'/api/jobs/{a["id"]}/welds.xlsx').status_code, 200)

    def test_shared_explicit_interface_is_counted_once_with_both_numbered_sources(self):
        from app.services.profiles import DrawingProfileInput

        profile = self.service.profiles.get('default')
        profile['rules']['end_weld_mode'] = 'idf-auto'
        self.service.profiles.save(DrawingProfileInput(**{key: profile[key] for key in DrawingProfileInput.model_fields}),
                                   'default')
        source_a, source_b = connected_idfs()
        marker = geometry(120, skey='BW').encode() + b'\n'
        source_a = source_a.replace(text(-30, 'B').encode(), marker + text(-30, 'B').encode())
        material_line = text(-20, 'P-CS').encode()
        source_b = source_b.replace(material_line, marker + text(-30, 'A').encode() + b'\n' + material_line)
        task = self.tasks.create('restore', [('A.idf', source_a), ('B.idf', source_b)], zone_id=self.z1['id'])
        job_ids = [row['id'] for row in task['pipelines']]
        scope = Scope(project_id='default', kind='pipelines', job_ids=job_ids).model_dump()
        stored = [self.service.store.get(key) for key in job_ids]
        before = [next(row for row in job['welds'] if row['xyz_mm'] == [0, 0, 0]) for job in stored]
        expected_count = sum(len(job['welds']) for job in stored) - 1
        self.assertEqual(task['summary']['welds'], expected_count)
        for index, (job, weld) in enumerate(zip(stored, before), 1):
            self.service.edit_weld(job['id'], weld['weld_id'], {'number': f'HAND-{index}'}, job['revision'])
        self.service.number_welds_batch(job_ids)
        stored = [self.service.store.get(key) for key in job_ids]
        self.assertEqual([next(row['number'] for row in job['welds'] if row['xyz_mm'] == [0, 0, 0]) for job in stored],
                         ['HAND-1', 'HAND-2'])
        self.assertEqual(self.tasks.get(task['id'])['summary']['welds'], expected_count)
        response = self.client.post('/api/workspace/export', json={'scope': scope, 'kind': 'welds'})
        self.assertEqual(response.status_code, 200)
        csv_bytes = response.content
        rows = list(csv.DictReader(io.StringIO(csv_bytes.decode('utf-8-sig'))))
        shared, = [row for row in rows if row['焊点位置'] == '0.00,0.00,0.00']
        self.assertEqual((shared['管线号'], shared['焊点编号']), ('A', 'HAND-1'))
        self.assertEqual(len(rows), expected_count)
        response = self.client.post('/api/workspace/export', json={'scope': scope, 'kind': 'welds-xlsx'})
        self.assertEqual(response.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(response.content)) as workbook:
            sheet = ET.fromstring(workbook.read('xl/worksheets/sheet1.xml'))
        table = [[''.join(cell.itertext()) for cell in row] for row in sheet.findall('{*}sheetData/{*}row')]
        fields, *data = table
        self.assertEqual(len(data), expected_count)
        self.assertEqual([row[fields.index('焊点编号')] for row in data if row[-1] == '0.00,0.00,0.00'], ['HAND-1'])
        for field in ('数量1', '数量2'):
            self.assertEqual([row[fields.index(field)] for row in data], [row[field] for row in rows])
        aggregate = export_task(self.service.store.root, self.tasks.record(task['id']), stored)
        self.assertEqual((Path(aggregate['artifact_dir']) / 'welds.csv').read_bytes(), csv_bytes)

    def test_exported_material_quantities_count_the_same_physical_part_once(self):
        source_a, source_b = connected_idfs()
        a = self.pipe('A', data=source_a)
        b = self.pipe('B', data=source_b)
        self.service.number_welds_batch([a['id'], b['id']])
        a = self.service.store.get(a['id'])
        sides = [side for row in a['welds'] for side in row['sides']]
        unique = {side['physical_key']: side for side in sides}
        self.assertGreater(len(sides), len(unique))
        self.assertGreater(len(unique), len({side['code'] for side in unique.values()}))
        expected = Counter()
        for side in unique.values():
            expected[side['unit']] += side['quantity']
        response = self.client.get(f'/api/jobs/{a["id"]}/welds.csv')
        rows = list(csv.DictReader(io.StringIO(response.content.decode('utf-8-sig'))))
        counted = Counter()
        for row in rows:
            for side in (1, 2):
                quantity = row[f'数量{side}']
                if quantity:
                    counted[row[f'单位{side}']] += float(quantity)
        self.assertEqual(counted, expected)
        self.assertEqual(len(rows), len(a['welds']))
        self.assertEqual(self.service.store.get(a['id'])['welds'], a['welds'])

    def test_later_import_cannot_reuse_an_already_paired_port(self):
        source_a, source_b = connected_idfs()
        a = self.pipe('A', data=source_a)
        b = self.pipe('B', data=source_b)
        task = self.tasks.create('restore', [('C.idf', source_a.replace(text(-6, 'A').encode(), text(-6, 'C').encode()))],
                                 zone_id=self.z1['id'])
        c = self.service.store.get(task['pipelines'][0]['id'])
        a, b = (self.service.store.get(job['id']) for job in (a, b))
        self.assertEqual(a['end_weld_plan'][0]['peer']['job_id'], b['id'])
        self.assertEqual([port['peer_job_id'] for port in b['suppressed_end_ports']], [a['id']])
        self.assertFalse(c['end_weld_plan'])
        self.assertIn('已与另一处接口确认连接', c['end_weld_report']['issues'][0]['reason'])

    def test_unknown_material_does_not_block_drawing_and_segmentation_records_component_errors(self):
        unknown=idf(length=25000).replace(b'TEST',b'UNKNOWN').replace(b'CS',b'ZZ')
        job=self.pipe('UNKNOWN',data=unknown)
        self.assertFalse(any(r['source']=='split' for r in job['welds']))
        self.service.execute(job['id'],'draw')
        self.assertIn(self.service.store.get(job['id'])['status'],{'completed','review'})
        job=self.service.store.get(job['id']);before=job['welds']
        segment_job(self.service,job,self.service.materials.resolver())
        self.assertEqual(job['segmentation']['status'],'failed')
        self.assertEqual(job['welds'],before)
        self.assertEqual(job['segmentation']['issues'][0]['code'],'P-ZZ')
        self.assertTrue(job['segmentation']['issues'][0]['component_id'])
        self.service.store.save(job)
        from unittest.mock import patch
        scope={'project_id':'default','kind':'zone','node_id':self.z1['id']}
        with patch.object(self.service.store,'get',side_effect=AssertionError('Material reports should not load full jobs')):
            response=self.client.post('/api/workspace/material-errors',json={'scope':scope})
            exported=self.client.post('/api/workspace/export',json={'scope':scope,'kind':'material-errors'})
        self.assertEqual(exported.status_code,200)
        self.assertEqual(response.status_code,200,response.text);self.assertEqual(response.json()['filtered'],1)
        material=self.service.materials.save(MaterialInput(name='ZZ',group='CS'))
        segment_job(self.service,job,self.service.materials.resolver());self.service.store.save(job)
        self.assertEqual(job['segmentation']['status'],'completed')
        self.assertEqual(len(job['segmentation']['cuts']),2)
        self.assertEqual(job['segmentation']['issues'],[])

    def test_rerun_fetches_new_materials_and_retains_manual_numbers(self):
        job=self.pipe('LONG',data=idf(length=25000).replace(b'TEST',b'LONG'))
        row=job['welds'][0]
        self.service.edit_weld(job['id'],row['weld_id'],{'number':'MANUAL-77','classification':'field'},job['revision'])
        job=self.service.store.get(job['id'])
        snapshot=self.service.materials.resolver()
        cs=next(r for r in self.service.materials.list() if r['name']=='CS')
        values={key:cs[key] for key in MaterialInput.model_fields if key in cs};values['group']='SS'
        self.service.materials.save(MaterialInput(**values),cs['id'])
        segment_job(self.service,job,snapshot);self.service.store.save(job)
        self.assertEqual(len(job['segmentation']['cuts']),2)
        self.service.parse_current(job)
        self.assertEqual(sum(r['source']=='split' for r in job['welds']),2)
        segment_job(self.service,job,self.service.materials.resolver());self.service.store.save(job)
        self.assertEqual(len(job['segmentation']['cuts']),4)
        manual=next(r for r in job['welds'] if r['weld_id']==row['weld_id'])
        self.assertEqual(manual['number'],'MANUAL-77');self.assertEqual(manual['classification'],'field')

    def test_progress_reports_success_and_failure_and_workbook_has_only_one_sheet(self):
        progress=self.client.post('/api/task-imports/progress',json={'project_id':'default'}).json()
        result=self.client.post('/api/tasks',data={'mode':'restore','allow_partial':'true','progress_id':progress['id']},
                                files=[('files',('A.IDF',idf())),('files',('BAD.idf',b'bad'))])
        self.assertEqual(result.status_code,201,result.text)
        final=self.client.get('/api/task-imports/progress/'+progress['id']).json()
        self.assertEqual((final['status'],final['done'],final['total'],final['success'],final['failed']),('completed',2,2,1,1))
        from app.services.error_workbook import workbook_bytes
        import zipfile
        from xml.etree import ElementTree as ET
        data=workbook_bytes([['LINE-1','=CODE','材料 A105','未识别','',2]])
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            workbook=ET.fromstring(archive.read('xl/workbook.xml'))
            self.assertEqual(len(workbook.findall('.//{*}sheet')),1)
            sheet=ET.fromstring(archive.read('xl/worksheets/sheet1.xml'))
            self.assertEqual(len(sheet.findall('.//{*}row')),2)
            self.assertFalse(sheet.findall('.//{*}f'))

    def test_scope_filters_are_paged_and_a_material_error_does_not_abort_other_pipelines(self):
        a=self.pipe('GOOD',data=idf(length=25000).replace(b'TEST',b'GOOD'))
        b=self.pipe('BAD',data=idf(length=25000).replace(b'TEST',b'BAD').replace(b'CS',b'ZZ'))
        scope=Scope(project_id='default',kind='site',node_id=self.site['id'])
        op=self.ops.submit(scope,'segment');self.ops.execute(op['id'],'segment')
        report=self.ops.get(op['id'])
        self.assertEqual(report['progress'],{'done':2,'total':2,'success':1,'failed':1})
        self.assertEqual(self.service.store.get(a['id'])['segmentation']['material_version'],self.service.store.get(b['id'])['segmentation']['material_version'])
        pending=self.client.post('/api/workspace/pipelines',json={'scope':scope.model_dump(),'state':'error'}).json()
        # Paired sheets are already present, so unnumbered cuts can have location errors.
        self.assertEqual(pending['filtered'],2)
        unnumbered=self.client.get('/api/jobs/'+a['id']).json()
        cuts=[row for row in unnumbered['welds'] if row['source']=='split']
        self.assertTrue(cuts)
        self.assertTrue(all(row['annotation']['code']=='unlocated' and
                            row['annotation']['label_status']=='pending_number' for row in cuts))
        numbering=self.ops.submit(scope,'weld-number');self.ops.execute(numbering['id'],'weld-number')
        response=self.client.post('/api/workspace/pipelines',json={'scope':scope.model_dump(),'state':'error','limit':1})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['filtered'],2)
        self.assertEqual(len(response.json()['items']),1)
        self.assertEqual(response.json()['items'][0]['id'],b['id'])
        page2=self.client.post('/api/workspace/pipelines',json={'scope':scope.model_dump(),'state':'error','limit':1,'page':2}).json()
        self.assertEqual(page2['items'][0]['id'],a['id'])
        self.assertEqual(response.json()['items'][0]['health']['label'],'分段材质异常')
        self.assertEqual(page2['items'][0]['segmentation']['status'],'completed')
        self.assertEqual(response.json()['summary']['total'],2)

    def test_interrupted_import_removes_unpublished_children_and_keeps_existing_pipelines(self):
        from app.services.import_progress import start,update,recover,get
        existing=self.pipe('KEEP')
        batch='b'*32
        ticket=start(self.service.store,'default')
        update(self.service.store,ticket['id'],status='running',batch_id=batch)
        child=self.service.create('paired',bundle(),task_id=batch)
        directory=self.service.store.directory(child['id'])
        recover(self.service.store)
        self.assertFalse(directory.exists())
        self.assertEqual(get(self.service.store,ticket['id'])['status'],'failed')
        self.assertEqual(self.service.store.get(existing['id'])['name'],'KEEP')

    def test_wrong_project_progress_ticket_cannot_be_modified(self):
        from app.services.import_progress import start,get
        other=self.service.projects.save(ProjectInput(name='Another project'))
        ticket=start(self.service.store,other['id'])
        response=self.client.post('/api/tasks',data={'mode':'restore','allow_partial':'true','project_id':'default','progress_id':ticket['id']},files={'files':('A.idf',idf())})
        self.assertEqual(response.status_code,400)
        self.assertEqual(get(self.service.store,ticket['id'])['status'],'uploading')

    def test_existing_table_preview_does_not_implicitly_require_stock_cuts(self):
        from app.domain.weld_table import FIELDS,table_cells
        job=self.pipe('LONG',data=idf(length=25000).replace(b'TEST',b'LONG'))
        output=io.StringIO(newline='');writer=csv.writer(output);writer.writerow(FIELDS)
        for row in job['welds']:
            cells=table_cells(row);writer.writerow([cells.get(key,'') for key in FIELDS])
        response=self.client.post('/api/projects/default/weld-table/preview',data={'job_id':job['id']},
                                  files={'file':('welds.csv',output.getvalue().encode('utf-8-sig'))})
        self.assertEqual(response.status_code,200,response.text)
        preview=response.json();self.assertEqual(preview['comparison']['errors'],[])
        applied=self.client.post('/api/projects/default/weld-table/import',json={'job_id':job['id'],'revision':job['revision'],'import_id':preview['id']})
        self.assertEqual(applied.status_code,200,applied.text)
        self.assertFalse(any(row['source']=='split' for row in applied.json()['welds']))

    def test_single_table_import_matches_a_threaded_connection_in_explicit_mode(self):
        source = idf([
            geometry(126, (4500, 0, 0), (4600, 0, 0), material=1, skey='NRSC'),
            geometry(100, (4600, 0, 0), (4900, 0, 0), material=1),
        ]).replace(b'TEST', b'THREADED')
        job = self.pipe('THREADED', data=source)
        self.assertEqual(job['rules']['threaded_weld_mode'], 'explicit')
        self.assertFalse(any(row['kind'] == 'scw' for row in job['welds']))

        def preview_at(point):
            output = io.StringIO(newline='')
            writer = csv.writer(output)
            writer.writerow(['管线号', '焊点编号', '焊接类型', '焊点类型', '焊点位置'])
            writer.writerow(['THREADED', 'LEGACY-7', 'scw', 'F', point])
            return self.client.post('/api/projects/default/weld-table/preview', data={'job_id': job['id']},
                                    files={'file': ('welds.csv', output.getvalue().encode('utf-8-sig'))})

        mismatched = preview_at('4700,0,0')
        self.assertEqual(mismatched.status_code, 200, mismatched.text)
        self.assertTrue(mismatched.json()['comparison']['errors'])
        response = preview_at('4500,0,0')
        self.assertEqual(response.status_code, 200, response.text)
        preview = response.json()
        self.assertEqual(preview['comparison']['errors'], [])
        self.assertEqual(preview['comparison']['matched'], 1)
        self.assertEqual(preview['comparison']['model_only'], len(job['welds']))

        response = self.client.post('/api/projects/default/weld-table/import', json={
            'job_id': job['id'], 'revision': preview['job_revision'], 'import_id': preview['id'],
        })
        self.assertEqual(response.status_code, 200, response.text)
        imported = response.json()
        row, = imported['welds']
        self.assertEqual((row['kind'], row['number'], row['classification']), ('scw', 'LEGACY-7', 'field'))
        self.assertEqual(row['number_source'], 'imported')

        response = self.client.post(f"/api/jobs/{job['id']}/weld-table/reset", json={'revision': imported['revision']})
        self.assertEqual(response.status_code, 200, response.text)
        reset = response.json()
        self.assertEqual([weld['kind'] for weld in reset['welds']], ['bw'])
        self.assertIsNone(reset['table_import_id'])
