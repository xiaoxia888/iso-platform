from collections import Counter
import unittest

from pydantic import ValidationError

from app.domain.rules import WeldRules, display_number
from app.parsers.idf import parse_idf
from app.services.stock_clearance import split_positions
from app.services.welds import build_welds
from tests.fixtures import geometry, idf, text


class WeldTests(unittest.TestCase):
    def test_short_tail_policy_is_explicit_at_boundaries(self):
        self.assertEqual(split_positions(12.1, 12, .2), [])
        self.assertEqual(split_positions(12.2, 12, .2), [12])
        self.assertEqual(split_positions(24.1, 12, .2), [12])
        self.assertEqual(split_positions(24.2, 12, .2), [12, 24])

    def test_split_welds_follow_the_natural_counter(self):
        rules = WeldRules(cs_length_m=2, prefixes={'bw': 'B'})
        welds, _ = build_welds(parse_idf(idf()), rules)
        self.assertEqual([row['number'] for row in welds], ['B1', 'B2', 'B3'])
        self.assertEqual([row['xyz_mm'][0] for row in welds], [0, 2000, 4000])

    def test_unconfigured_types_share_counter_and_configured_types_separate(self):
        extra = [geometry(100, (4500, 0, 0), (6000, 0, 0), material=1), text(-39, '2/2'),
                 geometry(126, (6000, 0, 0), (6100, 0, 0), material=1, skey='NRSC'), text(-39, '3/3')]
        welds, _ = build_welds(parse_idf(idf(extra)), WeldRules(prefixes={'scw': 'G'}))
        self.assertEqual(Counter(row['number'] for row in welds), Counter(['1', '2', 'G1']))

    def test_classification_hook_uses_stable_ids_and_adds_suffix(self):
        class Classifier:
            def classify(self, pipeline, welds):
                return {welds[0]['weld_id']: 'shop'}
        model = parse_idf(idf())
        plain, _ = build_welds(model, WeldRules())
        classified, _ = build_welds(model, WeldRules(), classifier=Classifier())
        self.assertEqual(plain[0]['weld_id'], classified[0]['weld_id'])
        self.assertEqual(classified[0]['number'], '1S')
        self.assertEqual(plain[0]['classification'], 'unknown')

    def test_support_does_not_restart_stock_segmentation(self):
        extra = [geometry(150, (7500, 0, 0)), text(-39, 'SUPPORT'),
                 geometry(100, (7500, 0, 0), (15000, 0, 0), material=1), text(-39, 'NEXT-TUBE')]
        model = parse_idf(idf(extra, length=7500))
        welds, _ = build_welds(model, WeldRules())
        cuts = [row for row in welds if row['source'] == 'split']
        self.assertEqual([row['xyz_mm'] for row in cuts], [[12000, 0, 0]])
        self.assertEqual(len(welds), 2)

    def test_page_break_continues_straight_stock_without_creating_a_weld(self):
        start, join, end = (0, 0, 0), (7500, 0, 0), (15000, 0, 0)
        origin_weld = (geometry(120, start)+'\n'+text(-39, '1/1')+'\n').encode('ascii')
        marker = text(-38, '++++')
        tube = geometry(100, join, end, material=1)

        def recognize(records, rules=None):
            source = idf(records, length=7500).replace(origin_weld, b'', 1)
            rows, _ = build_welds(parse_idf(source), rules or WeldRules())
            return [(tuple(row['xyz_mm']), row['source']) for row in rows]

        self.assertEqual(recognize([marker, tube]), [((12000, 0, 0), 'split')])
        self.assertEqual(recognize([marker, tube], WeldRules(cs_length_m=7.5)), [(join, 'split')])
        self.assertEqual(recognize([tube]), [(join, 'connection')])
        self.assertEqual(recognize([marker, tube, geometry(120, join, skey='BW')]), [(join, 'explicit')])
        self.assertEqual(recognize([marker, geometry(100, join, end, material=2)]), [(join, 'connection')])
        self.assertEqual(recognize([marker, geometry(100, join, (7500, 7500, 0), material=1)]), [(join, 'connection')])

    def test_olet_root_keeps_through_stock_continuous_and_respects_an_explicit_seam(self):
        root = (6030.15, 0, 0)
        branch = [geometry(40, root, root, material=1), text(-39, 'OLET'),
                  geometry(41, root, (root[0], 47, 0), bore=16, material=1, skey='SKSW'),
                  geometry(42, root, root, material=1),
                  geometry(100, root, (8446.01, 0, 0), material=1), text(-39, 'LSTU_OLET')]
        for explicit in (False, True):
            with self.subTest(explicit=explicit):
                extra = [*branch, geometry(120, root, material=1, skey='BW')] if explicit else branch
                source = idf(extra, length=root[0]).replace(b'PIPE CS BW', b'PIPE 304L BW')
                welds, _ = build_welds(parse_idf(source), WeldRules())
                cuts = [tuple(round(value, 2) for value in r['xyz_mm']) for r in welds if r['source'] == 'split']
                self.assertEqual(cuts, [] if explicit else [(6000, 0, 0)])
                self.assertTrue(any(r['kind'] == 'olet' for r in welds))

    def test_free_flange_weld_neck_is_distinguished_from_a_bolted_face(self):
        for has_gasket in (True, False):
            extra = ([geometry(110, (4500, 0, 0), (4503, 0, 0), material=1)] if has_gasket else [])
            extra += [geometry(105, (4503 if has_gasket else 4500, 0, 0), (4600, 0, 0), material=1, skey='FLWN'),
                      text(-39, '9/9'), text(-30, 'OTHER-LINE')]
            welds, _ = build_welds(parse_idf(idf(extra)), WeldRules())
            boundaries = [row for row in welds if row['source'] == 'boundary']
            self.assertEqual(len(boundaries), int(has_gasket))

    def test_unknown_material_is_not_silently_split_as_carbon_steel(self):
        data = idf(length=15000).replace(b'PIPE CS BW', b'UNIDENTIFIED').replace(b'P-CS', b'P-UNK')
        model = parse_idf(data)
        welds, warnings = build_welds(model, WeldRules())
        self.assertEqual(len(welds), 1)
        self.assertTrue(warnings)
        mapped, _ = build_welds(model, WeldRules(material_groups={'P-UNK': 'SS'}))
        self.assertEqual(sum(row['source'] == 'split' for row in mapped), 2)

    def test_rule_validation_rejects_invalid_lengths_and_label_whitespace(self):
        for values in ({'cs_length_m': 0}, {'cs_length_m': float('nan')}, {'min_remainder_m': 7},
                       {'prefixes': {'bw': ' bad '}}, {'shop_suffix': ' bad '}):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                WeldRules(**values)
