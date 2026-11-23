from tests.fixtures import numbered_job
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from app.main import create_app
from app.services.annotations.catalog import project_objects
from app.services.annotations.query import AnnotationQueries
from app.services.tasks import DrawingTasks
from app.services.jobs import Jobs
from tests.fixtures import bundle


class AnnotationRenderingTests(unittest.TestCase):
    def test_batched_plt_stream_retains_separate_vector_paths_and_scale(self):
        import pymupdf
        from app.domain.models import Plot
        from app.rendering.plt_pdf import PT, draw_plt_base

        paths = [[(10, 20), (20, 30)], [(20, 30), (20, 80)], [(65, 15), (85, 15)]]
        plot = Plot(100, 100, paths, [], 0)
        with pymupdf.open() as doc:
            page = doc.new_page(width=100*PT, height=100*PT)
            draw_plt_base(page, plot)
            page = doc.reload_page(page)
            drawing, = page.get_drawings()
            self.assertAlmostEqual(drawing['width'], .09*PT, places=4)
            self.assertEqual(len(drawing['items']), 3)
            for (kind, start, end), (a, b) in zip(drawing['items'], paths):
                self.assertEqual(kind, 'l')
                for actual, (x, y) in ((start, a), (end, b)):
                    self.assertAlmostEqual(actual.x/PT, x, places=3)
                    self.assertAlmostEqual(actual.y/PT, 100-y, places=3)
            self.assertEqual(page.get_texttrace(), [])

    def test_export_records_actual_weld_ids_and_lists_missing_labels(self):
        from app.rendering.export import render_drawings
        with TemporaryDirectory() as root:
            jobs=Jobs(Path(root),start_worker=False);self.addCleanup(jobs.close)
            public=numbered_job(jobs,'paired',bundle());job=jobs.store.get(public['id'])
            model,sheets=jobs.load(job)
            with patch('app.rendering.export.place_labels',return_value=[{'weld_id':job['welds'][0]['weld_id'],'number':'1','error':'no room'}]):
                result=render_drawings(sheets,job['welds'],Path(root)/'render',{'pipeline':job['name'],'revision':1})
            self.assertEqual(result['rendered_weld_ids'],[])
            self.assertEqual(result['annotation_issues'][0]['code'],'label_failed')
            job['result']=result
            objects,summary=project_objects(job)
            self.assertEqual(objects[0]['code'],'label_failed');self.assertEqual(summary['unannotated'],1)

    def test_task_summary_and_live_csv_are_available_before_drawing(self):
        with TemporaryDirectory() as root,TestClient(create_app(Path(root),start_worker=False)) as client:
            files=[(n,b'' if n.endswith('.hit') else d) for n,d in bundle()]
            task=client.app.state.tasks.create('paired',files)
            client.app.state.jobs.number_welds_batch([p['id'] for p in task['pipelines']])
            data=client.get(f'/api/tasks/{task["id"]}').json()
            self.assertEqual(data['summary']['annotation']['unlocated'],1)
            response=client.get(f'/api/tasks/{task["id"]}/annotation-issues?limit=1')
            self.assertEqual(response.status_code,200);self.assertEqual(response.json()['filtered'],1)
            exported=client.get(f'/api/tasks/{task["id"]}/annotation-issues.csv')
            self.assertEqual(exported.status_code,200);self.assertIn('异常原因',exported.text)
            other=client.app.state.tasks.create('paired',[(name,data.replace(b'TEST',b'OTHER') if name.endswith('.idf') else data) for name,data in bundle()])
            self.assertEqual(client.get(f'/api/tasks/{other["id"]}/annotation-issues?severity=error').json()['filtered'],0)
            pipelines=client.get(f'/api/tasks/{task["id"]}/pipelines?issues_only=true').json()
            self.assertEqual(pipelines['filtered'],1)

    def test_batch_delivery_contains_common_issue_csv_and_marks_incomplete(self):
        with TemporaryDirectory() as root:
            jobs=Jobs(Path(root),start_worker=False);self.addCleanup(jobs.close);tasks=DrawingTasks(jobs)
            task=tasks.create('paired',bundle());key=task['pipelines'][0]['id']
            jobs.number_welds_batch([key])
            def extra(job):
                from copy import deepcopy
                row=deepcopy(job['welds'][0]);row.update(weld_id='missing',number='MISSING',location=None,location_status='unresolved')
                job['welds'].append(row)
            jobs.store.mutate(key,extra)
            tasks.submit(task['id'],'draw',task['revision']);tasks.execute(task['id'],'draw')
            saved=tasks.get(task['id'])
            self.assertEqual(saved['result']['annotation']['unlocated'],1)
            self.assertTrue(saved['result']['incomplete'])
            self.assertTrue(saved['summary']['annotation']['incomplete_pipelines'])
            self.assertTrue(tasks.artifact(task['id'],'annotation-issues.csv').exists())
