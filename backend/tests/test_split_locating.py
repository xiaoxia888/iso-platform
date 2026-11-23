import unittest
from app.domain.models import Component,Pipeline,Plot,Sheet,Hit
from app.services.split_locating import locate_splits
from app.services.native_axis_anchors import support_controls
from app.services.locating import continuous_axis
from tests.test_native_port_geometry import row


class SplitLocatingTests(unittest.TestCase):
    def fixture(self):
        pipe=Component('P',100,'pipe',1,'P','NONE',1,[(0,0,0),(0,0,4000)],50)
        model=Pipeline('ANY','native',[0]*140,(0,0,0),'mm',[pipe],{}, {},[])
        a=row('A',(0,0,1000),'bw',('P',));a.update(location={'page':1,'x_mm':20,'y_mm':20,'references':['A']},location_status='located')
        b=row('B',(0,0,3000),'bw',('P',));b.update(location={'page':1,'x_mm':20,'y_mm':80,'references':['B']},location_status='located')
        cut=row('CUT',(0,0,2000),'bw',('P',));cut.update(source='split',stock_ends_mm=[[0,0,0],[0,0,4000]],review_notes=[])
        sheet=Sheet(1,'a',Plot(100,100,[],[((20,10),(20,90))],0),[])
        return model,sheet,[a,b,cut]

    def test_internal_controls_locate_a_cut_even_if_whole_stock_endpoints_have_no_weld(self):
        model,sheet,rows=self.fixture();locate_splits(model,[sheet],rows,continuous_axis)
        self.assertEqual((rows[-1]['location']['x_mm'],rows[-1]['location']['y_mm']),(20,50))
        self.assertEqual(rows[-1]['location_status'],'located')
        self.assertEqual(rows[-1]['review_notes'],[])

    def test_missing_control_and_native_axis_gap_are_not_extrapolated(self):
        for missing in ('control','axis'):
            model,sheet,rows=self.fixture()
            if missing=='control':rows[1]['location']=None
            else:sheet.plot.segments=[((20,10),(20,35)),((20,55),(20,90))]
            locate_splits(model,[sheet],rows,continuous_axis)
            self.assertIsNone(rows[-1]['location'])

    def test_identical_control_on_two_pages_stays_ambiguous(self):
        from copy import deepcopy
        model,sheet,rows=self.fixture();other=deepcopy(sheet);other.number=2
        extra=deepcopy(rows[:2])
        for value in extra:value['location']['page']=2
        cut=rows.pop();rows.extend(extra);rows.append(cut)
        locate_splits(model,[sheet,other],rows,continuous_axis)
        self.assertIsNone(cut['location']);self.assertEqual(cut['location_status'],'ambiguous')

    def test_native_cut_hit_ambiguity_is_not_overwritten_by_interpolation(self):
        model,sheet,rows=self.fixture();cut=rows[-1]
        cut.update(location_status='ambiguous',location_candidates=[{'method':'native-weld-point-HIT','page':1},{'method':'native-weld-point-HIT','page':2}])
        locate_splits(model,[sheet],rows,continuous_axis)
        self.assertIsNone(cut['location']);self.assertEqual(len(cut['location_candidates']),2)

    def test_support_bar_pair_supplies_a_control_without_creating_a_weld(self):
        model,sheet,rows=self.fixture();model.options[41]=3
        support=Component('S',150,'support',2,'SUPPORT','',1,[(0,0,0)],50);model.components.append(support)
        # Native bar pair is parallel to the vertical tube, separated horizontally.
        sheet.plot.paths=[[(18,8.2),(18,11.8)],[(22,8.2),(22,11.8)]]
        sheet.plot.segments=[((20,0),(20,90))]
        sheet.hits=[Hit('SUPPORT','SUPPORT',(20.5,10))]
        controls=support_controls(model,[sheet])
        self.assertEqual(len(controls),1);self.assertEqual(controls[0][0],(0,0,0))
        self.assertEqual((controls[0][1]['x_mm'],controls[0][1]['y_mm']),(20,10))
        self.assertEqual(len(rows),3)
