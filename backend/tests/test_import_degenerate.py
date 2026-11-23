"""Native one-port closures and degenerate pipe markers remain importable."""
import tempfile
import unittest
from pathlib import Path

from app.parsers.idf import parse_idf
from app.services.jobs import Jobs
from app.services.weld_details import side_data
from tests.fixtures import geometry,idf,text


class DegenerateImportTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.jobs=Jobs(Path(temp.name),start_worker=False);self.addCleanup(self.jobs.close)

    def test_one_port_closure_is_a_component_and_has_piece_quantity(self):
        data=idf([geometry(102,material=1,skey='PF'),text(-39,'CLOSURE'),
                  text(-20,'KM15'),text(-21,'PLUG SQ HEAD ANSI B16.11 ASTM A105')])
        model=parse_idf(data)
        closure=next(part for part in model.components if part.code==102)
        self.assertEqual((closure.kind,len(closure.ports)),('closure',1))
        side=side_data(closure,model,self.jobs.materials.resolver(),{},[],closure.ports[0])
        self.assertEqual((side['quantity'],side['unit'],side['grade']),(1,'个','A105'))
        job=self.jobs.create('restore',[('TEST.idf',data)])
        self.assertEqual(job['name'],'TEST')
        self.assertFalse(job['error'])

    def test_single_point_pipe_does_not_require_a_two_ended_stock_group(self):
        data=idf(length=0)
        model=parse_idf(data)
        part=next(part for part in model.components if part.kind=='pipe')
        self.assertEqual(len(part.ports),1)
        side=side_data(part,model,self.jobs.materials.resolver(),{},[],part.ports[0])
        self.assertEqual((side['quantity'],side['unit']),(0,'米'))
        job=self.jobs.create('restore',[('TEST.idf',data)])
        self.assertTrue(job['welds'])
        self.assertEqual(job['welds'][0]['sides'][0]['quantity'],0)
