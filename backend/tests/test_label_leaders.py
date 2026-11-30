from copy import deepcopy
import json
import math
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree

import pymupdf

from app.domain.models import Plot, PlotPatch, Sheet
from app.rendering.export import PT, render_drawings
from app.rendering.layout import overlaps, place_labels
from app.rendering.leaders import leaders_conflict, segment_hits_box
from app.services.bundles import pair_sheets


def weld(number, point, kind='sw'):
    return {'weld_id': number, 'pipeline': 'TEST', 'number': number, 'kind': kind,
            'xyz_mm': [7477., 114239., 10108.45 if kind == 'sw' else 10048.45],
            'location': {'page': 1, 'x_mm': point[0], 'y_mm': point[1]},
            'classification': 'shop', 'location_status': 'located', 'review_notes': []}


def crowded_sheet():
    # Free space below a vertical short nipple: formerly both leaders were stacked
    # there, so the later label covered the earlier leader and hid its endpoint.
    plot = Plot(100., 100., [], [], 0,
                text_boxes=[(4., 40., 44., 96.), (56., 40., 96., 96.), (44., 58., 56., 96.)])
    return Sheet(1, 'test', plot, [])


class LabelLeaderTests(unittest.TestCase):
    def test_pd20_fl2_uses_available_space_without_moving_the_flange_anchor(self):
        folder=Path(__file__).parent/'data/layout_review/20-PA-23195-202'
        sheet,=pair_sheets(folder,'20-PA-23195-202')
        rows=json.loads((folder/'labels.json').read_text(encoding='utf-8'))
        placed=place_labels(sheet,rows)
        flange=next(r for r in placed if r['number']=='FL2')
        self.assertEqual(flange['root'],[464.4,48.0])
        self.assertFalse(flange['overlap'])
        self.assertFalse(flange['leader_conflicts'])
        self.assertFalse(flange['leader_text_overlap'])
        self.assertFalse(any(r.get('error') for r in placed))

    def test_vertical_nipple_joints_remain_distinct_even_with_crowded_background(self):
        rows = [weld('21G', (50., 50.), 'scw'), weld('C20', (50., 56.4))]
        original = deepcopy(rows)
        placements = place_labels(crowded_sheet(), rows)
        self.assertEqual(rows, original)
        self.assertEqual(len(placements), 2)
        self.assertEqual([item['root'] for item in placements], [[50., 50.], [50., 56.4]])
        self.assertFalse(leaders_conflict(*(item['leader'] for item in placements)))
        for first, second in (placements, reversed(placements)):
            self.assertFalse(segment_hits_box(first['leader'], second['box']))
            self.assertEqual(first['leader_conflicts'], 0)
            self.assertEqual(first['leader'][0], first['root'])
            cx, cy = first['center']
            left, bottom, right, top = first['box']
            x, y = first['leader'][-1]
            self.assertAlmostEqual(((x-cx)/((right-left)/2))**2+((y-cy)/((top-bottom)/2))**2, 1.)

    def test_crossing_and_collinear_leaders_are_detected_but_diverging_shared_roots_are_allowed(self):
        for first, second in [([(0, 0), (10, 10)], [(0, 10), (10, 0)]),
                              ([(0, 0), (0, 10)], [(0, 5), (0, 15)]),
                              ([(0, 0), (0, 10)], [(.3, 0), (.3, 10)])]:
            self.assertTrue(leaders_conflict(first, second))
        self.assertFalse(leaders_conflict([(0, 0), (10, 0)], [(0, 0), (0, 10)]))
        self.assertFalse(leaders_conflict([(0, 0), (0, 10)], [(3, 0), (3, 10)]))
        for segment, expected in [([(0, 5), (10, 5)], True), ([(5, 0), (5, 10)], True),
                                  ([(0, 0), (1, 1)], False), ([(5, 5), (5, 5)], True)]:
            self.assertEqual(segment_hits_box(segment, (4, 4, 6, 6)), expected)

    def test_real_coincident_joint_types_can_fan_out_without_moving_the_anchor(self):
        rows = [weld('SW1', (50., 50.)), weld('SCW1', (50., 50.), 'scw')]
        placements = place_labels(Sheet(1, 'test', Plot(100., 100., [], [], 0), []), rows)
        self.assertTrue(all(item['root'] == [50., 50.] for item in placements))
        self.assertTrue(all(item['leader_conflicts'] == 0 for item in placements))
        self.assertFalse(leaders_conflict(*(item['leader'] for item in placements)))

    def test_nearby_weld_anchors_keep_their_positions_and_lead_away_from_each_other(self):
        points = (50.7036, 50.4057), (50., 50.)
        rows = [weld('5', points[0], 'bw'), weld('6', points[1], 'olet')]
        sheet = Sheet(1, 'test', Plot(100., 100., [], [], 0), [])
        first, second = place_labels(sheet, rows)
        self.assertEqual([first['root'], second['root']], [list(point) for point in points])
        self.assertFalse(overlaps(first['box'], second['box']))
        for item, other in ((first, second), (second, first)):
            start, end = item['leader']
            self.assertLessEqual(sum((b-a)*(c-a) for a,b,c in zip(start, end, other['root'])), 1e-8)

    def test_overlapping_leaders_are_drawn_without_review_when_label_boxes_are_clear(self):
        rows = [weld('1', (64., 8.5)), weld('2', (72., 8.5))]
        sheet = Sheet(1, 'test', Plot(75., 17., [], [], 0), [])
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)/'drawing'
            result = render_drawings([sheet], rows, output, {'pipeline': 'TEST', 'revision': 1})
            first, second = json.loads((output/'layout.json').read_text(encoding='utf-8'))[0]['placements']
            self.assertTrue(leaders_conflict(first['leader'], second['leader']))
            self.assertFalse(overlaps(first['box'], second['box']))
            self.assertEqual(result['annotated'], 2)
            self.assertEqual(result['annotation_issues'], [])
            self.assertEqual(json.loads((output/'issues.json').read_text(encoding='utf-8')), [])

    def test_leader_avoids_source_text_even_when_the_label_box_itself_is_clear(self):
        text_box = (45., 49., 47., 51.)
        sheet = Sheet(1, 'test', Plot(100., 100., [], [], 0, text_boxes=[text_box]), [])
        placement, = place_labels(sheet, [weld('21G', (50., 50.), 'scw')])
        self.assertEqual(placement['root'], [50., 50.])
        self.assertFalse(placement['leader_text_overlap'])
        self.assertFalse(segment_hits_box(placement['leader'], text_box, .25))

    def test_native_stock_cut_searches_between_compact_leaders_blocked_by_text(self):
        root = (50., 50.)
        text_boxes = []
        for direction in range(12):
            angle = math.tau*direction/12
            x, y = 50.+8*math.cos(angle), 50.+8*math.sin(angle)
            text_boxes.append((x-.5, y-.5, x+.5, y+.5))
        sheet = Sheet(1, 'test', Plot(100., 100., [], [], 0, text_boxes=text_boxes), [])
        placement, = place_labels(sheet, [dict(weld('5', root, 'bw'), source='split')])
        self.assertEqual(placement['root'], list(root))
        self.assertFalse(placement['leader_text_overlap'])

    def test_paired_stock_cut_avoids_pen_text_when_its_bounding_box_contains_the_anchor(self):
        root = (50., 50.)
        strokes = [((43.5, 53.), (46., 55.)), ((52., 44.), (55., 47.))]
        plot = Plot(100., 100., [], strokes, 0, text_boxes=[(43., 43., 57., 57.)])
        sheet = Sheet(1, 'test', plot, [], plot_patch=PlotPatch())
        placement, = place_labels(sheet, [dict(weld('5', root, 'bw'), source='split')])

        self.assertEqual(placement['root'], list(root))
        self.assertFalse(placement['leader_text_overlap'])
        self.assertFalse(any(leaders_conflict(placement['leader'], stroke) for stroke in strokes))

    def test_unplaceable_label_does_not_break_later_labels_or_other_pages(self):
        rows = [weld('X'*100, (50., 50.)), weld('OK', (50., 50.)), weld('PAGE2', (30., 30.))]
        rows[-1]['location']['page'] = 2
        placements = place_labels(crowded_sheet(), rows)
        self.assertEqual(len(placements), 2)
        self.assertIn('error', placements[0])
        self.assertNotIn('error', placements[1])

    def test_pdf_and_svg_use_the_audited_leaders_and_preserve_the_weld_table(self):
        rows = [weld('21G', (50., 50.), 'scw'), weld('C20', (50., 56.4))]
        original = deepcopy(rows)
        sheet = crowded_sheet()
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)/'drawing'
            result = render_drawings([sheet], rows, output, {'pipeline': 'TEST', 'revision': 1})
            self.assertEqual((result['annotated'], result['unresolved']), (2, 0))
            self.assertEqual(rows, original)
            self.assertEqual(json.loads((output/'welds.json').read_text(encoding='utf-8')), original)
            placements = json.loads((output/'layout.json').read_text(encoding='utf-8'))[0]['placements']
            with pymupdf.open(output/'drawing.pdf') as pdf:
                self.assertEqual(set(pdf[0].get_text().split()), {'C20', '21G'})
                lines = [path['items'][0] for path in pdf[0].get_drawings()
                         if len(path['items']) == 1 and path['items'][0][0] == 'l']
                self.assertEqual(len(lines), 2)
                for line, placement in zip(lines, placements):
                    for actual, expected in zip(line[1:], placement['leader']):
                        self.assertLess(math.dist((actual.x/PT, 100.-actual.y/PT), expected), .001)
            svg = ElementTree.fromstring((output/'page-1.svg').read_text(encoding='utf-8'))
            paths = svg.findall('{http://www.w3.org/2000/svg}path')
            self.assertEqual(len(paths), 2)
            for path, placement in zip(paths, placements):
                (x, y), (ex, ey) = placement['leader']
                self.assertEqual(path.attrib['d'], f'M{x},{100.-y} L{ex},{100.-ey}')
            elements = [node.tag.rsplit('}', 1)[-1] for node in svg]
            self.assertLess(max(i for i, tag in enumerate(elements) if tag == 'path'), elements.index('ellipse'))
