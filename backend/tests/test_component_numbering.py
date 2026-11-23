from pathlib import Path
import unittest

from app.domain.rules import WeldRules
from app.parsers.idf import parse_idf
from tests.fixtures import geometry, idf, text


def joint_source():
    return idf([
        geometry(105, (4500,0,0), (4600,0,0), skey='FLWN', material=1),text(-39,'F1'),
        geometry(110, (4600,0,0), (4603,0,0), material=1),text(-39,'G1'),
        geometry(115, bore=8, material=1),
        geometry(105, (4603,0,0), (4703,0,0), skey='FLWN', material=1),text(-39,'F2'),
        geometry(100, (4703,0,0), (5000,0,0), material=1),
        geometry(105, (5000,0,0), (5100,0,0), skey='FLWN', material=1),text(-39,'F3'),
        geometry(110, (5100,0,0), (5103,0,0), material=1),text(-39,'G2'),
        geometry(130, (5103,0,0), (5303,0,0), skey='VTFL', material=1),text(-39,'V1'),
        geometry(110, (5303,0,0), (5306,0,0), material=1),text(-39,'G3'),
        geometry(105, (5306,0,0), (5406,0,0), skey='FLWN', material=1),text(-39,'F4'),
        geometry(150, (1000,0,0), material=1),text(-39,'S1'),text(-37,'U1-A'),text(-22,'DESIGN-A'),
        geometry(150, (2000,0,0), material=1),text(-39,'S2'),
        geometry(150, (1000,0,0), material=1),text(-39,'S3'),text(-37,'U2-A'),text(-22,'DESIGN-B')])


class ComponentNumberingTests(unittest.TestCase):
    def build(self, source=None, previous=(), **values):
        from app.domain.component_numbering import ComponentNumbering
        from app.services.components.build import build_objects
        unit=values.pop('unit_no','')
        return build_objects(parse_idf(source or joint_source()), ComponentNumbering(**values), previous,active_types=['valve','flange','support'],unit_no=unit)

    def test_chengda_groups_use_representative_flange_or_integrated_gasket(self):
        rows = self.build()
        joints = [r for r in rows if r['object_type']=='flange']
        self.assertEqual(len(joints), 3)
        self.assertEqual([r['number'] for r in joints], ['FL1','FL2','FL3'])
        self.assertEqual([r['target_reference'] for r in joints], ['F1','G2','G3'])
        self.assertEqual([r['pair_kind'] for r in joints], ['FLANGE-FLANGE','FLANGED-COMPONENT-JOINT','FLANGED-COMPONENT-JOINT'])
        self.assertEqual(len({r['object_id'] for r in joints}), 3)
        valves = [r for r in rows if r['object_type']=='valve']
        self.assertEqual([r['number'] for r in valves], ['V1'])

    def test_nonadjacent_same_position_supports_have_one_number_and_retain_members(self):
        supports = [r for r in self.build() if r['object_type']=='support']
        self.assertEqual(len(supports), 2)
        merged = next(r for r in supports if r['xyz_mm']==[1000,0,0])
        self.assertEqual(merged['number'], 'SP1')
        self.assertEqual(len(merged['members']), 2)
        self.assertEqual(set(merged['cells']['支架图集号'].split('；')), {'U1-A','U2-A'})
        self.assertEqual(merged['cells']['支架坐标'], '1000.00,0.00,0.00')

    def test_manual_edits_survive_and_each_pipeline_has_its_own_counter(self):
        previous=self.build()
        valve=next(r for r in previous if r['object_type']=='valve')
        valve.update(number='MANUAL-V',manual_number='MANUAL-V',number_source='manual',
                     location_status='manual',location={'page':1,'x_mm':30,'y_mm':40,'method':'manual'})
        current=self.build(previous=previous,valve={'prefix':'VV','start':7,'enabled':True})
        saved=next(r for r in current if r['object_id']==valve['object_id'])
        self.assertEqual((saved['number'],saved['location_status']),('MANUAL-V','manual'))
        self.assertTrue(saved['enabled'])
        other=self.build(joint_source().replace(b'   -6 TEST',b'   -6 OTHER'))
        self.assertEqual(next(r for r in other if r['object_type']=='valve')['number'],'V1')

    def test_standalone_flange_and_blind_pair_do_not_number_a_gasket_twice(self):
        source=idf([geometry(105,(4500,0,0),(4600,0,0),skey='FLWN'),text(-39,'F1'),
                    geometry(110,(4600,0,0),(4603,0,0)),text(-39,'G'),
                    geometry(105,(4603,0,0),(4613,0,0),skey='FLBL'),text(-39,'BLIND'),
                    geometry(105,(9000,0,0),(9100,0,0),skey='FLWN'),text(-39,'ALONE')])
        joints=[r for r in self.build(source) if r['object_type']=='flange']
        self.assertEqual(len(joints),2)
        self.assertEqual([r['target_reference'] for r in joints],['F1','ALONE'])
        self.assertEqual(joints[0]['pair_kind'],'FLANGE-BLIND')
        self.assertTrue(joints[1]['review_notes'])

    def test_ep3d_business_column_counts_and_unknown_metadata(self):
        from app.services.components.tables import COLUMNS
        self.assertEqual({k:len(v) for k,v in COLUMNS.items()},{'valve':8,'flange':16,'support':11})
        for row in self.build(unit_no='UNIT-01'):
            self.assertEqual(row['cells']['单元号'],'UNIT-01')
            self.assertEqual(row['cells']['UCI'],'')
            self.assertEqual(list(row['cells']),COLUMNS[row['object_type']])

    def test_equipment_boundary_flange_keeps_its_gasket_and_bolt_evidence(self):
        source=idf([geometry(110,(4497,0,0),(4500,0,0),material=1),text(-39,'G'),
                    geometry(115,bore=24,material=1).replace(',       0 ,',',      16 ,'),
                    geometry(105,(4500,0,0),(4600,0,0),skey='FLWN',material=1),text(-39,'F')])
        flange=next(r for r in self.build(source) if r['object_type']=='flange')
        self.assertEqual(flange['cells']['垫片数量'],1)
        self.assertEqual(flange['cells']['螺栓数量'],16)
        self.assertEqual(flange['target_reference'],'F')

    def test_two_unmanaged_blinds_do_not_acquire_the_same_stable_identity(self):
        source=idf([geometry(105,(4500,0,0),(4600,0,0),skey='FLBL'),
                    geometry(110,(4600,0,0),(4603,0,0)),
                    geometry(105,(4603,0,0),(4703,0,0),skey='FLBL')])
        rows=[r for r in self.build(source) if r['object_type']=='flange']
        self.assertEqual(len(rows),2)
        self.assertEqual(len({r['object_id'] for r in rows}),2)

    def test_manual_number_does_not_shift_the_other_automatic_numbers(self):
        previous=self.build();supports=[r for r in previous if r['object_type']=='support']
        first=supports[0];first.update(number='SP-CUSTOM',manual_number='SP-CUSTOM',number_source='manual')
        current=[r for r in self.build(previous=previous) if r['object_type']=='support']
        self.assertEqual([r['number'] for r in current],['SP-CUSTOM','SP2'])


if __name__=='__main__':unittest.main()
