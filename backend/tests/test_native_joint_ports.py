import unittest
from dataclasses import replace

from app.domain.models import Component, Hit, Pipeline, Plot, Sheet
from app.domain.rules import WeldRules
from app.services.locating import continuous_axis, locate_welds
from app.services.native_fitting_ports import locate_joined_fitting_ports
from app.services.native_port_geometry import unit
from app.services.native_reducer_ports import locate_reducer_ports
from app.services.plot_symbols import has_dashed_butt_outline, native_weld_symbols
from app.services.welds import build_welds


def sheet_for(paths, reference, paper_hit):
    segments = [(a, b) for path in paths for a, b in zip(path, path[1:])]
    return Sheet(1, 'drawing001', Plot(100, 100, paths, segments, 0), [Hit(reference, reference, paper_hit)])


def model_for(*parts):
    return Pipeline('TEST', 'native', [0]*140, (0, 0, 0), 'mm', list(parts), {}, {}, [])


def filled_dot(x, y):
    ring = [(x-.6, y), (x-.3, y-.6), (x+.3, y-.6), (x+.6, y),
            (x+.3, y+.6), (x-.3, y+.6), (x-.6, y)]
    return [ring, *[[(x-.3, y+step*.1), (x+.3, y+step*.1)] for step in range(-3, 4)]]


def socket(x, y):
    a, b = (x-1, y), (x-1, y+.8)
    ring = [(x, y), a, b, (x+1, y+.8), (x+1, y), (x, y)]
    hatch = [a, *[(x-1+i*.1, y+(i%2)*.8) for i in range(1, 17)], b]
    return [ring, hatch]


def stem(start, end):
    dx, dy = unit((end[0]-start[0], end[1]-start[1]))
    def side(point, offset):
        return point[0]-dy*offset, point[1]+dx*offset
    return [start, side(start, .1), side(end, .1), side(end, -.1), side(start, -.1),
            side(start, .3), side(end, .3), side(end, -.3), side(start, -.3), start]


def curved_stroke(first, corner, last):
    edge = [tuple((1-t)**2*a+2*t*(1-t)*b+t*t*c for a, b, c in zip(first, corner, last))
            for t in (i/12 for i in range(13))]
    return [*edge, *((x+.08, y-.06) for x, y in reversed(edge)), first]


