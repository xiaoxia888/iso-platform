from tests import test_workspace_scope as base
from tests.fixtures import idf,geometry
from unittest import TestCase
from app.services.workspace_scope import Scope
from app.parsers.idf import parse_idf
from app.services.welds import build_welds
from app.services.weld_details import enrich_welds
from app.domain.rules import WeldRules


class PrefabricationScopeFailureTests(TestCase):
    setUp=base.WorkspaceScopeTests.setUp
    pipe=base.WorkspaceScopeTests.pipe

    def test_one_invalid_pipeline_does_not_copy_its_error_to_the_whole_zone(self):
        good=self.pipe('GOOD')
        bad=self.pipe('BAD',data=idf([geometry(120,(1000000,0,0),skey='SC')]).replace(b'TEST',b'BAD'))
        scope=Scope(project_id='default',kind='zone',node_id=self.z1['id'])
        op=self.ops.submit(scope,'classify');self.ops.execute(op['id'],'classify')
        result=self.ops.get(op['id']);self.assertEqual(result['progress'],{'done':2,'total':2,'success':1,'failed':1})
        self.assertNotEqual(self.service.store.get(good['id'])['status'],'failed')
        failed=self.service.store.get(bad['id']);self.assertIn('BAD',failed['error']);self.assertFalse(failed.get('prefabrication_result'))

    def test_zero_length_continuation_does_not_hide_a_threaded_closing_port(self):
        from tests.fixtures import text
        source=idf([geometry(95,(4500,0,0),(4600,0,0),skey='CHSW',material=1),text(-39,'C'),
                    geometry(96,(4600,0,0),(4600,0,0),skey='CHSW'),geometry(120,(4600,0,0),skey='SC')])
        model=parse_idf(source);part=next(p for p in model.components if p.reference=='C')
        self.assertEqual(part.ports,[(4500,0,0),(4600,0,0)])
        part.end_types[2] = 'SC'
        rows,_=build_welds(model,WeldRules(),split_plan=[])
        enrich_welds(model,rows,self.service.materials.resolver(),self.service.materials.dimensions())
        threaded=next(r for r in rows if r['kind']=='scw' and r['xyz_mm']==[4600,0,0])
        self.assertEqual(threaded['sides'][0]['component_id'],part.id)
