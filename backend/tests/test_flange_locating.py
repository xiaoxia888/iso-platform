from copy import deepcopy
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app.domain.models import Component, Hit
from app.parsers.idf import parse_idf
from app.services.bundles import pair_sheets
from app.services.components.build import build_objects
from app.services.components.joints import pressure, bolt_members
from app.services.components.locating import locate_objects
from app.services.jobs import Jobs
from tests.fixtures import text
from tests.test_native_joint_ports import filled_dot, model_for, sheet_for

FIXTURE=Path(__file__).parent/'data/pdms_export/150-A-57'


class LocalFlangeLocatingTests(TestCase):
    def test_gasket_without_its_own_hit_uses_an_identified_weld_neck_flange(self):
        pipe_end, face, nozzle = (0, 0, 76), (0, 0, 0), (0, 0, -1.5)
        flange = Component('flange', 105, 'flange', 1, 'F', 'FLWN', 1,
                           [pipe_end, face], 100, [(pipe_end, face)])
        gasket = Component('gasket', 110, 'gasket', 2, 'G', 'NONE', 2, [face, nozzle], 100,
                           attributes={'equipment_connection': 'NOZZLE'})
        model = model_for(flange, gasket)
        plate = [(38, 50), (38, 49.2), (42, 49.2), (42, 50), (38, 50)]
        neck = [(38.6, 50), (39.5, 53), (40.5, 53), (41.4, 50)]
        scenarios = [
            ('complete', neck, filled_dot(40, 53), (40, 51), 'located'),
            ('plate alone', None, filled_dot(40, 53), (40, 51), 'unresolved'),
            ('missing weld mark', neck, [], (40, 51), 'unresolved'),
            ('unrelated hit', neck, filled_dot(40, 53), (41.2, 51), 'unresolved'),
        ]
        for name, outline, glyph, hit, expected in scenarios:
            with self.subTest(case=name):
                paths = [plate, *([outline] if outline else []), *glyph, [(40, 53), (40, 65)]]
                sheet = sheet_for(paths, 'F', hit)
                row, = build_objects(model, active_types=['flange'])
                locate_objects(model, [sheet], [row])
                self.assertEqual(row['location_status'], expected)
                if row['location']:
                    self.assertEqual(row['target_reference'], 'G')
                    self.assertEqual(row['location']['references'], ['F'])
                    self.assertEqual((row['location']['x_mm'], row['location']['y_mm']), (40, 49.2))


