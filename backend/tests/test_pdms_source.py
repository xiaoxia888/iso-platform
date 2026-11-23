from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
from app.main import create_app
from app.services import pdms_sync
from tests.fixtures import idf,bundle


class NativeSourceTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.client = TestClient(create_app(Path(temporary.name), start_worker=False))
        self.client.__enter__(); self.addCleanup(self.client.__exit__, None, None, None)
        self.service = self.client.app.state.jobs
        self.options=Path(temporary.name)/'original.met'
        self.options.write_text('OPTIONS DEFAULT\nSIZE A2\n',encoding='ascii')
        self.project = self.client.post('/api/projects', json={'name':'原生项目','pdms_source':{'project':'SAM','mdb':'/SAMPLE'}}).json()

    def test_binding_validation_and_missing_binding(self):
        bad = self.client.post('/api/projects', json={'name':'Bad','pdms_source':{'project':'SAM & x','mdb':'/SAMPLE'}})
        self.assertEqual(bad.status_code,422)
        self.assertEqual(self.client.post('/api/projects/default/pdms/read').status_code,400)
        values = pdms_sync.settings(self.service,self.project)
        self.assertEqual((values['project'],values['mdb'],values['user']),('SAM','/SAMPLE','SYSTEM'))

    def test_native_inventory_filters_templates_and_discards_temporary_data(self):
        directories = []
        def native(*args):
            directory = args[-1]; directories.append(directory)
            (directory/'model.xml').write_text('<model><pipe><name>/P-01</name><ref>=1/2</ref><site>/SITE</site><zone>/ZONE</zone></pipe><pipe><name>/TEMPLATE</name><ref>=3/4</ref></pipe></model>',encoding='utf-8')
        with patch.object(pdms_sync,'validate_settings',return_value=(Path('C:/PDMS'),Path('C:/basic.met'))), patch.object(pdms_sync,'run',side_effect=native):
            response = self.client.post(f'/api/projects/{self.project["id"]}/pdms/read')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['source_format'],'idf+plt+hit')
        row=response.json()['items'][0]
        self.assertEqual({k:v for k,v in row.items() if k!='sync'},{'name':'/P-01','ref':'=1/2','site':'/SITE','zone':'/ZONE'})
        self.assertEqual(row['sync']['status'],'pending')
        self.assertTrue(all(not directory.exists() for directory in directories))

    def test_native_pull_reuses_hierarchy_replaces_current_and_reports_export_failure(self):
        inventory = [dict(name='/TEST',ref='=1/2',site='/S',zone='/Z'),dict(name='/BROKEN',ref='=1/3',site='/S',zone='/Z')]
        def native(*args):
            macro, directory = args[-2:]
            if 'DETAIL PIPE /TEST' in macro.read_text(encoding='gb18030'):
                for name,data in bundle():
                    target='drawing.idf' if name.endswith('.idf') else name.replace('TEST_Sht_1','drawing001').replace('TEST_Sht_2','drawing002')
                    (directory/target).write_bytes(data)
                (directory/'engine.log').write_text('The following drawings /TEST\nPlotted\n',encoding='utf-8')
        with patch.object(pdms_sync,'validate_settings',return_value=(Path('C:/PDMS'),self.options)), patch.object(pdms_sync,'inspect',return_value=inventory), patch.object(pdms_sync,'run',side_effect=native):
            first = pdms_sync.pull(self.service,self.client.app.state.tasks,self.project,['=1/2'])
            second = pdms_sync.pull(self.service,self.client.app.state.tasks,self.project,['=1/2','=1/3'])
        self.assertEqual(len(second['items']),1)
        self.assertEqual(second['failed'][0]['name'],'/BROKEN')
        self.assertNotEqual(first['items'][0]['id'],second['items'][0]['id'])
        self.assertEqual(len(self.service.store.list()),1)
        self.assertEqual(len(self.service.store.entities('drawing-site')),1)
        self.assertEqual(len(self.service.store.entities('drawing-zone')),1)
        self.assertEqual(self.service.store.list()[0]['hierarchy']['zone_name'],'Z')
        saved=self.service.store.list()[0]
        self.assertEqual(saved['mode'],'paired')
        self.assertEqual(saved['drawing_template'],'source')
        self.assertEqual(second['source_format'],'idf+plt+hit')
        self.assertEqual(second['sync']['=1/2']['status'],'synced')
        self.assertEqual(second['sync']['=1/3']['status'],'failed')
        with patch.object(pdms_sync,'run',side_effect=AssertionError('Status must not start PDMS')):
            states=self.client.get(f'/api/projects/{self.project["id"]}/pdms/status').json()['items']
        self.assertEqual(states['=1/2']['status'],'synced')
        self.assertTrue(states['=1/2']['available'])
        self.assertEqual(states['=1/3']['error'],second['failed'][0]['error'])
        log=self.client.get(f'/api/projects/{self.project["id"]}/pdms/log',params={'ref':'=1/2'})
        self.assertEqual(log.status_code,200)
        self.assertIn('/TEST',log.text)
        self.assertEqual(self.client.get(f'/api/projects/default/pdms/log',params={'ref':'=1/2'}).status_code,400)
        self.assertEqual(saved['source_origin']['format'],'idf+plt+hit')
        before={p.name:p.read_bytes() for p in (self.service.store.directory(saved['id'])/'uploads').iterdir()}
        task=self.client.app.state.tasks.get(saved['task_id'])
        tasks=self.client.app.state.tasks
        with patch('app.services.jobs.restore_idf',side_effect=AssertionError('Native drawing must not be reconstructed')) as engine:
            tasks.submit(task['id'],'draw',task['revision']);tasks.execute(task['id'],'draw')
            engine.assert_not_called()
        current=self.service.store.get(saved['id'])
        self.assertIsNotNone(current['result'],current.get('error'))
        self.assertEqual(before,{p.name:p.read_bytes() for p in (self.service.store.directory(saved['id'])/'uploads').iterdir()})

    def test_incomplete_resync_retains_the_current_native_drawing(self):
        from tests.test_native_bundle import native_files
        inventory=[dict(name='/TEST',ref='=1/2',site='/S',zone='/Z')]
        def native(*args):native_files(args[-1])
        with patch.object(pdms_sync,'validate_settings',return_value=(Path('C:/PDMS'),self.options)),patch.object(pdms_sync,'inspect',return_value=inventory),patch.object(pdms_sync,'run',side_effect=native):
            first=pdms_sync.pull(self.service,self.client.app.state.tasks,self.project,['=1/2'])
        key=first['items'][0]['id'];before=self.service.store.get(key)
        def incomplete(*args):
            (args[-1]/'drawing.idf').write_bytes(idf())
            (args[-1]/'engine.log').write_text('/TEST\nPlotted\n',encoding='utf-8')
        with patch.object(pdms_sync,'validate_settings',return_value=(Path('C:/PDMS'),self.options)),patch.object(pdms_sync,'inspect',return_value=inventory),patch.object(pdms_sync,'run',side_effect=incomplete):
            result=pdms_sync.pull(self.service,self.client.app.state.tasks,self.project,['=1/2'])
        self.assertEqual(result['items'],[])
        self.assertEqual(len(result['failed']),1)
        self.assertEqual(self.service.store.get(key),before)
        state=result['sync']['=1/2']
        self.assertEqual(state['status'],'failed')
        self.assertTrue(state['available'])
        self.assertEqual(state['last_synced_at'],before['source_origin']['exported_at'])

    def test_sync_state_is_source_scoped_and_deleted_pipelines_are_not_synced(self):
        from app.services.pdms_sync_state import PdmsSyncState
        from tests.test_native_bundle import native_files
        row=dict(name='/TEST',ref='=1/2',site='/S',zone='/Z')
        with patch.object(pdms_sync,'validate_settings',return_value=(Path('C:/PDMS'),self.options)),patch.object(pdms_sync,'inspect',return_value=[row]),patch.object(pdms_sync,'run',side_effect=lambda *args:native_files(args[-1])):
            first=pdms_sync.pull(self.service,self.client.app.state.tasks,self.project,[row['ref']])
        # A previous application version may have imported complete bundles without state rows.
        with self.service.store.connection() as db:db.execute("DELETE FROM entities WHERE kind='pdms-pipeline-sync'")
        state=PdmsSyncState(self.service.store,self.project)
        self.assertEqual(state.listing([row])[row['ref']]['status'],'synced')
        other=PdmsSyncState(self.service.store,dict(self.project,pdms_source={'project':'OTHER','mdb':'/SAMPLE'}))
        self.assertEqual(other.listing([row])[row['ref']]['status'],'pending')
        with self.service.store.connection() as db:db.execute('DELETE FROM jobs WHERE id=?',(first['items'][0]['id'],))
        self.assertEqual(state.listing([row])[row['ref']]['status'],'pending')

    def test_progress_concurrent_sync_and_restart_recovery(self):
        from app.services.pdms_sync_state import PdmsSyncState,recover_syncs
        state=PdmsSyncState(self.service.store,self.project)
        row=dict(name='/TEST',ref='=1/2',site='/S',zone='/Z')
        state.begin([row])
        self.assertEqual(state.listing([row])[row['ref']]['phase'],'queued')
        from app.domain.models import ConflictError
        with self.assertRaises(ConflictError):state.begin([row])
        state.update(row,status='syncing',phase='exporting')
        self.assertEqual(state.listing([row])[row['ref']]['phase'],'exporting')
        recover_syncs(self.service.store)
        restored=PdmsSyncState(self.service.store,self.project).listing([row])[row['ref']]
        self.assertEqual(restored['status'],'failed')
        self.assertIn('服务重启',restored['error'])
        state.begin([row])
        self.assertEqual(state.listing([row])[row['ref']]['error'],'')

    def test_unexpected_failure_clears_running_and_waiting_states(self):
        from app.services.pdms_sync_state import PdmsSyncState
        rows=[dict(name='/TEST',ref='=1/2',site='/S',zone='/Z'),dict(name='/TEST2',ref='=1/3',site='/S',zone='/Z')]
        with patch.object(pdms_sync,'validate_settings',return_value=(Path('C:/PDMS'),self.options)),patch.object(pdms_sync,'inspect',return_value=rows),patch.object(pdms_sync,'run',side_effect=RuntimeError('unexpected')):
            with self.assertRaises(RuntimeError):pdms_sync.pull(self.service,self.client.app.state.tasks,self.project,[r['ref'] for r in rows])
        self.assertEqual({s['status'] for s in PdmsSyncState(self.service.store,self.project).listing(rows).values()},{'failed'})

    def test_original_options_override_engine_options_but_empty_binding_inherits(self):
        from app.services.projects import ProjectInput
        self.service.settings.value['options']='C:/engine.met'
        self.assertEqual(pdms_sync.settings(self.service,self.project)['options'],'C:/engine.met')
        project=self.service.projects.save(ProjectInput(name='Original',pdms_source={'project':'SAM','mdb':'/SAMPLE','options':'C:/designer.met'}))
        self.assertEqual(pdms_sync.settings(self.service,project)['options'],'C:/designer.met')