class JointPortVariantTests(unittest.TestCase):
    def flange_case(self, dot_at, pipe_stroke=True):
        flange = Component('F', 105, 'flange', 1, 'FLANGE', 'FLSW', 0,
                           [(0, 0, 10), (0, 0, 5)], 25, [((0, 0, 10), (0, 0, 5))])
        tube = Component('T', 100, 'pipe', 2, '', 'NONE', 0, [(0, 0, 10), (0, 0, 70)], 25)
        model = model_for(flange, tube)
        rows, _ = build_welds(model, WeldRules(), boundaries=[], split_plan=[])
        plate = [(40, 60), (38, 60), (38, 59.2), (42, 59.2), (42, 60), (40, 60)]
        paths = [plate, *filled_dot(40, dot_at)]
        if pipe_stroke:
            paths.append([(40, 60), (40, 82)])
        return model, sheet_for(paths, 'FLANGE', (40, 60.5)), rows

    def test_socket_flange_can_use_a_filled_dot_on_the_actual_pipe_face(self):
        model, sheet, rows = self.flange_case(60)
        locate_welds(model, [sheet], rows)
        self.assertEqual(rows[0]['kind'], 'sw')
        self.assertEqual(rows[0]['location']['method'], 'native-socket-flange-port')
        self.assertAlmostEqual(rows[0]['location']['y_mm'], 60)

    def test_dot_on_sealing_face_or_without_external_axis_is_not_a_socket_weld(self):
        for dot_at, pipe_stroke in ((59.2, True), (60, False)):
            with self.subTest(dot_at=dot_at, pipe_stroke=pipe_stroke):
                model, sheet, rows = self.flange_case(dot_at, pipe_stroke)
                locate_welds(model, [sheet], rows)
                self.assertIsNone(rows[0]['location'])

    def test_weld_neck_outline_reaches_both_ends_of_a_sparse_native_tube(self):
        sealing, neck, end = (0, 0, 0), (0, 0, 40), (0, 0, 350)
        model = model_for(
            Component('F', 105, 'flange', 1, 'FLANGE', 'FLWN', 0, [sealing, neck], 50, [(sealing, neck)]),
            Component('P', 100, 'pipe', 2, '', '', 0, [neck, end], 50),
            Component('W', 120, 'weld', 3, '', 'BW', 0, [end], 50),
        )
        plate = [(40, 40), (38, 40), (38, 39.2), (42, 39.2), (42, 40), (40, 40)]
        taper = [(38.6, 40), (39.5, 43), (40.5, 43), (41.4, 40)]
        marks = [*filled_dot(40, 43), *filled_dot(40, 65)]
        for has_neck in (True, False):
            with self.subTest(has_neck=has_neck):
                paths = [plate, *marks, [(40, 43), (40, 65)]]
                if has_neck:
                    paths.insert(1, taper)
                sheet = sheet_for(paths, 'FLANGE', (39.1, 40))
                rows, _ = build_welds(model, WeldRules(), boundaries=[], split_plan=[])
                locate_welds(model, [sheet], rows)
                ports = {tuple(row['xyz_mm']): row['location'] for row in rows}
                if has_neck:
                    self.assertEqual(ports[neck]['method'], 'native-weld-neck-flange-port')
                    self.assertEqual(ports[neck]['y_mm'], 43)
                    self.assertEqual(ports[end]['method'], 'native-terminal-axis-IDF-HIT')
                    self.assertEqual(ports[end]['y_mm'], 65)
                else:
                    self.assertIsNone(ports[neck])
                    self.assertIsNone(ports[end])

    def test_explicit_terminal_socket_glyph_requires_its_opposite_port(self):
        lower, upper = (0, 0, 14), (0, 0, 20)
        tube = Component('T', 100, 'pipe', 2, '', 'NONE', 0, [(0, 0, 0), lower], 25)
        for end_type,method in (('SC','native-threaded-fitting-port'),('SW','native-socket-terminal-port')):
            fitting = Component('M', 95, 'misc', 1, 'FITTING', 'CHSW', 0,
                                [lower, upper], 25, [(lower, upper)], end_types={1:'SW', 2:end_type})
            explicit = Component('W', 120, 'weld', 3, '', end_type, 0, [upper], 25)
            model = model_for(fitting, tube, explicit)
            for opposite_glyph in (True, False):
                with self.subTest(end_type=end_type, opposite_glyph=opposite_glyph):
                    lower_mark = socket(20, 16) if opposite_glyph else []
                    sheet = sheet_for([*lower_mark, *socket(20, 20)], 'FITTING', (20, 20))
                    rows, _ = build_welds(model, WeldRules(), boundaries=[], split_plan=[])
                    locate_welds(model, [sheet], rows)
                    terminal = next(row for row in rows if row['source'] == 'explicit')
                    if opposite_glyph:
                        self.assertEqual(terminal['location']['method'], method)
                        self.assertEqual((terminal['location']['x_mm'], terminal['location']['y_mm']), (20, 20))
                    else:
                        self.assertIsNone(terminal['location'])


