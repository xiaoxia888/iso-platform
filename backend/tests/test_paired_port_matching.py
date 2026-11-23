import unittest

from app.domain.models import Component
from app.services.port_matching import local_port_candidate,reject_shared_points


class PortMatchingTests(unittest.TestCase):
    def test_a_proven_valve_port_pair_outweighs_a_nearby_single_symbol_guess(self):
        def row(key,x,method):
            return {'weld_id':key,'xyz_mm':[x,0,0],'location_status':'located','review_notes':[],
                    'location_candidates':[],'location':{'page':1,'x_mm':30,'y_mm':40,'method':method}}
        valve=row('V',0,'native-valve-port-outline-HIT');guess=row('G',10,'single-compatible-port-IDF-HIT')
        reject_shared_points([valve,guess])
        self.assertIsNotNone(valve['location']);self.assertIsNone(guess['location'])
    def setUp(self):
        self.flange=Component('F',105,'flange',1,'FLANGE','FLSW',0,[(0,0,0),(10,0,0)],50)
        self.row={'weld_id':'W','kind':'sw','source':'connection','component_ids':['F','P']}

    def test_local_matching_requires_unique_compatible_symbol_and_one_relevant_port(self):
        socket={'point':(10.4,10.3),'kind':'native-socket-symbol'}
        butt={'point':(10.1,10.1),'kind':'native-butt-symbol'}
        self.assertEqual(local_port_candidate(self.flange,self.row,(10,10),[socket,butt],[self.row]),socket)
        self.assertIsNone(local_port_candidate(self.flange,self.row,(10,10),[socket,dict(socket,point=(9.6,10.3))],[self.row]))
        second=dict(self.row,weld_id='OTHER')
        self.assertIsNone(local_port_candidate(self.flange,self.row,(10,10),[socket],[self.row,second]))

    def test_native_hit_is_kept_when_a_heuristic_claims_its_paper_point(self):
        def row(key,x,method):
            return {'weld_id':key,'xyz_mm':[x,0,0],'location_status':'located','review_notes':[],
                    'location_candidates':[],'location':{'page':1,'x_mm':30,'y_mm':40,'method':method}}
        exact=row('EXACT',0,'native-weld-point-HIT')
        inferred=row('GUESS',100,'single-compatible-port-IDF-HIT')
        reject_shared_points([exact,inferred])
        self.assertIsNotNone(exact['location'])
        self.assertIsNone(inferred['location'])
        self.assertEqual(inferred['location_status'],'ambiguous')
