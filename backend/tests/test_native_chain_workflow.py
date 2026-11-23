from collections import defaultdict
import hashlib,json,math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from app.domain.materials import MaterialInput
from app.domain.rules import WeldRules
from app.services.jobs import Jobs
from app.services.projects import ProjectInput
from app.services.segmentation import segment_job

FIXTURE=Path(__file__).parent/'data/native_branch_chain'


class NativeChainWorkflowTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.service=Jobs(Path(temp.name),start_worker=False);self.addCleanup(self.service.close)
        material=next(r for r in self.service.materials.list() if r['name']=='304L')
        values={key:material[key] for key in MaterialInput.model_fields if key in material}
        values['aliases']=[*material['aliases'],'S30403']
        self.service.materials.save(MaterialInput(**values),material['id'])
        self.project=self.service.projects.save(ProjectInput(name='Generic branch-chain regression',rules=WeldRules(cs_length_m=12,ss_length_m=6)))

    def create(self,rename=None):
        files=[(p.name,p.read_bytes()) for p in sorted(FIXTURE.iterdir()) if p.suffix in {'.idf','.plt','.hit'}]
        if rename:
            from app.parsers.text import decode_text
            replaced=[]
            for name,data in files:
                if name.endswith('.idf'):
                    lines=decode_text(data).splitlines();start=next(i for i,line in enumerate(lines) if line[:5].strip()=='-6');end=start+1
                    while end<len(lines) and lines[end][:5].strip()=='-1':end+=1
                    data=('\r\n'.join([*lines[:start],f'   -6 {rename}',*lines[end:]])+'\r\n').encode('utf-8')
                elif name.endswith('.hit'):data=data.replace(b'50-PW-88101-202-20',rename.encode())
                replaced.append((name,data))
            files=replaced
        public=self.service.create('paired',files,project_id=self.project['id'])
        from app.services.jobs import public_job
        return public_job(self.service.number_welds_batch([public['id']])[0])

    def one_meter(self):
        self.project=self.service.projects.save(ProjectInput(name=self.project['name'],revision=self.project['revision'],rules=WeldRules(cs_length_m=1,ss_length_m=1)),self.project['id'])

    def test_latest_one_meter_rule_produces_and_renders_all_cuts_with_native_base_unchanged(self):
        original=self.create();self.assertFalse(any(r['source']=='split' for r in original['welds']))
        key=original['welds'][0]['weld_id']
        self.service.edit_weld(original['id'],key,{'number':'MANUAL-88','classification':'shop'},original['revision'])
        self.one_meter();job=self.service.store.get(original['id'])
        source=Path(job['bundle_dir']);hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()}
        job=segment_job(self.service,job,self.service.materials.resolver());self.service.store.save(job)
        job=self.service.number_welds_batch([job['id']])[0]
        cuts=[r for r in job['welds'] if r['source']=='split']
        self.assertEqual((len(cuts),sum(bool(r['location']) for r in cuts)),(29,29))
        self.assertTrue(all(r['location_status']=='located' for r in cuts))
        self.assertTrue(all(not r['review_notes'] for r in cuts))
        self.assertEqual((len(job['welds']),job['summary']['located']),(39,39))
        from app.services.jobs import public_job
        reply=public_job(job)
        self.assertEqual(reply['annotation_summary']['inferred'],0)
        self.assertEqual((reply['pipe_cuts']['count'],reply['pipe_cuts']['located'],reply['pipe_cuts']['unlocated']),(29,29,0))
        by_stock=defaultdict(list)
        for cut in cuts:
            start,end=cut['stock_ends_mm']
            by_stock[round(math.dist(start,end),2)].append(round(math.dist(start,cut['xyz_mm']),2))
        self.assertEqual({length:sorted(positions) for length,positions in by_stock.items()},
                         {27936.0:list(range(1000,28000,1000)),2923.5:[1000,2000]})
        manual=next(r for r in job['welds'] if r['weld_id']==key)
        self.assertEqual((manual['number'],manual['classification']),('MANUAL-88','shop'))
        self.service.execute(job['id'],'draw');current=self.service.store.get(job['id'])
        self.assertNotEqual(current['status'],'failed',current['error'])
        self.assertEqual(current['result']['annotated'],39)
        self.assertEqual(set(current['result']['rendered_weld_ids']),{r['weld_id'] for r in current['welds']})
        from app.parsers.idf import parse_idf
        rewritten=parse_idf(self.service.artifact(job['id'],'drawing.idf').read_bytes())
        self.assertTrue(all(len(p.ports)==2 and math.dist(*p.ports)>0 for p in rewritten.components if p.kind=='pipe'))
        self.assertEqual(sum(p.kind=='weld' for p in rewritten.components),29)
        self.assertEqual(hashes,{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in source.iterdir()})
        snapshot=json.loads(self.service.artifact(job['id'],'snapshot.json').read_text(encoding='utf-8'))
        self.assertEqual(snapshot['layout_source'],'uploaded-plt')

    def test_same_geometry_with_an_unrelated_pipeline_name_uses_the_same_mapping(self):
        self.one_meter();original=self.create('ARBITRARY-RENAME')
        job=segment_job(self.service,self.service.store.get(original['id']),self.service.materials.resolver())
        self.service.store.save(job);job=self.service.number_welds_batch([job['id']])[0]
        self.assertEqual(job['name'],'ARBITRARY-RENAME')
        self.assertEqual((len(job['welds']),job['summary']['located']),(39,39))
