import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
from app.domain.models import InputError
from app.main import create_app
from app.services import pdms_sync
from tests.fixtures import bundle, idf


def native_transfer(directory):
    (directory/'drawing.idf').write_bytes(idf())
    (directory/'engine.log').write_text('The following drawings /TEST\nPlotted\n', encoding='utf-8')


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

    def test_saved_connection_controls_imported_idf_sync_and_later_redraw(self):
        from app.services.job_execution import restore_job
        from tests.test_native_bundle import native_files

        install = Path('C:/PDMS')
        endpoint = '/api/settings/connections'
        with (patch.dict(os.environ, {'PDMS_PASSWORD': ''}),
              patch('app.services.settings.validate_settings', return_value=(install, self.options)),
              patch('app.services.settings.protect', side_effect=lambda value, decrypt=False: value[::-1])):
            body = dict(install=str(install), options=str(self.options), name='本机常用', project='SAM',
                        mdb='/SAMPLE', user='SYSTEM', password='first-test-password')
            response = self.client.put(endpoint, json=body)
            self.assertEqual(response.status_code, 200, response.text)
            default, = response.json()['connections']
            response = self.client.put(endpoint, json=dict(body, name='工程连接', project='ABC', mdb='/PIPING',
                                                          user='DESIGN', password='second-test-password'))
            self.assertEqual(response.status_code, 200, response.text)
            native = next(row for row in response.json()['connections'] if row['project'] == 'ABC')
            invalid = self.client.put(endpoint, json={'password': body['password']})
            self.assertEqual(invalid.status_code, 422)
            self.assertNotIn(body['password'], invalid.text)
            project = self.client.post('/api/projects', json={
                'name': '同步连接测试', 'pdms_source': {'connection_id': native['id']},
            }).json()
            self.assertEqual(project['pdms_source']['user'], 'DESIGN')

            calls = []

            def run(installation, module, values, password, macro, directory):
                calls.append((module, values['project'], values['mdb'], values['user'], password))
                if module == 'Design':
                    (directory/'model.xml').write_text('<model><pipe><name>/TEST</name><ref>=1/2</ref>'
                        '<site>/S</site><zone>/Z</zone></pipe></model>', encoding='utf-8')
                else:
                    native_transfer(directory)
                return 0, 0.1

            project_api = f'/api/projects/{project["id"]}'
            with (patch.object(pdms_sync, 'validate_connection', return_value=install),
                  patch.object(pdms_sync, 'validate_settings', return_value=(install, self.options)),
                  patch.object(pdms_sync, 'run_batch', side_effect=run)):
                result = self.client.post(project_api+'/pdms/pull', json={'refs': ['=1/2']})
            self.assertEqual(result.status_code, 200, result.text)
            result = result.json()
            self.assertEqual(result['failed'], [])
            job = self.service.store.get(result['items'][0]['id'])
            self.assertEqual(job['source_origin']['connection_id'], native['id'])
            expected_login = ('ABC', '/PIPING', 'DESIGN', 'second-test-password')
            self.assertEqual(calls, [(module, *expected_login) for module in ('Design', 'IsoDraft')])

            def render(data, pipeline, values, password, directory, **options):
                calls.append(('draw', values['project'], values['mdb'], values['user'], password))
                if pipeline == job['name'] and options.get('source_options'):
                    self.assertEqual(options['source_options'], self.options.read_bytes())
                directory.mkdir(parents=True)
                native_files(directory)
                return [], {}

            imported = self.service.create('restore', [('TEST.idf', idf())], project_id=project['id'])
            unbound = self.service.create('restore', [('TEST.idf', idf())], project_id='default')
            with patch('app.services.job_execution.engine_workspace_root', return_value=self.options.parent/'drawing'):
                restore_job(self.service, imported, render)
                self.assertEqual(calls[-1], ('draw', *expected_login))
                self.assertEqual(self.client.put(f'{endpoint}/{native["id"]}/default').status_code, 200)
                restore_job(self.service, unbound, render)
                self.assertEqual(calls[-1], ('draw', *expected_login))
                self.assertEqual(self.client.put(f'{endpoint}/{default["id"]}/default').status_code, 200)
                rebound = self.client.put(project_api, json={'name': project['name'], 'revision': project['revision'],
                                            'pdms_source': {'connection_id': default['id']}})
                self.assertEqual(rebound.status_code, 200, rebound.text)
                restore_job(self.service, job, render)
                self.assertEqual(calls[-1], ('draw', *expected_login))
                restore_job(self.service, imported, render)
                self.assertEqual(calls[-1], ('draw', 'SAM', '/SAMPLE', 'SYSTEM', 'first-test-password'))

    def test_installed_projects_expose_local_display_names_with_login_codes(self):
        root = self.options.parent
        self.service.settings.value['install'] = str(root)
        environment = {'SAM000': str(root), 'SAM000ID': 'Sample', 'TST000': str(root),
                       'MIS000': str(root/'missing'), 'MIS000ID': 'Unavailable'}
        with patch('app.engines.pdms.validate_install', return_value=root), \
             patch('app.engines.pdms_environment.project_environment', return_value=environment):
            response = self.client.get('/api/pdms-projects')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['items'], [{'code': 'SAM', 'name': 'Sample'}, {'code': 'TST', 'name': 'TST'}])

    def test_connection_deletion_keeps_original_source_and_finds_a_matching_account(self):
        connection_url = '/api/settings/connections'
        with (patch.dict(os.environ, {'PDMS_PASSWORD': ''}),
              patch('app.services.settings.protect', side_effect=lambda value, decrypt=False: value[::-1]),
              patch('app.services.settings.validate_settings', return_value=(Path('C:/PDMS'), self.options))):
            identity = dict(project='TST', mdb='/PIPING', user='DESIGN')
            setup = dict(identity, install='C:/PDMS', name='项目连接', password='old-test-password')
            first = self.client.put(connection_url, json=setup).json()['connections'][-1]['id']
            second = self.client.put(connection_url, json=dict(setup, name='同账号连接', password='active-password')).json()['connections'][-1]['id']
            self.client.put(f'{connection_url}/{first}/default')
            response = self.client.post('/api/projects', json={
                'name': '保留已绑定项目', 'pdms_source': {'connection_id': first},
            })
            self.assertEqual(response.status_code, 201, response.text)
            project = response.json()
            job = self.service.create('restore', [('TEST.idf', idf())], project_id=project['id'])
            origin = dict(identity, kind='pdms', format='idf', connection_id=first, ref='=1/2')
            self.service.store.mutate(job['id'], lambda row: row.update(source_origin=origin))

            usage = self.client.get(f'{connection_url}/{first}/usage').json()
            self.assertEqual((usage['projects'], usage['synced_pipelines']), (1, 1))
            self.assertTrue(usage['matching_connection_available'])
            self.assertIn(second, {row['id'] for row in usage['replacements']})
            removed = self.client.request('DELETE', f'{connection_url}/{first}', json={
                'expected_default_id': first, 'replacement_id': second,
            })
            self.assertEqual(removed.status_code, 200, removed.text)
            self.assertEqual(self.service.projects.get(project['id'])['pdms_source']['connection_id'], first)
            self.assertEqual(self.service.store.get(job['id'])['source_origin'], origin)
            self.assertEqual(self.service.settings.password(origin), 'active-password')
            usage = self.client.get(f'{connection_url}/{second}/usage').json()
            self.assertEqual((usage['projects'], usage['synced_pipelines']), (1, 1))
            self.assertFalse(usage['matching_connection_available'])

    def test_native_inventory_filters_templates_and_discards_temporary_data(self):
        directories = []
        def native(*args):
            directory = args[-1]; directories.append(directory)
            (directory/'model.xml').write_text('<model><pipe><name>/P-01</name><ref>=1/2</ref><site>/SITE</site><zone>/ZONE</zone><spec-purpose>PIPE</spec-purpose></pipe><pipe><name>/TEMPLATE</name><ref>=3/4</ref><spec-purpose>PIPE</spec-purpose></pipe></model>',encoding='utf-8')
        with patch.object(pdms_sync,'validate_connection',return_value=Path('C:/PDMS')), patch.object(pdms_sync,'run',side_effect=native):
            response = self.client.post(f'/api/projects/{self.project["id"]}/pdms/read')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['source_format'],'idf')
        self.assertEqual(response.json()['inventory_scope'], 'site-zone-pipe')
        row=response.json()['items'][0]
        self.assertEqual({k:v for k,v in row.items() if k!='sync'},
                         {'name':'/P-01','ref':'=1/2','site':'/SITE','zone':'/ZONE',
                          'site_ref':'','zone_ref':'','zone_discipline':'unknown','discipline':'piping'})
        self.assertEqual(row['sync']['status'],'pending')
        self.assertTrue(all(not directory.exists() for directory in directories))

    def test_model_read_and_export_use_compatible_paths_with_unicode_user_temp(self):
        root = self.options.parent
        user_temp = root / '中文用户名' / 'Temp'
        shared_data = root / 'ProgramData'
        user_temp.mkdir(parents=True)
        shared_data.mkdir()
        runs = []

        def native(service, project, values, install, module, macro, directory):
            self.assertTrue(directory.is_relative_to(shared_data), directory)
            self.assertTrue(str(directory).isascii())
            runs.append(module)
            if module == 'Design':
                destination = directory / 'model.xml'
                self.assertIn(destination.as_posix(), macro.read_text(encoding='utf-8'))
                destination.write_text(
                    '<model><pipe><name>/TEST</name><ref>=1/2</ref><site>/S</site>'
                    '<zone>/Z</zone></pipe></model>', encoding='utf-8')
            else:
                native_transfer(directory)

        with (patch.dict(os.environ, {'PDMS_ISO_ENGINE_ROOT': '', 'PROGRAMDATA': str(shared_data)}),
              patch('tempfile.tempdir', str(user_temp)),
              patch.object(pdms_sync, 'validate_connection', return_value=Path('C:/PDMS')),
              patch.object(pdms_sync, 'validate_settings', return_value=(Path('C:/PDMS'), self.options)),
              patch.object(pdms_sync, 'run', side_effect=native)):
            result = pdms_sync.pull(self.service, self.client.app.state.tasks, self.project, ['=1/2'])
        self.assertEqual(runs, ['Design', 'IsoDraft'])
        self.assertEqual(result['failed'], [])
        self.assertEqual(len(result['items']), 1)

    def test_native_inventory_retains_all_disciplines_and_pulls_by_reference(self):
        records = (
            ('/P-01', '=1/1', '/ZONE', '<spec-purpose>TRAY</spec-purpose>'),
            ('/P-02', '=1/2', '/ZONE', '<spec-purpose>PIPE</spec-purpose>'
             '<branch><spec-purpose>HVAC</spec-purpose></branch>'),
            ('/P-03', '=1/3', '/ZONE', '<zone-function>Cable Tray</zone-function>'),
            ('/P-04', '=1/4', '/ZONE', '<zone-purpose>CABL</zone-purpose><spec-purpose>PIPE</spec-purpose>'),
            ('/P-05', '=1/5', '/ZONE', '<branch><spec-purpose>PIPE</spec-purpose></branch>'
             '<branch><spec-purpose>TRAY</spec-purpose></branch>'),
            ('/P-06', '=1/6', '/ZONE', '<spec-world-purpose>HVAC</spec-world-purpose>'),
            ('/P-07', '=1/7', '/ZONE', ''),
            ('/P-08', '=1/8', '/UNIT-02/CABLE_TRAY', '<spec-purpose>PIPE</spec-purpose>'),
            ('/CABLE-COOLING', '=1/9', '/ZONE', '<spec-purpose>PIPE</spec-purpose>'),
            ('/P-10', '=1/10', '/ZONE', '<zone-function>Piping - above grade</zone-function>'),
            ('/P-11', '=1/11', '/ZONE', '<branch><spec-purpose>PIPE</spec-purpose></branch>'),
        )
        inventory = '<model>'+''.join(f'<pipe><name>{name}</name><ref>{ref}</ref><site>/SITE</site>'
                                     f'<site-ref>=5/1</site-ref><zone>{zone}</zone><zone-ref>=5/2</zone-ref>{metadata}</pipe>'
                                     for name, ref, zone, metadata in records)+'</model>'

        def native(*args):
            module, macro, directory = args[-3:]
            if module == 'Design':
                (directory/'model.xml').write_text(inventory, encoding='utf-8')
                return
            self.assertEqual(module, 'IsoDraft')
            self.assertIn('DETAIL PIPE =1/1\n', macro.read_text(encoding='gb18030'))
            raise InputError('PDMS 原生导出失败。')

        api = f'/api/projects/{self.project["id"]}/pdms'
        with (patch.object(pdms_sync, 'validate_connection', return_value=Path('C:/PDMS')),
              patch.object(pdms_sync, 'validate_settings', return_value=(Path('C:/PDMS'), self.options)),
              patch.object(pdms_sync, 'run', side_effect=native) as run):
            response = self.client.post(api+'/read')
            self.assertEqual(response.status_code, 200, response.text)
            by_ref = {row['ref']: row for row in response.json()['items']}
            self.assertEqual(set(by_ref), {ref for _, ref, _, _ in records})
            self.assertEqual(by_ref['=1/1']['discipline'], 'cable_tray')
            self.assertEqual(by_ref['=1/3']['discipline'], 'cable_tray')
            self.assertEqual(by_ref['=1/4']['zone_discipline'], 'electrical')
            self.assertEqual(by_ref['=1/4']['discipline'], 'mixed')
            self.assertEqual(by_ref['=1/5']['discipline'], 'mixed')
            self.assertEqual(by_ref['=1/6']['discipline'], 'hvac')
            self.assertEqual(by_ref['=1/7']['discipline'], 'unknown')
            self.assertEqual(by_ref['=1/8']['discipline'], 'piping')
            self.assertEqual(by_ref['=1/8']['site_ref'], '=5/1')
            self.assertEqual(by_ref['=1/8']['zone_ref'], '=5/2')
            attempted = self.client.post(api+'/pull', json={'refs': ['=1/1']})
            self.assertEqual(attempted.status_code, 200, attempted.text)
            self.assertEqual([row['ref'] for row in attempted.json()['failed']], ['=1/1'])
            rejected = self.client.post(api+'/pull', json={'refs': ['=9/999']})
            self.assertEqual(rejected.status_code, 400, rejected.text)
            self.assertIn('当前 MDB 的模型树', rejected.json()['detail'])
            self.assertEqual(run.call_count, 4)

    def test_native_pull_reuses_hierarchy_replaces_current_and_reports_export_failure(self):
        inventory = [dict(name='/TEST',ref='=1/2',site='/S',zone='/Z'),dict(name='/BROKEN',ref='=1/3',site='/S',zone='/Z')]
        def native(*args):
            macro, directory = args[-2:]
            script = macro.read_text(encoding='gb18030')
            self.assertEqual((directory/'options.met').read_bytes(), b'OPTIONS DEFAULT\nSIZE A2\n')
            self.assertIn(f'$M "{(directory/"options.met").as_posix()}"', script)
            if 'DETAIL PIPE =1/3\n' in script:
                self.assertIn('DETAIL PIPE =1/2\n', script)
                self.assertIn('HANDLE ANY', script)
                native_transfer(directory/'pipe-0')
                (directory/'engine.log').write_text('PDMS_ISO_DETAIL_0\nThe following drawings /TEST\nPlotted\n'
                    'PDMS_ISO_DETAIL_1\n(33:195) BRANCH /BROKEN/B1 is not in the network\nPDMS_ISO_DETAIL_END\n', encoding='utf-8')
                (directory/'pipe-1'/'isodraft-messages.txt').write_text(
                    '(98:765) ERROR - Missing native catalogue property for /BROKEN/FIT1\n', encoding='utf-8')
            else:
                native_transfer(directory)
        with patch.object(pdms_sync,'validate_settings',return_value=(Path('C:/PDMS'),self.options)), patch.object(pdms_sync,'inspect',return_value=inventory), patch.object(pdms_sync,'run',side_effect=native) as engine:
            first = pdms_sync.pull(self.service,self.client.app.state.tasks,self.project,['=1/2'])
            second = pdms_sync.pull(self.service,self.client.app.state.tasks,self.project,['=1/2','=1/3'])
        self.assertEqual(engine.call_count, 2)
        self.assertEqual(len(second['items']),1)
        self.assertEqual(second['failed'][0]['name'],'/BROKEN')
        self.assertNotEqual(first['items'][0]['id'],second['items'][0]['id'])
        self.assertEqual(len(self.service.store.list()),1)
        self.assertEqual(len(self.service.store.entities('drawing-site')),1)
        self.assertEqual(len(self.service.store.entities('drawing-zone')),1)
        self.assertEqual(self.service.store.list()[0]['hierarchy']['zone_name'],'Z')
        saved=self.service.store.list()[0]
        self.assertEqual(saved['mode'],'restore')
        self.assertEqual(saved['drawing_template'],'source')
        self.assertEqual(saved['pages'], [])
        self.assertEqual(second['source_format'],'idf')
        self.assertEqual(second['sync']['=1/2']['status'],'synced')
        self.assertEqual(second['sync']['=1/3']['status'],'failed')
        self.assertIn('/BROKEN/B1',second['failed'][0]['error'])
        self.assertIn('(98:765) ERROR - Missing native catalogue property for /BROKEN/FIT1',second['failed'][0]['error'])
        self.assertEqual(second['sync']['=1/2']['batch_id'],second['sync']['=1/3']['batch_id'])
        with patch.object(pdms_sync,'run',side_effect=AssertionError('Status must not start PDMS')):
            states=self.client.get(f'/api/projects/{self.project["id"]}/pdms/status').json()['items']
        self.assertEqual(states['=1/2']['status'],'synced')
        self.assertTrue(states['=1/2']['available'])
        self.assertEqual(states['=1/3']['error'],second['failed'][0]['error'])
        log=self.client.get(f'/api/projects/{self.project["id"]}/pdms/log',params={'ref':'=1/2'})
        self.assertEqual(log.status_code,200)
        self.assertIn('/TEST',log.text)
        self.assertNotIn('/BROKEN',log.text)
        self.assertEqual(self.client.get(f'/api/projects/default/pdms/log',params={'ref':'=1/2'}).status_code,400)

        self.assertEqual(saved['source_origin']['format'],'idf')
        self.assertEqual(saved['source_origin']['options_file'], str(self.options))
        before={p.name:p.read_bytes() for p in (self.service.store.directory(saved['id'])/'uploads').iterdir()}
        self.assertEqual(before, {'drawing.idf': idf()})
        task=self.client.app.state.tasks.get(saved['task_id'])
        tasks=self.client.app.state.tasks
        original_options = self.options.read_bytes()
        self.options.write_bytes(b'OPTIONS DEFAULT\nSIZE A3\n')

        def restore(data, pipeline, settings, password, directory, **options):
            from tests.test_native_bundle import native_files

            self.assertEqual(data, idf())
            self.assertEqual((pipeline, settings['project'], settings['mdb']), ('TEST', 'SAM', '/SAMPLE'))
            self.assertEqual(settings['install'], str(Path('C:/PDMS')))
            self.assertEqual(options['source_options'], original_options)
            self.assertEqual(options['template_id'], 'source')
            directory.mkdir(parents=True)
            native_files(directory)
            return [], {}

        with (patch('app.services.jobs.validate_connection'),
              patch.object(self.service.settings, 'password', return_value='configured'),
              patch('app.services.jobs.restore_idf',side_effect=restore) as engine):
            tasks.submit(task['id'],'draw',task['revision']);tasks.execute(task['id'],'draw')
            engine.assert_called_once()
        current=self.service.store.get(saved['id'])
        self.assertIsNotNone(current['result'],current.get('error'))
        self.assertEqual(before,{p.name:p.read_bytes() for p in (self.service.store.directory(saved['id'])/'uploads').iterdir()})

    def test_read_returns_original_engine_error_on_native_exit_failure(self):
        diagnostic = '(96:818) ERROR - Access denied for native model database'

        def native(*args):
            (args[-1]/'engine.log').write_text(diagnostic+'\n', encoding='utf-8')
            return 1, 0.1

        with (patch.object(pdms_sync, 'validate_connection', return_value=Path('C:/PDMS')),
              patch.object(pdms_sync, 'run_batch', side_effect=native)):
            response = self.client.post(f'/api/projects/{self.project["id"]}/pdms/read')
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn(diagnostic, response.json()['detail'])

    def test_upload_and_native_sync_replace_the_same_pipeline_only_within_its_zone(self):
        from tests.test_native_bundle import native_files

        project_id = self.project['id']
        site = self.client.post('/api/drawing-tree/sites', json={'name': 'S', 'project_id': project_id}).json()
        zone, other_zone = [self.client.post('/api/drawing-tree/zones', json={'name': name, 'site_id': site['id']}).json()['id']
                            for name in ('Z', 'OTHER')]
        row = dict(name='/TEST', ref='=1/2', site='/S', zone='/Z')

        def upload(zone_id):
            response = self.client.post('/api/tasks', data={'mode': 'restore', 'project_id': project_id,
                                        'zone_id': zone_id, 'allow_partial': 'true'},
                                        files=[('files', ('renamed.idf', idf()))])
            self.assertEqual(response.status_code, 201, response.text)
            return response.json()['task']['pipelines'][0]['id']

        def active_ids():
            return {job['id'] for job in self.service.store.list()}

        other = upload(other_zone)
        original = upload(zone)
        current = upload(zone)
        self.assertNotEqual(original, current)
        self.assertEqual(active_ids(), {current, other})
        with (patch.object(pdms_sync, 'validate_settings', return_value=(Path('C:/PDMS'), self.options)),
              patch.object(pdms_sync, 'inspect', return_value=[row]),
              patch.object(pdms_sync, 'run', side_effect=lambda *args: native_files(args[-1]))):
            response = self.client.post(f'/api/projects/{project_id}/pdms/pull', json={'refs': [row['ref']]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['failed'], [])
        synced, = response.json()['items']
        self.assertNotEqual(synced['id'], current)
        self.assertEqual(active_ids(), {synced['id'], other})
        latest = upload(zone)
        self.assertEqual(active_ids(), {latest, other})

    def test_project_choice_overrides_shared_uploaded_template(self):
        from app.api import pdms_template_routes

        standard = self.options.parent/'SAMISO'/'std'
        standard.mkdir(parents=True)
        project_option = standard/'Shop.MET'
        project_option.write_bytes(b'OPTIONS DEFAULT\nSIZE A3\n')
        (standard/'notes.txt').touch()
        contents = b'OPTIONS DEFAULT\nSIZE A2\n'
        upload = self.client.post('/api/pdms-templates', files={'file': ('Common.met', contents)})
        self.assertEqual(upload.status_code, 201, upload.text)
        template = upload.json()
        self.assertEqual(self.client.get(f'/api/pdms-templates/{template["id"]}/file').content, contents)
        profile = self.client.post('/api/profiles', json={'name': 'Shared defaults', 'pdms_template_id': template['id']}).json()
        response = self.client.put(f'/api/projects/{self.project["id"]}', json={
            'name': self.project['name'], 'revision': self.project['revision'], 'profile_id': profile['id'],
            'pdms_source': {'project': 'SAM', 'mdb': '/SAMPLE', 'option_name': ''}})
        self.assertEqual(response.status_code, 200, response.text)
        inherited = response.json()
        install = self.options.parent
        with (patch.dict(os.environ, {'SAMISO': str(standard.parent)}),
              patch.object(pdms_template_routes, 'validate_install', return_value=install),
              patch.object(pdms_sync, 'validate_connection', return_value=install)):
            options = self.client.get('/api/pdms-templates/project', params={'project': 'SAM'}).json()['items']
            self.assertEqual(options, [{'name': 'Shop.MET'}])
            _, name, data = pdms_sync.selected_options(self.service, inherited, pdms_sync.settings(self.service, inherited))
            self.assertEqual((name, data), ('Common.met', contents))
            chosen = dict(inherited, pdms_source=dict(inherited['pdms_source'], option_name='Shop.MET'))
            _, name, data = pdms_sync.selected_options(self.service, chosen, pdms_sync.settings(self.service, chosen))
            self.assertEqual((name, data), (str(project_option), project_option.read_bytes()))
        templates = self.client.get('/api/pdms-templates').json()['items']
        self.assertEqual(templates[0]['profile_count'], 1)
        self.assertEqual(self.client.delete(f'/api/pdms-templates/{template["id"]}').status_code, 409)

    def test_upload_overwrites_same_name_in_template_store_and_preserves_binding(self):
        endpoint = '/api/pdms-templates'
        old_options = b'OPTIONS DEFAULT\nSIZE A2\n'
        new_options = b'OPTIONS DEFAULT\nSIZE A3\nCUTTINGLIST ON\n'
        uploaded = self.client.post(endpoint, files={'file': ('项目图框.met', old_options)})
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        template_id = uploaded.json()['id']
        profile = self.client.post('/api/profiles', json={
            'name': 'Default native template', 'pdms_template_id': template_id,
        }).json()
        bound = self.client.put(f'/api/projects/{self.project["id"]}', json={
            'name': self.project['name'], 'revision': self.project['revision'],
            'profile_id': profile['id'], 'pdms_source': self.project['pdms_source'],
        })
        self.assertEqual(bound.status_code, 200, bound.text)

        replaced = self.client.post(endpoint, files={'file': ('项目图框.MET', new_options)})
        self.assertEqual(replaced.status_code, 200, replaced.text)
        self.assertEqual(replaced.json()['id'], template_id)
        self.assertEqual(replaced.json()['size'], len(new_options))
        self.assertEqual(replaced.json()['profile_count'], 1)
        self.assertTrue(replaced.json()['replaced'])
        listed = self.client.get(endpoint).json()['items']
        self.assertEqual([item['id'] for item in listed], [template_id])
        stored_file, = (self.service.store.root / 'pdms-templates').glob('*.met')
        self.assertEqual(stored_file.read_bytes(), new_options)
        self.assertEqual(self.service.profiles.get(profile['id'])['pdms_template_id'], template_id)
        project = self.service.projects.get(self.project['id'])
        self.assertEqual(project['pdms_template_id'], template_id)

        invalid = self.client.post(endpoint, files={'file': ('项目图框.met', b'UNSUPPORTED OPTION\n')})
        self.assertEqual(invalid.status_code, 400, invalid.text)
        self.assertEqual(self.client.get(f'{endpoint}/{template_id}/file').content, new_options)
        self.assertEqual(stored_file.read_bytes(), new_options)
        with patch.object(pdms_sync, 'validate_connection', return_value=self.options.parent):
            _, filename, data = pdms_sync.selected_options(
                self.service, project, pdms_sync.settings(self.service, project))
        self.assertEqual((filename, data), ('项目图框.met', new_options))

    def test_incomplete_resync_retains_the_current_native_drawing(self):
        from tests.test_native_bundle import native_files
        inventory=[dict(name='/TEST',ref='=1/2',site='/S',zone='/Z',branches=[dict(name='/B1',ref='=1/3')])]
        def native(*args):native_files(args[-1])
        with patch.object(pdms_sync,'validate_settings',return_value=(Path('C:/PDMS'),self.options)),patch.object(pdms_sync,'inspect',return_value=inventory),patch.object(pdms_sync,'run',side_effect=native):
            first=pdms_sync.pull(self.service,self.client.app.state.tasks,self.project,['=1/2'])
        key=first['items'][0]['id'];before=self.service.store.get(key)
        def incomplete(*args):
            self.assertIn('DETAIL PIPE =1/2', args[-2].read_text(encoding='gb18030'))
            (args[-1]/'drawing.idf').write_bytes(idf())
            (args[-1]/'engine.log').write_text('(33:194) Starting to detail PIPE /TEST\n',encoding='utf-8')
        with patch.object(pdms_sync,'validate_settings',return_value=(Path('C:/PDMS'),self.options)),patch.object(pdms_sync,'inspect',return_value=inventory),patch.object(pdms_sync,'run',side_effect=incomplete):
            result=pdms_sync.pull(self.service,self.client.app.state.tasks,self.project,['=1/2'])
        self.assertEqual(result['items'],[])
        self.assertEqual(len(result['failed']),1)
        self.assertIn('未完成整线出图校验', result['failed'][0]['error'])
        self.assertEqual(self.service.store.get(key),before)
        state=result['sync']['=1/2']
        self.assertEqual(state['status'],'failed')
        self.assertTrue(state['available'])
        self.assertEqual(state['last_synced_at'],before['source_origin']['exported_at'])

    def test_sync_rejects_native_geometry_failure_even_with_output_and_continues_batch(self):
        from tests.test_native_bundle import native_files

        bad = dict(name='/TEST', ref='=1/2', site='/S', zone='/Z')
        good = dict(bad, name='/OK', ref='=1/3')
        diagnostics = ('********** DATA FAULT, DOUBLEBACK PIPE **********\n'
                       'ERROR detected in pipe /TEST\n'
                       '(35:1019) Fittings overlap which cannot be cut back\n')

        def native(*args):
            macro, directory = args[-2:]
            script = macro.read_text(encoding='gb18030')
            if 'PDMS_ISO_DETAIL_0' not in script:
                native_files(directory)
                return
            for index, row in enumerate((bad, good)):
                folder = directory/f'pipe-{index}'
                native_files(folder)
                (folder/'drawing.idf').write_bytes(idf().replace(b'TEST', row['name'][1:].encode('ascii')))
            (directory/'engine.log').write_text(
                'PDMS_ISO_DETAIL_0\nThe following drawings /TEST\nPlotted\n'
                'PDMS_ISO_DETAIL_1\nThe following drawings /OK\nPlotted\nPDMS_ISO_DETAIL_END\n', encoding='utf-8')
            if 'DETAIL PIPE =1/2' in script:
                (directory/'pipe-0'/'isodraft-messages.txt').write_text(diagnostics, encoding='utf-8')

        endpoint = f'/api/projects/{self.project["id"]}/pdms'
        with (patch.object(pdms_sync, 'validate_settings', return_value=(Path('C:/PDMS'), self.options)),
              patch.object(pdms_sync, 'inspect', return_value=[bad, good]),
              patch.object(pdms_sync, 'run', side_effect=native)):
            initial = self.client.post(endpoint+'/pull', json={'refs': [bad['ref']]})
            self.assertEqual(initial.status_code, 200, initial.text)
            before = self.service.store.get(initial.json()['items'][0]['id'])
            response = self.client.post(endpoint+'/pull', json={'refs': [bad['ref'], good['ref']]})

        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual([item['name'] for item in result['items']], ['OK'])
        failed, = result['failed']
        self.assertEqual(failed['ref'], bad['ref'])
        self.assertIn('管件重叠且无法退让（35:1019）', failed['error'])
        self.assertIn('管段折返（DOUBLEBACK PIPE）', failed['error'])
        self.assertEqual(self.service.store.get(before['id']), before)
        self.assertEqual(result['sync'][bad['ref']]['status'], 'failed')
        self.assertTrue(result['sync'][bad['ref']]['available'])
        accepted = self.service.store.get(result['items'][0]['id'])
        self.assertEqual([item['name'] for item in accepted['inputs']], ['drawing.idf'])
        self.assertEqual(accepted['pages'], [])
        log = self.client.get(endpoint+'/log', params={'ref': bad['ref']})
        self.assertEqual(log.status_code, 200, log.text)
        for line in diagnostics.splitlines():
            self.assertIn(line, log.text)
        self.assertNotIn('drawings /OK', log.text)

    def test_disconnected_native_pipe_reports_engine_error_and_retains_whole_copy(self):
        from tests.test_native_bundle import native_files

        branches = [dict(name='/B01', ref='=1/3'), dict(name='/B02', ref='=1/4')]
        row = dict(name='/TEST', ref='=1/2', site='/S', zone='/Z', branches=branches)
        diagnostics = '(33:195) BRANCH /B02 is not in the network\n(33:160) PIPE /TEST will not be detailed'
        endpoints = f'/api/projects/{self.project["id"]}/pdms'
        fail = True

        def native(*args):
            macro, directory = args[-2:]
            script = macro.read_text(encoding='gb18030')
            self.assertIn('DETAIL PIPE =1/2', script)
            self.assertNotIn('DETAIL BRANCH', script)
            native_files(directory)
            if fail:
                # PDMS can leave files behind even when the whole pipe failed.
                (directory/'engine.log').write_text(diagnostics+'\n', encoding='utf-8')

        def sync():
            response = self.client.post(endpoints+'/pull', json={'refs': [row['ref']]})
            self.assertEqual(response.status_code, 200, response.text)
            return response.json()

        with (patch.object(pdms_sync, 'validate_settings', return_value=(Path('C:/PDMS'), self.options)),
              patch.object(pdms_sync, 'inspect', return_value=[row]),
              patch.object(pdms_sync, 'run', side_effect=native) as engine):
            initial = sync()
            self.assertEqual(initial['items'], [])
            self.assertEqual(initial['sync'][row['ref']]['status'], 'failed')
            self.assertIn(diagnostics, initial['failed'][0]['error'])
            self.assertEqual(self.service.store.list(), [])
            self.assertEqual(engine.call_count, 1)
            log = self.client.get(endpoints+'/log', params={'ref': row['ref']})
            self.assertEqual(log.status_code, 200)
            self.assertEqual(log.text.splitlines(), diagnostics.splitlines())

            fail = False
            item, = sync()['items']
            before = self.service.store.get(item['id'])

            fail = True
            failed = sync()
            self.assertEqual(failed['items'], [])
            self.assertIn(diagnostics, failed['failed'][0]['error'])
            self.assertEqual(engine.call_count, 3)
            self.assertEqual(self.service.store.list(), [before])
            status = self.client.get(endpoints+'/status').json()['items'][row['ref']]
            self.assertEqual(status['status'], 'failed')
            self.assertTrue(status['available'])
            self.assertEqual(status['last_synced_at'], before['source_origin']['exported_at'])

    def test_legacy_branch_assembly_is_rejected_and_files_are_retained(self):
        from app.services.jobs import Jobs
        from app.services.pdms_sync_state import PdmsSyncState

        store = self.service.store
        uploaded = self.service.create('restore', [('TEST.idf', idf())], project_id=self.project['id'])
        job = store.get(uploaded['id'])
        directory = store.directory(job['id'])
        previous_pdf = directory/'drawing.pdf'
        previous_pdf.write_bytes(b'previous drawing')
        identity = dict(name='/TEST', ref='=1/2', site='/S', zone='/Z')
        origin = dict(identity, kind='pdms', project='SAM', mdb='/SAMPLE', format='idf',
                      bundle={'files': job['inputs'], 'sections': [['/B01'], ['/B02']]})
        store.save(dict(job, source_origin=origin, status='completed', bundle_dir=str(directory),
                        pages=[{'number': 1}], result={'pages': 1}, artifact_dir=str(directory),
                        artifacts=['drawing.pdf'], idf_section_count=2, idf_sections=[[], []]))
        state = PdmsSyncState(store, self.project)
        state.update(identity, status='synced', phase='', error='')

        restarted = Jobs(store.root, start_worker=False)
        self.addCleanup(restarted.close)
        current = restarted.store.get(job['id'])
        self.assertEqual(current['status'], 'failed')
        self.assertIn('33:195', current['error'])
        self.assertNotIn('idf_section_count', current)
        self.assertEqual(current['pages'], [])
        self.assertIsNone(current['result'])
        self.assertEqual(previous_pdf.read_bytes(), b'previous drawing')
        self.assertEqual((directory/'source.idf').read_bytes(), idf())
        for operation, args in (
                (restarted.load_model, (current,)), (restarted.submit, (job['id'], 'draw', current['revision'])),
        ):
            with self.assertRaisesRegex(InputError, '33:195'):
                operation(*args)
        with self.assertRaises(InputError):
            restarted.artifact(job['id'], 'drawing.pdf')
        sync = state.listing()[identity['ref']]
        self.assertEqual(sync['status'], 'failed')
        self.assertFalse(sync['available'])
        self.assertIn('33:195', sync['error'])

    def test_whole_pipe_doubleback_retries_without_plotting(self):
        row = dict(name='/TEST', ref='=1/2', site='/S', zone='/Z')
        calls = []

        def native(*args):
            macro, directory = args[-2:]
            command = next(line for line in macro.read_text(encoding='gb18030').splitlines() if line.endswith('=1/2'))
            calls.append(command)
            (directory/'drawing.idf').write_bytes(idf())
            (directory/'engine.log').write_text('WARNING - Data fault, doubleback pipe!', encoding='utf-8')

        with (patch.object(pdms_sync, 'validate_settings', return_value=(Path('C:/PDMS'), self.options)),
              patch.object(pdms_sync, 'inspect', return_value=[row]),
              patch.object(pdms_sync, 'run', side_effect=native)):
            result = pdms_sync.pull(self.service, self.client.app.state.tasks, self.project, [row['ref']])
        self.assertEqual(calls, ['DETAIL PIPE =1/2', 'CHECK PIPE =1/2'])
        self.assertEqual(result['failed'], [])
        self.assertEqual(len(result['items']), 1)

    def test_old_branch_pictures_are_unavailable_as_whole_pipes(self):
        from app.services.pdms_sync_state import PdmsSyncState
        from tests.test_native_bundle import native_files

        project_id = self.project['id']
        site = self.client.post('/api/drawing-tree/sites', json={'name': 'S', 'project_id': project_id}).json()
        zone = self.client.post('/api/drawing-tree/zones', json={'name': 'Z', 'site_id': site['id']}).json()
        branch = dict(name='/B01', ref='=1/3')
        row = dict(name='/TEST', ref='=1/2', site='/S', zone='/Z')
        task = self.client.app.state.tasks.create(
            'paired', [(name.replace('TEST', 'B01'), data.replace(b'TEST', b'B01') if name.endswith('.idf') else data)
                       for name, data in bundle()], project_id, zone_id=zone['id'])
        store = self.service.store
        job = store.get(task['pipelines'][0]['id'])
        origin = dict(row, kind='pdms', project='SAM', mdb='/SAMPLE', branch=branch, branch_count=2,
                      format='idf+plt+hit', bundle={'pages': 2, 'files': job['inputs']})
        store.save(dict(job, source_origin=origin))
        record = store.entity('drawing-task', task['id'])
        store.put_entity('drawing-task', task['id'], dict(record, native_branch_count=2))
        source = PdmsSyncState(store, self.project)
        source.update(row, status='synced', phase='')

        status = source.listing()[row['ref']]
        self.assertEqual(status['status'], 'incomplete')
        self.assertFalse(status['available'])
        self.assertEqual(self.client.get(f"/api/drawing-tree/zones/{zone['id']}/pipelines").json()['total'], 0)
        scope = dict(project_id=project_id, kind='zone', node_id=zone['id'])
        self.assertEqual(self.client.post('/api/workspace/pipelines', json={'scope': scope}).json()['total'], 0)
        self.assertEqual(self.client.get('/api/tasks', params={'project_id': project_id}).json()['total'], 0)
        self.assertEqual(store.list()[0]['id'], job['id'])

        with (patch.object(pdms_sync, 'validate_settings', return_value=(Path('C:/PDMS'), self.options)),
              patch.object(pdms_sync, 'inspect', return_value=[row]),
              patch.object(pdms_sync, 'run', side_effect=lambda *args: native_files(args[-1]))):
            result = pdms_sync.pull(self.service, self.client.app.state.tasks, self.project, [row['ref']])
        self.assertEqual(result['failed'], [])
        self.assertEqual(result['sync'][row['ref']]['status'], 'synced')
        self.assertEqual([saved['name'] for saved in store.list()], ['TEST'])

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

    def test_deleting_pipeline_and_nodes_retires_only_their_sync_attempts(self):
        from app.services.pdms_sync_state import PdmsSyncState
        from tests.test_native_bundle import native_files

        good = dict(name='/TEST',ref='=1/2',site='/S',zone='/PIPES')
        unimported = dict(name='/TRAY',ref='=1/3',site='/S',zone='/TRAYS')
        outside = dict(name='/OTHER',ref='=1/4',site='/OTHER',zone='/Z')
        failed = dict(name='/BROKEN',ref='=1/5',site='/S',zone='/PIPES')
        with patch.object(pdms_sync,'validate_settings',return_value=(Path('C:/PDMS'),self.options)), \
             patch.object(pdms_sync,'inspect',return_value=[good]), patch.object(pdms_sync,'run',side_effect=lambda *args:native_files(args[-1])):
            imported = pdms_sync.pull(self.service,self.client.app.state.tasks,self.project,[good['ref']])
        job = self.service.store.get(imported['items'][0]['id'])
        state = PdmsSyncState(self.service.store,self.project)
        state.begin([good, unimported, outside, failed])
        for row in (good, unimported, outside, failed):
            state.update(row,status='failed',phase='',error='Test error')
            log = state.log_path(row['ref'])
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text('PDMS failure', encoding='utf-8')

        deletion = self.client.request('DELETE', f'/api/jobs/{job["id"]}',json={'revision':job['revision']})
        self.assertEqual(deletion.status_code,200,deletion.text)
        self.assertEqual(state.listing([good])[good['ref']]['status'],'pending')
        self.assertFalse(state.log_path(good['ref']).exists())
        self.assertEqual(state.listing([failed])[failed['ref']]['status'],'pending')
        self.assertFalse(state.log_path(failed['ref']).exists())

        tree = self.client.app.state.tree
        state.begin([failed])
        blocked = self.client.delete(f'/api/drawing-tree/zones/{job["zone_id"]}')
        self.assertEqual(blocked.status_code,409,blocked.text)
        state.update(failed,status='failed',phase='',error='Test failure')
        self.assertEqual(state.listing([failed])[failed['ref']]['error'],'Test failure')
        self.assertTrue(tree.delete('zone', job['zone_id'])['deleted'])
        self.assertEqual(state.listing([failed])[failed['ref']]['status'],'pending')
        self.assertEqual(state.listing([unimported])[unimported['ref']]['status'],'failed')
        self.assertTrue(tree.delete('site', job['site_id'])['deleted'])
        self.assertEqual(state.listing([unimported])[unimported['ref']]['status'],'pending')
        self.assertFalse(state.log_path(unimported['ref']).exists())
        self.assertEqual(state.listing([outside])[outside['ref']]['status'],'failed')

    def test_bulk_deletion_clears_old_failures_only_after_last_copy_in_native_zone(self):
        from app.services.pdms_sync_state import PdmsSyncState
        from tests.test_native_bundle import native_files

        good = dict(name='/TEST', ref='=1/2', site='/S', zone='/PIPES')
        retained = dict(good, name='/KEEP', ref='=1/3')
        failed = dict(good, name='/BROKEN', ref='=1/4')
        other_site = dict(failed, site='/OTHER', ref='=1/5')

        def native(*args):
            macro, directory = args[-2:]
            native_files(directory)
            if 'DETAIL PIPE =1/3' in macro.read_text(encoding='gb18030'):
                for path in directory.iterdir():
                    if path.suffix in {'.idf', '.hit', '.log'}:
                        path.write_bytes(path.read_bytes().replace(b'TEST', b'KEEP'))

        tasks = self.client.app.state.tasks
        with (patch.object(pdms_sync,'validate_settings',return_value=(Path('C:/PDMS'),self.options)),
              patch.object(pdms_sync,'inspect',return_value=[good, retained, failed, other_site]),
              patch.object(pdms_sync,'run',side_effect=native)):
            first, second = (pdms_sync.pull(self.service,tasks,self.project,[row['ref']])['items'][0]
                             for row in (good, retained))
        state = PdmsSyncState(self.service.store, self.project)
        state.begin([failed, other_site])
        for row in (failed, other_site):
            state.update(row, status='failed', error='Previous failure')
        other_mdb = PdmsSyncState(self.service.store, dict(self.project, pdms_source={'project':'SAM','mdb':'/OTHER'}))
        other_mdb.update(failed, status='failed', error='Different MDB')

        def preview(**scope):
            response = self.client.post('/api/workspace/pipelines/delete-preview', json={'scope': {
                **scope, 'project_id': self.project['id'],
            }})
            self.assertEqual(response.status_code, 200, response.text)
            return {key: response.json()[key] for key in ('scope', 'versions')}

        delete_url = '/api/workspace/pipelines/delete'
        partial = self.client.post(delete_url, json=preview(kind='pipelines', job_ids=[first['id']]))
        self.assertEqual(partial.status_code, 200, partial.text)
        self.assertEqual(state.listing([failed])[failed['ref']]['error'], 'Previous failure')
        plan = preview(kind='zone', node_id=self.service.store.get(second['id'])['zone_id'])
        state.begin([failed])
        blocked = self.client.post(delete_url, json=plan)
        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertEqual(self.service.store.get(second['id'])['name'], 'KEEP')
        state.update(failed, status='failed', error='After retry')
        log = state.log_path(failed['ref'])
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text('Old failure log', encoding='utf-8')
        removed = self.client.post(delete_url, json=plan)
        self.assertEqual(removed.status_code, 200, removed.text)

        with patch.object(pdms_sync,'inspect',return_value=[good, retained, failed, other_site]):
            response = self.client.post(f'/api/projects/{self.project["id"]}/pdms/read')
        by_ref = {row['ref']:row['sync'] for row in response.json()['items']}
        for row in (good, retained, failed):
            self.assertEqual(by_ref[row['ref']]['status'], 'pending')
            self.assertEqual(by_ref[row['ref']]['error'], '')
        self.assertFalse(log.exists())
        self.assertEqual(by_ref[other_site['ref']]['error'], 'Previous failure')
        self.assertEqual(other_mdb.listing([failed])[failed['ref']]['error'], 'Different MDB')

    def test_deleting_and_restoring_a_native_task_resets_its_sync_attempts(self):
        from app.services.pdms_sync_state import PdmsSyncState
        from tests.test_native_bundle import native_files

        good = dict(name='/TEST', ref='=1/2', site='/S', zone='/PIPES')
        failed = dict(good, name='/BROKEN', ref='=1/3')
        tasks = self.client.app.state.tasks
        with (patch.object(pdms_sync,'validate_settings',return_value=(Path('C:/PDMS'),self.options)),
              patch.object(pdms_sync,'inspect',return_value=[good, failed]),
              patch.object(pdms_sync,'run',side_effect=lambda *args:native_files(args[-1]))):
            imported = pdms_sync.pull(self.service,tasks,self.project,[good['ref']])['items'][0]
        state = PdmsSyncState(self.service.store, self.project)
        state.update(failed, status='failed', error='Previous failure')
        key = self.service.store.get(imported['id'])['task_id']
        task = tasks.get(key)
        deleted = tasks.delete(key, task['revision'])
        self.assertTrue(deleted['deleted_at'])
        self.assertEqual({row['status'] for row in state.listing([good, failed]).values()}, {'pending'})
        tasks.restore(key, deleted['revision'])
        self.assertEqual(state.listing([good, failed])[good['ref']]['status'], 'synced')
        self.assertEqual(state.listing([good, failed])[failed['ref']]['status'], 'pending')

    def test_deleted_legacy_site_does_not_display_previous_failures_in_pdms_catalogue(self):
        from app.services.pdms_sync_state import PdmsSyncState

        old_pipe = dict(name='/GONE',ref='=1/10',site='/S',zone='/PIPES')
        old_fail = dict(name='/TRAY',ref='=1/11',site='/S',zone='/TRAYS')
        current_fail = dict(name='/BROKEN',ref='=1/12',site='/S',zone='/PIPES')
        external_fail = dict(name='/UNRELATED',ref='=1/13',site='/OTHER',zone='/Z')
        state = PdmsSyncState(self.service.store, self.project)
        previous = '2000-01-01T00:00:00+00:00'
        state.update(old_pipe, status='synced', finished_at=previous)
        state.update(old_fail, status='failed', finished_at=previous, error='Old error')
        state.update(external_fail, status='failed', finished_at=previous, error='Other site')
        tree = self.client.app.state.tree
        tree.create('site', 'S', project_id=self.project['id'])
        for row in (old_pipe, old_fail):
            log = state.log_path(row['ref'])
            log.parent.mkdir(parents=True)
            log.write_text('Old log',encoding='utf-8')
        state.begin([current_fail])
        state.update(current_fail,status='failed',phase='',error='Current error')
        rows = [old_pipe,old_fail,current_fail,external_fail]
        with patch.object(pdms_sync,'inspect',return_value=rows):
            response = self.client.post(f'/api/projects/{self.project["id"]}/pdms/read')
        by_ref = {row['ref']:row['sync'] for row in response.json()['items']}
        for row in (old_pipe,old_fail):
            self.assertEqual(by_ref[row['ref']]['status'],'pending')
            self.assertFalse(by_ref[row['ref']]['log_available'])
            self.assertNotIn(row['ref'],state.records())
            self.assertFalse(state.log_path(row['ref']).exists())
        self.assertEqual(by_ref[current_fail['ref']]['error'],'Current error')
        self.assertEqual(by_ref[external_fail['ref']]['error'],'Other site')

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
