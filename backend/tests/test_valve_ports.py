import unittest
from app.domain.models import Component,Pipeline,Plot,Sheet,Hit
from app.services.valve_ports import valve_port_choices,valve_outlines
from app.services.locating import locate_welds
from app.domain.rules import WeldRules
from app.services.welds import build_welds


def body(x=20,y=20):
    return [(x,y-4),(x-2,y-4),(x+2,y+4),(x-2,y+4),(x+2,y-4),(x,y-4)]


class ValvePortTests(unittest.TestCase):
    def fixture(self,hit=(20,20),flanged=False):
        valve=Component('V',130,'valve',2,'VALVE','VGFL' if flanged else 'VGSW',1,[(0,0,0),(0,0,100)],50)
        a=Component('A',100,'pipe',1,'A','NONE',1,[(0,0,-100),(0,0,0)],50)
        b=Component('B',100,'pipe',3,'B','NONE',1,[(0,0,100),(0,0,200)],50)
        options=[0]*140;options[41]=3
        model=Pipeline('P','native',options,(0,0,0),'mm',[a,valve,b],{}, {'VALVE':(0,0,50)},[])
        shape=body();segments=[(shape[i],shape[i+1]) for i in range(len(shape)-1)]+[((20,5),(20,16)),((20,24),(20,36))]
        sheet=Sheet(1,'p',Plot(100,100,[shape],segments,0),[Hit('VALVE','VALVE',hit)])
        rows,_=build_welds(model,WeldRules(),boundaries=[])
        return model,sheet,rows

    def test_valve_pair_uses_outline_end_faces_and_not_the_hit_centre(self):
        model,sheet,rows=self.fixture()
        self.assertEqual(len(valve_outlines(sheet.plot)),1)
        locate_welds(model,[sheet],rows)
        self.assertEqual([(r['location']['x_mm'],r['location']['y_mm']) for r in rows],[(20,16),(20,24)])
        self.assertTrue(all(r['location']['method']=='native-valve-port-outline-HIT' for r in rows))

    def test_displaced_hit_needs_both_external_pipe_axes(self):
        model,sheet,rows=self.fixture(hit=(25,24))
        self.assertEqual(len(valve_port_choices(model,[sheet],rows)),2)
        sheet.plot.segments=[((20,5),(20,16))]
        self.assertEqual(valve_port_choices(model,[sheet],rows),{})

    def test_two_equally_plausible_bodies_remain_ambiguous(self):
        model,sheet,rows=self.fixture(hit=(20,27))
        sheet.plot.paths.append(body(y=34));sheet.plot.segments.extend([((20,24),(20,30)),((20,38),(20,45))])
        choices=valve_port_choices(model,[sheet],rows)
        self.assertTrue(all(len(values)==2 for values in choices.values()))

    def test_flanged_valve_and_socket_outline_do_not_invent_welds(self):
        model,sheet,rows=self.fixture(flanged=True)
        self.assertEqual(rows,[])
        # Same six-point encoding, but its legs are parallel rather than crossing.
        sheet.plot.paths=[[(20,16),(18,16),(18,14),(22,14),(22,16),(20,16)]]
        self.assertEqual(valve_outlines(sheet.plot),[])

    def test_check_valve_face_midpoint_is_a_port_even_when_it_is_not_a_path_vertex(self):
        model,sheet,rows=self.fixture()
        shape=[(20,16),(22,23),(18,25),(20,16),(22,15),(22,15.2),(18,17.2),(18,17),(20,16)]
        sheet.plot.paths=[shape]
        bodies=valve_outlines(sheet.plot,[{'point':(20,16)},{'point':(20,24)}])
        self.assertEqual(len(bodies),1)
        self.assertEqual(set(bodies[0][:2]),{(20,16),(20,24)})

    def test_glyph_and_rounded_midpoint_of_same_valve_face_are_one_port(self):
        _,sheet,_=self.fixture()
        sheet.plot.paths=[[(20,16),(18,16),(22,24.1),(18,24),(22,16),(20,16)]]
        bodies=valve_outlines(sheet.plot,[{'point':(20,16)},{'point':(20,24)}])
        self.assertEqual([pair[:2] for pair in bodies],[((20,16),(20,24))])

    def test_neighbouring_valves_reserve_their_own_bodies_instead_of_sharing_ports(self):
        model,sheet,rows=self.fixture(hit=(19.1,20))
        other=Component('V2',130,'valve',4,'OTHER','CKSW',1,[(0,0,300),(0,0,400)],50)
        model.components.append(other);sheet.plot.paths.append(body(y=22.8));sheet.hits.append(Hit('OTHER','OTHER',(19.1,22.8)))
        rows.extend([dict(rows[0],weld_id='O1',component_ids=['V2'],xyz_mm=[0,0,300]),dict(rows[1],weld_id='O2',component_ids=['V2'],xyz_mm=[0,0,400])])
        choices=valve_port_choices(model,[sheet],rows)
        self.assertTrue(all(len(values)==1 for values in choices.values()))
        self.assertEqual(choices['O1'][0]['y_mm'],18.8)
        self.assertEqual(choices['O2'][0]['y_mm'],26.8)