class NativeFlangeLocatingTests(TestCase):
    def setUp(self):
        self.data=(FIXTURE/'drawing.idf').read_bytes()
        self.model=parse_idf(self.data)
        self.sheets=pair_sheets(FIXTURE,self.model.name)
        self.rows=[row for row in build_objects(self.model,active_types=['flange']) if row['object_type']=='flange']

    def test_missing_gasket_hits_are_located_on_distinct_owned_native_sealing_faces(self):
        locate_objects(self.model,self.sheets,self.rows)
        self.assertEqual(len(self.rows),6)
        self.assertTrue(all(row['location_status']=='located' for row in self.rows))
        self.assertEqual([row['location']['page'] for row in self.rows],[2,2,2,3,3,3])
        for row in self.rows:
            self.assertEqual(row['location']['method'],'native-flange-face-IDF-HIT-PLT')
            self.assertNotIn(row['target_reference'],row['location']['references'])
        locations={(row['location']['page'],round(row['location']['x_mm'],2),round(row['location']['y_mm'],2)) for row in self.rows}
        self.assertEqual(len(locations),6,'Two ends of the same valve must not collapse onto its centre')
        expected=[(502.95,109.4),(511.8,104.2),(528.3,76.0),(316.35,94.9),(325.2,89.7),(341.7,61.5)]
        for row,point in zip(self.rows,expected):
            self.assertAlmostEqual(row['location']['x_mm'],point[0],places=2)
            self.assertAlmostEqual(row['location']['y_mm'],point[1],places=2)

    def test_explicit_equipment_boundary_resolves_partial_group_but_preserves_old_identity(self):
        old=self.data
        for name in ['P1502A-N1','P1502B-N1']:old=old.replace(text(-31,name).encode(),b'')
        previous=[row for row in build_objects(parse_idf(old),active_types=['flange']) if row['object_type']=='flange']
        for index in (2,5):
            self.assertTrue(previous[index]['review_notes'])
            previous[index].update(number_source='manual',number=f'MANUAL-{index}',manual_number=f'MANUAL-{index}')
        rows=[row for row in build_objects(self.model,previous=previous,active_types=['flange']) if row['object_type']=='flange']
        for index,name in [(2,'P1502B-N1'),(5,'P1502A-N1')]:
            self.assertEqual(rows[index]['object_id'],previous[index]['object_id'])
            self.assertEqual(rows[index]['number'],f'MANUAL-{index}')
            self.assertEqual(rows[index]['pair_kind'],'EQUIPMENT-JOINT')
            self.assertEqual(rows[index]['equipment_connection'],name)
            self.assertFalse(rows[index]['review_notes'])

    def test_flange_table_excludes_nuts_and_washers_and_reads_class_after_hash(self):
        self.assertEqual([row['cells']['压力'] for row in self.rows],['CL150','CL150','CL300','CL150','CL150','CL300'])
        self.assertEqual([row['cells']['螺栓数量'] for row in self.rows],[8]*6)
        for row in self.rows:
            self.assertNotIn('NUT',row['cells']['螺栓材料描述'])
            self.assertNotIn('WASHER',row['cells']['螺栓材料描述'])
        for value,result in [('ANSI B16.10 #150.RF','CL150'),('ANSI B16.5 #300','CL300'),
                             ('ANSI B16.10',''),('150 LB','CL150'),('PN40 RF','PN40')]:
            self.assertEqual(pressure(value),result)

    def test_stud_assemblies_containing_nuts_are_still_counted_as_bolts(self):
        from types import SimpleNamespace
        descriptions=['全螺纹螺柱 & 2厚型六角螺母, A193B8 Cl.2 / A194 8',
                      'STUD BOLT WITH TWO HEX NUTS', 'HEX NUT', '螺母', 'WASHER']
        model=SimpleNamespace(materials={i:{'description':text} for i,text in enumerate(descriptions)})
        parts=[SimpleNamespace(material=i) for i in range(len(descriptions))]
        self.assertEqual([part.material for part in bolt_members(model,parts)],[0,1])

    def test_direct_gasket_hit_and_manual_location_remain_authoritative(self):
        row=self.rows[0]
        self.sheets[1].hits.append(Hit(row['target_reference'],'GASKET',(100,100)))
        locate_objects(self.model,self.sheets,[row])
        self.assertEqual((row['location']['x_mm'],row['location']['y_mm']),(100,100))
        self.assertEqual(row['location']['method'],'native-component-HIT')
        row.update(location={'page':1,'x_mm':12,'y_mm':34,'method':'manual'},location_status='manual')
        locate_objects(self.model,self.sheets,[row])
        self.assertEqual((row['location']['page'],row['location']['x_mm']),(1,12))

    def test_missing_owning_flange_reference_does_not_use_the_valve_centre(self):
        row=self.rows[0]
        reference='23584/5867'
        for sheet in self.sheets:sheet.hits=[hit for hit in sheet.hits if hit.reference!=reference]
        locate_objects(self.model,self.sheets,[row])
        self.assertIsNone(row['location']);self.assertEqual(row['location_status'],'unresolved')

    def test_multiple_matching_plates_remain_ambiguous(self):
        path=next(path for path in self.sheets[1].plot.paths if (500.1,108.6) in path and (505.0,110.6) in path)
        self.sheets[1].plot.paths.append([(x+.866,y-.5) for x,y in path])
        locate_objects(self.model,self.sheets,[self.rows[0]])
        self.assertIsNone(self.rows[0]['location'])
        self.assertEqual(self.rows[0]['location_status'],'ambiguous')
        self.assertGreater(len(self.rows[0]['location_candidates']),1)

    def test_joint_requires_actual_idf_contact_and_verified_hit_registration(self):
        model=deepcopy(self.model)
        flange=next(part for part in model.components if part.reference=='23584/5867')
        flange.ports=[(x+1,y,z) for x,y,z in flange.ports]
        locate_objects(model,self.sheets,[self.rows[0]])
        self.assertIsNone(self.rows[0]['location'])
        with patch('app.services.components.flange_locating.infer_hit_offset',return_value=((0,0),False)):
            locate_objects(self.model,self.sheets,[self.rows[1]])
        self.assertIsNone(self.rows[1]['location'])

    def test_paired_render_marks_all_six_flanges_without_native_redraw_or_input_mutation(self):
        with TemporaryDirectory() as temporary:
            service=Jobs(Path(temporary),start_worker=False);self.addCleanup(service.close)
            files=[(path.name,path.read_bytes()) for path in FIXTURE.iterdir()]
            job=service.create('paired',files)
            from app.services.components.editing import renumber_objects
            job=renumber_objects(service,job['id'],job['revision'],'flange')
            before={name:hashlib.sha256(value).hexdigest() for name,value in files}
            with patch('app.services.jobs.restore_idf',side_effect=AssertionError('Keep supplied PLT')) as engine:
                service.execute(job['id'],'draw');engine.assert_not_called()
            saved=service.store.get(job['id'])
            self.assertNotEqual(saved['status'],'failed',saved['error'])
            self.assertEqual(saved['result']['component_annotations'],6)
            self.assertEqual(saved['result']['component_unresolved'],0)
            self.assertEqual(before,{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in Path(saved['bundle_dir']).iterdir()})
