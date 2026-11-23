import struct
import unittest

from app.domain.models import InputError
from app.parsers.idf import parse_idf
from app.parsers.hit import parse_hit
from app.parsers.plt import parse_plt
from tests.fixtures import geometry, idf, plt, text


class ParserTests(unittest.TestCase):
    def test_adjacent_fixed_width_fields_and_exporter_continuations(self):
        model = parse_idf(idf(adjacent=True))
        self.assertEqual(len(model.options), 140)
        self.assertEqual(model.options[3:5], [245, 10000000])
        self.assertEqual(model.exporter, 'AVEVA PDMS Isodraft Mk12.0.SP6.25')

    def test_locator_reference_preserves_separator_on_continuation(self):
        model = parse_idf(idf([geometry(149, a=(50, 60, 70)), text(-73, "##=12345/67890 'ELBOW 1 of /TEST'")]))
        self.assertEqual(model.locators, {'12345/67890': (50, 60, 70)})

    def test_e3d_fixed_width_layout_records_are_not_component_geometry(self):
        values = [-700, 10000000, 10000000, 210, 0, 0, 0, 0, 0, 0, 0, 6, 0]
        layout = f'{3:5d} '+''.join(f'{value:8d}' for value in values)
        source = idf().replace(b'   -6 TEST', (layout+'\n   -6 TEST').encode('ascii'))
        model = parse_idf(source)
        record = next(record for record in model.records if record.code == 3)
        self.assertEqual(record.text, layout[6:])
        self.assertIsNone(record.start)
        self.assertEqual(model.name, 'TEST')
        self.assertEqual(len(model.components), 2)
        self.assertFalse(model.warnings)

    def test_malformed_layout_and_comma_less_geometry_are_rejected(self):
        for row in ['    3 1 2 3', '    3 '+('       0'*12)+'    word', '  100 '+('       0'*13)]:
            with self.subTest(row=row), self.assertRaises(InputError):
                parse_idf(idf([row]))

    def test_branch_return_belongs_to_tee_after_interleaved_branch_body(self):
        extra = [geometry(45, (4500, 0, 0), (4600, 0, 0), material=1, skey='TEBW'), text(-39, '2/2'),
                 geometry(0), geometry(46, (4600, 0, 0), (4600, 100, 0)),
                 geometry(100, (4600, 100, 0), (4600, 300, 0), material=1), text(-39, '3/3'),
                 geometry(47, (4600, 0, 0), (4700, 0, 0))]
        tee = next(component for component in parse_idf(idf(extra)).components if component.kind == 'tee')
        self.assertEqual(tee.reference, '2/2')
        self.assertEqual(set(tee.ports), {(4500, 0, 0), (4600, 100, 0), (4700, 0, 0)})

    def test_binary_and_missing_end_are_rejected(self):
        with self.assertRaises(InputError):
            parse_idf(b'\x00'*200)
        with self.assertRaises(InputError):
            parse_idf(idf().rsplit(b'  999', 1)[0])

    def test_socket_olet_keeps_host_port_and_boundary_before_branch_return(self):
        extra = [geometry(40, (4500, 0, 0), (4500, 0, 0), bore=200, material=1), text(-39, 'OLET'),
                 geometry(0), geometry(41, (4500, 0, 0), (4500, 100, 0), bore=40, material=2, skey='SKSW'),
                 text(-30, 'EXTERNAL'), geometry(42, (4500, 0, 0), (4500, 0, 0), bore=200),
                 geometry(100, (4500, 0, 0), (5000, 0, 0), material=1)]
        model = parse_idf(idf(extra))
        component = next(component for component in model.components if component.kind == 'olet')
        self.assertEqual(set(component.ports), {(4500, 0, 0), (4500, 100, 0)})
        self.assertEqual((component.skey, component.bore, component.material), ('SKSW', 40, 2))
        self.assertEqual(model.boundaries[0]['xyz_mm'], [4500, 100, 0])
        from app.services.welds import build_welds
        from app.domain.rules import WeldRules
        welds, _ = build_welds(model, WeldRules())
        self.assertEqual(next(w for w in welds if w['xyz_mm'] == [4500, 0, 0])['kind'], 'olet')
        self.assertEqual(next(w for w in welds if w['source'] == 'boundary')['kind'], 'sw')

    def test_terminal_instrument_does_not_create_a_port_at_zero(self):
        model = parse_idf(idf([geometry(90, (5000, 0, 0), (0, 0, 0), skey='IDFL'), text(-39, 'INSTRUMENT')]))
        component = next(component for component in model.components if component.kind == 'instrument')
        self.assertEqual(component.ports, [(5000, 0, 0)])

    def test_unknown_geometry_is_disclosed(self):
        model = parse_idf(idf([geometry(777)]))
        self.assertTrue(any('777' in message for message in model.warnings))

    def test_native_plot_preserves_paper_and_strokes(self):
        plot = parse_plt(plt())
        self.assertEqual((plot.width_mm, plot.height_mm), (594.2, 420.2))
        self.assertEqual(plot.segments, [((10, 30), (70, 30))])

    def test_unknown_plot_command_stops_decoder(self):
        with self.assertRaises(InputError):
            parse_plt(plt()[:16]+struct.pack('>H', 9999)+plt()[16:])

    def test_truncated_plot_and_invalid_hit_rejected(self):
        with self.assertRaises(InputError):
            parse_plt(plt()[:-3])
        with self.assertRaises(InputError):
            parse_hit(b'invalid row')

    def test_hit_accepts_stable_non_database_reference(self):
        self.assertEqual(parse_hit(b"10 20 =source-123 'WELD'\n")[0].reference, 'source-123')
