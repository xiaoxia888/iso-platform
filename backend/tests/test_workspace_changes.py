import csv
import io
from copy import deepcopy
from unittest import TestCase
from urllib.parse import unquote
from tests import test_workspace_scope as base
from tests.fixtures import idf,geometry,text
from app.domain.weld_table import FIELDS,table_cells
from app.services.workspace_scope import Scope
from app.services.workspace_tables import stage,commit
from app.services.components.editing import update_numbering,edit_object
from app.domain.models import InputError,ConflictError


def csv_data(columns,rows):
    out=io.StringIO(newline='');writer=csv.DictWriter(out,columns,extrasaction='ignore');writer.writeheader();writer.writerows(rows)
    return out.getvalue().encode('utf-8-sig')


class WorkspaceChangeTests(TestCase):
    setUp=base.WorkspaceScopeTests.setUp
    pipe=base.WorkspaceScopeTests.pipe

    def scope(self,**values):return Scope(project_id='default',**values)

    def test_bulk_delete_uses_reviewed_ids_and_cleans_files_and_combined_results(self):
        a=self.pipe('A');b=self.pipe('B',self.z2);outside=self.pipe('OUT',self.z3)
        op=self.ops.submit(self.scope(kind='site',node_id=self.site['id']),'draw');self.ops.execute(op['id'],'draw')
        folder=self.service.store.root/'workspace-operations'/op['id'];self.assertTrue(folder.exists())
        scope=self.scope(kind='site',node_id=self.site['id']).model_dump()
        preview=self.client.post('/api/workspace/pipelines/delete-preview',json={'scope':scope}).json()
        later=self.pipe('LATER')
        result=self.client.post('/api/workspace/pipelines/delete',json={'scope':scope,'versions':preview['versions']})
        self.assertEqual(result.status_code,200,result.text);self.assertEqual(result.json()['deleted'],2)
        for row in [a,b]:
            self.assertFalse(self.service.store.directory(row['id']).exists())
            self.assertEqual(self.client.get('/api/jobs/'+row['id']).status_code,400)
        self.assertFalse(folder.exists())
        self.assertEqual(self.service.store.get(later['id'])['name'],'LATER')
        self.assertEqual(self.service.store.get(outside['id'])['name'],'OUT')
        self.assertEqual(len(self.tree.sites('default')['items']),2)

    def test_stale_or_busy_bulk_delete_never_partially_deletes(self):
        a=self.pipe('A');b=self.pipe('B')
        scope=self.scope(kind='zone',node_id=self.z1['id']).model_dump()
        preview=self.client.post('/api/workspace/pipelines/delete-preview',json={'scope':scope}).json()
        self.service.store.mutate(b['id'],lambda row:row.update(revision=row['revision']+1))
        result=self.client.post('/api/workspace/pipelines/delete',json={'scope':scope,'versions':preview['versions']})
        self.assertEqual(result.status_code,409)
        self.assertEqual(len(self.service.store.list()),2)
        self.service.store.mutate(a['id'],lambda row:row.update(scope_busy=True))
        result=self.client.post('/api/workspace/pipelines/delete-preview',json={'scope':scope})
        self.assertEqual(result.status_code,409)
        self.assertEqual(len(self.service.store.list()),2)

    def test_node_weld_import_replaces_five_with_three_and_preserves_unmentioned_pipeline(self):
        source=idf([geometry(100,(4500+i*1000,0,0),(5500+i*1000,0,0),material=1) for i in range(4)])
        job=self.pipe('A',data=source.replace(b'TEST',b'A'));other=self.pipe('B')
        self.assertEqual(len(job['welds']),5)
        rows=[dict(table_cells(r),焊点编号=f'EXT-{i}',焊点类型='F') for i,r in enumerate(job['welds'][:3],1)]
        preview=stage(self.service,self.scope(kind='site',node_id=self.site['id']),'welds','welds.csv',csv_data(FIELDS,rows))
        self.assertEqual(preview['errors'],[]);self.assertEqual(preview['rows'][0]['after'],3)
        self.assertEqual(preview['unchanged_pipelines'],1)
        self.assertEqual(commit(self.service,preview['id'])['updated'],1)
        new=self.service.store.get(job['id']);self.assertEqual(len(new['welds']),3)
        self.assertEqual([r['number'] for r in new['welds']],['EXT-1','EXT-2','EXT-3'])
        self.assertTrue(all(r['classification']=='field' for r in new['welds']))
        self.assertEqual(self.service.store.get(other['id']),other)
        self.service.execute(job['id'],'parse')
        self.assertEqual(len(self.service.store.get(job['id'])['welds']),3)
        for i,row in enumerate(self.service.store.get(job['id'])['welds']):
            latest=self.service.store.get(job['id'])
            self.service.edit_weld(job['id'],row['weld_id'],{'location':{'page':1,'x_mm':30+i*20,'y_mm':30}},latest['revision'])
        self.service.execute(job['id'],'draw')
        new=self.service.store.get(job['id']);self.assertIsNotNone(new['result'],new['error']);self.assertEqual(new['result']['annotated'],3)

    def test_component_tables_round_trip_renamed_subset_and_manual_edits_survive_reparse(self):
        source=idf([geometry(150,(n*1000,0,0),material=1)+ '\n'+text(-39,'SUP'+str(n)) for n in range(1,4)])
        job=self.pipe('A',data=source.replace(b'TEST',b'A'))
        update_numbering(self.service,job,'support',True);self.service.store.save(job)
        scope=self.scope(kind='zone',node_id=self.z1['id'])
        response=self.client.post('/api/workspace/export',json={'scope':scope.model_dump(),'kind':'support'})
        rows=list(csv.DictReader(io.StringIO(response.content.decode('utf-8-sig'))))
        self.assertEqual(len(rows),3);self.assertTrue(rows[0]['匹配标识'])
        rows[0].update(支架编号='NEW-SP-1',材料描述='UPDATED')
        preview=stage(self.service,scope,'support','supports.csv',csv_data(list(rows[0]),rows[:1]))
        self.assertEqual(preview['errors'],[]);commit(self.service,preview['id'])
        new=self.service.store.get(job['id']);objects=[r for r in new['component_objects'] if r['object_type']=='support']
        self.assertEqual(len(objects),1);self.assertEqual(objects[0]['number'],'NEW-SP-1');self.assertEqual(objects[0]['cells']['材料描述'],'UPDATED')
        edit_object(self.service,job['id'],objects[0]['object_id'],{'number':'HAND'},new['revision'])
        self.service.execute(job['id'],'parse')
        new=self.service.store.get(job['id']);self.assertEqual(new['component_objects'][0]['number'],'HAND')
        rows[0]['支架编号']='EXT-AGAIN'
        preview=stage(self.service,scope,'support','supports.csv',csv_data(list(rows[0]),rows[:1]));commit(self.service,preview['id'])
        self.assertEqual(self.service.store.get(job['id'])['component_objects'][0]['number'],'EXT-AGAIN')

    def test_table_preview_with_errors_or_stale_revision_cannot_change_any_jobs(self):
        job=self.pipe('A');scope=self.scope(kind='zone',node_id=self.z1['id'])
        rows=[dict(table_cells(job['welds'][0]),焊点编号='NEW')]
        preview=stage(self.service,scope,'welds','welds.csv',csv_data(FIELDS,rows))
        self.service.edit_weld(job['id'],job['welds'][0]['weld_id'],{'number':'AFTER'},job['revision'])
        with self.assertRaises(ConflictError):commit(self.service,preview['id'])
        self.assertEqual(self.service.store.get(job['id'])['welds'][0]['number'],'AFTER')
        rows[0]['焊点位置']='123456,0,0'
        preview=stage(self.service,scope,'welds','welds.csv',csv_data(FIELDS,rows))
        self.assertTrue(preview['errors'])
        with self.assertRaises(InputError):commit(self.service,preview['id'])

    def test_component_csv_round_trip_accepts_negative_coordinates_and_protected_number_prefixes(self):
        job=self.pipe('NEG',data=idf([geometry(150,(-1000,0,0),material=1)]).replace(b'TEST',b'NEG'))
        update_numbering(self.service,job,'support',True);self.service.store.save(job)
        scope=self.scope(kind='pipelines',job_ids=[job['id']])
        exported=self.client.post('/api/workspace/export',json={'scope':scope.model_dump(),'kind':'support'})
        rows=list(csv.DictReader(io.StringIO(exported.content.decode('utf-8-sig'))));rows[0]['支架编号']="'-SP1"
        preview=stage(self.service,scope,'support','supports.csv',csv_data(list(rows[0]),rows))
        self.assertFalse(preview['errors']);commit(self.service,preview['id'])
        row=self.service.store.get(job['id'])['component_objects'][0]
        self.assertEqual((row['number'],row['xyz_mm']),('-SP1',[-1000,0,0]))

    def test_legacy_folder_unit_matches_without_managed_zone(self):
        from tests.fixtures import bundle
        files=[(name,idf([geometry(150,(1000,0,0),material=1)]) if name.endswith('.idf') else data) for name,data in bundle()]
        public=self.service.create('paired',files,source_path='PD20/TEST.idf')
        job=self.service.store.get(public['id']);update_numbering(self.service,job,'support',True);self.service.store.save(job)
        scope=self.scope(kind='pipelines',job_ids=[job['id']])
        exported=self.client.post('/api/workspace/export',json={'scope':scope.model_dump(),'kind':'support'})
        rows=list(csv.DictReader(io.StringIO(exported.content.decode('utf-8-sig'))));self.assertEqual(rows[0]['单元号'],'PD20')
        preview=stage(self.service,scope,'support','supports.csv',exported.content)
        self.assertFalse(preview['errors']);self.assertEqual(len(preview['rows']),1)

    def test_single_idf_path_keeps_authoritative_table_after_reparse(self):
        source=idf([geometry(100,(4500+i*1000,0,0),(5500+i*1000,0,0),material=1) for i in range(4)])
        public=self.service.create('restore',[('TEST.idf',source)])
        job=self.service.store.get(public['id']);self.assertEqual(len(job['welds']),5)
        rows=[dict(table_cells(row),焊点编号=f'IDF-{i}') for i,row in enumerate(job['welds'][:3],1)]
        scope=self.scope(kind='pipelines',job_ids=[job['id']])
        preview=stage(self.service,scope,'welds','welds.csv',csv_data(FIELDS,rows));self.assertFalse(preview['errors']);commit(self.service,preview['id'])
        self.service.execute(job['id'],'parse')
        job=self.service.store.get(job['id'])
        self.assertEqual([r['number'] for r in job['welds']],['IDF-1','IDF-2','IDF-3'])
        self.assertEqual(job['status'],'needs_engine')

    def test_single_number_only_import_survives_base_plot_and_manual_location(self):
        from unittest.mock import patch
        from tests.test_native_bundle import native_files

        job = self.service.create('restore', [('TEST.idf', idf())])
        original, = job['welds']
        self.assertEqual(original['number'], '')
        path = '/api/projects/default/weld-table'
        response = self.client.post(path+'/preview', data={'job_id': job['id']},
                                    files={'file': ('welds.csv', '管线号,焊口号\n/test,26\n'.encode('utf-8'))})
        self.assertEqual(response.status_code, 200, response.text)
        preview = response.json()
        self.assertEqual((preview['comparison']['awaiting_location'], preview['comparison']['errors']), (1, []))
        self.assertEqual(preview['rows'][0]['焊点位置'], '')
        response = self.client.post(path+'/import', json={
            'job_id': job['id'], 'import_id': preview['id'], 'revision': preview['job_revision'],
        })
        self.assertEqual(response.status_code, 200, response.text)
        placeholder, = response.json()['welds']
        self.assertIsNone(placeholder['xyz_mm'])

        def engine(data, pipeline, values, password, directory, **kwargs):
            self.assertEqual(kwargs['welds'], [])
            self.assertTrue(kwargs['allow_empty_hits'])
            directory.mkdir(parents=True)
            native_files(directory)
            return [], {}

        with (patch('app.services.jobs.restore_idf', side_effect=engine) as restore,
              patch.object(self.service.settings, 'password', return_value='test'),
              patch('app.services.job_execution.engine_workspace_root', return_value=self.service.store.root/'engine')):
            self.service.execute(job['id'], 'draw')
            base = self.service.store.get(job['id'])
            self.assertTrue(base['pages'], base['error'])
            self.assertIn('全部未定位', base['error'])
            self.assertIsNone(base['result'])
            self.service.edit_weld(job['id'], placeholder['weld_id'],
                                   {'location': {'page': 1, 'x_mm': 70, 'y_mm': 80}}, base['revision'])
            self.service.execute(job['id'], 'draw')
            self.assertEqual(restore.call_count, 1)
        drawn = self.service.store.get(job['id'])
        self.assertEqual(drawn['result']['annotated'], 1, drawn['error'])
        self.assertEqual(self.service.working_idf(job['id']), idf())
        self.service.execute(job['id'], 'parse')
        saved = self.service.store.get(job['id'])
        row, = saved['welds']
        self.assertEqual((row['weld_id'], row['number'], row['xyz_mm']),
                         (placeholder['weld_id'], '26', None))
        self.assertEqual(row['location'], {'page': 1, 'x_mm': 70, 'y_mm': 80, 'method': 'manual'})
        self.assertEqual(saved['table_errors'], [])

    def test_scope_import_matches_existing_numbers_and_keeps_optional_values(self):
        source = idf([geometry(100, (4500, 0, 0), (5500, 0, 0), material=1)]).replace(b'TEST', b'A')
        job = self.pipe('A', data=source)
        other = self.pipe('B')
        old = job['welds'][0]
        self.service.edit_weld(job['id'], old['weld_id'],
                               {'number': '007', 'classification': 'shop'}, job['revision'])
        scope = self.scope(kind='site', node_id=self.site['id'])
        data = '管线号,焊口号\nA,007\nA,26\n'.encode('utf-8')
        response = self.client.post('/api/workspace/tables/preview',
                                    data={'scope': scope.model_dump_json(), 'kind': 'welds'},
                                    files={'file': ('welds.csv', data)})
        self.assertEqual(response.status_code, 200, response.text)
        preview = response.json()
        self.assertEqual(preview['errors'], [])
        self.assertEqual(preview['rows'][0]['awaiting_location'], 1)
        response = self.client.post('/api/workspace/tables/import', json={'import_id': preview['id']})
        self.assertEqual(response.status_code, 200, response.text)
        saved = self.service.store.get(job['id'])
        row, extra = saved['welds']
        self.assertEqual((row['number'], row['classification'], row['kind'], row['xyz_mm']),
                         ('007', 'shop', old['kind'], old['xyz_mm']))
        self.assertEqual(row['details']['焊接材料1'], old['details']['焊接材料1'])
        self.assertEqual(self.service.store.get(other['id']), other)
        self.assertEqual((extra['number'], extra['xyz_mm'], extra['location']), ('26', None, None))
        self.service.edit_weld(job['id'], extra['weld_id'],
                               {'location': {'page': 1, 'x_mm': 71, 'y_mm': 92}}, saved['revision'])
        self.service.execute(job['id'], 'draw')
        drawn = self.service.store.get(job['id'])
        self.assertEqual(drawn['result']['annotated'], 2, drawn['error'])

    def test_manual_weld_location_links_to_a_unique_model_anchor(self):
        job = self.pipe('TEST')
        original, = job['welds']
        self.assertTrue(original['location'])
        scope = self.scope(kind='pipelines', job_ids=[job['id']])
        preview = stage(self.service, scope, 'welds', 'new.csv', '管线号,焊口号\nTEST,26\n'.encode('utf-8'))
        self.assertEqual(preview['rows'][0]['awaiting_location'], 1)
        commit(self.service, preview['id'])
        job = self.service.store.get(job['id'])
        pending, = job['welds']
        anchor = {name: original['location'][name] for name in ('page', 'x_mm', 'y_mm')}
        self.service.edit_weld(job['id'], pending['weld_id'], {'location': anchor}, job['revision'])
        saved, = self.service.number_welds_batch([job['id']])
        row, = saved['welds']
        self.assertEqual((row['number'], row['xyz_mm'], row['kind'], row['location_status']),
                         ('26', original['xyz_mm'], original['kind'], 'manual'))
        self.assertEqual(saved['imported_rows'][0]['xyz_mm'], original['xyz_mm'])

    def test_number_only_components_can_be_located_and_survive_reparse(self):
        job = self.pipe('A')
        scope = self.scope(kind='pipelines', job_ids=[job['id']])
        for kind, number, column in (('valve', 'V9', '阀门号'), ('flange', 'FL9', '法兰编号'),
                                     ('support', 'SP9', '支架编号')):
            data = f'管线号,{column}\nA,{number}\n'.encode('utf-8')
            preview = stage(self.service, scope, kind, kind+'.csv', data)
            self.assertEqual(preview['errors'], [])
            self.assertEqual(preview['rows'][0]['awaiting_location'], 1)
            commit(self.service, preview['id'])
            latest = self.service.store.get(job['id'])
            row, = [row for row in latest['component_objects'] if row['object_type'] == kind]
            self.assertEqual((row['number'], row['xyz_mm'], row['location']), (number, None, None))
            location = {'page': 1, 'x_mm': 70 + 20*len(latest['component_objects']), 'y_mm': 120}
            edit_object(self.service, job['id'], row['object_id'], {'location': location}, latest['revision'])
        self.service.execute(job['id'], 'parse')
        self.service.execute(job['id'], 'draw')
        drawn = self.service.store.get(job['id'])
        self.assertEqual(drawn['result']['component_annotations'], 3, drawn['error'])
        self.assertTrue(all(row['location_status']=='manual' and row['xyz_mm'] is None for row in drawn['component_objects']))

    def test_shared_number_can_be_disambiguated_with_type_or_coordinate(self):
        from app.domain.rules import WeldRules
        source = idf([geometry(120, (4500, 0, 0), (4500, 0, 0), skey='SW')])
        public = self.service.create('restore', [('TEST.idf', source)], rules=WeldRules(weld_type_number_mode='all'))
        job, = self.service.number_welds_batch([public['id']])
        self.assertEqual({(row['number'], row['kind']) for row in job['welds']}, {('1', 'bw'), ('1', 'sw')})
        scope = self.scope(kind='pipelines', job_ids=[job['id']])
        preview = stage(self.service, scope, 'welds', 'ambiguous.csv', '管线号,焊口号\nTEST,1\n'.encode('utf-8'))
        self.assertEqual(preview['errors'], [])
        self.assertEqual(preview['rows'][0]['awaiting_location'], 1)
        for contents in ('管线号,焊口号,焊接类型\nTEST,1,sw\n',
                         '管线号,焊口号,焊点位置\nTEST,NEW,"4500,0,0"\n'):
            preview = stage(self.service, scope, 'welds', 'resolved.csv', contents.encode('utf-8'))
            self.assertEqual(preview['errors'], [])
        commit(self.service, preview['id'])
        row, = self.service.store.get(job['id'])['welds']
        self.assertEqual((row['number'], row['kind']), ('NEW', 'sw'))

    def test_zone_import_retains_a_threaded_continuation_after_renumbering(self):
        scope = self.scope(kind='zone', node_id=self.z1['id'])
        other = self.pipe('UNMENTIONED')
        coupling = geometry(126, (4500, 0, 0), (4600, 0, 0), material=1, skey='NRSC')
        plotted_end = geometry(120, (4600, 0, 0), (4600, 0, 0), skey='SC').replace('       0 ,', ' 1100000 ,')
        for name, components in [('THREAD-DIRECT', [coupling]), ('THREAD-REFERENCE', [coupling, plotted_end])]:
            with self.subTest(name=name):
                source = idf([*components, text(-30, 'NEIGHBOUR')]).replace(b'TEST', name.encode())
                job = self.pipe(name, data=source)
                self.assertFalse(any(row['kind'] == 'scw' for row in job['welds']))

                rows = [{'管线号': job['name'], '焊点编号': 'OLD-SC-2', '焊接类型': 'scw',
                         '焊点类型': 'S', '焊点位置': '4600,0,0'}]
                preview = stage(self.service, scope, 'welds', 'welds.csv', csv_data(FIELDS, rows))
                self.assertEqual(preview['errors'], [])
                self.assertGreaterEqual(preview['unchanged_pipelines'], 1)
                self.assertEqual(commit(self.service, preview['id'])['updated'], 1)

                self.service.execute(job['id'], 'parse')
                updated, = self.service.number_welds_batch([job['id']])
                row, = updated['welds']
                self.assertEqual(updated['rules']['threaded_weld_mode'], 'explicit')
                self.assertEqual((row['number'], row['number_source'], row['classification']), ('OLD-SC-2', 'imported', 'shop'))
                self.assertEqual(row['other_pipeline'], 'NEIGHBOUR')
                self.assertEqual(self.service.store.get(other['id']), other)

    def test_material_error_csv_can_be_downloaded_during_scope_operation(self):
        description = 'PIPE ZZ BW, "shop note"'
        source = (idf(length=25000).replace(b'TEST', b'A')
                  .replace(text(-20, 'P-CS').encode(), text(-20, '=CODE').encode())
                  .replace(text(-21, 'PIPE CS BW').encode(), text(-21, description).encode()))
        job=self.pipe('A',data=source)
        scope=self.scope(kind='zone',node_id=self.z1['id'])
        from app.services.segmentation import segment_job
        segment_job(self.service,job,self.service.materials.resolver());job.update(scope_busy=True,status='segmenting');self.service.store.save(job)
        response=self.client.post('/api/workspace/export',json={'scope':scope.model_dump(),'kind':'material-errors'})
        self.assertEqual(response.status_code,200,response.text[:100])
        self.assertEqual(response.headers['Content-Type'].split(';')[0], 'text/csv')
        self.assertTrue(unquote(response.headers['Content-Disposition']).endswith('材质错误清单.csv'))
        self.assertTrue(response.content.startswith(b'\xef\xbb\xbf'))
        row, = list(csv.DictReader(io.StringIO(response.content.decode('utf-8-sig'))))
        self.assertEqual((row['管线号'], row['材料代码'], row['材料描述']), ('A', "'=CODE", description))

    def test_progress_csv_excludes_old_errors_in_pipelines_not_processed_this_run(self):
        from app.services.segmentation import segment_job
        a=self.pipe('A',data=idf(length=25000).replace(b'TEST',b'A').replace(b'CS',b'ZZ'))
        b=self.pipe('B');scope=self.scope(kind='zone',node_id=self.z1['id'])
        segment_job(self.service,a,self.service.materials.resolver());self.service.store.save(a)
        operation=self.ops.submit(scope,'segment');record=self.ops.get(operation['id'])
        record['rows']=[{'job_id':b['id'],'pipeline':'B','status':'success','reason':''}];self.ops.save(record)
        response=self.client.post('/api/workspace/export',json={'scope':scope.model_dump(),'kind':'material-errors','operation_id':operation['id']})
        self.assertEqual(response.status_code,200)
        reader = csv.DictReader(io.StringIO(response.content.decode('utf-8-sig')))
        self.assertEqual(reader.fieldnames, ['管线号', '材料代码', '材料描述', '错误原因', '候选材质', '受影响元件数'])
        self.assertEqual(list(reader), [])
