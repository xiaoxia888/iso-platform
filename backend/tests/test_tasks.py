import csv
from copy import deepcopy
import io
from pathlib import Path
import tempfile
import unittest
import zipfile

from fastapi.testclient import TestClient
import pymupdf

from app.domain.models import ConflictError, InputError
from app.main import create_app
from app.services.jobs import Jobs
from app.services.tasks import DrawingTasks
from tests.fixtures import bundle, idf


def paired_files(count):
    return [(f'folder/LINE-{index:03}/{name}',data.replace(b'TEST',f'LINE-{index:03}'.encode()) if name.endswith('.idf') else data)
            for index in range(count) for name,data in bundle()]


class DrawingTaskTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory();self.addCleanup(self.temporary.cleanup)
        self.jobs = Jobs(Path(self.temporary.name),start_worker=False);self.addCleanup(self.jobs.close)
        self.tasks = DrawingTasks(self.jobs)

    def test_one_hundred_pipelines_are_one_task_with_complete_batch_outputs(self):
        task = self.tasks.create('paired',paired_files(100))
        self.jobs.number_welds_batch([row['id'] for row in task['pipelines']])
        self.assertEqual(task['summary']['pipelines'],100)
        self.assertEqual(self.tasks.page()['total'],1)
        self.assertEqual(len(task['pipelines']),100)
        project = self.jobs.projects.page()['items'][0]
        self.assertEqual((project['task_count'],project['job_count']),(1,100))
        self.tasks.submit(task['id'],'draw',task['revision']);self.tasks.execute(task['id'],'draw')
        result = self.tasks.get(task['id'])
        self.assertEqual((result['result']['pipelines'],result['result']['pages'],result['result']['annotated']),(100,200,100))
        with pymupdf.open(self.tasks.artifact(task['id'],'drawing.pdf')) as pdf:
            self.assertEqual(len(pdf),200);self.assertEqual(len(pdf.get_toc()),100)
        rows = list(csv.DictReader(io.StringIO(self.tasks.artifact(task['id'],'welds.csv').read_text(encoding='utf-8-sig'))))
        self.assertEqual(len(rows),100);self.assertEqual(len({row['管线号'] for row in rows}),100)
        with zipfile.ZipFile(self.tasks.artifact(task['id'],'delivery.zip')) as archive:
            expected = set()
            for index in range(100):
                name = f'LINE-{index:03}'
                expected.update((f'{name}/{name}.idf', f'{name}/{name}.pdf'))
                expected.update(f'{name}/{name}_Sht_{page}.{extension}' for page in (1, 2) for extension in ('plt', 'hit'))
            self.assertEqual(set(archive.namelist()), expected)
            inputs = [(name, archive.read(name)) for name in expected if name.startswith('LINE-007/') and not name.endswith('.pdf')]
        self.assertEqual(self.tasks.create('paired', inputs)['summary']['pipelines'], 1)

    def test_folder_paths_repeated_basenames_and_flat_pipeline_names_are_grouped(self):
        task = self.tasks.create('restore',[(f'root/P{i}/same.idf',idf().replace(b'TEST',f'P{i}'.encode())) for i in range(2)] + [('root/readme.txt',b'ignore')])
        self.assertEqual(task['summary']['pipelines'],2)
        flat = [(name.replace('TEST',f'P{i}'),data.replace(b'TEST',f'P{i}'.encode()) if name.endswith('.idf') else data)
                for i in range(2) for name,data in bundle()]
        self.assertEqual(self.tasks.create('paired',flat)['summary']['pipelines'],2)

    def test_missing_or_ambiguous_pairs_do_not_create_partial_tasks(self):
        baseline = self.jobs.create('paired',bundle())
        before = deepcopy(self.jobs.store.get(baseline['id']))
        files = paired_files(2)
        files = [(name,b'bad plot' if 'LINE-001' in name and name.endswith('.plt') else data) for name,data in files]
        with self.assertRaises(InputError):self.tasks.create('paired',files)
        self.assertEqual(self.jobs.store.list(),[before])
        with self.assertRaises(InputError):self.tasks.create('paired',[(name,data) for name,data in paired_files(1) if not name.endswith('.hit')])
        self.assertFalse(self.jobs.store.entities('drawing-task'))

    def test_actions_are_repeatable_and_current_pipeline_scope_preserves_other_outputs(self):
        task = self.tasks.create('paired',paired_files(2))
        self.tasks.submit(task['id'],'draw',task['revision']);self.tasks.execute(task['id'],'draw')
        finished = self.tasks.get(task['id']);first,second = finished['pipelines']
        other = self.jobs.store.get(second['id'])
        self.jobs.edit_weld(first['id'],self.jobs.store.get(first['id'])['welds'][0]['weld_id'],{'number':'M-9'},first['revision'])
        with self.assertRaises(InputError):self.tasks.artifact(task['id'],'delivery.zip')
        self.tasks.submit(task['id'],'parse',finished['revision'],[first['id']]);self.tasks.execute(task['id'],'parse')
        parsed = self.tasks.get(task['id'])
        self.assertEqual(self.jobs.store.get(first['id'])['welds'][0]['number'],'M-9')
        self.assertEqual(self.jobs.store.get(second['id']),other)
        self.tasks.submit(task['id'],'draw',parsed['revision'],[first['id']]);self.tasks.execute(task['id'],'draw')
        self.assertEqual(self.tasks.get(task['id'])['result']['pipelines'],2)
        self.assertEqual(self.jobs.store.get(second['id']),other)

    def test_one_bad_pipeline_does_not_abort_other_drawings(self):
        task = self.tasks.create('paired',paired_files(3))
        self.tasks.submit(task['id'],'draw',task['revision']);self.tasks.execute(task['id'],'draw')
        task = self.tasks.get(task['id'])
        self.jobs.store.mutate(task['pipelines'][1]['id'],lambda row:row.update(table_errors=['导入焊口表校验失败']))
        self.tasks.submit(task['id'],'draw',task['revision']);self.tasks.execute(task['id'],'draw')
        result = self.tasks.get(task['id'])
        self.assertEqual(result['status'],'partial')
        self.assertEqual((result['summary']['completed'],result['summary']['failed']),(2,1))
        self.assertEqual(result['result']['pipelines'],2)

    def test_delete_restore_busy_guards_time_sorting_and_legacy_adoption(self):
        old = self.jobs.create('paired',bundle());saved = deepcopy(self.jobs.store.get(old['id']))
        self.tasks.register(old['id'])
        adopted = self.jobs.store.get(old['id'])
        self.assertEqual({k:v for k,v in adopted.items() if k!='task_id'},{k:v for k,v in saved.items() if k!='task_id'})
        newer = self.tasks.create('paired',paired_files(1))
        self.tasks.submit(old['id'],'parse',1);self.tasks.execute(old['id'],'parse')
        self.assertEqual(self.tasks.page()['items'][0]['id'],newer['id'])
        queued = self.tasks.submit(newer['id'],'draw',newer['revision'])
        with self.assertRaises(ConflictError):self.tasks.delete(newer['id'],queued['revision'])
        self.tasks.execute(newer['id'],'draw');done = self.tasks.get(newer['id'])
        before = self.jobs.store.get(done['pipelines'][0]['id']);pdf = self.tasks.artifact(done['id'],'drawing.pdf').read_bytes()
        deleted = self.tasks.delete(done['id'],done['revision'])
        self.assertTrue(deleted['deleted_at']);self.assertEqual(self.tasks.page(status='deleted')['total'],1)
        self.assertEqual(self.jobs.projects.page()['items'][0]['task_count'],1)
        restored = self.tasks.restore(done['id'],deleted['revision'])
        self.assertEqual(self.jobs.store.get(before['id']),before)
        self.assertEqual(self.tasks.artifact(restored['id'],'drawing.pdf').read_bytes(),pdf)
        with self.assertRaises(ConflictError):self.tasks.delete(restored['id'],done['revision'])

    def test_batch_http_upload_preserves_relative_paths_and_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as directory,TestClient(create_app(directory,start_worker=False)) as client:
            response = client.post('/api/tasks',data={'mode':'restore'},files=[('files',(f'P{i}/same.idf',idf().replace(b'TEST',f'P{i}'.encode()))) for i in range(2)])
            self.assertEqual(response.status_code,201,response.text)
            self.assertEqual(response.json()['summary']['pipelines'],2)
            self.assertEqual(client.get('/api/tasks').json()['filtered'],1)
            bad = client.post('/api/tasks',data={'mode':'restore'},files={'files':('../bad.idf',idf())})
            self.assertEqual(bad.status_code,400)
            self.assertEqual(client.get('/api/tasks').json()['filtered'],1)
