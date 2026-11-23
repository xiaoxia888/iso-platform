from tests.fixtures import numbered_job
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

from pydantic import ValidationError

from app.domain.prefabrication import PrefabricationSettings
from app.prefabrication.runner import run_rules
from app.services.projects import ProjectInput
from app.services.jobs import Jobs
from app.services.tasks import DrawingTasks
from app.domain.rules import WeldRules
from tests.test_paired_inputs import native_files
from app.prefabrication.adapter import build_input


def cap_weld(dn=50, index=1):
    return {'管线号':'TEST','焊点编号':str(index),'公称直径':dn,'英制':2,
            '焊接类型':'bw','焊接材料1':'P1','焊接材料2':'CAP1',
            '描述1':'管子 PIPE','描述2':'管帽 CAP','数量1':1.,'数量2':1.,
            '单位1':'米','单位2':'个','材料唯一码1':f'PIPE-{index}',
            '材料唯一码2':f'CAP-{index}','焊点位置':f'{index*1000},0,0','单元号':'U'}


class PrefabricationRuleTests(unittest.TestCase):
    def test_inclusive_default_threshold_and_all_diameters_mode(self):
        result=run_rules([cap_weld(49,1),cap_weld(50,2),cap_weld(51,3)],PrefabricationSettings())
        self.assertEqual(result.frame['焊点类型'].tolist(),['F','F','S'])
        result=run_rules([cap_weld(50)],PrefabricationSettings(small_bore_mode='all'))
        self.assertEqual(result.frame['焊点类型'].tolist(),['S'])

    def test_custom_threshold_uses_inclusive_boundary(self):
        result=run_rules([cap_weld(79,1),cap_weld(80,2),cap_weld(81,3)],
                         PrefabricationSettings(small_bore_dn=80))
        self.assertEqual(result.frame['焊点类型'].tolist(),['F','F','S'])

    def test_all_diameters_mode_does_not_depend_on_hidden_exclusion_threshold(self):
        rows=[cap_weld(60,1),cap_weld(60,2)]
        for row in rows:
            row['描述2']='弯头 ELBOW';row['材料唯一码2']='SHARED-ELBOW'
        low=run_rules(rows,PrefabricationSettings(small_bore_mode='all',small_bore_dn=50)).frame
        high=run_rules(rows,PrefabricationSettings(small_bore_mode='all',small_bore_dn=80)).frame
        self.assertEqual(low['焊点类型'].tolist(),high['焊点类型'].tolist())

    def test_all_diameters_still_respects_equipment_field_ports(self):
        row=cap_weld(100)
        row['描述2']='法兰 FLANGE'
        result=run_rules([row],PrefabricationSettings(small_bore_mode='all'),
                         equipment=[{'设备法兰口坐标':row['焊点位置'],'备注':'设备法兰'}])
        self.assertEqual(result.frame.iloc[0]['焊点类型'],'F')
        self.assertEqual(result.frame.iloc[0]['规则'],'S-F010')

    def test_manual_classification_is_locked_and_trace_is_per_weld(self):
        result=run_rules([cap_weld(100,1),cap_weld(50,2)],PrefabricationSettings(),locked={0:'F',1:'S'})
        self.assertEqual(result.frame['焊点类型'].tolist(),['F','S'])
        self.assertTrue(result.trace)
        self.assertTrue(all('index' in step and 'rule' in step for step in result.trace))

    def test_invalid_threshold_is_rejected(self):
        for value in (0,-1,float('nan'),float('inf')):
            with self.subTest(value=value),self.assertRaises(ValidationError):
                PrefabricationSettings(small_bore_dn=value)

    def test_project_persists_settings_and_legacy_projects_get_defaults(self):
        with TemporaryDirectory() as root:
            jobs=Jobs(Path(root),start_worker=False)
            try:
                self.assertEqual(jobs.projects.get('default')['prefabrication']['small_bore_dn'],50)
                project=jobs.projects.save(ProjectInput(name='Prefab',prefabrication=
                    PrefabricationSettings(small_bore_mode='all',small_bore_dn=80)))
                self.assertEqual(jobs.projects.get(project['id'])['prefabrication'],
                                 {'small_bore_mode':'all','small_bore_dn':80})
            finally:jobs.close()


class PrefabricationJobTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.jobs=Jobs(Path(self.temp.name),start_worker=False);self.addCleanup(self.jobs.close)
        self.project=self.jobs.projects.save(ProjectInput(name='Native prefab',
            rules=WeldRules(cs_length_m=1000,ss_length_m=1000),
            prefabrication=PrefabricationSettings(small_bore_mode='all')))
        self.job=numbered_job(self.jobs,'paired',native_files([1,2,3]),project_id=self.project['id'])

    def classify(self):
        self.jobs.execute(self.job['id'],'classify')
        job=self.jobs.store.get(self.job['id'])
        self.assertNotEqual(job['status'],'failed',job['error'])
        return job

    def test_native_job_updates_classifications_but_keeps_manual_number_and_field_override(self):
        first=self.job['welds'][0]['weld_id']
        self.jobs.edit_weld(self.job['id'],first,{'number':'KEEP-88','classification':'field'},self.job['revision'])
        job=self.classify()
        kept=next(w for w in job['welds'] if w['weld_id']==first)
        self.assertEqual(kept['number'],'KEEP-88');self.assertEqual(kept['classification'],'field')
        self.assertTrue(any(w['classification']=='shop' for w in job['welds']))
        self.assertTrue(all(w['classification']!='unknown' for w in job['welds']))
        self.assertEqual(job['prefabrication_result']['rule_count'],32)
        self.assertEqual(job['prefabrication_result']['manual'],1)
        self.assertIsNone(job['result']);self.assertEqual(job['artifacts'],[])

    def test_classification_survives_parse_and_second_run(self):
        job=self.classify()
        original={w['weld_id']:(w['classification'],w['number']) for w in job['welds']}
        self.jobs.execute(job['id'],'parse')
        parsed=self.jobs.store.get(job['id'])
        self.assertEqual(original,{w['weld_id']:(w['classification'],w['number']) for w in parsed['welds']})
        job=self.classify()
        self.assertEqual(original,{w['weld_id']:(w['classification'],w['number']) for w in job['welds']})

    def test_manual_change_refreshes_segment_identity_without_overwriting_other_classifications(self):
        job=self.classify();before={w['weld_id']:w['classification'] for w in job['welds']}
        first=next(w for w in job['welds'] if w['classification']=='shop')
        updated=self.jobs.edit_weld(job['id'],first['weld_id'],{'classification':'field'},job['revision'])
        row=next(w for w in updated['welds'] if w['weld_id']==first['weld_id'])
        self.assertEqual(row['prefabrication_rule'],'MANUAL');self.assertEqual(row['prefabrication_segment'],'')
        self.assertTrue(all(w['classification']==before[w['weld_id']] for w in updated['welds'] if w['weld_id']!=first['weld_id']))

    def test_button_uses_latest_project_policy_without_resetting_welds(self):
        self.jobs.projects.save(ProjectInput(name=self.project['name'],revision=self.project['revision'],
            rules=WeldRules.model_validate(self.project['rules']),prefabrication=PrefabricationSettings()),self.project['id'])
        job=self.classify()
        self.assertEqual(job['prefabrication_result']['settings']['small_bore_mode'],'exclude')
        self.assertTrue(all(w['classification']=='field' for w in job['welds']))

    def test_failed_rule_keeps_previous_weld_table_and_revision(self):
        from unittest.mock import patch
        before=self.jobs.store.get(self.job['id'])
        with patch('app.prefabrication.runner.run_rules',side_effect=ValueError('synthetic failure')):
            self.jobs.execute(self.job['id'],'classify')
        job=self.jobs.store.get(self.job['id'])
        self.assertEqual(job['status'],'failed')
        self.assertEqual(job['revision'],self.job['revision'])
        self.assertEqual(job['welds'],before['welds'])
        self.assertTrue(all(w['classification']=='unknown' for w in job['welds']))
        self.assertNotIn('prefabrication_result',job)

    def test_batch_scope_and_stale_revision(self):
        tasks=DrawingTasks(self.jobs)
        files=[(name.replace('40-B-10','40-B-12'),data.replace(b'40-B-10',b'40-B-12') if name.endswith('.idf') else data) for name,data in native_files([1,2,3])]
        other=[(name.replace('40-B-12','40-B-11'),data.replace(b'40-B-12',b'40-B-11') if name.endswith('.idf') else data) for name,data in files]
        task=tasks.create('paired',files+other,self.project['id'])
        selected=task['pipelines'][0]['id']
        tasks.submit(task['id'],'classify',task['revision'],[selected])
        from app.domain.models import ConflictError
        with self.assertRaises(ConflictError):tasks.submit(task['id'],'classify',task['revision'],[selected])
        tasks.execute(task['id'],'classify')
        self.assertEqual(tasks.get(task['id'])['status'],'parsed')
        self.assertEqual(self.jobs.store.get(selected)['summary']['unclassified'],0)
        unselected=next(p['id'] for p in task['pipelines'] if p['id']!=selected)
        self.assertTrue(all(w['classification']=='unknown' for w in self.jobs.store.get(unselected)['welds']))
        self.assertTrue(all(w['classification']=='unknown' for w in self.jobs.store.get(self.job['id'])['welds']))

    def test_topology_ids_differ_from_repeated_material_codes(self):
        job=self.jobs.store.get(self.job['id']);model,_=self.jobs.load(job)
        rows,_=build_input(job,model,self.jobs.materials.resolver(),self.jobs.materials.dimensions())
        pipe_codes={r['材料唯一码1'] for r in rows if r.get('单位1')=='米'}|{r['材料唯一码2'] for r in rows if r.get('单位2')=='米'}
        self.assertGreater(len(pipe_codes),1)
        material_codes={r['焊接材料1'] for r in rows if r.get('单位1')=='米'}|{r['焊接材料2'] for r in rows if r.get('单位2')=='米'}
        self.assertGreater(len(pipe_codes),len(material_codes))

    def test_task_batch_keeps_jacket_synchronization_across_pipelines(self):
        tasks=DrawingTasks(self.jobs)
        files=native_files([1,2,3])
        outer=[(name.replace('40-B-10','40-B-10(OUT)'),data.replace(b'40-B-10',b'40-B-10(OUT)') if name.endswith('.idf') else data) for name,data in files]
        task=tasks.create('paired',files+outer,self.project['id'])
        inner=next(p for p in task['pipelines'] if p['name']=='40-B-10')
        job=self.jobs.store.get(inner['id']);first=job['welds'][0]
        self.jobs.edit_weld(job['id'],first['weld_id'],{'classification':'field'},job['revision'])
        tasks.submit(task['id'],'classify',task['revision'])
        tasks.execute(task['id'],'classify')
        outside=self.jobs.store.get(next(p['id'] for p in task['pipelines'] if p['name'].endswith('(OUT)')))
        self.assertEqual(outside['welds'][0]['classification'],'field')
        self.assertEqual(outside['welds'][0]['prefabrication_rule'],'S-F024')

    def test_stock_cut_creates_distinct_physical_piece_keys(self):
        from tests.fixtures import bundle,segment
        public=numbered_job(self.jobs,'paired',bundle(),rules=WeldRules(cs_length_m=2))
        segment(self.jobs,public['id'])
        job=self.jobs.store.get(public['id']);model,_=self.jobs.load(job)
        rows,_=build_input(job,model,self.jobs.materials.resolver(),self.jobs.materials.dimensions())
        self.assertTrue(any(w['source']=='split' for w in job['welds']))
        for weld,row in zip(job['welds'],rows):
            if weld['source']=='split':self.assertNotEqual(row['材料唯一码1'],row['材料唯一码2'])

    def test_olet_root_and_branch_end_use_different_sf_rules(self):
        from tests.test_branch_locators import branch_source
        public=numbered_job(self.jobs,'restore',[('branch.idf',branch_source())],project_id=self.project['id'])
        self.jobs.execute(public['id'],'classify')
        job=self.jobs.store.get(public['id'])
        self.assertNotEqual(job['status'],'failed',job['error'])
        root=next(w for w in job['welds'] if w['kind']=='olet')
        branch=next(w for w in job['welds'] if w['kind']=='sw')
        self.assertEqual(root['classification'],'shop');self.assertEqual(branch['classification'],'field')
        self.assertEqual(root['prefabrication_rule'],'S-F022')
        self.assertEqual(branch['prefabrication_rule'],'S-F022')

    def test_imported_unknown_classification_survives_algorithm_and_reparse(self):
        from tests.test_project_materials import csv_bytes
        rows=[dict(w['cells'],焊点类型='') for w in self.job['welds']]
        preview=self.jobs.imports.stage(self.project['id'],'import.csv',csv_bytes(rows))
        self.jobs.apply_import(self.job['id'],preview['id'],self.job['revision'])
        job=self.classify();types=[w['classification'] for w in job['welds']]
        self.jobs.execute(job['id'],'parse')
        self.assertEqual([w['classification'] for w in self.jobs.store.get(job['id'])['welds']],types)

    def test_batch_failure_does_not_publish_an_earlier_pipeline_result(self):
        from unittest.mock import patch
        from app.domain.models import InputError
        import app.services.prefabrication as service
        tasks=DrawingTasks(self.jobs);files=[(name.replace('40-B-10','40-B-12'),data.replace(b'40-B-10',b'40-B-12') if name.endswith('.idf') else data) for name,data in native_files([1,2,3])]
        other=[(n.replace('40-B-12','40-B-11'),d.replace(b'40-B-12',b'40-B-11') if n.endswith('.idf') else d) for n,d in files]
        task=tasks.create('paired',files+other,self.project['id'])
        original=service.apply_result;calls=0
        def fail_second(*args):
            nonlocal calls
            calls+=1
            if calls==2:raise InputError('second pipeline failed')
            return original(*args)
        tasks.submit(task['id'],'classify',task['revision'])
        with patch.object(service,'apply_result',side_effect=fail_second):tasks.execute(task['id'],'classify')
        for pipeline in task['pipelines']:
            saved=self.jobs.store.get(pipeline['id'])
            self.assertEqual(saved['revision'],1);self.assertEqual(saved['status'],'failed')
            self.assertTrue(all(w['classification']=='unknown' for w in saved['welds']))
