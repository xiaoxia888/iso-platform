from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import json

import pymupdf

from app.domain.models import Hit, InputError, Plot, Sheet
from app.domain.rules import WeldRules
from app.engines.e3d import prepare_e3d, token_pattern
from app.engines.localized_text import restore_dxf, restore_unicode
from app.engines.pdms import replace_text_record
from app.parsers.idf import parse_idf
from app.rendering.export import render_drawings
from app.rendering.native_pdf import attach_pdf, PT
from app.services.locating import locate_welds
from app.services.welds import build_welds
from tests.fixtures import idf, text


def e3d_source():
    lines = idf().splitlines()
    replace_text_record(lines, -5, 'AVEVA E3D Design IsodraftMk3.1.8.1')
    layout = f'{3:5d} '+''.join(f'{value:8d}' for value in [-2601, 49500, 5600, 300, 0, 0, 0, 0, 0, 0, 0, 51, 0])
    position = next(i for i, line in enumerate(lines) if line[:5].strip() == b'-6')
    lines[position:position] = [layout.encode('ascii')]
    data = b'\n'.join(lines).decode('ascii')
    data = data.replace('   -6 TEST', text(-2601, '测试公司图签')+'\n'+text(-301, '序号')+'\n   -6 TEST')
    return data.encode('gb18030')


