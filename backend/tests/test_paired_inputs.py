from tests.fixtures import numbered_job
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.domain.rules import WeldRules
from app.services.jobs import Jobs
from app.services.projects import ProjectInput
from app.services.paired_files import staged_paired_files
from tests.fixtures import bundle
from tests.test_paired_locating import ROOT


def native_files(pages):
    return [('40-B-10.idf',(ROOT/'40-B-10.idf').read_bytes()),
        *[(f'40-B-10_Sht_{n}.{ext}',(ROOT/f'40-B-10_Sht_{n}.{ext}').read_bytes())
          for n in pages for ext in ('plt','hit')]]


class PairedInputTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.jobs=Jobs(Path(self.temp.name),start_worker=False);self.addCleanup(self.jobs.close)

    def test_partial_pages_report_requested_refs_missing_in_hit(self):
        job=numbered_job(self.jobs,'paired',native_files([1]))
        self.assertEqual(job['paired_input']['reference_count'],17)
        self.assertEqual(job['paired_input']['matched_reference_count'],2)
        self.assertEqual(job['paired_input']['missing_reference_count'],15)
        self.assertTrue(job['paired_input']['may_be_incomplete'])
        self.assertGreater(job['paired_input']['unlocated'],0)

    def test_full_bundle_uses_uploaded_layout_despite_project_a3_template(self):
        project=self.jobs.projects.save(ProjectInput(name='Native layout',drawing_template='standard-a3',
            rules=WeldRules(cs_length_m=1000,ss_length_m=1000)))
        # Fixture describes ASTM A106 GR.B without enough project native codes;
        # use the global material resolver's explicit supported terminology.
        job=numbered_job(self.jobs,'paired',native_files([1,2,3]),project_id=project['id'])
        self.assertEqual(job['drawing_template'],'source')
        self.assertEqual([p['width_mm'] for p in job['pages']],[594.2]*3)
        self.assertFalse(job['paired_input']['may_be_incomplete'])
        self.assertEqual(job['paired_input']['located'],26)
        with patch('app.services.jobs.restore_idf',side_effect=AssertionError('Paired must not call PDMS')):
            self.jobs.execute(job['id'],'draw')
        result=self.jobs.store.get(job['id'])
        self.assertNotEqual(result['status'],'failed',result['error'])
        self.assertEqual(result['result']['annotated'],26)
        snapshot=json.loads(self.jobs.artifact(job['id'],'snapshot.json').read_text(encoding='utf-8'))
        self.assertEqual(snapshot['layout_source'],'uploaded-plt')
        self.assertIsNone(snapshot['drawing_template'])

    def test_zero_located_welds_fail_without_publishing_bare_output(self):
        files=[(name,data.replace(b'=1/1',b'=LSTU_1/1') if name.endswith('.hit') else data) for name,data in bundle()]
        job=numbered_job(self.jobs,'paired',files)
        self.assertEqual(job['summary']['located'],0)
        self.jobs.store.mutate(job['id'],lambda value:value.pop('analysis_version',None))
        self.jobs.execute(job['id'],'draw')
        saved=self.jobs.store.get(job['id'])
        self.assertEqual(saved['status'],'failed')
        self.assertIn('未定位',saved['error'])
        self.assertIsNone(saved['result'])
        self.assertFalse(saved['artifacts'])
        self.assertTrue(saved['pages'])
        self.assertTrue(saved.get('analysis_version'))

    def test_redraw_upgrades_old_cached_locations_without_resetting_manual_edits(self):
        from copy import deepcopy
        from app.services.jobs import ANALYSIS_VERSION
        job=numbered_job(self.jobs,'paired',bundle())
        key=job['welds'][0]['weld_id']
        job=self.jobs.edit_weld(job['id'],key,{'number':'KEEP-1','classification':'field',
                    'location':{'page':1,'x_mm':40,'y_mm':40}},job['revision'])
        saved=self.jobs.store.get(job['id']);rules=deepcopy(saved['rules']);cuts=deepcopy(saved['segmentation'])
        saved.pop('analysis_version',None)
        for row in saved['welds']:
            if row['weld_id']!=key:row.update(location=None,location_status='unresolved')
        self.jobs.store.save(saved)
        with patch('app.services.jobs.restore_idf',side_effect=AssertionError('Paired must not call PDMS')):
            self.jobs.execute(job['id'],'draw')
        updated=self.jobs.store.get(job['id'])
        self.assertEqual(updated['analysis_version'],ANALYSIS_VERSION)
        self.assertEqual(updated['rules'],rules);self.assertEqual(updated['segmentation'],cuts)
        self.assertEqual(updated['result']['annotated'],len(saved['welds']))
        kept=next(row for row in updated['welds'] if row['weld_id']==key)
        self.assertEqual((kept['number'],kept['classification'],kept['location_status']),('KEEP-1','field','manual'))

    def test_supplement_missing_pages_keeps_job_number_classification_and_unchanged_manual_location(self):
        project=self.jobs.projects.save(ProjectInput(name='Supplement',rules=WeldRules(cs_length_m=1000,ss_length_m=1000)))
        job=numbered_job(self.jobs,'paired',native_files([1]),project_id=project['id'])
        weld_id=job['welds'][0]['weld_id']
        job=self.jobs.edit_weld(job['id'],weld_id,{'number':'CUSTOM-88','classification':'field',
                    'location':{'page':1,'x_mm':360.8,'y_mm':258.4}},job['revision'])
        updated=self.jobs.paired_files(job['id'],native_files([2,3])[1:],job['revision'])
        self.assertEqual(updated['id'],job['id'])
        self.assertEqual(len(updated['pages']),3)
        self.assertEqual(updated['summary']['located'],26)
        kept=next(r for r in updated['welds'] if r['weld_id']==weld_id)
        self.assertEqual((kept['number'],kept['classification'],kept['location_status']),('CUSTOM-88','field','manual'))
        self.assertFalse(updated['paired_input']['may_be_incomplete'])
        self.assertEqual(updated['revision'],job['revision']+1)

    def test_supplement_rejects_bad_pair_atomically(self):
        job=numbered_job(self.jobs,'paired',native_files([1]))
        before=self.jobs.store.get(job['id'])
        with self.assertRaises(ValueError):
            self.jobs.paired_files(job['id'],[('40-B-10_Sht_2.plt',(ROOT/'40-B-10_Sht_2.plt').read_bytes())],job['revision'])
        self.assertEqual(self.jobs.store.get(job['id']),before)

    def test_supplement_rejects_a_foreign_hit_page_even_when_other_pages_match(self):
        job=numbered_job(self.jobs,'paired',native_files([1,2,3]))
        before=self.jobs.store.get(job['id'])
        foreign=(ROOT/'40-B-10_Sht_3.hit').read_bytes().replace(b'15392/',b'99999/')
        with self.assertRaisesRegex(ValueError,'当前管线'):
            self.jobs.paired_files(job['id'],[('40-B-10_Sht_3.hit',foreign)],job['revision'])
        self.assertEqual(self.jobs.store.get(job['id']),before)

    def test_replacing_plot_does_not_retain_an_unsubmitted_old_pdf(self):
        root=Path(self.temp.name)/'old-bundle';root.mkdir()
        for ext in ('plt','hit','pdf'):(root/f'pipe.{ext}').write_bytes(b'old '+ext.encode())
        with staged_paired_files(Path(self.temp.name)/'new-job',root,[('pipe.plt',b'new plot'),('pipe.hit',b'new hit')]) as (stage,manifest,changed):
            self.assertFalse((stage/'pipe.pdf').exists())
            self.assertNotIn('pipe.pdf',[f['name'] for f in manifest])
