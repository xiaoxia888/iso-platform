import unittest
from unittest.mock import patch

from app.domain.skeys import SkeyCatalogue
from app.domain.connections import ConnectionResolver
from tests.test_connection_types import part, model


class SkeyUncertaintyTests(unittest.TestCase):
    def test_unknown_predicate_that_changes_port_types_is_reported_for_review(self):
        common={'pattern':'XABW','table':'skeytoglb1','variant':'','item':'VALVE',
                'condition':'','end_condition':'','source_line':1}
        custom=SkeyCatalogue({'source_sha256':'fixture','entries':[
            dict(common,table='skeytoglb1_con',condition='unsupportedPredicate',ends=['SW','BW','','']),
            dict(common,ends=['BW','BW','',''])]})
        a,b=(0,0,0),(100,0,0)
        pipe=part('P','pipe','',(-100,0,0),a)
        valve=part('V','valve','XABW',a,b)
        with patch('app.domain.connections.get_skey_catalogue',return_value=custom):
            result=ConnectionResolver(model(pipe,valve)).resolve([pipe,valve],a)
        self.assertTrue(result['review_notes'])


if __name__=='__main__':unittest.main()
