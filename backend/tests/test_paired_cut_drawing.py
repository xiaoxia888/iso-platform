import csv
from io import StringIO
import json
import math
from itertools import combinations
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import pymupdf

from app.domain.models import InputError, Plot, PlotPatch, Sheet
from app.domain.rules import WeldRules
from app.parsers.hit import parse_hit
from app.parsers.idf import parse_idf
from app.parsers.plt import parse_plt
from app.rendering.leaders import leaders_conflict
from app.rendering.native_numbers import Glyph, NumericStyle
from app.rendering.plt_pdf import PT, draw_plt_base
from app.services.jobs import Jobs
from app.services.fabrication_delivery import export_fabrication_details
from app.services.fabrication_native_tables import quantity_ink
from app.services.paired_cut_dimensions import PaperAxis, mark_net_length
from app.services.paired_cut_glyphs import cut_weld_paths, original_butt_marks
from app.services.paired_cut_table import Word
from app.services.plot_symbols import native_weld_symbols
from tests.fixtures import geometry, idf, segment, text
from tests.test_fabrication_details import worksheet


EXAMPLE = next(Path(__file__).resolve().parents[3].glob(
    'example/*/PD20/14_100-DI-24403-202_Sht_1.plt'), None)


PEN_EXAMPLE = {
    '<': [(1, 1.6), (.15, .9), (1, .2)],
    '>': [(.15, 1.6), (1, .9), (.15, .2)],
    '0': [(.15, 0), (.95, 0), (.95, 1.8), (.15, 1.8), (.15, 0)],
    '1': [(.25, 1.5), (.65, 1.8), (.65, 0), (.98, 0)],
    '2': [(.15, 1.5), (.35, 1.8), (.93, 1.8), (.98, 1.4), (.15, .12), (.15, 0), (.98, 0)],
    '3': [(.15, 1.8), (.97, 1.8), (.65, .9), (.97, .68), (.92, .15), (.65, 0), (.15, 0)],
    '4': [(.83, 0), (.83, 1.8), (.15, .65), (1.04, .65)],
    '6': [(.98, 1.8), (.37, 1.8), (.15, 1.16), (.15, .12), (.36, 0), (.8, 0), (.98, .35), (.78, .75), (.15, .75)],
}


def page_files(number, paths, inscriptions, hit=b'', after_inscriptions=()):
    # A few unchanged frame strokes let the platform register the PDF with the PLT.
    words = [11, 2100, 2970]
    figure = [((10, 10), (287, 10)), ((10, 10), (10, 200)), ((10, 200), (287, 200)), *paths]
    font = pymupdf.Font('helv')
    for x, y, value in inscriptions:
        if set(value) <= PEN_EXAMPLE.keys():
            for char in value:
                figure.append([(x+dx, y+dy) for dx, dy in PEN_EXAMPLE[char]])
                x += font.text_length(char, fontsize=2.5)
    figure.extend(after_inscriptions)
    for path in figure:
        words.extend((3, *(round(v*10) for v in path[0])))
        for point in path[1:]:
            words.extend((4, *(round(v*10) for v in point)))
    words.append(1)
    native = b'PDMS TEST PLOT  ' + struct.pack(f'>{len(words)}H', *words)
    with pymupdf.open() as doc:
        page = doc.new_page(width=297*PT, height=210*PT)
        draw_plt_base(page, parse_plt(native))
        for x, y, value in inscriptions:
            page.insert_text((x*PT, (210-y)*PT), value, fontsize=2.5*PT,
                             render_mode=3 if set(value) <= PEN_EXAMPLE.keys() else 0)
        pdf = doc.tobytes()
    stem = f'TEST_Sht_{number}'
    return [(stem+'.plt', native), (stem+'.hit', hit), (stem+'.pdf', pdf)]


