from pathlib import Path
from copy import deepcopy
from tempfile import TemporaryDirectory
import unittest

from app.domain.models import InputError
from app.domain.rules import WeldRules
from app.engines.idf_format import normalize_working_geometry
from app.engines.pdms import prepare_transfer
from app.engines.pipe_cuts import embed_pipe_cuts
from app.parsers.idf import parse_idf
from app.parsers.text import decode_text
from app.services.fabrication_idf import prepare_spool_source
from app.services.welds import build_welds
from tests.fixtures import geometry, idf, text

ROOT = Path(__file__).parent / 'data/project_variants'
CES = ROOT / 'ces/25-CWS-56304-106.idf'
JINDAN = ROOT / 'jindan/CWR-12401-350-QHA.idf'


class IdfCompatibilityTests(unittest.TestCase):
    def test_reordered_wall_branches_keep_ports_and_remove_the_straight_run_retrace(self):
        def branch(x, ref):
            root = (x, 0, 0)
            return [geometry(40, root, root, skey='NONE'),
                    geometry(41, root, (x, 0, 100), skey='SKSW'),
                    geometry(42, root, root, skey='NONE'), text(-39, ref)]

        first = geometry(100, (0, 0, 0), (4000, 0, 0), material=1, skey='NONE')
        other = [*branch(4000, '1/40'),
                 geometry(100, (4000, 0, 0), (3000, 0, 0), material=1, skey='NONE'),
                 *branch(3000, '1/30'),
                 geometry(100, (3000, 0, 0), (6000, 0, 0), material=1, skey='NONE'),
                 geometry(125, (6000, 0, 0), (6020, 0, 0), skey='CABW')]
        source = idf(other, length=4000).replace(geometry(100, b=(4000, 0, 0), material=1).encode(), first.encode())
        source = source.replace((geometry(120)+'\n'+text(-39, '1/1')+'\n').encode(), b'')
        fixed, audit = normalize_working_geometry(source)
        self.assertEqual(audit['ordered_wall_branch_runs'], 1)
        before, after = parse_idf(source), parse_idf(fixed)
        self.assertEqual({part.reference: part.ports for part in before.components if part.code == 40},
                         {part.reference: part.ports for part in after.components if part.code == 40})
        self.assertEqual([(part.ports[0][0], part.ports[1][0]) for part in after.components if part.code == 100],
                         [(0., 3000.), (3000., 4000.), (4000., 6000.)])

        owners = [part.id for part in before.components if part.code == 100]
        cut = {'weld_id': 'stock-cut', 'number': '7S', 'kind': 'bw', 'source': 'split',
               'xyz_mm': [3500., 0., 0.], 'component_ids': owners, 'stock_component_ids': owners}
        _, spool, origins = prepare_spool_source(source, [cut])
        self.assertEqual([(part.ports[0][0], part.ports[1][0]) for part in spool.components if part.code == 100],
                         [(0., 3000.), (3000., 3500.), (3500., 4000.), (4000., 6000.)])
        self.assertTrue(all(origins[part.id] in owners for part in spool.components if part.code == 100))

    def test_material_extension_fields_do_not_shift_skey_or_flags(self):
        model = parse_idf(CES.read_bytes())
        elbows = [c for c in model.components if c.kind == 'elbow']
        self.assertEqual([c.skey for c in elbows], ['ELSW'] * 5)
        self.assertEqual([c.skey for c in model.components if c.kind == 'valve'], ['VTSW'] * 2)
        valve = next(r for r in model.records if r.code == 130)
        self.assertEqual(valve.flags, '2000000')
        self.assertIn(',_AS ,', valve.text)
        rows, _ = build_welds(model, WeldRules(cs_length_m=1000, ss_length_m=1000))
        self.assertEqual(sorted(r['kind'] for r in rows), ['bw'] * 2 + ['sw'] * 19)

    def test_symbol_definitions_are_preserved_without_reading_them_as_coordinates(self):
        model = parse_idf(JINDAN.read_bytes())
        self.assertEqual(model.name, 'CWR-12401-350-QHA')
        self.assertEqual(sum(r.code == 501 for r in model.records), 4)
        self.assertEqual(sum(r.code == 502 for r in model.records), 12)
        symbol = next(r for r in model.records if r.code == 501)
        self.assertTrue(symbol.text.startswith('JFFL,NC**,NONE,'))
        self.assertIsNone(symbol.start)
        self.assertTrue(any(c.kind == 'pipe' and c.bore == 350 for c in model.components))
        with TemporaryDirectory() as temp:
            path = prepare_transfer(JINDAN.read_bytes(), Path(temp), Path(temp))
            output = parse_idf(path.read_bytes())
        self.assertEqual([(r.code, r.text.replace(',none,', ',NONE,')) for r in model.records if r.code in {501, 502}],
                         [(r.code, r.text) for r in output.records if r.code in {501, 502}])

    def test_structural_suffix_preserves_unknown_and_empty_skeys(self):
        for key in ['Q7ZZ', '']:
            line = geometry(130, (4500, 0, 0), (4600, 0, 0), skey=key)
            line = line.replace(',      ,       0 ,', ',CUSTOM,_AS,OTHER, 2000000 ,')
            model = parse_idf(idf([line]))
            row = next(r for r in model.records if r.code == 130)
            self.assertEqual((row.skey, row.flags), (key, '2000000'))
            self.assertIn('CUSTOM,_AS,OTHER', row.text)

    def test_ten_column_switches_accept_adjacent_full_integer_fields(self):
        lines = idf().decode().splitlines()
        values = [0] * 140
        values[0:2] = [1234567890, -123456789]
        values[40:42] = [100, 3]
        lines[:10] = [''.join(f'{v:10d}' for v in values[i:i+14]) for i in range(0, 140, 14)]
        self.assertEqual(parse_idf('\n'.join(lines).encode()).options, values)

    def test_native_geometry_widths_accept_adjacent_full_integer_fields(self):
        for widths in [(10,10,10,12,10,10,8,10), (12,12,12,12,12,12,11,11)]:
            values = [int('1' * widths[0]), int('2' * widths[1]), 0, 0, 0, 0, 25, 0]
            line = '  120 ' + ''.join(f'{value:{width}d}' for value, width in zip(values, widths)) + ',    ,0,BW,0 1'
            model = parse_idf(idf([line]))
            record = next(r for r in model.records if r.code == 120 and r.start[0] != 0)
            self.assertEqual(record.start[:2], tuple(v / 100 for v in values[:2]))

    def test_pdms_layout_record_four_is_preserved_for_native_drawing(self):
        values = (3, 0, 0, 210, 4, 100, 20, 1, 0, 0, 0, 0, 0)
        native_row = ('    4 ' + ''.join(f'{value:8d}' for value in values)).encode('ascii')
        original = idf()
        components = parse_idf(original).components
        for width in (8, 10):
            with self.subTest(width=width), TemporaryDirectory() as temp:
                lines = original.splitlines()
                row = ('    4 ' + ''.join(f'{value:{width}d}' for value in values)).encode('ascii')
                lines.insert(10, row)
                source = b'\r\n'.join(lines) + b'\r\n'
                model = parse_idf(source)
                record, = [record for record in model.records if record.code == 4]
                self.assertEqual(record.text, row[6:].decode('ascii'))
                self.assertIsNone(record.start)
                self.assertFalse(model.warnings)
                self.assertEqual([(part.kind, part.ports, part.material) for part in model.components],
                                 [(part.kind, part.ports, part.material) for part in components])
                prepared = prepare_transfer(source, Path(temp), Path(temp)).read_bytes()
                self.assertIn(native_row, prepared.splitlines())

    def test_incomplete_pdms_layout_record_four_is_rejected(self):
        with self.assertRaisesRegex(InputError, '版面记录 4 无效'):
            parse_idf(idf(['    4        3       0']))

    def test_saved_report_paths_are_redirected_to_the_engine_directory(self):
        destinations = {-104: 'matc', -108: 'matl', -112: 'supp'}
        source_paths = {code: f'/D:/旧项目/ISO/{name}' for code, name in destinations.items()}
        header = [text(code, path) for code, path in source_paths.items()]
        source = idf().replace(b'   -6 TEST', '\n'.join([*header, text(-6, 'TEST')]).encode('utf-8'))
        for preserve_native in (False, True):
            with self.subTest(preserve_native=preserve_native), TemporaryDirectory() as temp:
                directory = Path(temp)
                audit = {}
                transfer = prepare_transfer(source, directory, directory, audit, preserve_native=preserve_native)
                original = {row.code: row.text for row in parse_idf(source).records}
                working = {row.code: row.text for row in parse_idf(transfer.read_bytes()).records}
                for code, filename in destinations.items():
                    self.assertEqual(original[code], source_paths[code])
                    self.assertEqual(working[code], '/' + (directory/filename).as_posix())
                self.assertFalse(audit.get('localized_labels'))
                if preserve_native:
                    self.assertEqual(working[-103], original[-103])

    def test_malformed_symbol_records_and_short_component_tails_fail_explicitly(self):
        for line in ['  501 JFFL,NC**,NONE,1 2', '  502 1 2 word',
                     '  130 0 0 0 0 0 0 25 1,0,VTSW,0 1']:
            with self.subTest(line=line), self.assertRaises(InputError):
                parse_idf(idf([line]))

    def test_physical_cuts_preserve_extension_fields(self):
        source = idf().replace(b',      ,       0 ,    ,', b',      ,_CS,       0 ,    ,')
        model = parse_idf(source)
        rows, _ = build_welds(model, WeldRules(cs_length_m=2))
        rewritten, output, _, audit = embed_pipe_cuts(source, model, rows)
        self.assertEqual(len(audit['embedded_cuts']), 2)
        self.assertEqual(sum(c.kind == 'weld' for c in output.components), 3)
        pipes = [r for r in output.records if r.code == 100]
        self.assertEqual(len(pipes), 3)
        self.assertTrue(all(',_CS,' in r.text and r.skey == '' and r.flags == '0' for r in pipes))
        self.assertIn(b',_CS,', rewritten)

    def test_valid_component_only_transfer_does_not_require_a_straight_pipe(self):
        source = idf([geometry(130, (0, 0, 0), (100, 0, 0), skey='VTSW')])
        lines = [line for line in source.decode().splitlines() if line[:5].strip() not in {'100', '120'}]
        model = parse_idf('\n'.join(lines).encode())
        self.assertEqual([c.kind for c in model.components], ['valve'])

    def test_metadata_only_transfer_is_still_rejected(self):
        lines = [line for line in idf().decode().splitlines() if line[:5].strip() not in {'100', '120'}]
        with self.assertRaises(InputError):
            parse_idf('\n'.join(lines).encode())

    def test_native_chinese_sources_use_the_existing_safe_text_adapter(self):
        for path in [CES, JINDAN]:
            source = path.read_bytes()
            before = parse_idf(source)
            with self.subTest(path=path.name), TemporaryDirectory() as temp:
                audit = {}
                working = parse_idf(prepare_transfer(source, Path(temp), Path(temp), audit).read_bytes())
                self.assertEqual(working.options[78], 1)
                self.assertTrue(audit['localized_labels'])
                self.assertEqual(audit['source_exporter'], before.exporter)
                self.assertTrue(all(r.text.isascii() for r in working.records if r.code < 0))
                self.assertEqual(next(r.text for r in working.records if r.code == -119), '/Arial Unicode MS')
                self.assertEqual([(c.code, c.ports, c.skey) for c in before.components],
                                 [(c.code, c.ports, c.skey) for c in working.components])
                self.assertEqual(path.read_bytes(), source)

    def test_legacy_seven_bit_chinese_is_decoded_for_material_resolution(self):
        model = parse_idf(JINDAN.read_bytes())
        description = model.materials[1]['description']
        self.assertIn('非金属平垫片', description)
        self.assertIn('PTFE Garlock3500', description)
        self.assertNotIn('&~', description)
        raw = next(r.text for r in model.records if r.code == -21)
        self.assertIn('&~7G=p', raw)

    def test_wide_native_geometry_is_normalized_for_the_engine_without_truncation(self):
        source = JINDAN.read_bytes()
        original = parse_idf(source)
        with TemporaryDirectory() as temp:
            output = prepare_transfer(source, Path(temp), Path(temp)).read_bytes()
        lines = decode_text(output).splitlines()
        self.assertEqual([len(line) for line in lines[:10]], [112] * 10)
        model = parse_idf(output)
        for record in model.records:
            if record.start is not None:
                self.assertEqual(len(record.text.split(',')[0]), 80)
        self.assertEqual([(c.code, c.ports, c.bore) for c in original.components],
                         [(c.code, c.ports, c.bore) for c in model.components])

    def test_none_spindle_keyword_is_canonicalized_only_in_engine_transfer(self):
        source = JINDAN.read_bytes()
        model = parse_idf(source)
        self.assertTrue(any(',none,' in r.text for r in model.records if r.code == 501))
        with TemporaryDirectory() as temp:
            prepared = parse_idf(prepare_transfer(source, Path(temp), Path(temp)).read_bytes())
        self.assertFalse(any(',none,' in r.text for r in prepared.records if r.code == 501))
        self.assertEqual(source, JINDAN.read_bytes())

    def test_invalid_legacy_font_and_engine_overflow_are_not_silently_replaced(self):
        from app.parsers.text import decode_pdms_text
        from app.engines.idf_format import format_geometry_values
        self.assertEqual(decode_pdms_text('PIPE  SS 304  OS&Y'), 'PIPE  SS 304  OS&Y')
        with self.assertRaises(InputError):
            decode_pdms_text('&~A &')
        with self.assertRaises(InputError):
            format_geometry_values(100, [12345678901, 0, 0, 0, 0, 0, 25, 1], ', ,0,NONE,0 1')

    def test_fixed_width_origin_uses_structural_integers(self):
        source = idf()
        widths = (10,10,10,12,10,10,8,10)
        values = [1234567890,1234567890,0,0,0,0,0,0]
        origin = '  300 ' + ''.join(f'{value:{width}d}' for value, width in zip(values, widths)) + ', ,0,    ,0 0'
        lines = [origin if line[:5].strip() == '300' else line for line in source.decode().splitlines()]
        model = parse_idf('\n'.join(lines).encode())
        self.assertEqual(model.origin_mm, (1234567890000,1234567890000,0))
        self.assertEqual(len(next(c for c in model.components if c.kind == 'pipe').ports), 2)

    def test_material_attributes_offer_native_word_wrap_without_splitting_chinese_words(self):
        from app.engines.e3d import prepare_ascii_transfer
        source = JINDAN.read_bytes()
        _, audit = prepare_ascii_transfer(source, parse_idf(source))
        labels = audit['localized_labels']
        self.assertIn('全螺纹螺柱/II型六角螺母;', labels.values())
        self.assertIn('管子;', labels.values())
        self.assertTrue(all(len(token) <= 40 for token in labels))
        self.assertIn('非金属平垫片;RF;PN16;', parse_idf(source).materials[1]['description'])

    def test_corrected_skey_retains_old_manual_number_classification_and_location(self):
        model = parse_idf(CES.read_bytes())
        previous_model = deepcopy(model)
        for component in previous_model.components:
            if component.kind not in {'weld', 'support'}:
                component.skey = '0'
        rules = WeldRules(cs_length_m=1000, ss_length_m=1000)
        previous, _ = build_welds(previous_model, rules)
        old = next(r for r in previous if r['xyz_mm'] == [6600, 11756, 5605.58])
        old.update(number='KEEP-OLD', manual_number='KEEP-OLD', number_source='manual',
                   classification='field', classification_source='manual', location_status='manual',
                   location={'page': 1, 'x_mm': 358, 'y_mm': 194.1, 'method': 'manual'})
        rows, _ = build_welds(model, rules, previous)
        saved = next(r for r in rows if r['xyz_mm'] == old['xyz_mm'])
        self.assertEqual((saved['kind'], saved['weld_id'], saved['number'], saved['classification'], saved['location']),
                         ('sw', old['weld_id'], 'KEEP-OLD', 'field', old['location']))


if __name__ == '__main__':
    unittest.main()
