from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.domain.rules import WeldRules
from app.services.numbering import renumber_welds
from app.services.jobs import Jobs
from tests.fixtures import idf
from tests.test_numbering_modes import number_fixture


class NumberingCompatibilityTests(unittest.TestCase):
    def test_configured_types_with_equal_prefix_share_the_counter(self):
        rows=number_fixture()
        rules=WeldRules(prefixes={'sw':'C','scw':'C','olet':'D'})
        renumber_welds(rows,rules)
        self.assertEqual([r['number'] for r in rows],['1','2','3','C1','C2','D1','4'])

    def test_every_supported_kind_uses_the_chosen_counter_policy_and_suffix(self):
        kinds=['bw','sw','scw','olet','seton','so','boss','pad','tap']
        prefixes={kind:('D' if kind in {'olet','seton','boss'} else 'C' if kind!='bw' else '') for kind in kinds}
        for mode in ['configured','all','none']:
            rows=[dict(number_fixture()[0],weld_id=str(i),kind=kind,classification='shop') for i,kind in enumerate(kinds)]
            rules=WeldRules(prefixes=prefixes,weld_type_number_mode=mode)
            renumber_welds(rows,rules)
            expected={'configured':['1S','C1S','C2S','D1S','D2S','C3S','D3S','C4S','C5S'],
                      'all':['1S','C1S','C1S','D1S','D1S','C1S','D1S','C1S','C2S'],
                      'none':['1S','C2S','C3S','D4S','D5S','C6S','D7S','C8S','C9S']}[mode]
            self.assertEqual([row['number'] for row in rows],expected)

    def test_internal_tap_uses_socket_prefix_and_socket_counter_like_ep3d(self):
        rows=[dict(number_fixture()[0],kind=kind,weld_id=kind) for kind in ['sw','tap','sw']]
        rows[-1]['weld_id']='sw2'
        rules=WeldRules(prefixes={'sw':'C','tap':'X'},weld_type_number_mode='all')
        renumber_welds(rows,rules)
        self.assertEqual([row['number'] for row in rows],['C1','C2','C3'])

    def test_pipe_end_codes_keep_both_type_prefixes_and_manual_text_without_double_affixes(self):
        rows=number_fixture()
        rules=WeldRules(prefixes={'bw':'B','sw':'C'},weld_type_number_mode='none',pipe_split_number_mode='pipe-end')
        rows[0]['classification']='field';rows[1]['classification']='shop';rows[3]['classification']='shop'
        renumber_welds(rows,rules)
        self.assertEqual([r['number'] for r in rows[:4]],['B1F','B1/C2-1','B1/C2-2','C2S'])
        rows[0].update(number_source='manual',manual_number='USER-99F')
        renumber_welds(rows,rules)
        self.assertEqual(rows[1]['number'],'USER-99F/C2-1')

    def test_pipe_end_codes_follow_traversal_direction_instead_of_xyz_order(self):
        rows=list(reversed(number_fixture()))
        rules=WeldRules(weld_type_number_mode='none',pipe_split_number_mode='pipe-end',prefixes={'sw':'C'})
        renumber_welds(rows,rules)
        cuts=[row for row in rows if row['source']=='split']
        self.assertEqual([row['number'] for row in cuts],['C4/5-1','C4/5-2'])
        self.assertEqual(cuts[0]['xyz_mm'][0],2000)

    def test_unanchored_cuts_get_available_numbers_and_never_zero_composites(self):
        rows=[row for row in number_fixture() if row['weld_id'] not in {'A','B'}]
        renumber_welds(rows,WeldRules(weld_type_number_mode='none',pipe_split_number_mode='pipe-end'))
        self.assertEqual([r['number'] for r in rows if r['source']=='split'],['4','5'])

    def test_reparse_reserves_manual_numbers_but_direct_duplicate_edits_are_rejected(self):
        rows=number_fixture()
        rows[0].update(number_source='manual',manual_number='2')
        renumber_welds(rows,WeldRules(weld_type_number_mode='none'),preserve_manual=True)
        self.assertEqual([r['number'] for r in rows[:3]],['2','3','4'])

    def test_classification_edit_after_reparse_keeps_reserved_manual_number(self):
        with TemporaryDirectory() as directory:
            jobs=Jobs(Path(directory),start_worker=False)
            self.addCleanup(jobs.close)
            job=jobs.create('restore',[('TEST.idf',idf())],rules=WeldRules(cs_length_m=2))
            first=job['welds'][0]['weld_id']
            job=jobs.edit_weld(job['id'],first,{'number':'4'},job['revision'])
            job=jobs.rules(job['id'],WeldRules(cs_length_m=1),job['revision'])
            job=jobs.edit_weld(job['id'],first,{'classification':'field'},job['revision'])
            self.assertEqual(job['welds'][0]['number'],'4')
            self.assertEqual(len({row['number'] for row in job['welds']}),len(job['welds']))


if __name__=='__main__':unittest.main()