class NativeStrokeLocatingTests(unittest.TestCase):
    def test_connected_fittings_use_a_unique_weld_on_their_paper_axis(self):
        start, joint, end = (0, 0, 0), (0, 100, 0), (0, 200, 0)
        first = Component('A', 45, 'tee', 1, 'FIRST', 'TEBW', 0, [joint], 50, [(joint, start)])
        second = Component('B', 45, 'tee', 2, 'SECOND', 'TEBW', 0, [joint], 50, [(joint, end)])
        model = model_for(first, second)
        left, right = (20, 20), (24, 40)
        for axis, marks, expected in (([left, right], [(22, 30)], (22, 30)),
                                      ([], [(22, 30)], None),
                                      ([left, right], [(22, 30), (23, 35)], None)):
            with self.subTest(axis=axis, marks=marks):
                paths = [axis, *(path for x, y in marks for path in filled_dot(x, y))]
                sheet = sheet_for(paths, 'FIRST', left)
                sheet.hits.append(Hit('SECOND', 'SECOND', right))
                rows, _ = build_welds(model, WeldRules(), boundaries=[], split_plan=[])
                hits = {hit.reference: [hit] for hit in sheet.hits}
                indexes = {1: (hits, native_weld_symbols(sheet.plot), (0, 0), True)}
                locate_joined_fitting_ports(model, [sheet], rows, indexes, continuous_axis)
                location = rows[0]['location']
                self.assertEqual((location['x_mm'], location['y_mm']) if location else None, expected)

    def test_support_hit_is_corrected_by_its_bar_pair_and_continuous_tube(self):
        from app.services.components.build import build_objects
        from app.services.components.locating import locate_objects

        root = (0, 0, 75)
        model = model_for(
            Component('A', 100, 'pipe', 1, '', 'NONE', 0, [(0, 0, 0), root], 50),
            Component('SUP', 150, 'support', 2, 'SUP', '', 0, [root], 50),
            Component('B', 100, 'pipe', 3, '', 'NONE', 0, [root, (0, 0, 150)], 50))
        point = (30, 35)
        paths = [stem((30, 20), point), stem(point, (30, 49))]
        bars = [[(28, 33.2), (28, 36.8)], [(32, 33.2), (32, 36.8)]]
        for confirmed in (True, False):
            with self.subTest(confirmed=confirmed):
                sheet = sheet_for([*paths, *bars] if confirmed else paths, 'SUP', (40, 45))
                rows = build_objects(model, active_types=['support'])
                locate_objects(model, [sheet], rows)
                row, = rows
                if confirmed:
                    self.assertEqual(row['location']['method'], 'native-support-bar-pair')
                    self.assertEqual((row['location']['x_mm'], row['location']['y_mm']), point)
                else:
                    self.assertEqual(row['location_status'], 'unresolved')
                    self.assertTrue(row['review_notes'])

    def test_filled_weld_outline_can_share_a_pen_path_with_the_hatch(self):
        outline, *hatch = filled_dot(20, 25)
        outline.append((19.7, 24.7))
        sheet = sheet_for([outline, *hatch], 'A', (20, 25))
        self.assertEqual([s['point'] for s in native_weld_symbols(sheet.plot)], [(20, 25)])
        sheet.plot.paths = [outline]
        self.assertEqual(native_weld_symbols(sheet.plot), [])

    def test_joined_elbow_strokes_disambiguate_offset_hits_and_duplicate_pages(self):
        center, a, b = (0, 0, 0), (0, 0, -75), (70, -70, 0)
        elbow = Component('E', 35, 'elbow', 1, 'ELBOW', 'ELBW', 0, [a, b], 50,
                          [(a, center), (center, b)])
        model = model_for(elbow, Component('A', 100, 'pipe', 2, '', 'NONE', 0, [a, (0, 0, -180)], 50),
                          Component('B', 100, 'pipe', 3, '', 'NONE', 0, [b, (160, -160, 0)], 50))
        first, second = (28, 25), (37, 34)
        inside_a, inside_b = (28, 31), (31, 34)
        strokes = [*filled_dot(*first), *filled_dot(*second), stem(first, inside_a), stem(inside_b, second)]
        for skey, has_curve, copies, expected in (('ELBW', True, 1, 2), ('ELBW', False, 1, 0), ('ELBW', True, 2, 0),
                                                  ('ELSW', True, 1, 2), ('ELSW', False, 1, 0)):
            with self.subTest(skey=skey, has_curve=has_curve, sheets=copies):
                elbow.skey = skey
                paths = [*strokes, curved_stroke(inside_a, (28, 34), inside_b)] if has_curve else strokes
                sheet = sheet_for(paths, 'ELBOW', (23, 35))
                pages = [sheet, replace(sheet, number=2)] if copies == 2 else [sheet]
                rows, _ = build_welds(model, WeldRules(), boundaries=[], split_plan=[])
                locate_welds(model, pages, rows)
                located = [row['location'] for row in rows if row['location']]
                self.assertEqual(len(located), expected)
                if located:
                    self.assertTrue(all(loc['method'] == 'native-fitting-stroke-ports' for loc in located))
                    self.assertEqual({(loc['x_mm'], loc['y_mm']) for loc in located}, {first, second})

    def test_schematic_elbow_axis_can_locate_its_actual_connected_tube(self):
        center, a, b, end = (0, 0, 0), (-100, 0, 0), (0, 100, -100), (0, 300, -300)
        model = model_for(
            Component('E', 35, 'elbow', 1, 'ELBOW', 'ELBW', 0, [a, b], 50, [(a, center), (center, b)]),
            Component('A', 100, 'pipe', 2, '', 'NONE', 0, [a, (-240, 0, 0)], 50),
            Component('B', 100, 'pipe', 3, '', 'NONE', 0, [b, end], 50),
            Component('W', 120, 'weld', 4, '', 'BW', 0, [end], 50))
        first, second, terminal = (42.2, 45.5), (45.5, 42.2), (33.5, 21.4)
        inside_a, inside_b = (47.4, 48.5), (48.5, 47.4)
        paths = [*filled_dot(*first), *filled_dot(*second), *filled_dot(*terminal),
                 stem(first, inside_a), stem(inside_b, second), stem(second, terminal),
                 curved_stroke(inside_a, (50, 50), inside_b)]
        sheet = sheet_for(paths, 'ELBOW', (50, 50))
        rows, _ = build_welds(model, WeldRules(), boundaries=[], split_plan=[])
        ports = {tuple(row['xyz_mm']): row for row in rows}
        ports[a].update(location_status='manual', location={'page': 1, 'x_mm': first[0], 'y_mm': first[1]})
        locate_welds(model, [sheet], rows)
        self.assertEqual(ports[a]['location_status'], 'manual')
        self.assertEqual(ports[b]['location']['method'], 'native-fitting-stroke-ports')
        self.assertAlmostEqual(ports[end]['location']['x_mm'], terminal[0])
        self.assertAlmostEqual(ports[end]['location']['y_mm'], terminal[1])

    def test_small_dashed_butt_outline_requires_a_closed_run_of_pen_dashes(self):
        paths = [[(20, 19.3), (20.4, 19.3)], [(20.7, 19.4), (21.1, 19.4), (21.2, 19.7)],
                 [(21.3, 20), (20.6, 20.4)], [(20.3, 20.5), (20, 20.7), (19.6, 20.7)],
                 [(19.3, 20.6), (18.9, 20.6), (18.8, 20.3)], [(18.7, 20), (19.4, 19.6)],
                 [(19.7, 19.5), (20, 19.3)]]
        self.assertTrue(has_dashed_butt_outline(sheet_for(paths, 'A', (20, 20)).plot, (20, 20)))
        self.assertFalse(has_dashed_butt_outline(sheet_for(paths[:-1], 'A', (20, 20)).plot, (20, 20)))

    def test_reducer_faces_correct_weak_assignment_and_respect_manual_location(self):
        lower, upper = (0, 0, 20), (0, 0, 40)
        model = model_for(
            Component('R', 70, 'reducer', 1, 'REDUCER', 'RCBW', 0, [lower, upper], 50, [(lower, upper)]),
            Component('A', 100, 'pipe', 2, '', 'NONE', 0, [(0, 0, 0), lower], 50),
            Component('B', 100, 'pipe', 3, '', 'NONE', 0, [upper, (0, 0, 90)], 25))
        outline = [(30, 35), (28, 35), (29.5, 41), (30.5, 41), (32, 35), (30, 35)]
        strokes = [outline, *filled_dot(30, 35), *filled_dot(30, 41), [(30, 27), (30, 35)], [(30, 41), (30, 62)]]
        sheet = sheet_for(strokes, 'REDUCER', (30, 49))
        indexes = {1: ({'REDUCER': sheet.hits}, native_weld_symbols(sheet.plot), (0, 0), False)}
        for status in ('located', 'manual'):
            with self.subTest(status=status):
                rows, _ = build_welds(model, WeldRules(), boundaries=[], split_plan=[])
                ports = {tuple(row['xyz_mm']): row for row in rows}
                ports[lower].update(location_status=status, location={'page': 1, 'x_mm': 30, 'y_mm': 41})
                self.assertEqual(locate_reducer_ports(model, [sheet], rows, indexes), status == 'located')
                self.assertAlmostEqual(ports[lower]['location']['y_mm'], 35 if status == 'located' else 41)
                if status == 'located':
                    self.assertAlmostEqual(ports[upper]['location']['y_mm'], 41)
                else:
                    self.assertIsNone(ports[upper]['location'])

    def test_reducer_quadrilateral_uses_both_visible_weld_marks_and_axes(self):
        lower, upper = (0, 0, 20), (0, 0, 40)
        model = model_for(
            Component('R', 55, 'reducer', 1, 'REDUCER', 'RCBW', 0, [lower, upper], 50, [(lower, upper)]),
            Component('W', 120, 'weld', 2, '', 'BW', 0, [lower], 50),
            Component('T', 100, 'pipe', 3, '', '', 0, [upper, (0, 0, 90)], 50),
        )
        outline = [(29.5, 35), (30.5, 35), (32, 41), (28, 41), (29.5, 35)]
        strokes = [outline, *filled_dot(30, 35.5), *filled_dot(30, 41.5), [(30, 41), (30, 62)]]
        for has_axis in (True, False):
            with self.subTest(has_axis=has_axis):
                paths = [*strokes, [(30, 33), (30, 35)]] if has_axis else strokes
                sheet = sheet_for(paths, 'REDUCER', (29.1, 38))
                rows, _ = build_welds(model, WeldRules(), boundaries=[], split_plan=[])
                locate_welds(model, [sheet], rows)
                ports = {tuple(row['xyz_mm']): row['location'] for row in rows}
                if has_axis:
                    self.assertEqual(ports[lower]['method'], 'native-reducer-outline-ports')
                    self.assertEqual(ports[lower]['y_mm'], 35.5)
                    self.assertEqual(ports[upper]['y_mm'], 41.5)
                else:
                    self.assertIsNone(ports[lower])
                    self.assertIsNone(ports[upper])
