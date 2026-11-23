from pathlib import Path
import unittest
from unittest.mock import patch

from app.domain.models import Component, Hit, Pipeline, Plot, Sheet
from app.domain.rules import WeldRules
from app.parsers.idf import parse_idf
from app.services.bundles import pair_sheets
from app.services.locating import component_anchor, locate_welds
from app.services.welds import build_welds
from tests.test_native_joint_ports import filled_dot, sheet_for

ROOT = Path(__file__).parent / 'data/project_variants/ces'


def terminal_fixture():
    options = [0] * 140
    options[41] = 3
    pipe = Component('P', 100, 'pipe', 1, 'TUBE', 'NONE', 0,
                     [(0, 0, 0), (0, 0, 1000)], 50, [((0, 0, 0), (0, 0, 1000))])
    a = Component('A', 120, 'weld', 2, '', 'BW', 0, [(0, 0, 0)], 50)
    b = Component('B', 120, 'weld', 3, '', 'BW', 0, [(0, 0, 1000)], 50)
    model = Pipeline('T', 'PDMS', options, (0, 0, 0), 'mm', [pipe, a, b], {}, {}, [])
    rows, _ = build_welds(model, WeldRules())
    target = next(r for r in rows if r['xyz_mm'] == [0, 0, 0])
    other = next(r for r in rows if r is not target)
    other.update(location={'page': 1, 'x_mm': 50, 'y_mm': 60, 'method': 'manual', 'references': []}, location_status='manual')
    sheet = Sheet(1, 'T', Plot(100, 100, [], [((50, 10), (50, 60))], 0), [])
    symbols = [{'point': (50, 10), 'kind': 'native-filled-butt-symbol'}]
    return model, sheet, rows, target, other, symbols


