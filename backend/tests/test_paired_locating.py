from pathlib import Path
import unittest

from app.domain.models import Sheet,Component,Pipeline,Plot,Hit
from app.domain.rules import WeldRules
from app.parsers.idf import parse_idf
from app.parsers.hit import parse_hit
from app.parsers.plt import parse_plt
from app.services.locating import locate_welds,native_weld_symbols,infer_hit_offset
from app.services.welds import build_welds

ROOT=Path(__file__).parent/'data/pdms_export'


def native_fixture(pages=(1,2,3),cuts=False):
    model=parse_idf((ROOT/'40-B-10.idf').read_bytes())
    sheets=[Sheet(n,f'40-B-10_Sht_{n}',parse_plt((ROOT/f'40-B-10_Sht_{n}.plt').read_bytes()),
                  parse_hit((ROOT/f'40-B-10_Sht_{n}.hit').read_bytes())) for n in pages]
    rules=WeldRules(cs_length_m=1000,ss_length_m=1000,prefixes={'sw':'C'})
    rows,_=build_welds(model,rules)
    return model,sheets,rows


class PairedLocatingTests(unittest.TestCase):
    def test_one_symbol_cannot_calibrate_two_different_arms(self):
        elbow=Component('E',35,'elbow',1,'E','ELSW',0,[(100,0,0),(0,0,100)],50,
                        [((100,0,0),(0,0,0)),((0,0,0),(0,0,100))])
        options=[0]*140;options[41]=3
        model=Pipeline('X','test',options,(0,0,0),'mm',[elbow],{}, {'E':(0,0,0)},[])
        sheet=Sheet(1,'x',Plot(100,100,[],[],0),[Hit('E','ELBOW',(30,30))])
        self.assertFalse(infer_hit_offset(model,sheet,[{'point':(30.7,30.7),'kind':'native-socket-symbol'}])[1])

    def test_different_3d_interfaces_do_not_silently_share_a_paper_point(self):
        a=Component('A',120,'weld',1,'A','BW',0,[(0,0,0)],50)
        b=Component('B',120,'weld',2,'B','BW',0,[(100,0,0)],50)
        model=Pipeline('X','test',[0]*140,(0,0,0),'mm',[a,b],{}, {},[])
        rows,_=build_welds(model,WeldRules())
        sheet=Sheet(1,'x',Plot(100,100,[],[],0),[Hit('WELD_'+r['weld_id'],'weld',(30,30)) for r in rows])
        locate_welds(model,[sheet],rows)
        self.assertTrue(all(not row['location'] for row in rows))
    def test_all_original_connections_locate_without_replotting_native_layout(self):
        model,sheets,rows=native_fixture()
        locate_welds(model,sheets,rows)
        self.assertEqual(len(rows),26)
        self.assertEqual([(r['number'],r['location_status']) for r in rows if not r['location']],[])
        self.assertEqual(len({(r['location']['page'],round(r['location']['x_mm'],1),round(r['location']['y_mm'],1)) for r in rows}),26)

    def test_single_elbow_with_two_independent_arms_can_verify_page_offset(self):
        model,sheets,_=native_fixture((1,))
        offset,verified=infer_hit_offset(model,sheets[0],native_weld_symbols(sheets[0].plot))
        self.assertTrue(verified)
        self.assertAlmostEqual(offset[0],.9,delta=.08)
        self.assertAlmostEqual(offset[1],0,delta=.08)

    def test_dashed_native_socket_symbol_at_tee_return_port_is_identified(self):
        _,sheets,_=native_fixture((2,))
        self.assertTrue(any(abs(s['point'][0]-297.0)<.1 and abs(s['point'][1]-139.8)<.1
                            for s in native_weld_symbols(sheets[0].plot)))

    def test_short_eccentric_and_flange_ports_match_their_actual_glyphs(self):
        model,sheets,rows=native_fixture()
        locate_welds(model,sheets,rows)
        expected={
            (8628.1,14300.0,3993.96):(1,360.8,258.4),
            (9340.0,14446.3,1292.57):(2,446.8,51.1),
            (9340.0,14450.47,1292.57):(2,438.8,55.7),
            (9340.0,14669.52,1292.0):(2,428.5,61.7),
            (9340.0,14673.69,1292.0):(2,420.1,66.5),
            (9340.0,16099.75,1300.0):(2,297.0,139.8)}
        for row in rows:
            if (key:=tuple(row['xyz_mm'])) not in expected:continue
            self.assertIsNotNone(row['location'],str(key))
            page,x,y=expected[key]
            self.assertEqual(row['location']['page'],page)
            self.assertAlmostEqual(row['location']['x_mm'],x,delta=.1)
            self.assertAlmostEqual(row['location']['y_mm'],y,delta=.1)


if __name__=='__main__':unittest.main()
