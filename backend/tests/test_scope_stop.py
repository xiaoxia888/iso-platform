import subprocess
from threading import Thread
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

from app.services import scope_calculations
from app.services.workspace_scope import Scope
from tests import test_workspace_scope as base


HANGING_CALCULATION = """
import json
from pathlib import Path
import sys
from time import sleep

stage = Path(sys.argv[1])
request = json.loads((stage/'request.json').read_text(encoding='utf-8'))
if request['action'] == 'classify':
    from app.services.jobs import Jobs
    service = Jobs(Path(request['root']), start_worker=False, read_only=True)
    first = service.store.get(request['job_ids'][0])
    results = service.calculate_classifications([first])
    (stage/'1.json').write_text(json.dumps(results), encoding='utf-8')
    print(json.dumps({'type': 'result', 'index': 1}), flush=True)
print(json.dumps({'type': 'progress', 'state': {'phase': '正在计算', 'current_pipeline': 'B'}}), flush=True)
sleep(120)
"""


class ScopeStopTests(TestCase):
    setUp = base.WorkspaceScopeTests.setUp
    pipe = base.WorkspaceScopeTests.pipe

    def scope(self):
        return Scope(project_id='default', kind='zone', node_id=self.z1['id'])

    def stop(self, operation):
        response = self.client.post(f'/api/workspace/operations/{operation["id"]}/stop')
        self.assertEqual(response.status_code, 200)
        return response.json()

    def wait_for_progress(self, operation):
        deadline = monotonic() + 15
        while monotonic() < deadline:
            row = self.ops.get(operation['id'])
            if row['current_pipeline'] == 'B':
                return row
            if row['status'] != 'running' and row['status'] != 'queued':
                self.fail(row['error'])
            sleep(.02)
        self.fail('no progress reported')

    def start_hanging(self, operation):
        spawn = subprocess.Popen
        processes = []

        def intercept(command, **options):
            process = spawn([command[0], '-B', '-c', HANGING_CALCULATION, command[-1]], **options)
            processes.append(process)
            return process

        launcher = patch.object(scope_calculations.subprocess, 'Popen', side_effect=intercept)
        launcher.start()
        self.addCleanup(launcher.stop)
        worker = Thread(target=self.ops.execute, args=(operation['id'], operation['action']), daemon=True)
        worker.start()

        def cleanup():
            self.service.stopped.set()
            worker.join(8)

        self.addCleanup(cleanup)
        return worker, processes

    def test_stop_while_queued_restores_pipeline_and_skips_work(self):
        original = self.pipe('A')
        operation = self.ops.submit(self.scope(),'weld-number')
        self.assertTrue(operation['can_stop'])
        self.assertEqual(self.stop(operation)['status'],'stopped')
        self.ops.execute(operation['id'],'weld-number')
        self.assertEqual(self.stop(operation)['status'],'stopped')
        saved = self.service.store.get(original['id'])
        self.assertFalse(saved['scope_busy'])
        self.assertEqual(saved['status'],original['status'])
        self.assertEqual(saved['welds'],original['welds'])

    def test_stop_running_calculation_kills_process_and_keeps_saved_classification(self):
        first, second = self.pipe('A'), self.pipe('B')
        operation = self.ops.submit(self.scope(),'classify')
        worker, processes = self.start_hanging(operation)
        active = self.wait_for_progress(operation)
        self.assertEqual(active['progress']['done'],1)
        self.assertEqual(self.stop(operation)['status'],'stopping')
        worker.join(8)
        self.assertFalse(worker.is_alive())
        self.assertIsNotNone(processes[0].poll())
        result = self.ops.get(operation['id'])
        self.assertEqual((result['status'],result['progress']['success']),('stopped',1))
        saved, untouched = (self.service.store.get(row['id']) for row in (first,second))
        self.assertTrue(saved['prefabrication_result'])
        self.assertEqual(untouched['welds'],second['welds'])
        self.assertEqual(untouched['revision'],second['revision'])
        self.assertFalse(saved['scope_busy'] or untouched['scope_busy'])
        self.assertEqual(self.ops.submit(self.scope(),'weld-number')['status'],'queued')

    def test_stalled_numbering_times_out_without_publishing(self):
        original = self.pipe('A')
        operation = self.ops.submit(self.scope(),'weld-number')
        with patch.object(scope_calculations,'INACTIVITY_SECONDS',1.5):
            worker, processes = self.start_hanging(operation)
            worker.join(8)
        self.assertFalse(worker.is_alive())
        self.assertIsNotNone(processes[0].poll())
        result = self.ops.get(operation['id'])
        self.assertEqual((result['status'],result['progress']['done']),('timed_out',0))
        saved = self.service.store.get(original['id'])
        self.assertFalse(saved['scope_busy'])
        self.assertEqual(saved['welds'],original['welds'])
