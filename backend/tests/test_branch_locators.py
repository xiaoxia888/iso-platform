from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.domain.models import Hit, Plot, Sheet
from app.domain.rules import WeldRules
from app.engines.e3d import prepare_e3d
from app.engines.pdms import replace_text_record
from app.engines.weld_locators import WELD_LOCATOR_PROTOCOL, locator_owner
from app.parsers.idf import parse_idf
from app.services.locating import locate_welds
from app.services.weld_checks import branch_location_conflicts
from app.services.welds import build_welds
from tests.fixtures import geometry, idf, text


def branch_source():
    extra = [geometry(40,(4500,0,0),(4500,0,0),bore=64,material=1),text(-39,'OLET'),
             geometry(41,(4500,0,0),(4500,142,0),bore=16,material=1,skey='SKSW'),
             geometry(100,(4500,142,0),(4500,400,0),bore=16,material=1),text(-39,'BRANCH-PIPE'),
             geometry(42,(4500,0,0),(4500,0,0),bore=64,material=1),
             geometry(100,(4500,0,0),(7500,0,0),bore=64,material=1),text(-39,'HOST-AFTER')]
    rows = idf(extra).splitlines()
    replace_text_record(rows,-5,'AVEVA E3D Design IsodraftMk3.1.8.1')
    return b'\n'.join(rows)+b'\n'


def branched_elbow_source():
    center = (4600, 0, 0)
    branch = (4600, 0, 35)
    guide = geometry(100, branch, (4600, 0, -1000), material=999, skey='2')
    return idf([
        geometry(70, (4500, 0, 0), center, material=1, skey='ETBW'), text(-39, 'BRANCHED-ELBOW'),
        geometry(71, center, branch, bore=0, skey='ELBC'),
        guide.replace(',       0 ,', ', 1100000 ,'),
        geometry(120, branch, branch, bore=0, skey='WW'),
        geometry(100, branch, (4600, 0, -215), bore=16, material=1), text(-39, 'INSERT-TUBE'),
        geometry(72, center, (4600, 100, 0), skey='ELBW'),
        geometry(100, (4600, 100, 0), (4600, 600, 0), material=1), text(-39, 'OUTLET-TUBE'),
    ])