class E3DTests(TestCase):
    def test_unicode_words_keep_source_spacing_and_mixed_numbers_when_restored(self):
        content = '现场加槽10，南北向支撑  法兰仪表件 300LB BB,OS&Y'
        source = e3d_source().decode('gb18030').replace('   -6 TEST', text(-37, content)+'\n   -6 TEST').encode('gb18030')
        working, audit = prepare_e3d(source, parse_idf(source))
        encoded = next(record.text for record in parse_idf(working).records if record.code == -37)
        restored = token_pattern(audit['localized_labels']).sub(lambda match: audit['localized_labels'][match[0]], encoded)
        self.assertEqual(restored, content)
        self.assertIn('现场加槽10，南北向支撑', audit['localized_labels'].values())
        self.assertEqual(encoded.count(' '), content.count(' '))

    def test_continuous_chinese_pdf_text_uses_one_font_size_and_matches_dxf(self):
        value = '现场加槽10，南北向支撑'
        source = e3d_source().decode('gb18030').replace('   -6 TEST', text(-37, value)+'\n   -6 TEST').encode('gb18030')
        _, audit = prepare_e3d(source, parse_idf(source))
        marker = next(token for token, original in audit['localized_labels'].items() if original == value)
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with pymupdf.open() as document:
                page = document.new_page()
                page.insert_text((40, 50), marker, fontsize=10)
                document.save(root/'drawing001.pdf')
            (root/'drawing001.dxf').write_text('0\nTEXT\n1\n'+marker+'\n0\nEOF\n', encoding='ascii')
            self.assertEqual(restore_unicode(root, {marker: value}), 1)
            with pymupdf.open(root/'drawing001.pdf') as document:
                spans = [span for block in document[0].get_text('dict')['blocks'] if 'lines' in block for line in block['lines'] for span in line['spans']]
                self.assertEqual([span['text'] for span in spans], [value])
                self.assertAlmostEqual(spans[0]['size'], 10, places=3)
            self.assertNotIn(marker, (root/'drawing001.dxf').read_text(encoding='ascii'))

    def test_native_truncated_marker_is_rejected_instead_of_becoming_plot_text(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with pymupdf.open() as document:
                document.new_page().insert_text((40, 50), 'Q012', fontsize=10)
                document.save(root/'drawing001.pdf')
            (root/'drawing001.dxf').write_text('0\nTEXT\n1\nQ012\n0\nEOF\n', encoding='ascii')
            with self.assertRaises(InputError):
                restore_unicode(root, {'Q012000000': '现场加槽10，南北向支撑'})

    def test_dxf_restore_preserves_user_comment_and_native_text(self):
        marker = 'Q012000000'
        token = marker.encode('ascii')
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / 'drawing001.dxf'
            for encoding in ('utf-8', 'gb18030'):
                with self.subTest(encoding=encoding):
                    user = '工程用户'.encode(encoding)
                    native_text = '原始文字'.encode(encoding)
                    header = (b'  0\r\nSECTION\r\n  2\r\nHEADER\r\n999\r\nUser:  ' + user
                              + b'\r\n999\r\n' + token + b'\r\n  0\r\nENDSEC\r\n')
                    prefix = header + b'  0\r\nSECTION\r\n  2\r\nENTITIES\r\n  0\r\nTEXT\r\n  1\r\n' + native_text + b' '
                    suffix = b'\r\n  0\r\nENDSEC\r\n  0\r\nEOF\r\n'
                    path.write_bytes(prefix + token + suffix)

                    self.assertEqual(restore_dxf(path, {marker: '焊口'}), {marker: 1})
                    self.assertEqual(path.read_bytes(), prefix + rb'\U+710A\U+53E3' + suffix)

    def test_adapter_preserves_geometry_units_and_position_records(self):
        data = e3d_source()
        before = parse_idf(data)
        working, audit = prepare_e3d(data, before)
        after = parse_idf(working)
        signature = lambda model: [(r.code, r.start, r.end, r.bore, r.material, r.skey) for r in model.records if r.code >= 0 and r.code != 149]
        self.assertEqual(signature(before), signature(after))
        expected = before.options.copy()
        expected[70], expected[73], expected[78] = 17, 1, 1
        self.assertEqual(after.options, expected)
        self.assertEqual(before.bore_unit, after.bore_unit)
        self.assertEqual(next(r.text for r in before.records if r.code == 3), next(r.text for r in after.records if r.code == 3))
        self.assertEqual(audit['source_exporter'], before.exporter)
        self.assertNotEqual(before.exporter, after.exporter)
        self.assertIn('测试公司图签', audit['localized_labels'].values())

    def test_native_reference_points_use_the_weld_table_coordinates(self):
        data = e3d_source()
        model = parse_idf(data)
        welds, _ = build_welds(model, WeldRules(cs_length_m=2))
        working, audit = prepare_e3d(data, model, welds)
        prepared = parse_idf(working)
        self.assertEqual(len(audit['weld_references']), len(welds))
        for weld in welds:
            self.assertEqual(prepared.locators[audit['weld_references'][weld['weld_id']]], tuple(weld['xyz_mm']))

    def test_new_reference_protocol_supports_paired_replay_and_keeps_ambiguity(self):
        model = parse_idf(idf())
        welds, _ = build_welds(model, WeldRules())
        reference = 'WELD_'+welds[0]['weld_id']
        plot = Plot(100, 80, [], [], 0)
        first = Sheet(1, 'drawing001', plot, [Hit(reference, 'weld', (20, 30))])
        locate_welds(model, [first], welds)
        self.assertEqual(welds[0]['location']['method'], 'native-weld-point-HIT')
        second = Sheet(2, 'drawing002', plot, [Hit(reference, 'weld', (40, 50))])
        locate_welds(model, [first, second], welds)
        self.assertEqual(welds[0]['location_status'], 'ambiguous')
        self.assertIsNone(welds[0]['location'])

    def test_unicode_restore_handles_compact_headings_and_matches_dxf(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            labels = {'~A': '序号', 'Q001': '测试公司'}
            with pymupdf.open() as document:
                page = document.new_page()
                page.insert_text((50, 50), '~A Q001', fontsize=11)
                document.save(root/'drawing001.pdf')
            (root/'drawing001.dxf').write_text('0\nSECTION\n0\nTEXT\n1\n~A Q001\n0\nENDSEC\n', encoding='ascii')
            self.assertEqual(restore_unicode(root, labels), 2)
            with pymupdf.open(root/'drawing001.pdf') as document:
                output = document[0].get_text()
                self.assertIn('序号', output)
                self.assertIn('测试公司', output)
                self.assertFalse(token_pattern(labels).search(output))
            self.assertIn('\\U+5E8F', (root/'drawing001.dxf').read_text(encoding='ascii'))

    def test_registered_pdf_retains_base_text_and_checks_only_new_weld_labels(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = [[(5, 5), (95, 5), (95, 75), (5, 75), (5, 5)], [(10, 30), (70, 30)]]
            segments = [pair for path in paths for pair in zip(path, path[1:])]
            plot = Plot(100, 80, paths, segments, 0)
            with pymupdf.open() as document:
                page = document.new_page(width=99.8*PT, height=79.8*PT)
                for a, b in segments:
                    points = [pymupdf.Point((x-.31)*PT, (79.8-y+.27)*PT) for x, y in (a, b)]
                    page.draw_line(*points)
                page.insert_text((30, 30), '1', fontsize=10)
                document.save(root/'base.pdf')
            sheet = Sheet(1, 'drawing001', plot, [])
            attach_pdf(sheet, root/'base.pdf')
            self.assertAlmostEqual(sheet.pdf_offset[0], .31, places=3)
            self.assertAlmostEqual(sheet.pdf_offset[1], .27, places=3)
            self.assertTrue(plot.text_boxes)
            welds, _ = build_welds(parse_idf(idf()), WeldRules())
            welds[0]['location'] = {'page': 1, 'x_mm': 20, 'y_mm': 30}
            welds[0]['location_status'] = 'manual'
            result = render_drawings([sheet], welds, root/'output', {'pipeline': 'TEST', 'revision': 1})
            self.assertEqual(result['annotated'], 1)
            with pymupdf.open(root/'output/drawing.pdf') as document:
                self.assertEqual(Counter(document[0].get_text().splitlines())['1'], 2)
