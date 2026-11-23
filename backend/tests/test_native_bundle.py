import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app.domain.models import InputError
from app.engines.native_bundle import export_macro, collect_bundle
from tests.fixtures import bundle


def native_files(directory):
    values={}
    for name,data in bundle():
        target='drawing.idf' if name.endswith('.idf') else name.replace('TEST_Sht_1','drawing001').replace('TEST_Sht_2','drawing002')
        values[target]=data;(directory/target).write_bytes(data)
    (directory/'engine.log').write_text('The following drawings /TEST\nPlotted\n',encoding='utf-8')
    return values


class NativeBundleTests(TestCase):
    def test_native_network_and_catalogue_failures_report_the_affected_source_objects(self):
        with TemporaryDirectory() as temporary:
            root=Path(temporary)
            (root/'engine.log').write_text('(33:177) Cannot get DETAIL info. on SPCOMPONENT /RDUCT/DXS\n'
                '(33:195) BRANCH /PIPE/B1 is not in the network\n(33:160) PIPE /PIPE will not be detailed\n',encoding='utf-8')
            with self.assertRaises(InputError) as error:collect_bundle(root,'/PIPE')
            for text in ['33:177','/RDUCT/DXS','33:195','/PIPE/B1']:self.assertIn(text,str(error.exception))
            # Even a partial drawing must not be published as a complete source sync.
            native_files(root)
            with (root/'engine.log').open('a',encoding='utf-8') as output:output.write('(33:177) Cannot get DETAIL info. on SPCOMPONENT /RDUCT/DFC\n')
            with self.assertRaisesRegex(InputError,'DETAIL'):collect_bundle(root,'/TEST')
    def test_export_uses_native_detail_and_initializes_fonts_without_editing_model(self):
        macro=export_macro('/TEST',Path('C:/original.met'),Path('C:/export'))
        self.assertLess(macro.index('TTFONT INIT'),macro.index('$M'))
        for text in ['DETAIL PIPE /TEST','HYPERPLANT ON','TRANSFERFILENAME','MARK DETAIL OFF','MARK REVISION OFF']:
            self.assertIn(text,macro)
        for text in ['CHECK PIPE','PROCESS TRANSFERFILE','SAVEWORK','SAVE\n']:
            self.assertNotIn(text,macro)

    def test_native_bundle_is_complete_and_all_original_bytes_are_preserved(self):
        with TemporaryDirectory() as temporary:
            root=Path(temporary);original=native_files(root)
            files,report=collect_bundle(root,'/TEST')
            self.assertEqual(dict(files),original)
            self.assertEqual(report['pages'],2)
            self.assertEqual(report['format'],'idf+plt+hit')
            for row in report['files']:
                self.assertEqual(hashlib.sha256(original[row['name']]).hexdigest(),row['sha256'])

    def test_missing_hit_or_plot_does_not_fall_back_to_idf(self):
        for missing in ['drawing001.hit','drawing001.plt']:
            with self.subTest(missing=missing),TemporaryDirectory() as temporary:
                root=Path(temporary);native_files(root);(root/missing).unlink()
                with self.assertRaises(InputError):collect_bundle(root,'/TEST')

    def test_wrong_pipe_and_unplotted_output_are_not_published(self):
        with TemporaryDirectory() as temporary:
            root=Path(temporary);native_files(root)
            (root/'engine.log').write_text('/OTHER\nPlotted\n',encoding='utf-8')
            with self.assertRaises(InputError):collect_bundle(root,'/OTHER')
            (root/'engine.log').write_text('/TEST\nPLOTTING ABANDONED\n',encoding='utf-8')
            with self.assertRaises(InputError):collect_bundle(root,'/TEST')

    def test_missing_original_underlay_is_not_silently_replaced(self):
        with TemporaryDirectory() as temporary:
            root=Path(temporary);native_files(root)
            with (root/'engine.log').open('a',encoding='utf-8') as stream:
                stream.write('ERROR opening underlay plotfile\nThe underlay option has been switched off\n')
            with self.assertRaisesRegex(InputError,'图框'):collect_bundle(root,'/TEST')
