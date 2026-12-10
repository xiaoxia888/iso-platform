from copy import deepcopy
from pathlib import Path
import struct
from unittest import TestCase
from unittest.mock import patch

from app.domain.models import Hit, Pipeline, Plot, Sheet
from app.parsers.plt import parse_plt
from app.services.paired_weld_recovery import METHOD, REASONS, apply_recovery, verified_replay
from tests.fixtures import geometry, idf
from tests.test_native_joint_ports import filled_dot, sheet_for
from tests import test_workspace_scope


class ReplayEvidenceTests(TestCase):
    def test_synchronized_idf_keeps_recovery_for_the_verified_engine_pages(self):
        source = {'name': 'line.idf', 'sha256': 'idf'}
        generated = {'name': 'drawing.hit', 'sha256': 'hit'}
        location = {'page': 1, 'x_mm': 30, 'y_mm': 40, 'method': METHOD}
        row = {'weld_id': 'W', 'source': 'explicit', 'kind': 'bw', 'xyz_mm': [0, 0, 0],
               'component_ids': ['marker'], 'location': None}
        job = {'mode': 'restore', 'source_origin': {'kind': 'pdms', 'format': 'idf'},
               'inputs': [source], 'generated_inputs': [generated], 'weld_location_recovery': {
                   'inputs': [['drawing.hit', 'hit'], ['line.idf', 'idf']],
                   'welds': {'W': {'source': ['bw', 'explicit', [0, 0, 0], ['marker']], 'location': location}},
               }}
        apply_recovery(job, [row])
        self.assertEqual(row['location'], location)

        generated['sha256'] = 'changed'
        row['location'] = None
        apply_recovery(job, [row])
        self.assertIsNone(row['location'])
        self.assertNotIn('weld_location_recovery', job)

    def test_verified_explicit_weld_position_survives_adding_its_owners(self):
        original = {'page': 2, 'x_mm': 30, 'y_mm': 40, 'method': METHOD}
        job = {'mode': 'paired', 'inputs': [], 'weld_location_recovery': {
            'inputs': [], 'welds': {'W': {'source': ['bw', 'explicit', [0, 0, 0], ['marker']], 'location': original}},
        }}
        row = {'weld_id': 'W', 'source': 'explicit', 'kind': 'bw', 'xyz_mm': [0, 0, 0],
               'component_ids': ['marker', 'flange'], 'topology_port_mm': [0, .59, 0],
               'connection_ports': [{'component_id': 'marker', 'source': 'idf-explicit-weld'}],
               'location': {'page': 2, 'x_mm': 29, 'y_mm': 40, 'method': 'fallback'}}
        apply_recovery(job, [row])
        self.assertEqual(row['location'], original)

    def test_replay_requires_original_sheet_geometry_and_unique_ownership(self):
        paths = [[(29.5, 40), (30.5, 40)], [(30, 39.5), (30, 40.5)], [(29.9, 39.9), (30.3, 40.2)]]
        plot = Plot(100, 100, paths, [(a, b) for a, b in paths], 0)
        original = Sheet(1, 'original', plot, [Hit('A', '', (10, 10)), Hit('B', '', (70, 70)), Hit('C', '', (29.8, 40))])
        missing = {'weld_id': 'missing', 'xyz_mm': [0, 0, 0], 'location': None}
        located = {'weld_id': 'located', 'xyz_mm': [100, 0, 0], 'location': {'page': 1, 'x_mm': 70, 'y_mm': 70}}
        refs = {'missing': 'WELD_M', 'located': 'WELD_L'}
        model = Pipeline('TEST', 'native', [0]*140, (0, 0, 0), 'mm', [], {}, {}, [])

        for case, cause in [('unchanged', None), ('replaced_owner', None), ('missing_owner', 'layout'),
                            ('moved_anchor', 'layout'), ('owner_on_other_page', 'layout'),
                            ('geometry', 'geometry'), ('conflict', 'conflict')]:
            with self.subTest(case=case):
                replay = deepcopy(original)
                owners = {'missing': {'reference': 'C'}} if case != 'missing_owner' else {}
                if case in {'replaced_owner', 'missing_owner', 'moved_anchor', 'owner_on_other_page'}:
                    replay.hits.pop()
                    extra_path = [(1, 1), (2, 1)]
                    replay.plot.paths.append(extra_path)
                    replay.plot.segments.append(tuple(extra_path))
                replay.hits.append(Hit('WELD_M', '', (30, 40)))
                if case == 'moved_anchor':
                    replay.hits[1] = Hit('B', '', (70, 71))
                if case == 'geometry':
                    replay.plot.segments.pop()
                if case == 'conflict':
                    replay.hits.append(Hit('WELD_L', '', (30, 40)))
                replay_pages = [replay]
                if case == 'owner_on_other_page':
                    replay_pages.append(Sheet(2, 'another page', plot, [original.hits[2]]))
                locations, reasons = verified_replay(model, [original], replay_pages, refs, [missing, located], [missing],
                                                     locator_owners=owners)
                if cause:
                    self.assertEqual(locations, {})
                    self.assertEqual(reasons, {'missing': cause})
                else:
                    self.assertEqual(locations['missing']['method'], METHOD)
                    self.assertEqual(locations['missing']['x_mm'], 30)

    def test_explicit_weld_can_explain_the_added_replay_leader(self):
        tip = (30, 40)
        paths = [*filled_dot(*tip), [(30, 30), tip]]
        arrow = [[tip, (30, 54)], [tip, (29.5, 41.9)], [tip, (30.5, 41.9)]]
        original = sheet_for(paths, 'A', (10, 10))
        original.hits.append(Hit('B', '', (70, 70)))
        weld = {'weld_id': 'pending', 'source': 'explicit', 'kind': 'bw', 'xyz_mm': [0, 0, 0], 'location': None}
        references = {'pending': 'WELD_P'}
        model = Pipeline('TEST', 'native', [0]*140, (0, 0, 0), 'mm', [], {}, {}, [])

        for case in ('arrow', 'removed_stroke', 'extra_stroke', 'unverified_offset', 'component_owner'):
            with self.subTest(case=case):
                replay_paths = paths[1:] if case == 'removed_stroke' else paths
                replay = sheet_for([*replay_paths, *arrow], 'A', (10, 10))
                replay.hits += [Hit('B', '', (70, 70)), Hit('WELD_P', '', (29.1, 40))]
                if case == 'extra_stroke':
                    replay.plot.segments.append(((30, 40), (30.8, 40.8)))
                owner = {'pending': {'kind': 'elbow' if case == 'component_owner' else 'weld'}}
                offset = ((.9, 0), case != 'unverified_offset')
                with patch('app.services.paired_weld_recovery.infer_hit_offset', return_value=offset):
                    locations, reasons = verified_replay(model, [original], [replay], references, [weld], [weld],
                                                          locator_owners=owner)
                if case == 'arrow':
                    self.assertEqual(locations['pending']['method'], METHOD)
                    self.assertEqual((locations['pending']['x_mm'], locations['pending']['y_mm']), tip)
                else:
                    self.assertEqual(locations, {})
                    self.assertEqual(reasons, {'pending': 'geometry'})


