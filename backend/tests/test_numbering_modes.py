from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pymupdf

from app.domain.models import InputError
from app.domain.rules import WeldRules
from app.services.jobs import Jobs
from app.services.numbering import renumber_welds
from tests.fixtures import bundle, idf


def number_fixture():
    rows = []
    for key, kind, x, split in [('A','bw',0,False),('S1','bw',1000,True),('S2','bw',2000,True),
                               ('B','sw',3000,False),('C','scw',4000,False),('D','olet',5000,False),('E','bw',6000,False)]:
        row = {'weld_id':key,'kind':kind,'xyz_mm':[x,0,0], 'source':'split' if split else 'connection',
               'classification':'unknown','component_ids':['TUBE' if key in {'A','S1','S2','B'} else 'OTHER'],
               'sequence':0,'number':''}
        if split:row.update(stock_ends_mm=[[0,0,0],[3000,0,0]],stock_component_ids=['TUBE'])
        rows.append(row)
    return rows


class NumberingModeTests(unittest.TestCase):
    def test_six_rule_combinations_match_independent_expected_examples(self):
        expected = {
            ('configured','sequence'): ['1','2','3','C1','4','5','6'],
            ('configured','pipe-end'): ['1','1/C1-1','1/C1-2','C1','2','3','4'],
            ('all','sequence'): ['1','2','3','C1','1','1','4'],
            ('all','pipe-end'): ['1','1/C1-1','1/C1-2','C1','1','1','2'],
            ('none','sequence'): ['1','2','3','C4','5','6','7'],
            ('none','pipe-end'): ['1','1/C2-1','1/C2-2','C2','3','4','5'],
        }
        for (mode, split), labels in expected.items():
            with self.subTest(mode=mode, split=split):
                rows = number_fixture()
                rules = WeldRules(prefixes={'sw':'C'},weld_type_number_mode=mode,pipe_split_number_mode=split)
                warnings = renumber_welds(rows,rules)
                self.assertEqual([row['number'] for row in rows], labels)
                self.assertEqual(bool(warnings),mode=='all')

    def test_pipe_end_labels_ignore_automatic_affixes_but_follow_manual_endpoint_edits(self):
        rows = number_fixture()
        rules = WeldRules(weld_type_number_mode='none',pipe_split_number_mode='pipe-end',prefixes={'bw':'B','sw':'C'})
        rows[0].update(classification='field')
        rows[3].update(classification='shop')
        renumber_welds(rows,rules)
        self.assertEqual([row['number'] for row in rows[:4]], ['B1F','B1/C2-1','B1/C2-2','C2S'])
        rows[0].update(number_source='manual',manual_number='B99F')
        renumber_welds(rows,rules)
        self.assertEqual([row['number'] for row in rows[:4]], ['B99F','B99F/C2-1','B99F/C2-2','C2S'])

    def test_one_or_no_numbered_pipe_ends_and_support_fragments(self):
        rules = WeldRules(pipe_split_number_mode='pipe-end',weld_type_number_mode='none')
        for excluded, labels in [({'B'},['1-1','1-2']),({'A','B'},['4','5'])]:
            rows = [row for row in number_fixture() if row['weld_id'] not in excluded]
            renumber_welds(rows,rules)
            self.assertEqual([row['number'] for row in rows if row['source']=='split'], labels)
        rows = number_fixture()
        rows[0]['component_ids'] = ['PIECE-1'];rows[3]['component_ids']=['PIECE-2']
        for row in rows[1:3]:row['stock_component_ids']=['PIECE-1','PIECE-2']
        renumber_welds(rows,rules)
        self.assertEqual(rows[1]['number'],'1/2-1')

    def test_legacy_boolean_rules_migrate_without_changing_their_meaning(self):
        self.assertEqual(WeldRules.model_validate({'separate_configured_types':True}).weld_type_number_mode,'configured')
        self.assertEqual(WeldRules.model_validate({'separate_configured_types':False}).weld_type_number_mode,'none')
        self.assertEqual(WeldRules().pipe_split_number_mode,'sequence')
        self.assertNotIn('separate_configured_types',WeldRules().model_dump())

    def test_manual_number_and_classification_survive_parse_native_restore_and_pdf(self):
        with tempfile.TemporaryDirectory() as directory:
            jobs = Jobs(Path(directory),start_worker=False)
            self.addCleanup(jobs.close)
            job = jobs.create('restore',[('TEST.idf',idf())])
            job = jobs.edit_weld(job['id'],job['welds'][0]['weld_id'],{'number':'CUSTOM-99','classification':'shop'},job['revision'])
            jobs.execute(job['id'],'parse')
            parsed = jobs.store.get(job['id'])
            self.assertEqual((parsed['welds'][0]['number'],parsed['welds'][0]['classification']),('CUSTOM-99','shop'))
            def engine(data,pipeline,settings,password,output,**kwargs):
                output.mkdir(parents=True)
                for name,data in bundle():
                    if not name.endswith('.idf'):(output/name).write_bytes(data)
                return [],{}
            with patch('app.services.jobs.restore_idf',side_effect=engine), patch.object(jobs.settings,'password',return_value='secret'):
                jobs.execute(job['id'],'draw')
            drawn = jobs.store.get(job['id'])
            self.assertIn(drawn['status'],{'completed','review'},drawn['error'])
            self.assertEqual(drawn['welds'][0]['number'],'CUSTOM-99')
            with pymupdf.open(jobs.artifact(job['id'],'drawing.pdf')) as pdf:self.assertIn('CUSTOM-99',pdf[0].get_text())
            jobs.execute(job['id'],'parse')
            reparsed = jobs.store.get(job['id'])
            self.assertEqual(reparsed['welds'][0]['number'],'CUSTOM-99')

    def test_manual_duplicate_is_rejected_without_mutating_saved_welds(self):
        rows = number_fixture()
        renumber_welds(rows,WeldRules())
        rows[1].update(number_source='manual',manual_number=rows[0]['number'])
        with self.assertRaises(InputError):renumber_welds(rows,WeldRules())