class TerminalMatchingTests(unittest.TestCase):
    def test_valve_hit_without_explicit_locator_uses_center(self):
        model, _, _, _, _, _ = terminal_fixture()
        valve = Component('V', 130, 'valve', 1, 'V', 'VTSW', 0,
                          [(0, 0, 100), (0, 0, 200)], 50, [((0, 0, 100), (0, 0, 200))])
        self.assertEqual(component_anchor(valve, model), (0, 0, 150))
        model.locators['V'] = (0, 0, 180)
        self.assertEqual(component_anchor(valve, model), (0, 0, 180))

    def test_ces_all_twenty_one_welds_have_distinct_positions(self):
        model = parse_idf((ROOT / '25-CWS-56304-106.idf').read_bytes())
        rows, _ = build_welds(model, WeldRules(cs_length_m=1000, ss_length_m=1000))
        locate_welds(model, pair_sheets(ROOT, model.name), rows)
        self.assertEqual([(r['number'], r['location_status']) for r in rows if not r['location']], [])
        self.assertEqual(len(rows), 21)
        self.assertEqual(len({(r['location']['page'], round(r['location']['x_mm'], 2),
                              round(r['location']['y_mm'], 2)) for r in rows}), 21)
        first = next(r for r in rows if r['xyz_mm'] == [6600, 11756, 5090.15])
        self.assertAlmostEqual(first['location']['x_mm'], 358)
        self.assertAlmostEqual(first['location']['y_mm'], 141)
        top = next(r for r in rows if r['xyz_mm'] == [2943.85, 12457.78, 7289.89])
        self.assertAlmostEqual(top['location']['y_mm'], 337.4)

    def test_unique_terminal_symbol_requires_proven_axis_and_correct_direction(self):
        model, sheet, rows, target, _, symbols = terminal_fixture()
        with patch('app.services.locating.native_weld_symbols', return_value=symbols):
            locate_welds(model, [sheet], rows)
        self.assertIsNotNone(target['location'])
        self.assertEqual(target['location']['y_mm'], 10)
        self.assertEqual(target['location']['method'], 'native-terminal-axis-IDF-HIT')

    def test_support_between_tube_records_anchors_the_terminal(self):
        for case in ('verified', 'missing-bar', 'broken-axis'):
            with self.subTest(case=case):
                model, _, _, _, _, _ = terminal_fixture()
                first_tube = model.components[0]
                support_point = (0, 0, 500)
                first_tube.ports[1] = support_point
                first_tube.segments[:] = [((0, 0, 0), support_point)]
                model.components.extend([
                    Component('S', 150, 'support', 4, 'SUPPORT', '', 0, [support_point], 50),
                    Component('P2', 100, 'pipe', 5, 'TUBE2', 'NONE', 0,
                              [support_point, (0, 0, 1000)], 50, [(support_point, (0, 0, 1000))]),
                ])
                rows, _ = build_welds(model, WeldRules())
                target = next(row for row in rows if row['xyz_mm'] == [0, 0, 0])
                paths = [*filled_dot(50, 10), [(48, 33.2), (48, 36.8)]]
                if case != 'missing-bar':
                    paths.append([(52, 33.2), (52, 36.8)])
                if case == 'broken-axis':
                    paths.extend([[(50, 10), (50, 20)], [(50, 28), (50, 60)]])
                else:
                    paths.append([(50, 10), (50, 60)])
                sheet = sheet_for(paths, 'SUPPORT', (50, 35))
                locate_welds(model, [sheet], rows)
                if case == 'verified':
                    self.assertEqual(target['location_status'], 'located')
                    self.assertEqual(target['location']['method'], 'native-terminal-axis-support-PLT')
                    self.assertAlmostEqual(target['location']['y_mm'], 10)
                else:
                    self.assertIsNone(target['location'])

    def test_terminal_is_not_guessed_from_wrong_or_incomplete_evidence(self):
        for case in ['broken-axis', 'wrong-direction', 'other-page', 'no-anchor', 'wrong-kind', 'split-source']:
            model, sheet, rows, target, other, symbols = terminal_fixture()
            if case == 'broken-axis': sheet.plot.segments = [((50, 10), (50, 25)), ((50, 40), (50, 60))]
            if case == 'wrong-direction':
                symbols[0]['point'] = (50, 90)
                sheet.plot.segments = [((50, 60), (50, 90))]
            if case == 'other-page': other['location']['page'] = 2
            if case == 'no-anchor': other.update(location=None, location_status='unresolved')
            if case == 'wrong-kind': symbols[0]['kind'] = 'native-socket-symbol'
            if case == 'split-source': target['source'] = 'split'
            with self.subTest(case=case), patch('app.services.locating.native_weld_symbols', return_value=symbols):
                locate_welds(model, [sheet], rows)
                self.assertIsNone(target['location'])

    def test_multiple_terminal_symbols_remain_ambiguous(self):
        model, sheet, rows, target, _, symbols = terminal_fixture()
        symbols.append({'point': (50, 30), 'kind': 'native-filled-butt-symbol'})
        with patch('app.services.locating.native_weld_symbols', return_value=symbols):
            locate_welds(model, [sheet], rows)
        self.assertIsNone(target['location'])
        self.assertEqual(target['location_status'], 'ambiguous')
        self.assertEqual(len(target['location_candidates']), 2)

    def test_occupied_paper_position_does_not_create_a_second_physical_weld(self):
        model, sheet, rows, target, _, symbols = terminal_fixture()
        occupied = dict(target, weld_id='OCCUPIED', component_ids=[], xyz_mm=[999, 999, 999],
                        location={'page': 1, 'x_mm': 50, 'y_mm': 10, 'method': 'manual'},
                        location_status='manual', location_candidates=[], review_notes=[])
        rows.append(occupied)
        with patch('app.services.locating.native_weld_symbols', return_value=symbols):
            locate_welds(model, [sheet], rows)
        self.assertIsNone(target['location'])
        self.assertIsNotNone(occupied['location'])

    def test_explicit_native_ambiguity_is_not_overwritten_by_terminal_inference(self):
        for second_page in [1, 2]:
            model, sheet, rows, target, _, symbols = terminal_fixture()
            reference = 'WELD_' + target['weld_id']
            sheet.hits = [Hit(reference, 'WELD', (50, 10))]
            other = Sheet(second_page, 'other', Plot(100, 100, [], [], 0),
                          [Hit(reference, 'WELD', (70, 20))])
            sheets = [sheet, other] if second_page == 2 else [sheet]
            if second_page == 1:
                sheet.hits.extend(other.hits)
            with self.subTest(page=second_page), patch('app.services.locating.native_weld_symbols', return_value=symbols):
                locate_welds(model, sheets, rows)
            self.assertIsNone(target['location'])
            self.assertEqual(target['location_status'], 'ambiguous')
            self.assertEqual(len(target['location_candidates']), 2)


if __name__ == '__main__':
    unittest.main()
