from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from app.engines.pdms import prepare_transfer
from app.parsers.idf import parse_idf
from tests.fixtures import geometry, idf, text


class NativeOutputTests(TestCase):
    def test_material_codes_set_the_needed_width_on_both_native_drawing_routes(self):
        for template, preserve_native, code, width in (
                ('standard-a2', False, '012345678901234567', 18),
                ('standard-a3', False, 'P-CS', 8),
                ('source', True, '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZABCDE', 41),
                ('source', True, '012345678901234567', 25)):
            with self.subTest(template=template, width=width), TemporaryDirectory() as temporary:
                lines = idf().splitlines()
                lines[1] = lines[1][:-8] + b'      25'
                source = b'\n'.join(lines).replace(text(-20, 'P-CS').encode(), text(-20, code).encode()) + b'\n'
                directory = Path(temporary)
                audit = {}
                transfer = prepare_transfer(source, Path('C:/PDMS'), directory, audit, template_id=template,
                                            preserve_native=preserve_native)
                plotted = parse_idf(transfer.read_bytes())
                self.assertEqual(plotted.options[27], width)
                self.assertEqual(audit['material_code_column_width'], width)
                self.assertEqual(plotted.materials[1]['code'], code)
                self.assertEqual(parse_idf(source).options[27], 25)

    def test_material_codes_are_reflowed_into_native_continuations(self):
        code = 'FS25S80C150A105AB165ZS8'
        for split, preserve_native in ((19, False), (5, True)):
            with self.subTest(split=split), TemporaryDirectory() as temporary:
                records = f'  -20 {code[:split]}\n   -1 {code[split:]}'.encode()
                source = idf().replace(text(-20, 'P-CS').encode(), records)
                model = parse_idf(source)
                audit = {}
                payload = prepare_transfer(source, Path('C:/PDMS'), Path(temporary), audit,
                                           preserve_native=preserve_native).read_bytes()
                self.assertIn(text(-20, code).replace('\n', '\r\n').encode(), payload)
                self.assertEqual(parse_idf(payload).materials, model.materials)
                self.assertEqual(audit['material_code_column_width'], len(code))
                self.assertTrue(audit['material_code_records_reflowed'])

    def test_replay_can_keep_the_original_material_column_width_and_records(self):
        records = b'  -20 012345678901234\n   -1 567'
        source = idf().replace(text(-20, 'P-CS').encode(), records)
        with TemporaryDirectory() as temporary:
            audit = {}
            payload = prepare_transfer(source, Path('C:/PDMS'), Path(temporary), audit,
                                       fit_material_code_column=False).read_bytes()
            self.assertEqual(parse_idf(payload).options[27], parse_idf(source).options[27])
            self.assertIn(records.replace(b'\n', b'\r\n'), payload)
            self.assertNotIn('material_code_column_width', audit)

    def test_weld_probe_leaves_native_connection_notes_with_the_weld(self):
        from app.domain.rules import WeldRules
        from app.services.welds import build_welds

        source = idf([geometry(120, (4500, 0, 0), (4500, 0, 0), skey='WW'),
                      text(-37, 'Insert Depth: 0mm'), text(-37, 'Insert Connection'), text(-36, '')])
        welds, _ = build_welds(parse_idf(source), WeldRules())
        weld = next(row for row in welds if row['xyz_mm'][0] == 4500)
        with TemporaryDirectory() as temporary:
            audit = {}
            transfer = prepare_transfer(source, Path('C:/PDMS'), Path(temporary), audit, [weld],
                                        preserve_native=True, locator_probe=True)
            records = parse_idf(transfer.read_bytes()).records
        reference = audit['weld_references'][weld['weld_id']]
        anchor = next(index for index, record in enumerate(records) if record.code == -73 and reference in record.text)
        self.assertEqual([row.code for row in records[anchor-5:anchor+1]], [120, -37, -37, -36, 149, -73])

    def test_native_text_records_keep_their_physical_continuations(self):
        from app.domain.rules import WeldRules
        from app.services.welds import build_welds

        description = ['  -21 R ANSI B16.9', '   -1 BW SCH40 ASTM']
        source = idf(description)
        welds, _ = build_welds(parse_idf(source), WeldRules())
        for preserve_native in (False, True):
            with self.subTest(preserve_native=preserve_native), TemporaryDirectory() as temporary:
                payload = prepare_transfer(source, Path('C:/PDMS'), Path(temporary), {}, welds,
                                           preserve_native=preserve_native).read_bytes()
                self.assertIn('\r\n'.join(description).encode('ascii'), payload)
                if preserve_native:
                    self.assertEqual(next(row.text for row in parse_idf(payload).records if row.code == -119), '/original/font')
                    self.assertNotIn(b'COMPONENT_', payload)

    def test_flow_arrow_stays_outside_the_leading_support_block(self):
        pipe = geometry(100, b=(4500, 0, 0), material=1)
        for point, reordered in (((50, 0, 0), True), ((50, 20, 0), False)):
            with self.subTest(flow_point=point):
                records = [geometry(150), text(-37, 'Attachment'), text(-39, '1/2'),
                           geometry(149, a=point, skey='FLOW'), pipe]
                source = idf().replace(pipe.encode(), '\n'.join(records).encode())
                before = parse_idf(source)
                with TemporaryDirectory() as temporary:
                    audit = {}
                    after = parse_idf(prepare_transfer(source, Path('C:/PDMS'), Path(temporary), audit).read_bytes())
                self.assertEqual([(row.kind, row.reference, row.ports) for row in before.components],
                                 [(row.kind, row.reference, row.ports) for row in after.components])
                support = after.components[0]
                flow = next(row for row in after.records if row.skey == 'FLOW')
                self.assertEqual(flow.line < support.line, reordered)
                reference = audit['component_references'][before.components[0].id]
                self.assertEqual(after.locators[reference], support.ports[0])

    def test_bent_instrument_comment_lies_on_a_native_segment(self):
        from app.domain.rules import WeldRules
        from app.services.welds import build_welds
        source = idf([geometry(90, (4500, 0, 0), (4600, 0, 0), skey='RAFL'),
                      text(-39, '1/3'), geometry(93, (4600, 0, 0), (4600, 100, 0), skey='RAFL')])
        before = parse_idf(source)
        welds, _ = build_welds(before, WeldRules())
        with TemporaryDirectory() as temporary:
            after = parse_idf(prepare_transfer(source, Path('C:/PDMS'), Path(temporary), {}, welds).read_bytes())
        self.assertEqual(after.locators['1/3'], (4550, 0, 0))
        self.assertEqual(after.components[-1].segments, before.components[-1].segments)

    def test_check_export_without_plot_or_hit_flags_still_requests_paired_output(self):
        source = idf()
        options = parse_idf(source).options
        options[70], options[73] = 0, 0
        lines = source.splitlines()
        lines[:10] = [''.join(f'{value:8d}' for value in options[i:i+14]).encode() for i in range(0,140,14)]
        source = b'\r\n'.join(lines)+b'\r\n'
        before = parse_idf(source)
        with TemporaryDirectory() as temporary:
            audit = {}
            path = prepare_transfer(source,Path('C:/PDMS'),Path(temporary),audit)
            after = parse_idf(path.read_bytes())
        self.assertEqual((after.options[70],after.options[73]),(17,1))
        self.assertEqual(after.options,audit['effective_options'])
        self.assertEqual([(i,v) for i,v in enumerate(before.options) if i not in (70,73)],[(i,v) for i,v in enumerate(after.options) if i not in (70,73)])
        self.assertEqual([(c.kind,c.ports) for c in before.components],[(c.kind,c.ports) for c in after.components])
        self.assertEqual((parse_idf(source).options[70],parse_idf(source).options[73]),(0,0))

    def test_plain_native_anchor_adaptation_does_not_translate_native_ampersand_text(self):
        from app.domain.rules import WeldRules
        from app.services.welds import build_welds
        source=idf([text(-21,'BOLTS & NUTS')])
        model=parse_idf(source);welds,_=build_welds(model,WeldRules())
        with TemporaryDirectory() as temporary:
            audit={}
            after=parse_idf(prepare_transfer(source,Path('C:/PDMS'),Path(temporary),audit,welds).read_bytes())
        self.assertEqual(audit['localized_labels'],{})
        self.assertFalse(audit['localized_protocol'])
        self.assertTrue(any(record.code==-21 and record.text=='BOLTS & NUTS' for record in after.records))

    def test_plain_check_transfer_without_locators_gets_native_weld_anchors(self):
        from app.services.welds import build_welds
        from app.domain.rules import WeldRules
        source=idf();model=parse_idf(source)
        self.assertFalse(model.locators)
        welds,_=build_welds(model,WeldRules())
        self.assertTrue(welds)
        with TemporaryDirectory() as temporary:
            audit={}
            after=parse_idf(prepare_transfer(source,Path('C:/PDMS'),Path(temporary),audit,welds).read_bytes())
        self.assertEqual(audit['adapter'],'pdms-ascii-anchors-to-pdms121')
        self.assertTrue(audit['weld_references'])
        self.assertTrue(set(audit['weld_references'].values()).issubset(after.locators))
        self.assertEqual([(c.kind,c.ports) for c in model.components],[(c.kind,c.ports) for c in after.components])