class BranchLocatorTests(unittest.TestCase):
    def test_branched_elbow_main_welds_use_their_tubes_and_insert_weld_uses_its_record(self):
        source = branched_elbow_source()
        model = parse_idf(source)
        elbow = next(part for part in model.components if part.skey == 'ETBW')
        self.assertEqual(elbow.run_ports, [(4500, 0, 0), (4600, 100, 0)])
        self.assertEqual(elbow.branch_ports, [(4600, 0, 35)])
        self.assertFalse(any(part.material == 999 for part in model.components))
        rows, _ = build_welds(model, WeldRules())
        parts = {part.id: part for part in model.components}
        transfer, audit = prepare_e3d(source, model, rows, ensure_weld_locators=True)
        prepared = parse_idf(transfer)
        for point, reference in ((elbow.run_ports[0], 'LSTU_1/1'), (elbow.run_ports[1], 'OUTLET-TUBE')):
            weld, = [row for row in rows if row['xyz_mm'] == list(point)]
            owner = audit['weld_locator_owners'][weld['weld_id']]
            self.assertEqual((owner['kind'], owner['reference']), ('pipe', reference))
            self.assertEqual(prepared.locators[audit['weld_references'][weld['weld_id']]], point)
        insert, = [row for row in rows if row['xyz_mm'] == list(elbow.branch_ports[0])]
        self.assertEqual(insert['source'], 'explicit')
        self.assertEqual({parts[key].reference for key in insert['component_ids'] if parts[key].kind == 'pipe'}, {'INSERT-TUBE'})
        self.assertEqual(audit['weld_locator_owners'][insert['weld_id']]['kind'], 'weld')
        self.assertTrue(any(record.material == 999 and record.flags == '1100000' for record in prepared.records))

    def test_saved_branched_elbow_center_locators_refresh_when_drawing(self):
        from app.services.jobs import Jobs
        with TemporaryDirectory() as directory:
            jobs = Jobs(Path(directory), start_worker=False)
            self.addCleanup(jobs.close)
            source = branched_elbow_source()
            job = jobs.create('restore', [('TEST.idf', source)])
            elbow = next(part for part in parse_idf(source).components if part.skey == 'ETBW')
            row = next(row for row in job['welds'] if row['xyz_mm'] == [4500, 0, 0])
            audit = {'weld_locator_protocol': 'port-context-v3',
                     'weld_locator_owners': {row['weld_id']: {'component_id': elbow.id}}}
            job.update(bundle_dir=directory, engine_audit=audit)
            self.assertTrue(jobs.needs_native(job))
            row['location_status'] = 'manual'
            self.assertFalse(jobs.needs_native(job))
            row['location_status'] = 'unresolved'
            audit['weld_locator_protocol'] = WELD_LOCATOR_PROTOCOL
            self.assertFalse(jobs.needs_native(job))

    def test_main_outlet_locator_follows_the_return_record_before_any_pipe_annotations(self):
        for kind, codes in [('tee', (45, 46, 47)), ('cross', (50, 51, 53))]:
            with self.subTest(kind=kind):
                start, branch, end = codes
                second_branch = [geometry(52, (4600,0,0), (4600,0,100), skey='CRBW')] if kind == 'cross' else []
                source = idf([geometry(start, (4500,0,0), (4600,0,0), skey='TEBW'), text(-39, 'BRANCH'),
                              geometry(branch, (4600,0,0), (4600,100,0), skey='TEBW'),
                              geometry(100, (4600,100,0), (4600,400,0), material=1), *second_branch,
                              geometry(end, (4600,0,0), (4700,0,0), skey='TEBW'),
                              geometry(149, (5000,0,0), skey='FLOW'),
                              geometry(100, (4700,0,0), (7500,0,0), material=1)])
                model = parse_idf(source)
                rows, _ = build_welds(model, WeldRules())
                weld = next(row for row in rows if row['xyz_mm'] == [4700,0,0])
                owner = locator_owner(weld, {part.id: part for part in model.components})
                self.assertEqual(owner.kind, kind)
                transfer, audit = prepare_e3d(source, model, rows, ensure_weld_locators=True)
                weld_record = 'WELD_' + weld['weld_id']
                self.assertEqual(audit['weld_locator_owners'][weld['weld_id']]['return_line'], owner.run_return_line)
                prepared = parse_idf(transfer)
                i = next(i for i, record in enumerate(prepared.records) if weld_record in record.text)
                self.assertEqual([record.code for record in prepared.records[i-2:i+2]], [end, 149, -73, 149])
                self.assertEqual(prepared.records[i+1].skey, 'FLOW')
                self.assertEqual(prepared.locators[weld_record], (4700,0,0))

    def test_old_native_outlet_is_refreshed_when_drawing_only_if_it_is_automatic(self):
        from app.services.jobs import Jobs
        from tests.test_numbering_order import branch_source as tee_source
        with TemporaryDirectory() as directory:
            jobs = Jobs(Path(directory), start_worker=False)
            self.addCleanup(jobs.close)
            job = jobs.create('restore', [('TEST.idf', tee_source('tee'))])
            job.update(bundle_dir=directory, engine_audit={'weld_locator_protocol':'port-context-v2'})
            self.assertTrue(jobs.needs_native(job))
            outlet = next(row for row in job['welds'] if row['xyz_mm'] == [4700,0,0])
            outlet['location_status'] = 'manual'
            self.assertFalse(jobs.needs_native(job))
            outlet['location_status'] = 'unresolved'
            job['engine_audit']['weld_locator_protocol'] = WELD_LOCATOR_PROTOCOL
            self.assertFalse(jobs.needs_native(job))

    def test_zero_length_seton_tee_root_uses_host_context_and_rejects_old_collapse(self):
        source=branch_source().replace(geometry(40,(4500,0,0),(4500,0,0),bore=64,material=1).encode(),
                                      geometry(45,(4500,0,0),(4500,0,0),bore=64,material=1,skey='TESO').encode())
        source=source.replace(b'   41 ',b'   46 ').replace(b'   42 ',b'   47 ')
        model=parse_idf(source);rows,_=build_welds(model,WeldRules())
        root=next(row for row in rows if row['kind']=='seton')
        end=next(row for row in rows if row['xyz_mm']==[4500,142,0])
        parts={part.id:part for part in model.components}
        self.assertEqual(locator_owner(root,parts).kind,'pipe')
        self.assertEqual(locator_owner(end,parts).kind,'tee')
        sheet=Sheet(1,'TEST',Plot(100,80,[],[],0),[Hit('WELD_'+row['weld_id'],'weld',(20,30)) for row in [root,end]])
        locate_welds(model,[sheet],rows)
        self.assertIsNone(root['location'])

    def setUp(self):
        self.source = branch_source()
        self.model = parse_idf(self.source)
        self.welds,_ = build_welds(self.model,WeldRules())
        self.root = next(w for w in self.welds if w['kind']=='olet')
        self.end = next(w for w in self.welds if w['kind']=='sw')

    def test_root_uses_arriving_host_pipe_and_branch_end_uses_olet(self):
        parts = {p.id:p for p in self.model.components}
        root_owner = locator_owner(self.root,parts)
        self.assertEqual(root_owner.reference,'LSTU_1/1')
        self.assertEqual(locator_owner(self.end,parts).kind,'olet')
        working,audit = prepare_e3d(self.source,self.model,self.welds)
        self.assertEqual(audit['weld_locator_protocol'], WELD_LOCATOR_PROTOCOL)
        self.assertEqual(audit['weld_locator_owners'][self.root['weld_id']]['component_id'],root_owner.id)
        prepared = parse_idf(working)
        for weld in (self.root,self.end):
            self.assertEqual(prepared.locators['WELD_'+weld['weld_id']],tuple(weld['xyz_mm']))
        signature = lambda m:[(r.code,r.start,r.end,r.bore,r.material,r.skey) for r in m.records if r.code>=0 and r.code!=149]
        self.assertEqual(signature(self.model),signature(prepared))
        last_reference = ''
        contexts = {}
        for record in prepared.records:
            if record.code == -39:last_reference = record.text.strip()
            if record.code == -73 and 'WELD_' in record.text:
                contexts[record.text.split()[0].removeprefix('##=')] = last_reference
        self.assertEqual(contexts['WELD_'+self.root['weld_id']],'LSTU_1/1')
        self.assertEqual(contexts['WELD_'+self.end['weld_id']],'OLET')

    def sheet(self,root_point,end_point,legacy=False):
        key = 'legacy_weld_id' if legacy else 'weld_id'
        return Sheet(1,'drawing001',Plot(100,80,[],[],0),
            [Hit('WELD_'+self.root[key],'root',root_point),Hit('WELD_'+self.end[key],'end',end_point)])

    def test_paired_replay_preserves_two_distinct_native_points(self):
        locate_welds(self.model,[self.sheet((20,30),(23.4,32))],self.welds)
        self.assertEqual(self.root['location_status'],'located')
        self.assertEqual(self.end['location_status'],'located')
        self.assertEqual(self.root['location']['x_mm'],20)
        self.assertEqual(self.end['location']['x_mm'],23.4)
        self.assertFalse(branch_location_conflicts(self.welds))

    def test_old_collapsed_native_hit_is_not_accepted_as_a_proven_root(self):
        for legacy in (False,True):
            with self.subTest(legacy=legacy):
                locate_welds(self.model,[self.sheet((23.4,32),(23.4,32),legacy)],self.welds)
                self.assertIsNone(self.root['location'])
                self.assertEqual(self.root['location_status'],'unresolved')
                self.assertEqual(self.end['location_status'],'located')
                self.assertTrue(any('根部' in note for note in self.root['review_notes']))

    def test_manual_root_is_retained_and_missing_host_does_not_fabricate_context(self):
        self.root.update(location={'page':1,'x_mm':20,'y_mm':30},location_status='manual')
        locate_welds(self.model,[self.sheet((23.4,32),(23.4,32))],self.welds)
        self.assertEqual(self.root['location']['x_mm'],20)
        parts = {p.id:p for p in self.model.components}
        unsupported = deepcopy(self.root)
        unsupported['component_ids'] = [key for key in self.root['component_ids'] if parts[key].kind=='olet']
        self.assertIsNone(locator_owner(unsupported,parts))

    def test_task_conflict_check_uses_geometry_and_does_not_merge_coincident_types(self):
        for weld in (self.root,self.end):
            weld.update(location={'page':1,'x_mm':20,'y_mm':30},location_status='located')
        self.assertTrue(branch_location_conflicts(self.welds))
        self.end['xyz_mm'] = self.root['xyz_mm'].copy()
        self.assertFalse(branch_location_conflicts(self.welds))


if __name__=='__main__':unittest.main()
