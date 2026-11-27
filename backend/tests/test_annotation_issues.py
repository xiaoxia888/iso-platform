from tests.fixtures import numbered_job
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sqlite3
import unittest

from app.services.annotations.catalog import project_objects,register_provider
from app.services.annotations.query import AnnotationQueries
from app.services.jobs import Jobs
from app.services.storage import Store
from tests.fixtures import bundle


class AnnotationProjectionTests(unittest.TestCase):
    def job(self):
        return {'id':'a'*32,'task_id':'b'*32,'name':'PIPE','mode':'paired','status':'ready','revision':1,
                'pages':[{'number':1}],'result':None,'error':'','welds':[{'weld_id':'w1','number':'USER-88',
                'kind':'bw','xyz_mm':[1,2,3],'location':None,'location_status':'unresolved','review_notes':[]}]}

    def test_unlocated_is_current_plot_mismatch_not_model_absence(self):
        objects,summary=project_objects(self.job())
        self.assertEqual(summary['unlocated'],1);self.assertEqual(summary['errors'],1)
        self.assertEqual(objects[0]['code'],'unlocated')
        self.assertIn('当前',objects[0]['reason']);self.assertNotIn('模型不存在',objects[0]['reason'])

    def test_pending_single_idf_does_not_report_missing_positions(self):
        job=self.job();job.update(mode='restore',pages=[],status='needs_engine')
        objects,summary=project_objects(job)
        self.assertEqual(summary['errors'],0);self.assertEqual(objects[0]['location_status'],'pending')

    def test_new_native_boundary_waits_for_updated_plot_and_is_checked_after_regeneration(self):
        job = self.job()
        job.update(mode='restore', engine_audit={'end_weld_ids':['known']})
        first = job['welds'][0]
        first['connection_role'] = 'pipeline-end'
        job['welds'].append(dict(first, weld_id='known', number='2'))
        objects, summary = project_objects(job)
        self.assertEqual([row['location_status'] for row in objects], ['pending_refresh', 'unresolved'])
        self.assertEqual((summary['pending'], summary['unlocated'], summary['errors']), (1, 1, 1))
        self.assertIn('生成图纸', objects[0]['reason'])
        job['engine_audit']['end_weld_ids'].append('w1')
        objects, summary = project_objects(job)
        self.assertEqual([row['location_status'] for row in objects], ['unresolved', 'unresolved'])
        self.assertEqual((summary['pending'], summary['errors']), (0, 2))
        job.update(mode='paired', engine_audit={'end_weld_ids':['known']})
        _, summary = project_objects(job)
        self.assertEqual((summary['pending'], summary['errors']), (0, 2))

    def test_unnumbered_welds_keep_their_location_status_after_base_only_drawing(self):
        job=self.job()
        job['welds'][0]['number']=''
        job['result']={'annotated':0,'rendered_weld_ids':[]}
        objects,summary=project_objects(job)
        self.assertEqual((objects[0]['location_status'],objects[0]['label_status']),('unresolved','pending_number'))
        self.assertEqual((summary['unlocated'],summary['unannotated'],summary['incomplete_pipelines']),(1,0,0))
        job['welds'][0].update(location={'page':1,'x_mm':20,'y_mm':30},location_status='manual')
        objects,summary=project_objects(job)
        self.assertEqual((objects[0]['location_status'],objects[0]['label_status']),('manual','pending_number'))
        self.assertEqual(summary['errors'],0)

    def test_located_and_labelled_are_independent(self):
        job=self.job();row=job['welds'][0];row.update(location={'page':1,'x_mm':20,'y_mm':30},location_status='manual')
        objects,_=project_objects(job)
        self.assertEqual(objects[0]['label_status'],'pending')
        job['result']={'annotated':0,'rendered_weld_ids':[],'annotation_issues':[]}
        objects,summary=project_objects(job)
        self.assertEqual(objects[0]['code'],'label_failed');self.assertEqual(summary['unannotated'],1)
        job['result']['rendered_weld_ids']=['w1'];job['result']['annotated']=1
        objects,summary=project_objects(job)
        self.assertEqual(summary['issue_objects'],0);self.assertEqual(objects[0]['label_status'],'annotated')

    def test_ambiguous_and_inferred_are_distinguished(self):
        job=self.job();job['welds'][0]['location_status']='ambiguous'
        objects,_=project_objects(job);self.assertEqual(objects[0]['code'],'ambiguous')
        job['welds'][0].update(location={'page':1,'x_mm':20,'y_mm':30},location_status='inferred')
        objects,summary=project_objects(job)
        self.assertEqual(objects[0]['severity'],'warning');self.assertEqual(summary['inferred'],1)

    def test_future_object_provider_reuses_same_contract(self):
        def support(job):
            return [{'object_type':'support','object_id':'SUP1','number':'S1','code':'unlocated',
                     'severity':'error','reason':'支架尚未定位','location_status':'unresolved',
                     'label_status':'pending','xyz_mm':[0,0,0],'page':None,'notes':[]}]
        unregister=register_provider('support','支架',support)
        try:
            objects,summary=project_objects(self.job())
            self.assertEqual(len(objects),2);self.assertEqual(summary['issue_objects'],2)
        finally:unregister()

    def test_legacy_automatic_cut_is_located_without_changing_manual_edits(self):
        from app.domain.location_state import OLD_CUT_REVIEW_NOTES
        job=self.job();row=job['welds'][0]
        row.update(source='split',classification='shop',location_status='inferred',
                   location={'page':1,'x_mm':20,'y_mm':30,'method':'pipe-bracketing-native-anchor-interpolation'},
                   review_notes=[*OLD_CUT_REVIEW_NOTES,'保留独立的来源说明'])
        before=deepcopy(job)
        objects,summary=project_objects(job)
        self.assertEqual((objects[0]['location_status'],summary['inferred'],summary['issue_objects']),('located',0,0))
        self.assertEqual(objects[0]['notes'],['保留独立的来源说明'])
        # Projection and API reads must not modify saved row identity or user edits.
        self.assertEqual(row,before['welds'][0])

    def test_incomplete_or_ambiguous_cut_is_not_promoted_to_confirmed(self):
        from app.domain.location_state import effective_location_status
        row=self.job()['welds'][0]
        row.update(source='split',location_status='ambiguous')
        self.assertEqual(effective_location_status(row),'ambiguous')
        row.update(location_status='inferred',location={'page':1,'x_mm':1,'y_mm':2,'method':'unverified-guess'})
        self.assertEqual(effective_location_status(row),'inferred')


class AnnotationIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.jobs=Jobs(Path(self.temp.name),start_worker=False);self.addCleanup(self.jobs.close)
        self.job=numbered_job(self.jobs,'paired',bundle())
        self.query=AnnotationQueries(self.jobs.store)

    def unresolved(self,count=1):
        def change(job):
            first=deepcopy(job['welds'][0]);job['welds']=[]
            for index in range(count):
                row=deepcopy(first);row.update(weld_id=f'w{index:05}',number=f'W{index:05}',location=None,location_status='unresolved')
                job['welds'].append(row)
            job['task_id']='b'*32
        return self.jobs.store.mutate(self.job['id'],change)

    def test_server_paging_filters_and_scope(self):
        self.unresolved(1205)
        result=self.query.page(task_id='b'*32,page=2,limit=50)
        self.assertEqual(result['filtered'],1205);self.assertEqual(len(result['items']),50)
        self.assertEqual(result['items'][0]['number'],'W00050')
        self.assertEqual(self.query.page(task_id='c'*32)['filtered'],0)
        self.assertEqual(self.query.page(task_id='b'*32,search='W01204')['filtered'],1)
        self.assertEqual(self.query.page(task_id='b'*32,severity='warning')['filtered'],0)

    def test_manual_fix_removes_current_issue_and_keeps_pending_output(self):
        job=self.unresolved()
        self.assertEqual(self.query.page(job_id=job['id'])['filtered'],1)
        self.jobs.edit_weld(job['id'],'w00000',{'location':{'page':1,'x_mm':20,'y_mm':20}},job['revision'])
        self.assertEqual(self.query.page(job_id=job['id'])['filtered'],0)

    def test_saved_automatic_cut_is_normal_in_index_and_api_without_rewriting_user_data(self):
        from app.services.jobs import public_job
        from app.domain.location_state import OLD_CUT_REVIEW_NOTES
        def change(job):
            job['welds']=job['welds'][:1]
            job['welds'][0].update(number='USER-99',classification='field',source='split',
                location_status='inferred',review_notes=list(OLD_CUT_REVIEW_NOTES),
                location={'page':1,'x_mm':20,'y_mm':30,'method':'single-pipe-independent-terminal-interpolation'})
        saved=self.jobs.store.mutate(self.job['id'],change)
        reply=public_job(saved)
        row=reply['welds'][0]
        self.assertEqual((row['location_status'],row['annotation']['code'],row['review_notes']),('located','',[]))
        self.assertEqual((row['number'],row['classification']),('USER-99','field'))
        self.assertEqual(self.query.page(job_id=saved['id'],code='inferred')['filtered'],0)
        self.assertEqual(self.jobs.store.get(saved['id']),saved)
        self.assertEqual(saved['welds'][0]['location_status'],'inferred')

    def test_startup_backfill_keeps_original_revision_and_timestamp(self):
        job=self.unresolved()
        with self.jobs.store.connection() as db:
            db.execute('DELETE FROM annotation_objects');db.execute('DELETE FROM annotation_summaries')
        Store(self.jobs.store.root)
        saved=self.jobs.store.get(job['id'])
        self.assertEqual(saved['revision'],job['revision']);self.assertEqual(saved['updated_at'],job['updated_at'])
        self.assertEqual(self.query.page(job_id=job['id'])['filtered'],1)

    def test_legacy_backfill_reads_bounded_keyset_batches(self):
        from unittest.mock import patch
        job=self.unresolved();rows=[]
        for index in range(61):
            row=deepcopy(job);row['id']=f'{index+100:032x}';rows.append(row)
        self.jobs.store.save_many(rows)
        with self.jobs.store.connection() as db:
            db.execute('DELETE FROM annotation_objects');db.execute('DELETE FROM annotation_summaries')
        statements=[];connect=sqlite3.connect
        def traced(*args,**kwargs):
            connection=connect(*args,**kwargs);connection.set_trace_callback(statements.append);return connection
        with patch('sqlite3.connect',side_effect=traced):Store(self.jobs.store.root)
        reads=[sql for sql in statements if sql.lstrip().upper().startswith('SELECT') and 'j.payload' in sql and 'annotation_summaries' in sql]
        self.assertGreater(len(reads),2)
        self.assertTrue(all('LIMIT' in sql.upper() and 'ORDER BY' in sql.upper() for sql in reads))
        self.assertEqual(self.query.summary([row['id'] for row in rows])['unlocated'],61)

    def test_index_and_job_update_roll_back_together(self):
        from unittest.mock import patch
        job=self.unresolved()
        before=self.jobs.store.get(job['id'])
        with patch('app.services.storage.sync_annotations',side_effect=ValueError('index failure')):
            with self.assertRaises(ValueError):
                self.jobs.store.mutate(job['id'],lambda row:row.update(error='must roll back'))
        self.assertEqual(self.jobs.store.get(job['id']),before)
        self.assertEqual(self.query.page(job_id=job['id'])['filtered'],1)

    def test_csv_uses_same_filters_and_preserves_business_table(self):
        self.unresolved(3)
        content=''.join(self.query.csv(task_id='b'*32,search='W00001'))
        self.assertIn('W00001',content);self.assertNotIn('W00000',content)
        self.assertIn('异常原因',content)
        from app.domain.weld_table import FIELDS
        self.assertEqual(len(FIELDS),26)

    def test_two_thousand_pipeline_paging_does_not_load_weld_payloads(self):
        import uuid
        seed=self.jobs.store.get(self.job['id']);rows=[]
        for index in range(2000):
            row=deepcopy(seed);row.update(id=uuid.uuid4().hex,task_id='b'*32,name=f'LINE-{index:04}')
            row['welds'][0].update(location=None,location_status='unresolved')
            rows.append(row)
        self.jobs.store.save_many(rows)
        result=self.query.pipelines('b'*32,issues_only=True,page=2,limit=50)
        self.assertEqual(result['filtered'],2000);self.assertEqual(len(result['items']),50)
        self.assertEqual(result['items'][0]['name'],'LINE-0050')
        self.assertNotIn('welds',result['items'][0])
        self.assertEqual(self.query.summary([row['id'] for row in rows])['affected_pipelines'],2000)

    def test_code_and_severity_match_the_same_secondary_issue_in_page_and_csv(self):
        job=self.unresolved()
        def fail_label(job):
            job['welds'][0].update(location={'page':1,'x_mm':20,'y_mm':30},location_status='inferred')
            job['result']={'annotated':0,'rendered_weld_ids':[],'annotation_issues':[]}
        self.jobs.store.mutate(job['id'],fail_label)
        result=self.query.page(job_id=job['id'],code='inferred',severity='warning')
        self.assertEqual(result['filtered'],1)
        self.assertEqual(result['items'][0]['code'],'inferred');self.assertEqual(result['items'][0]['severity'],'warning')
        content=''.join(self.query.csv(job_id=job['id'],code='inferred',severity='warning'))
        self.assertIn('推算',content);self.assertNotIn('已有纸面位置',content)
        self.assertEqual(self.query.page(job_id=job['id'],code='inferred',severity='error')['filtered'],0)

    def test_registering_new_provider_refreshes_existing_indexes_on_startup(self):
        job=self.unresolved()
        def supports(job):
            return [{'object_id':'SUP1','number':'SUP-1','code':'unlocated','severity':'error',
                     'reason':'支架未定位','location_status':'unresolved','label_status':'pending'}]
        unregister=register_provider('test-new-support','支架',supports)
        try:
            Store(self.jobs.store.root)
            result=self.query.page(job_id=job['id'],object_type='test-new-support')
            self.assertEqual(result['filtered'],1)
            self.assertEqual(result['items'][0]['object_label'],'支架')
        finally:unregister()
