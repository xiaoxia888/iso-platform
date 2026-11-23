from pathlib import Path
from tempfile import TemporaryDirectory
import math
import unittest
import json
import zipfile

from app.domain.rules import WeldRules
from app.engines.pdms import prepare_transfer
from app.parsers.idf import parse_idf
from app.services.welds import build_welds
from app.engines.weld_locators import locator_owner
from tests.fixtures import bundle, geometry, idf, segment
from app.services.jobs import Jobs
from tests.test_e3d import e3d_source


class NativeCutTests(unittest.TestCase):
    def test_native_fonts_are_not_replaced_when_cut_audit_is_present(self):
        for source in [idf(),e3d_source()]:
            for length in [2,12]:
                model=parse_idf(source);rows,_=build_welds(model,WeldRules(cs_length_m=length))
                with self.subTest(exporter=model.exporter,length=length),TemporaryDirectory() as temp:
                    path=prepare_transfer(source,Path(temp),Path(temp),{},rows)
                    output=parse_idf(path.read_bytes())
                    font=next(record.text for record in output.records if record.code==-119)
                    expected='/Arial Unicode MS' if model.exporter.startswith('AVEVA E3D') else '/'+(Path(temp)/'f0890111901').as_posix()
                    self.assertEqual(font,expected)

    def test_old_or_changed_cut_geometry_cannot_reuse_native_output(self):
        from app.engines.pipe_cuts import cut_signature
        with TemporaryDirectory() as temp:
            jobs=Jobs(Path(temp),start_worker=False);self.addCleanup(jobs.close)
            public=jobs.create('paired',bundle(),rules=WeldRules(cs_length_m=2))
            job=segment(jobs,public['id']);job['mode']='restore'
            job['engine_audit']={'weld_references':{row['weld_id']:'R'+row['weld_id'] for row in job['welds']}}
            self.assertTrue(jobs.needs_native(job),'Legacy overlay cuts must be regenerated physically')
            job['engine_audit']['cut_signature']=cut_signature(job['welds'])
            self.assertFalse(jobs.needs_native(job))
            job['welds'][0].update(number='MANUAL-88',number_source='manual',manual_number='MANUAL-88')
            self.assertFalse(jobs.needs_native(job),'Only the label changed')
            job['welds']=[row for row in job['welds'] if row['source']!='split']
            self.assertTrue(jobs.needs_native(job),'Removing cuts must also invalidate native geometry')

    def test_delivery_contains_modified_idf_and_preserves_uploaded_source(self):
        with TemporaryDirectory() as temp:
            jobs=Jobs(Path(temp),start_worker=False);self.addCleanup(jobs.close)
            job=jobs.create('paired',bundle(),rules=WeldRules(cs_length_m=2))
            segment(jobs,job['id'])
            jobs.number_welds_batch([job['id']])
            jobs.execute(job['id'],'render')
            saved=jobs.store.get(job['id'])
            self.assertNotEqual(saved['status'],'failed',saved['error'])
            rewritten=parse_idf(jobs.artifact(job['id'],'drawing.idf').read_bytes())
            self.assertEqual(sum(part.kind=='weld' for part in rewritten.components),3)
            with zipfile.ZipFile(jobs.artifact(job['id'],'delivery.zip')) as archive:
                self.assertEqual(archive.read('inputs/source.idf'),idf())
                self.assertEqual(archive.read('drawing.idf'),jobs.artifact(job['id'],'drawing.idf').read_bytes())
                manifest=json.loads(archive.read('pipe-cuts.json'))
                self.assertEqual(len(manifest['welds']),2)
                self.assertTrue(all(row['number'] for row in manifest['welds']))
    def test_inserted_weld_cannot_become_locator_owner_for_a_different_joint(self):
        from app.engines.pipe_cuts import embed_pipe_cuts
        source=idf([geometry(125,(4500,0,0),(4600,0,0),skey='CABW')]);model=parse_idf(source)
        rows,_=build_welds(model,WeldRules(cs_length_m=2))
        _,rewritten,translated,_=embed_pipe_cuts(source,model,rows)
        by_id={part.id:part for part in rewritten.components}
        for row in translated:
            owner=locator_owner(row,by_id)
            if owner and owner.kind=='weld':self.assertLess(math.dist(owner.ports[0],row['xyz_mm']),.15)

    def test_prepared_idf_contains_real_welds_and_individual_stock_lengths(self):
        for source in [idf(),e3d_source()]:
            with self.subTest(exporter=parse_idf(source).exporter),TemporaryDirectory() as temp:
                model=parse_idf(source)
                rows,_=build_welds(model,WeldRules(cs_length_m=2))
                audit={}
                path=prepare_transfer(source,Path(temp),Path(temp),audit,rows)
                output=parse_idf(path.read_bytes())
                explicit=[p for p in output.components if p.kind=='weld']
                self.assertEqual(len(explicit),3)
                self.assertEqual([p.ports[0] for p in explicit],[(2000,0,0),(4000,0,0),(0,0,0)])
                lengths=sorted(round(math.dist(*p.ports)) for p in output.components if p.kind=='pipe')
                self.assertEqual(lengths,[500,2000,2000])
                self.assertEqual(model.origin_mm,output.origin_mm)
                for row in rows:
                    if row['source']=='split':
                        self.assertIn('WELD_'+row['weld_id'],output.locators)
                        self.assertEqual(output.locators['WELD_'+row['weld_id']],tuple(row['xyz_mm']))
                self.assertEqual(len(audit['embedded_cuts']),2)
                self.assertEqual(source,idf() if model.exporter.startswith('AVEVA PDMS') else e3d_source())

    def test_no_cuts_keep_geometry_and_do_not_create_fake_welds(self):
        source=idf();model=parse_idf(source)
        rows,_=build_welds(model,WeldRules())
        with TemporaryDirectory() as temp:
            path=prepare_transfer(source,Path(temp),Path(temp),{},rows)
            output=parse_idf(path.read_bytes())
        signature=lambda m:[(p.code,p.ports,p.bore,p.material) for p in m.components]
        self.assertEqual(signature(output),signature(model))

    def test_each_stock_piece_keeps_the_original_component_spec_override(self):
        from tests.fixtures import text
        source=idf().replace(text(-39,'LSTU_1/1').encode(),(text(-39,'LSTU_1/1')+'\n'+text(-26,'SPECIAL-PIPE-SPEC')).encode())
        model=parse_idf(source);rows,_=build_welds(model,WeldRules(cs_length_m=2))
        with TemporaryDirectory() as temp:
            output=parse_idf(prepare_transfer(source,Path(temp),Path(temp),{},rows).read_bytes())
        self.assertEqual([part.spec for part in output.components if part.kind=='pipe'],['SPECIAL-PIPE-SPEC']*3)

    def test_support_record_boundary_becomes_a_single_weld_without_zero_length_tube(self):
        source=idf([geometry(150,(2000,0,0)),geometry(100,(2000,0,0),(4500,0,0),material=1)],length=2000)
        for drift in (0.,-1e-10,1e-10,1e-8):
            model=parse_idf(source);rows,_=build_welds(model,WeldRules(cs_length_m=2))
            for cut in rows:
                if cut['source']=='split' and abs(cut['xyz_mm'][0]-2000)<.01:cut['xyz_mm'][0]+=drift
            with self.subTest(drift=drift),TemporaryDirectory() as temp:
                output=parse_idf(prepare_transfer(source,Path(temp),Path(temp),{},rows).read_bytes())
                self.assertEqual(sum(p.kind=='weld' and p.ports[0]==(2000,0,0) for p in output.components),1)
                self.assertTrue(all(len(p.ports)==2 and math.dist(*p.ports)>0 for p in output.components if p.kind=='pipe'))
                self.assertAlmostEqual(sum(math.dist(*p.ports) for p in output.components if p.kind=='pipe'),4500)

    def test_reversed_support_fragments_keep_reference_on_the_tube(self):
        from tests.fixtures import text
        source=idf([geometry(150,(2000,0,0)),geometry(100,(4500,0,0),(2000,0,0),material=1)],length=2000)
        model=parse_idf(source);rows,_=build_welds(model,WeldRules(cs_length_m=2))
        with TemporaryDirectory() as temp:
            output=parse_idf(prepare_transfer(source,Path(temp),Path(temp),{},rows).read_bytes())
        original=next(p for p in output.components if p.reference=='LSTU_1/1')
        self.assertEqual(original.kind,'pipe')
        self.assertEqual(original.ports,[(0,0,0),(2000,0,0)])

    def test_imported_interior_bw_is_also_a_physical_cut(self):
        from app.services.weld_imports import reconcile
        from app.engines.pipe_cuts import embed_pipe_cuts, native_cuts_match
        source=idf();model=parse_idf(source);generated,_=build_welds(model,WeldRules())
        imported=[{'line':2,'cells':{'管线号':'TEST','焊接类型':'bw','焊点编号':'IMPORTED-1'},
                   'xyz_mm':[1000,0,0],'classification':'field'}]
        rows=reconcile(model,generated,imported)['rows']
        self.assertEqual(rows[0]['source'],'imported')
        data,rewritten,_,audit=embed_pipe_cuts(source,model,rows)
        self.assertEqual(sum(p.kind=='weld' for p in rewritten.components),2)
        self.assertEqual(len(audit['embedded_cuts']),1)
        self.assertFalse(native_cuts_match({'welds':rows,'engine_audit':{}}))

    def test_scheduled_cut_on_same_reference_record_boundary_is_not_omitted(self):
        from tests.fixtures import text
        source=idf([geometry(100,(2000,0,0),(4500,0,0),material=1),text(-39,'LSTU_1/1')],length=2000)
        model=parse_idf(source);rows,_=build_welds(model,WeldRules(cs_length_m=2))
        with TemporaryDirectory() as temp:
            output=parse_idf(prepare_transfer(source,Path(temp),Path(temp),{},rows).read_bytes())
        self.assertEqual(sorted(p.ports[0][0] for p in output.components if p.kind=='weld'),[0,2000,4000])
        self.assertEqual(next(row for row in rows if row['xyz_mm']==[2000,0,0])['source'],'split')

    def test_partial_native_cut_reference_map_keeps_ordinary_located_weld_cache(self):
        from app.engines.pipe_cuts import cut_signature
        with TemporaryDirectory() as temp:
            jobs=Jobs(Path(temp),start_worker=False);self.addCleanup(jobs.close)
            public=jobs.create('paired',bundle(),rules=WeldRules(cs_length_m=2))
            job=jobs.store.get(public['id']);job['mode']='restore'
            original_bundle=job['bundle_dir']
            job['engine_audit']={'cut_signature':cut_signature(job['welds']),
                'weld_references':{row['weld_id']:'WELD_'+row['weld_id'] for row in job['welds'] if row['source']=='split'}}
            for row in job['welds']:row['location']={'page':1,'x_mm':10,'y_mm':20}
            jobs.refresh_native_if_needed(job)
            self.assertEqual(job['bundle_dir'],original_bundle)

    def test_nonzero_origin_and_millimetre_bores_are_preserved(self):
        from tests.fixtures import text
        source=idf().replace(geometry(300).encode(),geometry(300,(1,-.3,.1)).encode())
        header=parse_idf(source).options;header[40]=200
        source=('\n'.join(''.join(f'{v:8d}' for v in header[i:i+14]) for i in range(0,140,14))+'\n').encode()+b'\n'.join(source.splitlines()[10:])+b'\n'
        model=parse_idf(source);rows,_=build_welds(model,WeldRules(cs_length_m=2))
        with TemporaryDirectory() as temp:
            output=parse_idf(prepare_transfer(source,Path(temp),Path(temp),{},rows).read_bytes())
        self.assertEqual(output.origin_mm,(100000,-30000,10000))
        self.assertEqual(output.bore_unit,'mm')
        self.assertEqual([p.bore for p in output.components if p.kind=='pipe'],[64,64,64])
        self.assertEqual([p.ports[0] for p in output.components if p.kind=='weld'],[(102000,-30000,10000),(104000,-30000,10000),(100000,-30000,10000)])
