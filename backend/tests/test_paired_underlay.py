import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import zipfile

import pymupdf

from app.domain.rules import WeldRules
from app.parsers.idf import parse_idf
from app.services.jobs import Jobs
from tests.fixtures import bundle,segment


class PairedUnderlayTests(TestCase):
    def setUp(self):
        temporary=TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name)
        self.service=Jobs(self.root,start_worker=False);self.addCleanup(self.service.close)
        public=self.service.create('paired',bundle(),rules=WeldRules(cs_length_m=2))
        self.key=public['id']
        segment(self.service,self.key)
        job=self.service.store.get(self.key)
        job['source_origin']={'kind':'pdms','project':'SAM','mdb':'/SAMPLE','format':'idf+plt+hit'}
        self.service.store.save(job)

    def test_pdms_source_with_stock_cuts_uses_only_supplied_plot_and_never_calls_native_engine(self):
        job=self.service.store.get(self.key);directory=Path(job['bundle_dir'])
        original={path.name:path.read_bytes() for path in directory.iterdir()}
        self.assertFalse(self.service.needs_native(job))
        self.service.edit_weld(self.key,job['welds'][0]['weld_id'],{'number':'KEEP-88','classification':'field'},job['revision'])
        with patch('app.services.jobs.restore_idf',side_effect=AssertionError('PLT route must not redraw')) as engine:
            self.service.execute(self.key,'draw');engine.assert_not_called()
        saved=self.service.store.get(self.key)
        self.assertNotEqual(saved['status'],'failed',saved['error'])
        self.assertEqual(saved['bundle_dir'],str(directory));self.assertFalse(saved.get('engine_attempted'))
        self.assertEqual(saved['welds'][0]['number'],'KEEP-88');self.assertEqual(saved['welds'][0]['classification'],'field')
        self.assertEqual(saved['result']['pipe_cuts'],{'count':2,'native':False})
        self.assertTrue(saved['result']['incomplete'])
        self.assertTrue(any('原图切管尺寸和切管表待复核' in warning for warning in saved['warnings']))
        self.assertEqual(original,{path.name:path.read_bytes() for path in directory.iterdir()})
        with zipfile.ZipFile(self.service.artifact(self.key,'delivery.zip')) as archive:
            for name, value in original.items():
                self.assertEqual(archive.read('TEST/' + name), value)
            self.assertEqual(len(archive.namelist()), len(original) + 1)
        snapshot=json.loads(self.service.artifact(self.key,'snapshot.json').read_text(encoding='utf-8'))
        self.assertEqual(snapshot['layout_source'],'pdms-native-plt')
        self.assertIn('原图切管尺寸和切管表待复核', snapshot['cut_drawing_review'])
        with pymupdf.open(self.service.artifact(self.key, 'drawing.pdf')) as document:
            self.assertTrue(all('切管图待复核' in page.get_text() for page in document))
        self.assertEqual(sum(part.kind=='weld' for part in parse_idf(self.service.working_idf(self.key)).components),3)

    def test_earlier_working_redraw_recovers_original_underlay_without_losing_manual_numbers(self):
        job=self.service.store.get(self.key);original=job['bundle_dir']
        self.service.edit_weld(self.key,job['welds'][0]['weld_id'],{'number':'MANUAL-KEEP','classification':'shop'},job['revision'])
        job=self.service.store.get(self.key)
        generated=self.service.store.directory(self.key)/'generated'/'earlier-redraw';shutil.copytree(original,generated)
        job.update(native_working=True,native_source_bundle_dir=original,bundle_dir=str(generated),engine_audit={'cut_signature':'old'},generated_inputs=[{'name':'old.plt'}])
        self.service.store.save(job)
        restarted=Jobs(self.root,start_worker=False);self.addCleanup(restarted.close)
        recovered=restarted.store.get(self.key)
        self.assertEqual(recovered['bundle_dir'],original);self.assertFalse(recovered.get('native_working'))
        self.assertFalse(recovered['generated_inputs']);self.assertFalse(recovered['engine_audit'])
        self.assertEqual(recovered['welds'][0]['number'],'MANUAL-KEEP');self.assertEqual(recovered['welds'][0]['classification'],'shop')
        self.assertFalse(restarted.needs_native(recovered))
