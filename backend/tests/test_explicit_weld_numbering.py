from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.domain.models import Component,Pipeline
from app.domain.rules import WeldRules
from app.parsers.idf import parse_idf
from app.services.end_welds import build_end_plans
from app.services.jobs import Jobs
from app.services.welds import build_welds
from tests.fixtures import bundle,connected_idfs,segment,idf,geometry,text


def end_model(name,kind='elbow',with_weld=False,peer=''):
    if kind=='pipe':part=Component(name+'-P',100,'pipe',1,name+'-P','NONE',1,[(0,0,0),(-100,0,0)],50)
    elif kind=='flange':part=Component(name+'-F',105,'flange',1,name+'-F','FLWN',1,[(0,0,0),(10,0,0)],50)
    else:part=Component(name+'-E',35,'elbow',1,name+'-E','ELBW',1,[(0,0,0),(10,10,0)],50,
                       segments=[((0,0,0),(10,0,0)),((10,0,0),(10,10,0))])
    parts=[part]
    if with_weld:parts.append(Component(name+'-W',120,'weld',2,'','BW',0,[(0,0,0)],50))
    model=Pipeline(name,'native',[0]*140,(0,0,0),'mm',parts,{1:{'code':'CS','description':'CS'}},{},[])
    if peer:model.boundaries=[{'component_id':part.id,'xyz_mm':[0,0,0],'other_pipeline':peer}]
    job={'id':name,'name':name,'project_id':'project','zone_id':'zone'}
    rows,_=build_welds(model,WeldRules(),number=False,boundaries=[])
    return job,model,rows


class EndWeldTests(unittest.TestCase):
    def test_explicit_idf_weld_keeps_ownership_when_the_other_side_is_a_fitting(self):
        a=end_model('A',peer='B');b=end_model('B','pipe',True,'A')
        plans=build_end_plans([a,b])
        self.assertEqual(plans['A']['additions'],[])
        record = plans['B']['additions'][0]
        self.assertEqual(record['status'],'confirmed')
        self.assertEqual(record['peer']['job_id'],'A')
        self.assertTrue(record['reused'])
        self.assertEqual(plans['B']['suppressed'],[])

    def test_two_fitting_ends_reuse_one_weld_independent_of_selection_order(self):
        a=end_model('A',peer='B');b=end_model('B',peer='A')
        self.assertEqual(build_end_plans([a,b]),build_end_plans([b,a]))
        plans=build_end_plans([a,b]);self.assertEqual(sum(len(p['additions']) for p in plans.values()),1)

    def test_bare_tubes_flange_faces_and_unrelated_coincident_lines_do_not_create_welds(self):
        for a,b in [(end_model('A','pipe',False,'B'),end_model('B','pipe',False,'A')),
                    (end_model('A','flange',False,'B'),end_model('B','pipe',False,'A')),
                    (end_model('A'),end_model('B'))]:
            plans=build_end_plans([a,b]);self.assertFalse(any(p['additions'] for p in plans.values()))

    def test_continuation_to_an_unavailable_neighbour_is_not_an_automatic_weld(self):
        a=end_model('A',peer='B');before=deepcopy(a)
        plans=build_end_plans([a]);self.assertEqual(set(plans),{'A'})
        self.assertEqual(plans['A']['additions'], [])
        self.assertEqual(a,before)

    def test_plotted_tee_end_and_real_one_sided_weld_are_distinct(self):
        junction = (4550, 0, 0)
        outlet = (4600, 0, 0)
        reference = geometry(120, outlet, outlet, skey='BW').replace('       0 ,', ' 1100000 ,')
        source = idf([
            geometry(45, (4500, 0, 0), junction, material=2, skey='TEBW'),
            geometry(46, junction, (4550, 50, 0), material=2), text(-30, 'OPEN-NEIGHBOUR'),
            geometry(47, junction, outlet, material=2),
            reference, text(-30, 'B'),
        ]).replace(geometry(120).encode(), geometry(120, skey='BW').encode())
        source = source.replace(geometry(999).encode(), '\n'.join([
            text(-20, 'TEE-CS'), text(-21, 'BUTT-WELD TEE'), geometry(999),
        ]).encode())
        model = parse_idf(source)
        self.assertTrue(any(record.code == 120 and record.flags == '1100000' for record in model.records))
        self.assertEqual([part.ports for part in model.components if part.kind == 'weld'], [[(0, 0, 0)]])

        job, _, _ = end_model('A')
        welds, _ = build_welds(model, WeldRules(), number=False, split_plan=[], boundaries=[])
        self.assertEqual([(row['xyz_mm'], row['source'], row['kind']) for row in welds], [
            ([0, 0, 0], 'explicit', 'bw'), ([4500, 0, 0], 'connection', 'bw'),
        ])
        self.assertEqual(build_end_plans([(job, model, welds)])['A']['additions'], [])

        peer = end_model('B', 'pipe')
        peer[1].components[0].ports = [outlet, (4700, 0, 0)]
        plans = build_end_plans([(job, model, welds), peer])
        confirmed, = plans['A']['additions']
        self.assertEqual((confirmed['xyz_mm'], confirmed['status'], confirmed['reused']), (list(outlet), 'confirmed', False))
        self.assertEqual(plans['B']['additions'], [])
        paired, _ = build_welds(model, WeldRules(), number=False, split_plan=[], boundaries=[confirmed])
        self.assertEqual([row['source'] for row in paired if row['xyz_mm'] == list(outlet)], ['boundary'])

    def test_ambiguous_neighbours_and_conflicting_human_numbers_are_reported(self):
        a=end_model('A',peer='B');b=end_model('B','pipe',True,'A')
        extra=deepcopy(b);extra[0]['id']='B-copy'
        plans=build_end_plans([a,b,extra]);self.assertTrue(plans['A']['issues']);self.assertEqual(plans['A']['additions'],[])
        a[2].append(dict(b[2][0],number='H1',number_source='manual',manual_number='H1'))
        b[2][0].update(number='H2',number_source='manual',manual_number='H2')
        plans=build_end_plans([a,b]);self.assertTrue(plans['A']['issues'])
        self.assertFalse(plans['A']['suppressed']);self.assertFalse(plans['B']['suppressed'])


class ExplicitNumberingTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.jobs=Jobs(Path(temp.name),start_worker=False);self.addCleanup(self.jobs.close)

    def test_import_and_drawing_do_not_generate_numbers_but_explicit_action_does(self):
        job=self.jobs.create('paired',bundle())
        self.assertTrue(job['welds']);self.assertTrue(all(not r['number'] for r in job['welds']))
        self.jobs.execute(job['id'],'draw');saved=self.jobs.store.get(job['id'])
        self.assertNotEqual(saved['status'],'failed',saved['error'])
        self.assertEqual(saved['result']['annotated'],0);self.assertFalse(saved['result']['incomplete'])
        numbered=self.jobs.number_welds_batch([job['id']])[0]
        self.assertTrue(all(r['number'] for r in numbered['welds']))
        self.jobs.execute(job['id'],'draw');self.assertEqual(self.jobs.store.get(job['id'])['result']['annotated'],1)

    def test_segmentation_and_sf_edit_preserve_numbers_and_leave_new_cuts_pending(self):
        job=self.jobs.create('paired',bundle());job=self.jobs.number_welds_batch([job['id']])[0]
        first=job['welds'][0]['weld_id']
        job=self.jobs.edit_weld(job['id'],first,{'number':'HAND-88'},job['revision'])
        saved=self.jobs.store.get(job['id']);saved['rules'].update(cs_length_m=1,ss_length_m=1);self.jobs.store.save(saved)
        saved=segment(self.jobs,job['id']);cuts=[r for r in saved['welds'] if r['source']=='split']
        self.assertTrue(cuts);self.assertTrue(all(not r['number'] for r in cuts))
        saved=self.jobs.edit_weld(job['id'],cuts[0]['weld_id'],{'classification':'field'},saved['revision'])
        self.assertTrue(all(not r['number'] for r in saved['welds'] if r['source']=='split'))
        self.assertEqual(next(r['number'] for r in saved['welds'] if r['weld_id']==first),'HAND-88')
        saved=self.jobs.number_welds_batch([job['id']])[0]
        self.assertEqual(next(r['number'] for r in saved['welds'] if r['weld_id']==first),'HAND-88')
        self.assertTrue(all(r['number'] for r in saved['welds']))

    def test_prefabrication_algorithm_can_run_before_numbering_without_assigning_numbers(self):
        job=self.jobs.create('paired',bundle())
        self.jobs.execute(job['id'],'classify')
        saved=self.jobs.store.get(job['id'])
        self.assertNotEqual(saved['status'],'failed',saved['error'])
        self.assertTrue(all(not row['number'] for row in saved['welds']))
        self.assertIsNotNone(saved['prefabrication_result'])

    def test_node_numbering_reuses_one_cross_line_joint_and_is_repeatable_at_different_scopes(self):
        a=idf([geometry(35,(200,0,0),(300,0,0),material=1,skey='ELBW'),text(-39,'ELBOW'),
               geometry(36,(300,0,0),(300,100,0),material=1),text(-30,'B')],length=200).replace(b'TEST',b'A')
        b=idf([text(-30,'A')],length=400).replace(b'TEST',b'B')
        b=b.replace(geometry(100,b=(400,0,0),material=1).encode(),geometry(100,(300,100,0),(700,100,0),material=1).encode())
        b=b.replace(geometry(120).encode(),geometry(120,(300,100,0),(300,100,0)).encode())
        first=self.jobs.create('restore',[('A.idf',a)]);second=self.jobs.create('restore',[('B.idf',b)])
        ids=[first['id'],second['id']]
        def check_stages(entries, *, known_contexts):
            for _, _, rows in entries:
                self.assertTrue(all(not row['number'] for row in rows))
            return build_end_plans(entries, known_contexts=known_contexts)

        progress=[]
        with patch('app.services.weld_numbering.build_end_plans',side_effect=check_stages):
            self.jobs.number_welds_batch(ids,lambda *state:progress.append(state))
        self.assertEqual([step for _,step,_,_,_ in progress],[1,1,2,2,2])
        self.assertIn((1,1,2),[(step,done,total) for _,step,done,total,_ in progress])
        self.assertIn((2,1,2),[(step,done,total) for _,step,done,total,_ in progress])
        for selected in [ids,ids,[second['id']],[first['id']],list(reversed(ids))]:
            result=self.jobs.number_welds_batch(selected)
            self.assertTrue(all(r['status']!='failed' for r in result),[r['error'] for r in result])
            adjacent=self.jobs.store.get(first['id']);owner=self.jobs.store.get(second['id'])
            self.assertEqual(len(adjacent['welds']),2)
            self.assertEqual(len(owner['welds']),1)
            joint=next(r for r in owner['welds'] if r.get('other_pipeline')=='A')
            self.assertEqual(joint['number'],'1')
            self.assertEqual(joint['boundary_evidence']['status'],'confirmed')
            self.assertEqual(len(joint['sides']),2)
            self.assertEqual(joint['sides'][1]['pipeline'],'A')

    def test_cross_line_start_is_numbered_in_position_and_can_be_edited(self):
        a, b = connected_idfs()
        first = self.jobs.create('restore', [('A.idf', a)])
        self.assertEqual(len(first['welds']), 2)
        other = self.jobs.create('restore', [('B.idf', b)])
        first = self.jobs.store.get(first['id'])
        start = first['welds'][0]
        self.assertEqual((start['connection_role'], start['other_pipeline'], start['number']),
                         ('pipeline-end', 'B', ''))
        self.assertEqual(start['boundary_peer']['job_id'], other['id'])
        self.assertEqual(other['welds'], [])
        numbered = self.jobs.number_welds_batch([first['id']])[0]
        self.assertEqual([(r['xyz_mm'], r['number']) for r in numbered['welds']],
                         [([0,0,0], '1'), ([100,100,0], '2'), ([100,500,0], '3')])
        saved = self.jobs.edit_weld(first['id'], start['weld_id'], {'number':'H-12','classification':'field'}, numbered['revision'])
        again = self.jobs.number_welds_batch([other['id'], saved['id']])[1]
        self.assertEqual((again['welds'][0]['number'], again['welds'][0]['classification']), ('H-12', 'field'))
