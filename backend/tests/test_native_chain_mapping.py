from copy import deepcopy
import unittest
from app.domain.models import Component,Pipeline,Plot,Sheet,Hit
from app.services.native_chain_mapping import locate_wall_chains
from app.services.native_port_geometry import locate_tee_branch_outlines
from tests.test_native_port_geometry import row


def fixture():
    options=[0]*140;options[41]=3
    pipe=Component('P',100,'pipe',1,'P','NONE',1,[(-1000,0,0),(4000,0,0)],100)
    body=[(0,0),(1.3,-.8),(2.4,.6),(1.3,3.2),(-1.5,4.8),(-2.4,3.4),(-1.5,.8),(0,0)]
    parts=[pipe];paths=[];symbols=[];hits=[];rows=[]
    for index in range(3):
        name=f'O{index}';root=(index*1000,0,0);tip=(index*1000,0,100)
        parts.append(Component(name,40,'olet',2+index,name,'SKSW',1,[root,tip],25,[(root,root),(root,tip),(root,root)],branch_ports=[tip]))
        x,y=30+index*20*.8660254,30+index*10
        paths.append([(x+a,y+b) for a,b in body]);symbols.append({'point':(x,y),'kind':'native-filled-butt-symbol'})
        drift=5 if index==1 else 0
        hits.append(Hit(name,'OLET',(x+drift*.8660254,y+drift*.5)))
        rows.extend([row(name+'-R',root,'olet',('P',name)),row(name+'-B',tip,'sw',(name,))])
    model=Pipeline('ARBITRARY','native',options,(0,0,0),'mm',parts,{}, {},[])
    sheet=Sheet(1,'a',Plot(150,150,paths,[((20,24.2264973),(90,64.641016))],0),hits)
    return model,sheet,rows,symbols


class NativeChainMappingTests(unittest.TestCase):
    def test_ordered_chain_uses_actual_contours_instead_of_drifted_hit_points(self):
        model,sheet,rows,symbols=fixture()
        locate_wall_chains(model,[sheet],rows,{1:symbols})
        self.assertTrue(all(r['location'] for r in rows))
        self.assertAlmostEqual(rows[2]['location']['x_mm'],30+20*.8660254)
        self.assertNotEqual(rows[2]['location']['x_mm'],sheet.hits[1].point[0])

    def test_missing_extra_disconnected_cross_axis_and_inverted_evidence_stay_unresolved(self):
        for scenario in ('missing','extra','disconnected','cross-axis','inverted','authority'):
            model,sheet,rows,symbols=fixture()
            if scenario=='missing':sheet.plot.paths.pop()
            elif scenario=='extra':
                path=[(x+5*.8660254,y+2.5) for x,y in sheet.plot.paths[0]]
                sheet.plot.paths.append(path);symbols.append({'point':path[0],'kind':'native-filled-butt-symbol'})
            elif scenario=='disconnected':model.components[0].ports=[(-1000,0,0),(500,0,0)]
            elif scenario=='cross-axis':sheet.hits[1].point=(sheet.hits[1].point[0]+3,sheet.hits[1].point[1]-3)
            elif scenario=='inverted':sheet.hits[1].point,sheet.hits[2].point=sheet.hits[2].point,sheet.hits[1].point
            else:rows[0]['location_candidates']=[{'method':'native-weld-point-HIT'}]
            with self.subTest(scenario=scenario):
                locate_wall_chains(model,[sheet],rows,{1:symbols})
                self.assertTrue(all(r['location'] is None for r in rows))

    def test_duplicate_page_chain_is_ambiguous_and_manual_locations_are_preserved(self):
        model,sheet,rows,symbols=fixture();other=deepcopy(sheet);other.number=2
        locate_wall_chains(model,[sheet,other],rows,{1:symbols,2:symbols})
        self.assertTrue(all(r['location'] is None for r in rows))
        self.assertTrue(all(r['location_status']=='ambiguous' for r in rows))
        model,sheet,rows,symbols=fixture()
        rows[0].update(location={'page':1,'x_mm':30,'y_mm':30,'method':'manual'},location_status='manual')
        locate_wall_chains(model,[sheet],rows,{1:symbols})
        self.assertEqual(rows[0]['location_status'],'manual')
        self.assertTrue(all(r['location'] for r in rows))

    def test_tee_three_port_outline_tolerates_axial_hit_drift_but_requires_branch_edges(self):
        options=[0]*140;options[41]=3
        tee=Component('T',45,'tee',1,'T','TEBW',1,[(-100,0,0),(100,0,0),(0,0,100)],50,
              [((-100,0,0),(0,0,0))],run_ports=[(-100,0,0),(100,0,0)],branch_ports=[(0,0,100)])
        model=Pipeline('ANY','native',options,(0,0,0),'mm',[tee],{}, {},[])
        symbols=[{'point':(50+v*10*.8660254,50+v*5),'kind':'native-filled-butt-symbol'} for v in (-1,1)]
        for missing in (False,True):
            edges=[((49.9,50),(49.9,59))] if missing else [((49.9,50),(49.9,59)),((50.1,50),(50.1,59))]
            sheet=Sheet(1,'tee',Plot(100,100,[],edges,0),[Hit('T','TEE',(50+3*.8660254,51.5))])
            rows=[row('A',(-100,0,0)),row('B',(100,0,0)),row('C',(0,0,100))]
            locate_tee_branch_outlines(model,[sheet],rows,{1:symbols})
            if missing:self.assertTrue(all(r['location'] is None for r in rows))
            else:
                self.assertTrue(all(r['location'] for r in rows))
                self.assertEqual((rows[2]['location']['x_mm'],rows[2]['location']['y_mm']),(50,59))
