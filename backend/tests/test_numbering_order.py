"""Physical paths, independent of type counter buckets and source record order."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.domain.rules import WeldRules
from app.parsers.idf import parse_idf
from app.services.jobs import Jobs
from app.services.projects import ProjectInput
from app.services.welds import build_welds
from tests.fixtures import geometry, idf, text


def branch_source(kind='olet', nested=False, short_stock=False):
    """Put branch records before the remaining main run, as native IDFs do."""
    rows = []
    if kind in {'olet', 'seton'}:
        skey = 'TESO' if kind == 'seton' else 'TOSW'
        rows += [geometry(45 if kind=='seton' else 40, (4500,0,0), (4500,0,0), skey=skey),
                 geometry(46 if kind=='seton' else 41, (4500,0,0), (4500,100,0), bore=16, skey=skey)]
        branch_end = (4500,100,0)
    else:
        rows += [geometry(45, (4500,0,0), (4600,0,0), skey='TEBW'),
                 geometry(46, (4600,0,0), (4600,100,0), skey='TEBW')]
        branch_end = (4600,100,0)
    rows += [geometry(100, branch_end, (branch_end[0],2100,0), material=1),
             text(-39,'BRANCH-TUBE')]
    if nested:
        rows += [geometry(40,(branch_end[0],2100,0),(branch_end[0],2100,0),skey='TOSW'),
                 geometry(41,(branch_end[0],2100,0),(branch_end[0],2100,100),bore=16,skey='TOSW'),
                 geometry(125,(branch_end[0],2100,100),(branch_end[0],2100,150),skey='CASW'),
                 geometry(42,(branch_end[0],2100,0),(branch_end[0],2100,0)),
                 geometry(100,(branch_end[0],2100,0),(branch_end[0],3000,0),material=1)]
    rows += [geometry(125,(branch_end[0],3000 if nested else 2100,0),(branch_end[0],3100 if nested else 2200,0),skey='CASW')]
    if kind in {'olet','seton'}:
        rows += [geometry(47 if kind=='seton' else 42,(4500,0,0),(4500,0,0)), geometry(100,(4500,0,0),(9000,0,0),material=1)]
    else:
        rows += [geometry(47,(4600,0,0),(4700,0,0),skey='TEBW'),geometry(100,(4700,0,0),(9000,0,0),material=1)]
    rows += [text(-39,'MAIN-LAST'),geometry(125,(9000,0,0),(9100,0,0),skey='CABW')]
    return idf(rows)


class NumberingOrderTests(unittest.TestCase):
    def main_rules(self, **values):
        return WeldRules.model_validate({'numbering_order':'main-first',**values})

    def test_olet_and_seton_root_wait_until_both_main_ends_are_numbered(self):
        for kind in ['olet','seton']:
            with self.subTest(kind=kind):
                rows,_ = build_welds(parse_idf(branch_source(kind)),self.main_rules(weld_type_number_mode='none'))
                self.assertEqual([row['xyz_mm'] for row in rows[:3]],[[0,0,0],[9000,0,0],[4500,0,0]])
                self.assertEqual([row['number'] for row in rows],['1','2','3','4','5'])
                self.assertEqual(rows[2]['kind'],kind)

    def test_equal_bore_tee_uses_record_roles_even_when_branch_record_is_first(self):
        rows,_ = build_welds(parse_idf(branch_source('tee')),self.main_rules())
        self.assertEqual([row['xyz_mm'] for row in rows],
                         [[0,0,0],[4500,0,0],[4700,0,0],[9000,0,0],[4600,100,0],[4600,2100,0]])

    def test_stock_cut_moves_upstream_of_an_inline_support(self):
        # The nominal 6 m point is only 36.91 mm past the support.
        model = parse_idf(idf([
            geometry(150, (5963.09,0,0), (5963.09,0,0)),
            geometry(100, (5963.09,0,0), (6368.95,0,0), material=1),
        ], length=5963.09))
        rows, _ = build_welds(model, WeldRules(cs_length_m=6, support_clearance_mm=250))
        cuts = [row for row in rows if row['source']=='split']
        self.assertEqual(len(cuts), 1)
        self.assertAlmostEqual(cuts[0]['xyz_mm'][0], 5663.09)

    def test_rejoining_bypass_is_numbered_after_the_through_run(self):
        model = parse_idf(idf([
            geometry(45, (1000, 0, 0), (1100, 0, 0), skey='TEBW'),
            geometry(46, (1100, 0, 0), (1100, 100, 0), skey='TEBW'),
            geometry(100, (1100, 100, 0), (1100, 300, 0), material=1),
            geometry(35, (1100, 300, 0), (1100, 400, 0), skey='ELBW'),
            geometry(36, (1100, 400, 0), (1200, 400, 0)),
            geometry(100, (1200, 400, 0), (2900, 400, 0), material=1),
            geometry(35, (2900, 400, 0), (3000, 400, 0), skey='ELBW'),
            geometry(36, (3000, 400, 0), (3000, 300, 0)),
            geometry(100, (3000, 300, 0), (3000, 100, 0), material=1),
            geometry(47, (1100, 0, 0), (1200, 0, 0), skey='TEBW'),
            geometry(100, (1200, 0, 0), (2900, 0, 0), material=1),
            geometry(45, (2900, 0, 0), (3000, 0, 0), skey='TEBW'),
            geometry(46, (3000, 0, 0), (3000, 100, 0), skey='TEBW'),
            geometry(47, (3000, 0, 0), (3100, 0, 0), skey='TEBW'),
            geometry(100, (3100, 0, 0), (4500, 0, 0), material=1),
            geometry(125, (4500, 0, 0), (4600, 0, 0), skey='CABW'),
        ], length=1000))
        through = [[x, 0, 0] for x in (0, 1000, 1200, 2900, 3100, 4500)]
        bypass = [[x, y, 0] for x, y in ((1100, 100), (1100, 300), (1200, 400),
                                        (2900, 400), (3000, 300), (3000, 100))]
        for order in ('default', 'main-first'):
            with self.subTest(order=order):
                rows, warnings = build_welds(model, WeldRules(numbering_order=order))
                self.assertEqual([row['xyz_mm'] for row in rows], through + bypass)
                self.assertEqual([row['sequence'] for row in rows], list(range(1, 13)))
                self.assertFalse(any('主管优先' in warning for warning in warnings))

    def test_nested_branches_complete_parent_run_before_child(self):
        rows,_ = build_welds(parse_idf(branch_source(nested=True)),self.main_rules())
        points=[row['xyz_mm'] for row in rows]
        self.assertLess(points.index([9000,0,0]),points.index([4500,100,0]))
        self.assertLess(points.index([4500,3000,0]),points.index([4500,2100,0]))
        self.assertLess(points.index([4500,2100,0]),points.index([4500,2100,100]))
        self.assertEqual(len({row['weld_id'] for row in rows}),len(rows))

    def test_cross_defers_both_offline_ports(self):
        source=branch_source('tee').decode('ascii')
        source=source.replace('   45 ', '   50 ').replace('   46 ', '   51 ').replace('   47 ', '   53 ')
        extra=[geometry(52,(4600,0,0),(4600,-100,0),skey='CRBW'),
               geometry(100,(4600,-100,0),(4600,-2000,0),material=1),
               geometry(125,(4600,-2000,0),(4600,-2100,0),skey='CABW')]
        source=source.replace('   53 ', '\n'.join(extra)+'\n   53 ')
        rows,warnings=build_welds(parse_idf(source.encode()),self.main_rules())
        self.assertFalse(any('主管优先' in warning for warning in warnings))
        self.assertEqual([row['xyz_mm'] for row in rows[:4]],[[0,0,0],[4500,0,0],[4700,0,0],[9000,0,0]])
        self.assertEqual(len(rows),8)

    def test_branch_continues_across_nonwelded_gasket_connections(self):
        source=branch_source().decode('ascii')
        cap=geometry(125,(4500,2100,0),(4500,2200,0),skey='CASW')
        extra=[geometry(110,(4500,2100,0),(4500,2103,0)),
               geometry(105,(4500,2103,0),(4500,2200,0),skey='FLSW'),
               geometry(100,(4500,2200,0),(4500,3000,0),material=1),
               geometry(125,(4500,3000,0),(4500,3100,0),skey='CASW')]
        source=source.replace(cap,'\n'.join(extra))
        rows,_=build_welds(parse_idf(source.encode()),self.main_rules())
        root=next(i for i,row in enumerate(rows) if row['kind']=='olet')
        self.assertTrue(all(i>root for i,row in enumerate(rows) if row['xyz_mm'][1]>0))

    def test_sidewall_connection_inside_unsplit_mother_pipe_is_found(self):
        source=branch_source().decode('ascii')
        source=source.replace(geometry(100,b=(4500,0,0),material=1),geometry(100,b=(9000,0,0),material=1),1)
        source=source.replace(geometry(100,(4500,0,0),(9000,0,0),material=1)+'\n','')
        rows,_=build_welds(parse_idf(source.encode()),self.main_rules())
        self.assertEqual([row['xyz_mm'] for row in rows[:3]],[[0,0,0],[9000,0,0],[4500,0,0]])
        self.assertEqual(rows[2]['kind'],'olet')

    def test_zero_length_seton_tee_preserves_wall_port_and_defers_its_root(self):
        source=branch_source('seton').decode('ascii')
        source=source.replace('   40 ','   45 ').replace('   41 ','   46 ').replace('   42 ','   47 ')
        rows,_=build_welds(parse_idf(source.encode()),self.main_rules())
        self.assertEqual([row['xyz_mm'] for row in rows[:3]],[[0,0,0],[9000,0,0],[4500,0,0]])
        self.assertEqual(rows[2]['kind'],'seton')

    def test_coincident_branch_port_uses_its_idf_branch_record_interval(self):
        source=branch_source('seton').decode('ascii')
        source=source.replace(geometry(46,(4500,0,0),(4500,100,0),bore=16,skey='TESO'),
                              geometry(46,(4500,0,0),(4500,0,0),bore=16,skey='TESO'))
        source=source.replace(geometry(100,(4500,100,0),(4500,2100,0),material=1),
                              geometry(100,(4500,0,0),(4500,2100,0),material=1))
        for variant in [source,source.replace('   40 ','   45 ').replace('   41 ','   46 ').replace('   42 ','   47 ')]:
            with self.subTest(variant=variant[:20]):
                rows,warnings=build_welds(parse_idf(variant.encode()),self.main_rules())
                self.assertFalse(any('主管优先' in warning for warning in warnings))
                self.assertEqual([row['xyz_mm'] for row in rows],[[0,0,0],[9000,0,0],[4500,0,0],[4500,2100,0]])

    def test_zero_length_unmodelled_offline_leg_still_defers_its_root(self):
        source=branch_source('seton').decode('ascii')
        begin=source.index(geometry(46,(4500,0,0),(4500,100,0),bore=16,skey='TESO'))
        end=source.index(geometry(47,(4500,0,0),(4500,0,0)))
        source=source[:begin]+geometry(46,(4500,0,0),(4500,0,0),bore=16,skey='TESO')+'\n'+source[end:]
        rows,warnings=build_welds(parse_idf(source.encode()),self.main_rules())
        self.assertFalse(any('主管优先' in warning for warning in warnings))
        self.assertEqual([row['xyz_mm'] for row in rows],[[0,0,0],[9000,0,0],[4500,0,0]])

    def test_main_through_route_can_turn_without_selecting_the_straight_leg(self):
        source=branch_source('tee').decode('ascii')
        source=source.replace(geometry(46,(4600,0,0),(4600,100,0),skey='TEBW'),geometry(46,(4600,0,0),(4700,0,0),skey='TEBW'))
        source=source.replace(geometry(47,(4600,0,0),(4700,0,0),skey='TEBW'),geometry(47,(4600,0,0),(4600,100,0),skey='TEBW'))
        source=source.replace(geometry(100,(4600,100,0),(4600,2100,0),material=1),geometry(100,(4700,0,0),(4600,2100,0),material=1))
        source=source.replace(geometry(100,(4700,0,0),(9000,0,0),material=1),geometry(100,(4600,100,0),(9000,0,0),material=1))
        rows,_=build_welds(parse_idf(source.encode()),self.main_rules())
        self.assertEqual([row['xyz_mm'] for row in rows[:4]],[[0,0,0],[4500,0,0],[4600,100,0],[9000,0,0]])

    def test_unknown_junction_and_ring_keep_every_weld_and_report_review(self):
        source=branch_source().decode('ascii').replace(geometry(42,(4500,0,0),(4500,0,0))+'\n','')
        model=parse_idf(source.encode())
        expected,_=build_welds(model,WeldRules())
        rows,warnings=build_welds(model,self.main_rules())
        self.assertEqual([row['weld_id'] for row in rows],[row['weld_id'] for row in expected])
        self.assertTrue(any('主管优先' in warning for warning in warnings))

    def test_closed_ring_uses_default_order_with_an_explicit_review_warning(self):
        source=idf([geometry(100,(4500,0,0),(4500,1000,0),material=1),
                    geometry(100,(4500,1000,0),(0,1000,0),material=1),
                    geometry(100,(0,1000,0),(0,0,0),material=1)])
        model=parse_idf(source);default,_=build_welds(model,WeldRules())
        rows,warnings=build_welds(model,self.main_rules())
        self.assertEqual([row['weld_id'] for row in rows],[row['weld_id'] for row in default])
        self.assertTrue(any('主管优先' in warning for warning in warnings))

    def test_main_first_is_orthogonal_to_all_type_and_split_counters(self):
        model=parse_idf(branch_source())
        for mode in ['configured','all','none']:
            for split in ['pipe-end','sequence']:
                with self.subTest(mode=mode,split=split):
                    rules=self.main_rules(cs_length_m=2,prefixes={'sw':'C'},weld_type_number_mode=mode,pipe_split_number_mode=split)
                    rows,_=build_welds(model,rules)
                    root=next(i for i,row in enumerate(rows) if row['kind']=='olet')
                    self.assertTrue(all(row['xyz_mm'][1]==0 for row in rows[:root]))
                    self.assertTrue(all(i<root for i,row in enumerate(rows) if row['xyz_mm'][1]==0 and row['kind']!='olet'))
                    self.assertEqual(sum(row['source']=='split' for row in rows),4)
                    numbered=[row for row in rows if row['source']!='split' or split=='sequence']
                    if mode=='none':self.assertEqual([row['sequence'] for row in numbered],list(range(1,len(numbered)+1)))
                    for row in rows:
                        if row['source']=='split':self.assertEqual(isinstance(row['raw_number'],str),split=='pipe-end')

    def test_old_configuration_keeps_default_order_exactly(self):
        model=parse_idf(branch_source())
        old,_=build_welds(model,WeldRules())
        explicit,_=build_welds(model,WeldRules.model_validate({'numbering_order':'default'}))
        self.assertEqual([(r['weld_id'],r['number']) for r in old],[(r['weld_id'],r['number']) for r in explicit])
        self.assertEqual([r['xyz_mm'] for r in old],[[0,0,0],[4500,0,0],[4500,100,0],[4500,2100,0],[9000,0,0]])

    def test_project_roundtrip_and_manual_changes_survive_both_orders(self):
        with TemporaryDirectory() as directory:
            jobs=Jobs(Path(directory),start_worker=False);self.addCleanup(jobs.close)
            project=jobs.projects.save(ProjectInput(name='Main first',rules=self.main_rules()))
            self.assertEqual(jobs.projects.get(project['id'])['rules']['numbering_order'],'main-first')
            job=jobs.create('restore',[('TEST.idf',branch_source())],project_id=project['id'])
            root=next(row for row in job['welds'] if row['kind']=='olet')
            job=jobs.edit_weld(job['id'],root['weld_id'],{'number':'USER-88','classification':'shop'},job['revision'])
            project=jobs.projects.save(ProjectInput(name=project['name'],rules=WeldRules(),revision=project['revision']),project['id'])
            jobs.execute(job['id'],'parse')
            parsed=jobs.store.get(job['id'])
            edited=next(row for row in parsed['welds'] if row['weld_id']==root['weld_id'])
            self.assertEqual((edited['number'],edited['classification']),('USER-88','shop'))
            self.assertEqual(parsed['rules']['numbering_order'],'default')