class PairedCutDrawingTests(unittest.TestCase):
    def test_material_quantity_reads_a_missed_decimal_from_the_source_plot(self):
        paths = [[(10., 10.), (10.8, 10.), (10.8, 12.), (10., 12.), (10., 10.)],
                 [(11.2, 10.), (11.2, 10.2)],
                 [(11.7, 12.), (12.5, 12.), (11.7, 11.), (12.5, 10.), (11.8, 10.)],
                 [(12.9, 10.), (12.9, 12.), (13.3, 11.4), (13.7, 12.), (13.7, 10.)]]
        sheet = Sheet(1, 'source', Plot(297., 210., paths, [line for path in paths
                                                           for line in zip(path, path[1:])], 0), [])
        text, _, _, _ = quantity_ink(sheet, Word('85M', (9.9, 9.9, 13.8, 12.1)))
        self.assertEqual(text, '8.5M')

    def test_short_cut_gets_a_separate_length_by_the_pipe(self):
        axis = PaperAxis((20., 40.), (50., 40.))
        installation_rail = ((20., 48.), (50., 48.))
        sheet = Sheet(1, 'pipe', Plot(297., 210., [], [installation_rail], 0), [])
        plot_patch = PlotPatch()
        glyph = Glyph(.6, (((0., 0.), (.6, 0.), (.6, 1.)),))
        font = NumericStyle(dict.fromkeys('L=105', glyph), 2.5, .15)
        mark_net_length(sheet, plot_patch, axis, (0., 6.), 105, font, dimension_level=8.)
        self.assertFalse(plot_patch.removed)
        self.assertEqual(sheet.plot.segments, [installation_rail])
        number_box, = plot_patch.text_boxes
        self.assertLess(number_box[3], 40.)
        self.assertIn((23., 39.3), plot_patch.added[0])

    def test_plain_pipe_has_no_native_butt_mark_to_copy(self):
        line = [(20., 40.), (170., 40.)]
        sheet = Sheet(1, 'pipe', Plot(297., 210., [line], [tuple(line)], 0), [])
        marks = original_butt_marks(sheet, line)
        with self.assertRaisesRegex(InputError, '缺少可复用的同方向对接焊口符号'):
            cut_weld_paths(sheet, PaperAxis(*line), (70., 40.), marks)

    def test_cuts_on_both_pages_share_one_stock_piece_across_the_continuation(self):
        last = (6000, 0, 0)
        model = idf([geometry(120, last, last, skey='BW'), text(-39, '1/2')], length=6000)

        def butt(x, y):
            return [tuple((x+a, y+b) for a, b in ((.8, 0), (.5, .6), (-.5, .6), (-.8, 0),
                                                  (-.5, -.6), (.5, -.6), (.8, 0))),
                    *[((x-.5, y+d), (x+.5, y+d)) for d in (-.4, -.2, .2, .4)]]

        first = page_files(1, [((20, 80), (115, 80)), *butt(20, 80)],
                           [(38, 82, '<1>')], b"20 80 =1/1 'WELD'\r\n")
        second = page_files(2, [((20, 110), (185, 110)), *butt(185, 110)], [],
                            b"185 110 =1/2 'WELD'\r\n")
        table = page_files(3, [], [(198, 90, 'CUT PIPE LENGTH'), (190, 81, 'PIECE'),
                                  (208, 81, 'CUT LENGTH'), (235, 81, 'N.S. (INS)'),
                                  (191, 71, '<1>'), (208, 71, '6000'), (235, 71, '4'),
                                  (208, 54, '23')])
        with TemporaryDirectory() as directory:
            service = Jobs(Path(directory), start_worker=False)
            try:
                key = service.create('paired', [('TEST.idf', model), *first, *second, *table],
                                     rules=WeldRules(cs_length_m=2))['id']
                segment(service, key)
                service.number_welds_batch([key])
                job = service.store.get(key)
                cuts = sorted((row for row in job['welds'] if row['source'] == 'split'), key=lambda r: r['xyz_mm'])
                for index, (row, x, y, boundary) in enumerate(zip(cuts, (83.3, 75.), (80., 110.), (115., 20.)), 1):
                    row['location_status'] = 'manual'
                    row['location'] = {'page': index, 'x_mm': x, 'y_mm': y, 'stock_controls': [
                        {'xyz_mm': (3000., 0., 0.), 'x_mm': boundary, 'y_mm': y},
                    ]}
                service.store.save(job)
                service.execute(key, 'draw')
                job = service.store.get(key)
                self.assertNotEqual(job['status'], 'failed', job['error'])
                self.assertTrue(job['result']['pipe_cuts']['native'], job['warnings'])
                self.assertTrue(job['result']['pipe_cuts']['verified_table'])
                audit = json.loads(service.artifact(key, 'pipe-cuts.json').read_bytes())
                self.assertEqual([(p['page'], p['table_page'], p['length_mm']) for p in audit['drawing_pieces']],
                                 [(1, 3, 2000), (2, 3, 2000), (2, 3, 2000)])
                with zipfile.ZipFile(service.artifact(key, 'delivery.zip')) as archive:
                    for page, row in enumerate(cuts, 1):
                        hits = parse_hit(archive.read(f'TEST/TEST_Sht_{page}.hit'))
                        self.assertEqual([h.reference for h in hits if h.reference.startswith('WELD_')],
                                         ['WELD_' + row['weld_id']])
            finally:
                service.close()

    def test_dimension_and_cut_list_can_be_on_separate_original_pages(self):
        last = (6000, 0, 0)
        model = idf([geometry(120, last, last, skey='BW'), text(-39, '1/2'),
                     geometry(100, (0, 150, 0), (1000, 150, 0), material=1)], length=6000)
        plot = [((20, 40), (170, 40)), ((20, 50), (90, 50)), ((100, 50), (170, 50)),
                ((20, 42), (20, 51)), ((170, 42), (170, 51)),
                ((21.8, 50.4), (20, 50), (21.8, 49.6)),
                ((168.2, 50.4), (170, 50), (168.2, 49.6)),
                ((20.8, 40), (20.5, 40.6), (19.5, 40.6), (19.2, 40),
                 (19.5, 39.4), (20.5, 39.4), (20.8, 40))]
        plot.extend(((19.5, y), (20.5, y)) for y in (39.6, 39.8, 40.2, 40.4))
        original_hit = b"20 40 =1/1 'WELD'\r\n170 40 =1/2 'WELD'\r\n"
        material_tag = (((44.7, 43.9), (45.3, 44.5), (45.3, 42.)),
                        ((43.6, 45.4), (46.7, 45.4), (46.7, 41.3), (43.6, 41.3), (43.6, 45.4)))
        # Some originals round the overall dimension before segmentation.
        drawing = page_files(1, plot, [(91, 49, '6001'), (38, 42, '<1>')], original_hit, material_tag)
        table = page_files(2, [], [(198, 90, 'CUT PIPE LENGTH'), (190, 81, 'PIECE'),
                                  (208, 81, 'CUT LENGTH'), (235, 81, 'N.S. (INS)'),
                                  (191, 71, '<1>'), (208, 71, '6001'), (235, 71, '4'),
                                  (191, 65, '<2>'), (208, 65, '1001'), (235, 65, '4'),
                                  (208, 54, '23')])
        untouched = page_files(3, [], [(22, 131, 'ORIGINAL SHEET THREE')])
        with TemporaryDirectory() as directory:
            service = Jobs(Path(directory), start_worker=False)
            self.addCleanup(service.close)
            key = service.create('paired', [('TEST.idf', model), *drawing, *table, *untouched],
                                 rules=WeldRules(cs_length_m=2))['id']
            segment(service, key)
            service.number_welds_batch([key])
            with patch('app.services.paired_cut_dimensions.mark_net_length', wraps=mark_net_length) as draw:
                service.execute(key, 'draw')
            job = service.store.get(key)
            self.assertNotEqual(job['status'], 'failed', job['error'])
            self.assertTrue(job['result']['pipe_cuts']['native'], job['warnings'])
            audit = json.loads(service.artifact(key, 'pipe-cuts.json').read_bytes())
            self.assertEqual([call.args[4] for call in draw.call_args_list], [2000, 2000, 2000])
            self.assertEqual([(p['page'], p['table_page'], p['length_mm']) for p in audit['drawing_pieces']],
                             [(1, 2, 2000)]*3)
            self.assertEqual([p['piece'] for p in audit['drawing_pieces']], ['<1>', '<3>', '<4>'])
            from app.services.cut_table import cut_table_rows
            self.assertTrue(job['result']['pipe_cuts']['verified_table'])
            table = [row['cells'] for row in cut_table_rows(service, [job])]
            self.assertEqual([(row['件号'], row['切割长度(mm)']) for row in table],
                             [('1', 2000), ('2', 1000), ('3', 2000), ('4', 2000)])
            self.assertEqual(table[1]['备注'], '')
            self.assertTrue(all(row['备注'].startswith('分段焊口 ') for row in (table[0], *table[2:])))
            with zipfile.ZipFile(service.artifact(key, 'delivery.zip')) as archive:
                self.assertEqual(archive.read('TEST/TEST_Sht_3.plt'), dict(untouched)['TEST_Sht_3.plt'])
                self.assertTrue(archive.read('TEST/TEST_Sht_1.hit').startswith(original_hit))
                self.assertEqual(archive.read('TEST/TEST_Sht_2.hit'), b'')
                drawn = parse_plt(archive.read('TEST/TEST_Sht_1.plt'))
                paths = drawn.paths
                original = parse_plt(dict(drawing)['TEST_Sht_1.plt'])
                self.assertTrue(set(original.segments) <= set(drawn.segments))

                def local_strokes(path):
                    return [(round(x-path[0][0], 1), round(y-path[0][1], 1)) for x, y in path]

                for mark in material_tag:
                    self.assertEqual(sum(local_strokes(mark) == local_strokes(path) for path in paths), 3)
                with pymupdf.open(stream=archive.read('TEST/TEST.pdf')) as pdf:
                    self.assertEqual(len(pdf), 3)
                    self.assertIn('ORIGINAL SHEET THREE', pdf[2].get_text())


