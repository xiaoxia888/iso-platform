import unittest

from app.services.skey_extraction import extract_catalogue
from app.domain.skeys import SkeyCatalogue


class SkeyCatalogueTests(unittest.TestCase):
    def test_literal_extraction_ignores_comments_never_executes_and_last_assignment_wins(self):
        source = b'''-- skeytoglb1["BAD"]={["m_item"]="PIPE"}
skeytoglb1["VBZZ"]={["m_item"]="GATEV",["m_et_1"]="SW",["m_et_2"]="SC"}
skeytoglb1_con["NOZZ"]={{["m_item"]="CAP",["m_et_1"]="BW",confunc=isNozBend}}
skeytoglb2["WT**"]={["m_item"]="OLET",["m_et_1"]="**"}
skeytoglb1["VBZZ"]={["m_item"]="BALLV",["m_et_1"]="SW",["m_et_2"]="SC"}
os.execute("must never execute")
'''
        data = extract_catalogue(source, 'fixture.lua')
        self.assertEqual(len(data['entries']), 3)
        self.assertEqual(len(data['source_sha256']), 64)
        self.assertEqual(next(e for e in data['entries'] if e['pattern']=='VBZZ')['item'], 'BALLV')
        self.assertEqual(next(e for e in data['entries'] if e['pattern']=='NOZZ')['condition'], 'isNozBend')

    def test_built_in_snapshot_supports_mixed_ports_and_flanges(self):
        catalogue = SkeyCatalogue()
        self.assertGreater(len(catalogue.entries), 400)
        self.assertEqual(catalogue.lookup('VBXX', kind='valve')['ends'][:2], ['SW', 'SC'])
        self.assertEqual(catalogue.lookup('FLWN', kind='flange')['ends'][:2], ['BW', 'FLRF'])
        entry = catalogue.lookup('SKSW', kind='olet')
        self.assertEqual((entry['item'], entry['ends'][1]), ('OLET', 'SW'))

    def test_conditions_use_shape_and_description_instead_of_suffix_only(self):
        catalogue = SkeyCatalogue()
        self.assertEqual(catalogue.lookup('WTBW',kind='olet',description='SOCKOLET SW A105')['ends'][0], 'SW')
        self.assertEqual(catalogue.lookup('WTBW',kind='olet',description='THREADOLET A105')['ends'][0], 'SC')
        self.assertEqual(catalogue.lookup('TESO',kind='tee')['item'], 'PIPE')
        self.assertEqual(catalogue.lookup('TESO',kind='olet')['item'], 'OLET')

    def test_wildcards_have_fixed_length_and_unknown_conditions_are_not_assumed_true(self):
        catalogue = SkeyCatalogue()
        self.assertIsNone(catalogue.lookup('VBTOOLONG',kind='valve'))
        self.assertEqual(catalogue.lookup('NOZZ',kind='valve')['item'], 'NOZZLE')
        conditional = SkeyCatalogue({'source_sha256':'fixture', 'entries':[{
            'table':'skeytoglb1_con','pattern':'XXXX','item':'CAP','variant':'','ends':['SW','','',''],
            'condition':'unknownFunction','end_condition':'','source_line':1}]})
        self.assertIsNone(conditional.lookup('XXXX',kind='valve'))


if __name__ == '__main__': unittest.main()
