import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from app.domain.models import InputError
from app.engines.native_bundle import export_macro, collect_bundle
from app.engines.iso_options import isolated_options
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
            native_files(root)
            with (root/'engine.log').open('a',encoding='utf-8') as output:
                output.write('(33:195) 支路 /PIPE/B1 不在连接网络中\n')
            with self.assertRaisesRegex(InputError, '33:195'):
                collect_bundle(root, '/TEST')
    def test_export_uses_native_detail_and_initializes_fonts_without_editing_model(self):
        macro=export_macro('/TEST',Path('C:/original.met'),Path('C:/export'))
        self.assertLess(macro.index('TTFONT INIT'),macro.index('$M'))
        for text in ['DETAIL PIPE /TEST','HYPERPLANT ON','TRANSFERFILENAME','MARK DETAIL OFF',
                     'MARK REVISION OFF','MARK IGNORE ON','REPEATABILITY OFF','FILE SET PDF NOVIEW',
                     'MESSAGEFILENAME "C:/export/isodraft-messages.txt"']:
            self.assertIn(text,macro)
        for text in ['CHECK PIPE','PROCESS TRANSFERFILE','SAVEWORK','SAVE\n']:
            self.assertNotIn(text,macro)

    def test_template_keeps_layout_and_resources_but_export_controls_file_outputs(self):
        data = (b'Options Default\nSize A3\nUnderlayplot /%SAMISO%/und/frame.plt\n'
                b'File "C:/issued/pipe" SINGLE\nFile SET PDF Noview\n'
                b'MessageFilename /original/log OVERWRITE\nMatlistFile "C:/issued/mat"\n'
                b'Postprocess "external-command"\nRepeatability On\nMark Revision On\n')
        self.assertEqual(isolated_options(data),
                         b'OPTIONS DEFAULT\nSize A3\nUnderlayplot /%SAMISO%/und/frame.plt\nFile SET PDF Noview\n')
        for command in (b'SAVEWORK', b'$M "another.mac"', b'Size A2; SAVEWORK'):
            with self.subTest(command=command), self.assertRaises(InputError):
                isolated_options(b'Options Default\n'+command)

    def test_template_preserves_multiline_table_headings_and_accepts_macro_end(self):
        table = b"TextPosition WeldTable Corner BL\r\n  Column 1 Heading ' WELD\r\n NO' Fill WLDP Width 6\r\n"
        source = b'Options Default\r\nFINCH Distance\r\n'+table+b'$.\r\n'
        expected = (b'OPTIONS DEFAULT\nFINCH Distance\nTextPosition WeldTable Corner BL\n'
                    b"Column 1 Heading ' WELD\n NO' Fill WLDP Width 6\n")
        self.assertEqual(isolated_options(source), expected)

    def test_template_keeps_utf8_bom_so_isodraft_reads_chinese_text(self):
        title = "POSITION '年产6万吨多功能化学品项目' AT X 425mm Y 68mm CHARHEIGHT 3mm\n"
        source = (f'OPTIONS DEFAULT\r\n{title}FILE /old/plot\r\n').encode('utf-8-sig')
        self.assertEqual(isolated_options(source), ('OPTIONS DEFAULT\n' + title).encode('utf-8-sig'))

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