@unittest.skipUnless(EXAMPLE, 'Local original PLT/HIT example is unavailable')
class OriginalCutDrawingTests(unittest.TestCase):
    def test_cross_page_cut_table_retries_a_missing_source_row_before_binding(self):
        stem = '100-C-12'
        folder = EXAMPLE.parents[2] / '例子1'
        source = folder / (stem + '.idf')
        if not source.is_file():
            self.skipTest('Local original multi-page PLT/HIT example is unavailable')
        uploads = [(source.name, source.read_bytes())]
        for page in (1, 2):
            for extension in ('.plt', '.hit'):
                name = f'{stem}_Sht_{page}{extension}'
                uploads.append((name, (folder / name).read_bytes()))
        with TemporaryDirectory() as directory:
            service = Jobs(Path(directory), start_worker=False)
            key = service.create('paired', uploads, rules=WeldRules(
                stock_by_dn={'threshold_dn': 50, 'small_length_m': 1.5, 'large_length_m': 1.5},
            ))['id']
            segment(service, key)
            service.number_welds_batch([key])
            service.execute(key, 'draw')
            job = service.store.get(key)
            self.assertTrue(job['result']['pipe_cuts'].get('verified_table'), job['warnings'])
            self.assertEqual(len(job['pages']), 2)
            audit = json.loads(service.artifact(key, 'pipe-cuts.json').read_text(encoding='utf-8'))
            self.assertIn(1243, [piece['length_mm'] for piece in audit['drawing_pieces']])

    def test_paired_spool_keeps_original_frame_and_exports_verified_takeoff_without_pdms(self):
        stem = '100-DI-24403-202'
        source_plot = EXAMPLE.read_bytes()
        uploads = [(stem + '.idf', (EXAMPLE.parent / (stem + '.idf')).read_bytes()),
                   ('drawing001.plt', source_plot),
                   ('drawing001.hit', (EXAMPLE.parent / (stem + '_Sht_1.hit')).read_bytes())]
        with TemporaryDirectory() as directory:
            service = Jobs(Path(directory), start_worker=False)
            self.addCleanup(service.close)
            key = service.create('paired', uploads, rules=WeldRules(
                stock_by_dn={'threshold_dn': 50, 'small_length_m': 5, 'large_length_m': 5},
            ))['id']
            segment(service, key)
            service.classify_batch([key])
            service.number_welds_batch([key])
            with patch('app.services.fabrication_delivery.restore_idf',
                       side_effect=AssertionError('PLT spool must use original drawing')):
                service.execute(key, 'draw')
                job = service.store.get(key)
                package, failed = export_fabrication_details(service, [job])
            with package, zipfile.ZipFile(package) as archive:
                index = worksheet(archive.read('管段索引.xlsx'))
                self.assertEqual(failed, 0, index)
                self.assertEqual([row['管段号'] for row in index], list('ABCDEFG'))
                spool = next(row for row in index if row['管段号'] == 'A')
                self.assertEqual(spool['文件'], f'{stem}/A.pdf', spool)
                cuts = worksheet(archive.read(f'{stem}/切管表.xlsx'))
                self.assertEqual({row['件号']: int(row['切割长度(mm)']) for row in cuts
                                  if row['管段号'] == 'A'}, {'<1>': 5000, '<11>': 677, '<12>': 5000})
                materials = csv.DictReader(StringIO(archive.read(f'{stem}/材料表.csv').decode('utf-8-sig')))
                takeoff = {}
                for row in materials:
                    if row['管段号'] == 'A':
                        code = row['材料编码']
                        takeoff[code] = takeoff.get(code, 0) + float(row['数量'])
                self.assertAlmostEqual(takeoff['I30711772'], 10.677)
                self.assertEqual(takeoff['I85584515'], 1)
                self.assertEqual(len(takeoff), 2)
                with pymupdf.open(stream=archive.read(spool['文件'])) as document:
                    page, = document
                    plot = parse_plt(source_plot)
                    self.assertAlmostEqual(page.rect.width / PT, plot.width_mm, places=3)
                    self.assertAlmostEqual(page.rect.height / PT, plot.height_mm, places=3)
                    text = set(page.get_text().splitlines())
                    self.assertIn('预制管段 A', text)
                    numbers = (spool['现场焊口'] + ' / ' + spool['预制焊口']).split(' / ')
                    self.assertTrue(set(filter(None, numbers)) <= text)

    def test_original_pages_deliver_matching_derived_idf_plt_hit_and_cut_dimensions(self):
        stem = '100-DI-24403-202'
        source_idf = (EXAMPLE.parent / (stem + '.idf')).read_bytes()
        source_plot = EXAMPLE.read_bytes()
        source_hit = (EXAMPLE.parent / (stem + '_Sht_1.hit')).read_bytes()
        uploads = [(stem + '.idf', source_idf), ('drawing001.plt', source_plot), ('drawing001.hit', source_hit)]
        for origin in ('upload', 'pdms'):
            with self.subTest(origin=origin), TemporaryDirectory() as directory:
                service = Jobs(Path(directory), start_worker=False)
                try:
                    key = service.create('paired', uploads, rules=WeldRules(
                        stock_by_dn={'threshold_dn': 50, 'small_length_m': 5, 'large_length_m': 5},
                    ))['id']
                    job = segment(service, key)
                    if origin == 'pdms':
                        job['source_origin'] = {'kind': 'pdms', 'project': 'TEST', 'mdb': '/TEST'}
                        service.store.save(job)
                    service.number_welds_batch([key])
                    with (patch('app.services.jobs.restore_idf', side_effect=AssertionError('Paired route replotted')),
                          patch('app.services.paired_cut_dimensions.mark_net_length', wraps=mark_net_length) as draw):
                        service.execute(key, 'draw')
                    job = service.store.get(key)
                    self.assertNotEqual(job['status'], 'failed', job['error'])
                    self.assertTrue(job['result']['pipe_cuts']['native'], job['warnings'])
                    self.assertEqual(sorted(call.args[4] for call in draw.call_args_list), [677, 1369, 5000, 5000])
                    cuts = [row for row in job['welds'] if row['source'] == 'split']
                    self.assertEqual(len(cuts), 2)
                    public_files = Path(job['bundle_dir'])
                    self.assertEqual((public_files / 'drawing001.plt').read_bytes(), source_plot)
                    self.assertEqual((public_files / 'drawing001.hit').read_bytes(), source_hit)
                    audit = json.loads(service.artifact(key, 'pipe-cuts.json').read_text(encoding='utf-8'))
                    self.assertEqual(sorted(piece['length_mm'] for piece in audit['drawing_pieces']),
                                     [677, 1369, 5000, 5000])
                    piece_lengths = {piece['piece']: piece['length_mm'] for piece in audit['drawing_pieces']}
                    self.assertEqual(piece_lengths, {'<1>': 5000, '<11>': 677, '<12>': 5000, '<2>': 1369})
                    with zipfile.ZipFile(service.artifact(key, 'delivery.zip')) as delivery:
                        rewritten = parse_idf(delivery.read(f'{stem}/{stem}.idf'))
                        graph = parse_plt(delivery.read(f'{stem}/{stem}_Sht_1.plt'))
                        hits = parse_hit(delivery.read(f'{stem}/{stem}_Sht_1.hit'))
                    original = parse_plt(source_plot)
                    self.assertEqual((graph.width_mm, graph.height_mm), (original.width_mm, original.height_mm))
                    self.assertEqual(hits[:len(parse_hit(source_hit))], parse_hit(source_hit))
                    marks = [item for item in native_weld_symbols(graph, capture_paths=True) if item.get('paths')]
                    original_marks = [item for item in native_weld_symbols(original, capture_paths=True)
                                      if item.get('paths')]
                    def relative_strokes(mark):
                        x, y = mark['point']
                        return {tuple(sorted(((round(a[0]-x, 1), round(a[1]-y, 1)),
                                              (round(b[0]-x, 1), round(b[1]-y, 1)))))
                                for path in mark['paths'] for a, b in zip(path, path[1:])}
                    for row in cuts:
                        reference = 'WELD_' + row['weld_id']
                        self.assertIn(reference, rewritten.locators)
                        hit, = [hit for hit in hits if hit.reference == reference]
                        mark, = [item for item in marks if math.dist(item['point'], hit.point) <= .15]
                        self.assertTrue(any(relative_strokes(source) <= relative_strokes(mark)
                                            for source in original_marks))
                    changed = {tuple(sorted(segment)) for segment in original.segments} - {
                        tuple(sorted(segment)) for segment in graph.segments}
                    # The new cut lengths sit next to the original installation dimensions.
                    original_rails = {tuple(sorted(line)) for line in (
                        ((87.4, 387.6), (147., 353.2)),
                        ((214., 314.5), (283., 274.6)), ((359.3, 230.5), (291.3, 269.8)),
                    )}
                    original_witnesses = {tuple(sorted(line)) for line in (
                        ((81.4, 384.1), (88.5, 388.2)), ((206.2, 310.), (215.1, 315.1)),
                        ((353.3, 227.), (360.4, 231.1)), ((209.7, 312.), (267.6, 278.5)),
                        ((209.3, 300.8), (213.8, 293.0)),  # The original branch-leg 105.
                    )}
                    self.assertFalse(original_rails & changed)
                    self.assertTrue(original_witnesses <= {tuple(sorted(line)) for line in graph.segments})
                    layout = json.loads(service.artifact(key, 'layout.json').read_bytes())
                    near_tee = [item for item in layout[0]['placements'] if item['number'] in {'2', '3', '4'}]
                    self.assertEqual(len(near_tee), 3)
                    self.assertFalse(any(item['leader_text_overlap'] for item in near_tee))
                    self.assertFalse(any(leaders_conflict(a['leader'], b['leader']) for a, b in combinations(near_tee, 2)))
                    split_numbers = {row['number'] for row in cuts}
                    for item in layout[0]['placements']:
                        if item['number'] in split_numbers:
                            dx, dy = (target-root for target, root in zip(item['center'], item['root']))
                            self.assertLess(dx+math.sqrt(3)*dy, 0)
                finally:
                    service.close()