class AutomaticRecoveryTests(TestCase):
    setUp = test_workspace_scope.WorkspaceScopeTests.setUp

    def paired_files(self, name):
        data = idf([geometry(120, (100, 0, 0), (100, 0, 0), skey='BW')]).replace(b'TEST', name.encode())
        words = (11, 4202, 5942, 3, 295, 400, 4, 305, 400,
                 3, 300, 395, 4, 300, 405, 3, 299, 399, 4, 303, 402, 1)
        plot = b'PDMS TEST PLOT  ' + struct.pack(f'>{len(words)}H', *words)
        return [(name+'.idf', data), (name+'.plt', plot), (name+'.hit', b"20.0 30.0 =1/1 'WELD'\n")]

    def paired(self, name, *, shifted=False, engine_error=None):
        files = self.paired_files(name)
        plot = files[1][1]
        def replay(_source, pipeline, _settings, _password, directory, *, welds, fit_material_code_column):
            self.assertEqual(pipeline, name)
            self.assertFalse(fit_material_code_column)
            self.assertFalse(directory.exists())
            if engine_error:
                raise engine_error
            pending = next(row for row in welds if not row['location'])
            reference = 'WELD_' + pending['weld_id']
            hits = [Hit('1/1', '', (20, 31 if shifted else 30)), Hit(reference, '', (30, 40))]
            return [Sheet(1, name, parse_plt(plot), hits)], {'weld_references': {pending['weld_id']: reference}}

        with (patch('app.services.paired_weld_recovery.validate_install'),
              patch('app.services.paired_weld_recovery.replay_settings', return_value={}),
              patch.object(self.service.settings, 'password', return_value='test'),
              patch('app.services.paired_weld_recovery.restore_idf', side_effect=replay) as engine):
            task = self.tasks.create('paired', files, zone_id=self.z1['id'])
        return self.service.store.get(task['pipelines'][0]['id']), engine.call_count

    def test_batch_import_defers_replay_and_recovers_only_the_drawn_pipeline(self):
        first = self.paired_files('FIRST')
        with (patch('app.services.paired_weld_recovery.validate_install'),
              patch('app.services.paired_weld_recovery.replay_settings', return_value={}),
              patch.object(self.service.settings, 'password', return_value='test'),
              patch('app.services.paired_weld_recovery.restore_idf') as engine):
            response = self.client.post('/api/tasks', data={
                'mode': 'paired', 'allow_partial': 'true', 'zone_id': self.z1['id'],
            }, files=[('files', item) for item in first + self.paired_files('SECOND')])
            self.assertEqual(response.status_code, 201, response.text)
            self.assertEqual(response.json()['report']['imported'], 2)
            engine.assert_not_called()
            keys = {row['name']: row['id'] for row in response.json()['task']['pipelines']}
            job = self.service.store.get(keys['FIRST'])
            pending = next(row for row in job['welds'] if not row['location'])
            self.assertEqual(job['summary']['located'], 1)
            ref = 'WELD_' + pending['weld_id']
            sheet = Sheet(1, 'FIRST', parse_plt(first[1][1]), [Hit('1/1', '', (20, 30)), Hit(ref, '', (30, 40))])
            engine.return_value = ([sheet], {'weld_references': {pending['weld_id']: ref}})

            self.service.number_welds_batch([job['id']])
            self.service.execute(job['id'], 'draw')
            engine.assert_called_once()
            self.assertEqual(engine.call_args.args[1], 'FIRST')
            self.assertEqual(self.service.store.get(job['id'])['result']['annotated'], 2)
            self.assertEqual(self.service.store.get(keys['SECOND'])['summary']['located'], 1)

    def test_recovery_runs_during_import_and_survives_numbering_and_draw_with_original_files(self):
        job, calls = self.paired('REPLAY')
        source_dir = Path(job['bundle_dir'])
        original = {path.name: path.read_bytes() for path in source_dir.iterdir()}
        self.assertEqual(calls, 1)
        self.assertEqual(job['summary']['located'], 2)
        self.assertEqual(sum(row['location'].get('method') == METHOD for row in job['welds']), 1)
        self.assertTrue(all(not row['number'] for row in job['welds']))
        self.service.number_welds_batch([job['id']])
        self.service.execute(job['id'], 'draw')
        saved = self.service.store.get(job['id'])
        self.assertEqual(saved['result']['annotated'], 2)
        self.assertEqual(saved['bundle_dir'], str(source_dir))
        self.assertEqual(original, {path.name: path.read_bytes() for path in source_dir.iterdir()})
        changed = self.service.paired_files(job['id'], [('REPLAY.hit', b"20.0 30.0 =1/1 'CHANGED'\n")], saved['revision'])
        self.assertEqual(changed['summary']['located'], 1)

    def test_draw_retries_layout_failure_only_after_verification_changes(self):
        job, calls = self.paired('SHIFTED', shifted=True)
        self.assertEqual(calls, 2)
        self.assertEqual(job['summary']['located'], 1)
        self.service.number_welds_batch([job['id']])
        with patch('app.services.paired_weld_recovery.validate_install') as engine:
            self.service.execute(job['id'], 'draw')
        engine.assert_not_called()
        detail = self.client.get('/api/jobs/'+job['id']).json()
        self.assertIsNotNone(detail['result'])
        row = next(weld for weld in detail['welds'] if not weld['location'])
        self.assertEqual(row['annotation']['reason'], REASONS['layout'])

        self.service.store.mutate(job['id'], lambda saved: saved['weld_location_recovery'].pop('layout_protocol'))
        ref = 'WELD_' + row['weld_id']
        plot = parse_plt(self.paired_files('SHIFTED')[1][1])
        sheet = Sheet(1, 'SHIFTED', plot, [Hit('1/1', '', (20, 30)), Hit(ref, '', (30, 40))])
        with (patch('app.services.paired_weld_recovery.validate_install'),
              patch('app.services.paired_weld_recovery.replay_settings', return_value={}),
              patch.object(self.service.settings, 'password', return_value='test'),
              patch('app.services.paired_weld_recovery.restore_idf', return_value=([sheet], {'weld_references': {row['weld_id']: ref}})) as engine):
            self.service.execute(job['id'], 'draw')
        engine.assert_called_once()
        self.assertEqual(self.service.store.get(job['id'])['summary']['located'], 2)

    def test_engine_io_failure_preserves_valid_import_and_original_location(self):
        with self.assertLogs('app.services.paired_weld_recovery', level='WARNING'):
            job, calls = self.paired('ENGINE-FAILURE', engine_error=OSError('cannot open engine output'))
        self.assertEqual(calls, 1)
        self.assertEqual(job['summary']['located'], 1)
        self.assertEqual(job['status'], 'ready')

    def test_draw_retries_cached_conflict_after_locator_changes(self):
        job, _ = self.paired('CONFLICT', shifted=True)
        self.service.number_welds_batch([job['id']])
        pending = next(row for row in job['welds'] if not row['location'])

        def old_conflict(saved):
            recovery = saved['weld_location_recovery']
            recovery['layout_protocol'] = 2
            recovery['welds'][pending['weld_id']]['reason'] = REASONS['conflict']

        self.service.store.mutate(job['id'], old_conflict)
        ref = 'WELD_' + pending['weld_id']
        plot = parse_plt(self.paired_files('CONFLICT')[1][1])
        sheet = Sheet(1, 'CONFLICT', plot, [Hit('1/1', '', (20, 30)), Hit(ref, '', (30, 40))])
        with (patch('app.services.paired_weld_recovery.validate_install'),
              patch('app.services.paired_weld_recovery.replay_settings', return_value={}),
              patch.object(self.service.settings, 'password', return_value='test'),
              patch('app.services.paired_weld_recovery.restore_idf', return_value=([sheet], {'weld_references': {pending['weld_id']: ref}})) as engine):
            self.service.execute(job['id'], 'draw')
        engine.assert_called_once()
        self.assertEqual(self.service.store.get(job['id'])['result']['annotated'], 2)
