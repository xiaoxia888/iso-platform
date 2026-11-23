import json
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
import unittest
import pymupdf
from app.domain.models import Plot,Sheet
from app.rendering.export import render_drawings
from app.rendering.layout import place_labels
from tests.test_label_leaders import weld


class FieldLabelTests(unittest.TestCase):
    def test_field_weld_uses_the_same_diamond_and_edge_attachment_in_pdf_svg_and_audit(self):
        rows=[weld('F12',(30,30)),weld('S10',(70,70))]
        rows[0]['classification']='field';rows[1]['classification']='shop'
        sheet=Sheet(1,'p',Plot(100,100,[],[],0),[])
        placements=place_labels(sheet,rows)
        field,shop=placements
        self.assertEqual((field['shape'],shop['shape']),('diamond','ellipse'))
        x,y=field['leader'][-1];cx,cy=field['center'];left,bottom,right,top=field['box']
        self.assertAlmostEqual(abs((x-cx)/((right-left)/2))+abs((y-cy)/((top-bottom)/2)),1)
        with TemporaryDirectory() as temp:
            output=Path(temp)/'out'
            result=render_drawings([sheet],rows,output,{'pipeline':'P','revision':1})
            self.assertEqual(result['annotated'],2)
            svg=ElementTree.fromstring((output/'page-1.svg').read_text(encoding='utf-8'))
            self.assertEqual(len(svg.findall('{http://www.w3.org/2000/svg}polygon')),1)
            self.assertEqual(len(svg.findall('{http://www.w3.org/2000/svg}ellipse')),1)
            audit=json.loads((output/'layout.json').read_text(encoding='utf-8'))
            self.assertEqual(audit[0]['placements'][0]['shape'],'diamond')
            with pymupdf.open(output/'drawing.pdf') as doc:
                self.assertEqual(set(doc[0].get_text().split()),{'F12','S10'})
                polygons=[drawing for drawing in doc[0].get_drawings() if drawing.get('fill')==(1,1,1) and all(item[0]=='l' for item in drawing['items'])]
                self.assertEqual(len(polygons),1)

    def test_component_number_frames_are_rectangular_in_pdf_svg_and_audit(self):
        sheet = Sheet(1, 'p', Plot(100, 100, [], [], 0), [])
        components = []
        for kind, number, point in (('support', 'SP4', (30, 30)), ('flange', 'FL2', (70, 30)), ('valve', 'V5', (70, 70))):
            row = weld(number, point)
            row.update(object_type=kind, object_id=number, cells={}, enabled=True)
            components.append(row)
        with TemporaryDirectory() as temp:
            output = Path(temp)/'out'
            render_drawings([sheet], [], output, {'pipeline': 'P', 'revision': 1, 'component_objects': components})
            svg = ElementTree.fromstring((output/'page-1.svg').read_text(encoding='utf-8'))
            self.assertEqual(len(svg.findall('{http://www.w3.org/2000/svg}rect[@data-label-shape="rectangle"]')), 3)
            self.assertEqual(svg.findall('{http://www.w3.org/2000/svg}ellipse'), [])
            placements = json.loads((output/'layout.json').read_text(encoding='utf-8'))[0]['placements']
            for item in placements:
                self.assertEqual(item['shape'], 'rectangle')
                x, y = item['leader'][-1]
                cx, cy = item['center']
                left, bottom, right, top = item['box']
                self.assertAlmostEqual(max(abs(x-cx)/((right-left)/2), abs(y-cy)/((top-bottom)/2)), 1.)
            with pymupdf.open(output/'drawing.pdf') as doc:
                self.assertEqual(set(doc[0].get_text().split()), {'SP4', 'FL2', 'V5'})
                frames = [drawing for drawing in doc[0].get_drawings()
                          if drawing.get('fill') == (1, 1, 1) and any(item[0] == 're' for item in drawing['items'])]
                self.assertEqual(len(frames), 3)
