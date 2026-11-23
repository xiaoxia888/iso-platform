import unittest
from app.domain.models import Component,Pipeline,Plot,Sheet,Hit
from app.services.native_port_geometry import locate_native_ports,outline_axis_tip


def row(key,point,kind='bw',owners=('T',)):
    return {'weld_id':key,'xyz_mm':point,'kind':kind,'component_ids':list(owners),'source':'connection','location':None,'location_status':'unresolved','location_candidates':[]}


class NativePortGeometryTests(unittest.TestCase):
    def model(self,parts):
        options=[0]*140;options[41]=3
        return Pipeline('TEST','native',options,(0,0,0),'mm',parts,{}, {},[])

    def wall_fixture(self):
        pipe=Component('P',100,'pipe',1,'P','NONE',1,[(-1000,0,0),(1000,0,0)],100)
        olet=Component('O',40,'olet',2,'O','SKSW',1,[(0,0,0),(0,0,100)],25,
                       [((0,0,0),(0,0,0)),((0,0,0),(0,0,100)),((0,0,0),(0,0,0))],branch_ports=[(0,0,100)])
        outline=[(30,30),(31.3,29.2),(32.4,30.6),(31.3,33.2),(28.5,34.8),(27.6,33.4),(28.5,30.8),(30,30)]
        axis=((21.339746,25),(38.660254,35))
        sheet=Sheet(1,'x',Plot(100,100,[outline],[axis],0),[Hit('O','OLET',(30,30.2))])
        rows=[row('ROOT',(0,0,0),'olet',('P','O')),row('END',(0,0,100),'sw',('O',))]
        return self.model([pipe,olet]),sheet,rows

    def test_wall_root_and_branch_terminal_use_different_native_contour_ports(self):
        model,sheet,rows=self.wall_fixture()
        locate_native_ports(model,[sheet],rows,{1:[{'point':(30,30),'kind':'native-filled-butt-symbol'}]})
        self.assertEqual((rows[0]['location']['x_mm'],rows[0]['location']['y_mm']),(30,30))
        self.assertAlmostEqual(rows[1]['location']['x_mm'],30)
        self.assertAlmostEqual(rows[1]['location']['y_mm'],33.94285714285714)
        self.assertNotEqual(rows[0]['location']['method'],rows[1]['location']['method'])

    def test_branch_terminal_is_the_axis_face_intersection_not_the_farthest_corner(self):
        import math
        path=[(0,0),(0,-1.5),(1.7,-1.8),(3.4,.4),(3.4,3.6),(1.7,3.8),(0,1.7),(0,0)]
        point=outline_axis_tip(path,(0,0),(math.sqrt(3)/2,.5))
        self.assertAlmostEqual(point[0],3.4)
        self.assertAlmostEqual(point[1],3.4/math.sqrt(3))
        self.assertNotEqual(point,(3.4,3.6))

    def test_wall_root_hit_can_be_on_the_edge_of_the_original_filled_glyph(self):
        for point, expected in (((30.7, 29.4), True), ((30.7, 28.9), False)):
            with self.subTest(hit=point):
                model, sheet, rows = self.wall_fixture()
                sheet.hits[0].point = point
                symbols = {1: [{'point': (30, 30), 'kind': 'native-filled-butt-symbol', 'bounds': (29, 29, 31, 31)}]}
                locate_native_ports(model, [sheet], rows, symbols)
                self.assertEqual(all(row.get('location') for row in rows), expected)

    def test_unrelated_hit_or_missing_host_axis_cannot_guess_the_nearest_fitting(self):
        for mismatch in ('hit','axis'):
            model,sheet,rows=self.wall_fixture()
            if mismatch=='hit':sheet.hits[0].point=(50,50)
            else:sheet.plot.segments=[]
            locate_native_ports(model,[sheet],rows,{1:[{'point':(30,30),'kind':'native-filled-butt-symbol'}]})
            self.assertTrue(all(r['location'] is None for r in rows))

    def test_two_unique_tee_run_symbols_support_original_hit_rounding(self):
        tee=Component('T',45,'tee',1,'T','TEBW',1,[(-100,0,0),(100,0,0),(0,0,100)],100,
                      [((-100,0,0),(0,0,0)),((0,0,0),(100,0,0))],run_ports=[(-100,0,0),(100,0,0)])
        symbols=[{'point':(50-9*.8660254,45.5),'kind':'native-filled-butt-symbol'},
                 {'point':(50+9*.8660254,54.5),'kind':'native-filled-butt-symbol'}]
        sheet=Sheet(1,'x',Plot(100,100,[],[],0),[Hit('T','TEE',(50,50.2))])
        rows=[row('A',(-100,0,0)),row('B',(100,0,0))]
        locate_native_ports(self.model([tee]),[sheet],rows,{1:symbols})
        self.assertTrue(all(r['location'] for r in rows))
        self.assertTrue(all(r['location']['method']=='native-tee-run-pair-HIT' for r in rows))
        rows=[row('A',(-100,0,0)),row('B',(100,0,0))]
        locate_native_ports(self.model([tee]),[sheet],rows,{1:symbols+[{'point':(50+12*.8660254,56),'kind':'native-filled-butt-symbol'}]})
        self.assertTrue(all(r['location'] is None for r in rows))
