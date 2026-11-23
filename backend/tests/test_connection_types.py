import unittest

from app.domain.connections import ConnectionResolver
from app.domain.models import Component, Pipeline
from app.domain.rules import WeldRules
from app.services.welds import build_welds


def part(name, kind, skey, a, b, *, run=(), branch=(), description=''):
    component = Component(name, {'pipe':100,'olet':40,'tee':45,'flange':105,'weld':120}.get(kind,130),
        kind, len(name), name, skey, 0, list(dict.fromkeys([a,b,*run,*branch])), 50,
        [(a,b)], run_ports=list(run), branch_ports=list(branch))
    return component


def model(*parts, description=''):
    return Pipeline('TEST','test',[],(0,0,0),'mm',list(parts),{0:{'description':description}}, {}, [])


class ConnectionTypesTests(unittest.TestCase):
    def test_mixed_end_valve_uses_the_connected_port_not_the_whole_skey(self):
        valve=part('V','valve','VBXX',(100,0,0),(200,0,0))
        left=part('P1','pipe','',(0,0,0),(100,0,0))
        right=part('P2','pipe','',(200,0,0),(300,0,0))
        resolver=ConnectionResolver(model(left,valve,right))
        self.assertEqual(resolver.resolve([left,valve],(100,0,0))['kind'],'sw')
        self.assertEqual(resolver.resolve([valve,right],(200,0,0))['kind'],'scw')

    def test_flange_weld_neck_is_identified_from_contacts_in_either_record_order(self):
        for reverse in (False,True):
            a,b=(100,0,0),(120,0,0)
            flange=part('FL','flange','FLWN',*( (b,a) if reverse else (a,b)))
            pipe=part('P','pipe','',(0,0,0),a)
            gasket=part('G','gasket','',b,(125,0,0))
            resolver=ConnectionResolver(model(pipe,flange,gasket))
            self.assertEqual(resolver.resolve([pipe,flange],a)['kind'],'bw')
            self.assertIsNone(resolver.resolve([flange,gasket],b)['kind'])

    def test_explicit_socket_weld_has_one_row_and_retains_adjacent_owners(self):
        p1=part('P1','pipe','',(0,0,0),(100,0,0))
        p2=part('P2','pipe','',(100,0,0),(200,0,0))
        weld=part('W','weld','SW',(100,0,0),(100,0,0))
        rows,_=build_welds(model(p1,p2,weld),WeldRules())
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['kind'],'sw')
        self.assertEqual(set(rows[0]['component_ids']),{'P1','P2','W'})

    def test_olet_root_is_distinct_from_its_socket_outlet_and_ordinary_tee(self):
        root=(100,0,0);exit=(100,20,0)
        main=part('P','pipe','',(0,0,0),(200,0,0))
        olet=part('O','olet','SKSW',root,root,run=[root],branch=[exit])
        branch=part('B','pipe','',exit,(100,100,0))
        resolver=ConnectionResolver(model(main,olet,branch))
        self.assertEqual(resolver.resolve([main,olet],root)['kind'],'olet')
        self.assertEqual(resolver.resolve([olet,branch],exit)['kind'],'sw')
        tee=part('T','tee','TEBW',(90,0,0),root,run=[(90,0,0),(110,0,0)],branch=[exit])
        resolver=ConnectionResolver(model(tee,branch))
        self.assertEqual(resolver.resolve([tee,branch],exit)['kind'],'bw')

    def test_direct_seton_boss_and_pad_roots_follow_fitting_identity(self):
        root=(100,0,0)
        main=part('P','pipe','',(0,0,0),(200,0,0))
        for kind,skey,description,expected in [('tee','TESO','PIPE CS','seton'),
                ('olet','HCBW','A105','boss'),('tee','TESR','REINFORCEMENT PAD A105','pad')]:
            branch=part('T',kind,skey,root,root,run=[root],branch=[(100,20,0)])
            resolver=ConnectionResolver(model(main,branch,description=description))
            self.assertEqual(resolver.resolve([main,branch],root)['kind'],expected)

    def test_validated_native_end_types_override_symbol_inference(self):
        a,b=(0,0,0),(100,0,0)
        valve=part('V','valve','VABW',a,b)
        valve.end_types={1:'SW',2:'SC'}
        valve.end_type_source='pdms-ckey'
        pipe=part('P','pipe','',(-100,0,0),a)
        result=ConnectionResolver(model(valve,pipe)).resolve([valve,pipe],a)
        self.assertEqual(result['kind'],'sw')
        self.assertTrue(any(p['source']=='pdms-ckey' for p in result['ports']))

    def test_type_correction_merges_legacy_duplicates_without_losing_human_fields(self):
        p1=part('P1','pipe','',(0,0,0),(100,0,0))
        p2=part('P2','pipe','',(100,0,0),(200,0,0))
        weld=part('W','weld','SW',(100,0,0),(100,0,0))
        m=model(p1,p2,weld)
        before,_=build_welds(m,WeldRules())
        numbered=dict(before[0],kind='bw',weld_id='OLD-BW',number_source='manual',manual_number='CUSTOM-88')
        classified=dict(before[0],weld_id='OLD-SW',classification='field',classification_source='manual',
                        location_status='manual',location={'page':1,'x_mm':10,'y_mm':20})
        rows,_=build_welds(m,WeldRules(),previous=[numbered,classified])
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['weld_id'],rows[0]['kind'],rows[0]['number']),('OLD-BW','sw','CUSTOM-88'))
        self.assertEqual((rows[0]['classification'],rows[0]['location_status']),('field','manual'))

    def test_unknown_native_connection_code_is_not_silently_treated_as_butt_weld(self):
        a,b=(0,0,0),(100,0,0)
        valve=part('V','valve','VASW',a,b)
        valve.end_types={1:'CUSTOM-PCON'}
        valve.end_type_source='pdms-pcon'
        pipe=part('P','pipe','',(-100,0,0),a)
        result=ConnectionResolver(model(valve,pipe)).resolve([valve,pipe],a)
        self.assertEqual(result['kind'],'sw')
        self.assertTrue(result['review_notes'])

    def test_coincident_stock_cut_and_wall_root_keep_separate_human_identity(self):
        p=part('P','pipe','',(0,0,0),(2200,0,0))
        root=(1000,0,0)
        branch=part('O','olet','SKSW',root,root,run=[root],branch=[(1000,20,0)])
        m=model(p,branch,description='PIPE CS')
        rules=WeldRules(cs_length_m=1)
        before,_=build_welds(m,rules)
        wall=next(row for row in before if row['kind']=='olet')
        wall.update(number_source='manual',manual_number='ROOT-1',classification='field',classification_source='manual')
        after,_=build_welds(m,rules,previous=before)
        self.assertEqual(len(after),len(before))
        self.assertEqual(len({row['weld_id'] for row in after}),len(after))
        self.assertEqual(next(row for row in after if row['source']=='split' and row['xyz_mm']==[1000,0,0])['kind'],'bw')
        self.assertEqual(next(row for row in after if row['kind']=='olet')['number'],'ROOT-1')

    def test_description_disambiguates_mixed_ends_and_unresolved_conditions_require_review(self):
        a,b=(0,0,0),(100,0,0)
        pipe=part('P','pipe','',(-100,0,0),a)
        for skey,desc,expected in [('VTSC','SW/FNPT','sw'),('NRSC','PE/MNPT',None)]:
            fitting=part('V','valve',skey,a,b)
            result=ConnectionResolver(model(pipe,fitting,description=desc)).resolve([pipe,fitting],a)
            self.assertEqual(result['kind'],expected)

    def test_explicit_main_seam_coincident_with_olet_has_two_physical_interfaces(self):
        root=(100,0,0)
        p1=part('P1','pipe','',(0,0,0),root)
        p2=part('P2','pipe','',root,(200,0,0))
        olet=part('O','olet','SKSW',root,root,run=[root],branch=[(100,20,0)])
        explicit=part('W','weld','BW',root,root)
        rows,_=build_welds(model(p1,p2,olet,explicit),WeldRules())
        self.assertEqual(sorted(row['kind'] for row in rows),['bw','olet'])
        self.assertEqual(len({row['weld_id'] for row in rows}),2)
        self.assertNotIn('O',next(row for row in rows if row['kind']=='bw')['component_ids'])

    def test_wall_root_keeps_full_source_coordinate_precision(self):
        root=(100.05,0,0)
        pipe=part('P','pipe','',(0,0,0),(200,0,0))
        olet=part('O','olet','SKSW',root,root,run=[root],branch=[(100.05,20,0)])
        rows,_=build_welds(model(pipe,olet),WeldRules())
        self.assertEqual(rows[0]['xyz_mm'],list(root))

    def test_pdms_standard_valve_ends_precede_ep3d_shape_only_override(self):
        a,b=(0,0,0),(100,0,0)
        left=part('L','pipe','',(-100,0,0),a)
        right=part('R','pipe','',b,(200,0,0))
        for suffix,expected in [('BW','bw'),('SW','sw'),('SC','scw'),('FL',None),('PL',None)]:
            valve=part('V','valve','VB'+suffix,a,b)
            resolver=ConnectionResolver(model(left,valve,right))
            for point,owners in [(a,[left,valve]),(b,[valve,right])]:
                self.assertEqual(resolver.resolve(owners,point)['kind'],expected)

    def test_shop_or_site_weld_symbol_does_not_override_actual_socket_connection(self):
        a,b=(0,0,0),(100,0,0)
        pipe=part('P','pipe','',(-100,0,0),a)
        valve=part('V','valve','VASW',a,b)
        for symbol in ['WW','WS','WF','']:
            explicit=part('W','weld',symbol,a,a)
            rows,_=build_welds(model(pipe,valve,explicit),WeldRules())
            self.assertEqual((len(rows),rows[0]['kind']),(1,'sw'))


if __name__=='__main__':unittest.main()
