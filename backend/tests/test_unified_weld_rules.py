from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.domain.models import Component, Pipeline
from app.domain.rules import StockLengthsByDn, WeldRules
from app.parsers.idf import parse_idf
from app.services.end_welds import build_end_plans, pipeline_context
from app.services.jobs import Jobs, public_job
from app.services.numbering import renumber_welds
from app.services.profiles import DrawingProfileInput
from app.services.stock_clearance import stock_clearance_cuts
from app.services.welds import build_welds
from tests.fixtures import geometry, idf, plt, segment
from tests.test_explicit_weld_numbering import end_model
from tests.test_numbering_order import branch_source


def endpoint(name, mode, kind='elbow', other='', *, explicit=False, offset=0):
    job, model, rows = end_model(name, kind, explicit, other)
    job['rules'] = {'end_weld_mode': mode}
    if offset:
        for part in model.components:
            part.ports = [(x + offset, y, z) for x, y, z in part.ports]
        for point in model.boundaries:
            point['xyz_mm'][0] += offset
    return job, model, rows


def part(key, kind, ends, skey, flags=''):
    return Component(key, 0, kind, 1, key, skey, 1, [(x, 0, 0) for x in ends], 50, idf_flags=flags)


def pipeline(parts):
    return Pipeline('TEST', 'AVEVA PDMS', [0] * 140, (0, 0, 0), 'mm', parts, {1: {'code': 'CS'}}, {}, [])


class UnifiedWeldRulesTests(unittest.TestCase):
    def test_legacy_rule_payloads_migrate_without_losing_effective_parameters(self):
        ordinary = WeldRules.model_validate({'support_clearance_mm': 65, 'min_remainder_m': .35})
        self.assertEqual((ordinary.short_remainder_mode, ordinary.support_clearance_mm, ordinary.min_remainder_m), ('merge', 65, .35))
        self.assertIsNone(ordinary.branch_clearance_mm)
        saved = {'cs_length_m': 10, 'support_clearance_mm': 65, 'numbering_order': 'default', 'shop_suffix': 'P',
                 'min_remainder_m': .35, 'ep3d': {'numbering_order': 'branch-first', 'number_width': 3,
                                                'classification_position': 'before', 'branch_clearance_mm': 0,
                                                'support_clearance_mm': 275, 'end_weld_mode': 'idf-auto'}}
        rules = WeldRules.model_validate(saved)
        self.assertEqual((rules.support_clearance_mm, rules.branch_clearance_mm, rules.joint_clearance_mm), (275, 0, 150))
        self.assertEqual((rules.cs_length_m, rules.min_remainder_m, rules.shop_suffix), (10, .35, 'P'))
        self.assertEqual((rules.short_remainder_mode, rules.numbering_order, rules.end_weld_mode), ('cut', 'branch-first', 'idf-auto'))
        self.assertEqual((rules.number_width, rules.classification_position), (3, 'before'))
        self.assertNotIn('ep3d', rules.model_dump())
        self.assertEqual(WeldRules.model_validate(rules.model_dump()), rules)

    def test_threaded_weld_scope_uses_the_current_profile_and_preserves_confirmed_rows(self):
        source = idf([
            geometry(126, (4500, 0, 0), (4600, 0, 0), material=1, skey='NRSC'),
            geometry(100, (4600, 0, 0), (4700, 0, 0), material=1),
            geometry(120, (4700, 0, 0), skey='SC'),
        ])
        with TemporaryDirectory() as temporary:
            jobs = Jobs(Path(temporary), start_worker=False)
            self.addCleanup(jobs.close)

            def change_scope(mode):
                profile = jobs.profiles.get('default')
                fields = {name: profile[name] for name in DrawingProfileInput.model_fields}
                fields['rules']['threaded_weld_mode'] = mode
                jobs.profiles.save(DrawingProfileInput(**fields), 'default')

            self.assertEqual(jobs.profiles.get('default')['rules']['threaded_weld_mode'], 'explicit')
            self.assertEqual(WeldRules().threaded_weld_mode, 'ports')
            change_scope('ports')
            created = jobs.create('restore', [('TEST.idf', source)])
            self.assertTrue(all(not row['number'] for row in created['welds']))
            job, = jobs.number_welds_batch([created['id']])
            threaded = {row['xyz_mm'][0]: row for row in job['welds'] if row['kind'] == 'scw'}
            self.assertEqual(set(threaded), {4500, 4600, 4700})
            jobs.edit_weld(job['id'], threaded[4500]['weld_id'], {'number': 'MAN-1'}, job['revision'])

            change_scope('explicit')
            strict, = jobs.number_welds_batch([job['id']])
            self.assertEqual(strict['weld_numbering']['rules']['threaded_weld_mode'], 'explicit')
            kept = {row['xyz_mm'][0]: row for row in strict['welds'] if row['kind'] == 'scw'}
            self.assertEqual(set(kept), {4500, 4700})
            self.assertEqual(kept[4500]['number'], 'MAN-1')
            self.assertEqual(kept[4700]['source'], 'explicit')
            self.assertEqual((jobs.store.directory(job['id']) / 'source.idf').read_bytes(), source)

            change_scope('ports')
            restored, = jobs.number_welds_batch([job['id']])
            self.assertIn(threaded[4600]['weld_id'], {row['weld_id'] for row in restored['welds']})

    def test_reference_connections_are_excluded_without_losing_real_one_sided_welds(self):
        model = pipeline([
            part('REF', 'instrument', [0], 'IDPL', '1000000'),
            part('FL', 'flange', [0, 20], 'FLSW'),
            part('EL', 'elbow', [30, 50], 'ELBW', '1200000'),
            part('ADJ', 'pipe', [50, 60], 'NONE', '1200000'),
            part('PIPE', 'pipe', [30, 25], 'NONE'),
            part('W', 'weld', [60], 'BW'),
        ])
        rows, _ = build_welds(model, WeldRules(), split_plan=[], boundaries=[])
        self.assertEqual({(row['xyz_mm'][0], row['source']) for row in rows}, {(30, 'connection'), (60, 'explicit')})

    def test_new_thread_scope_accepts_a_paired_hit_from_an_older_weld_table(self):
        source = idf([geometry(126, (4500, 0, 0), (4600, 0, 0), material=1, skey='NRSC')])
        rows, _ = build_welds(parse_idf(source), WeldRules(threaded_weld_mode='ports'), number=False)
        inferred, = [row for row in rows if row['kind'] == 'scw']
        hit = f"20.0 30.0 =WELD_{inferred['weld_id']} 'WELD'\n".encode('ascii')
        with TemporaryDirectory() as temporary:
            jobs = Jobs(Path(temporary), start_worker=False)
            self.addCleanup(jobs.close)
            saved = jobs.create('paired', [('TEST.idf', source), ('TEST_Sht_1.plt', plt()), ('TEST_Sht_1.hit', hit)])
            self.assertEqual(saved['rules']['threaded_weld_mode'], 'explicit')
            self.assertEqual(len(saved['pages']), 1)
            self.assertFalse(any(row['kind'] == 'scw' for row in saved['welds']))

    def test_gaskets_identify_faces_of_back_to_back_weld_necks(self):
        model = pipeline([
            part('G1', 'gasket', [-1, 0], ''), part('L', 'flange', [0, 10], 'FLWN'),
            part('R', 'flange', [10, 20], 'FLWN'), part('G2', 'gasket', [20, 21], ''),
        ])
        rows, _ = build_welds(model, WeldRules(), split_plan=[], boundaries=[])
        self.assertEqual([(row['xyz_mm'], row['kind']) for row in rows], [([10, 0, 0], 'bw')])

    def test_known_socket_port_controls_type_and_keeps_human_number(self):
        model = pipeline([part('W', 'weld', [0], 'SC')])
        before, _ = build_welds(model, WeldRules(), split_plan=[], boundaries=[])
        prior, = before
        self.assertEqual(prior['kind'], 'scw')
        prior.update(number='HAND-9', manual_number='HAND-9', number_source='manual')
        model.components.insert(0, part('E', 'elbow', [0, 10], 'ELSW'))
        rows, _ = build_welds(model, WeldRules(), before, split_plan=[], boundaries=[])
        result, = rows
        self.assertEqual((result['kind'], result['weld_id'], result['number']), ('sw', prior['weld_id'], 'HAND-9'))


class WeldEndTests(unittest.TestCase):
    def test_two_ports_cannot_claim_one_opposing_endpoint(self):
        for mode in ('platform', 'deal-end'):
            with self.subTest(mode=mode):
                a = endpoint('A', mode, other='B')
                b = endpoint('B', mode, kind='pipe')
                source = a[1].components[0]
                second = deepcopy(source)
                second.id += '-second'
                second.line += 1
                second.ports = [(x, y + .6, z) for x, y, z in source.ports]
                second.segments = [((ax, ay + .6, az), (bx, by + .6, bz))
                                   for (ax, ay, az), (bx, by, bz) in source.segments]
                a[1].components.append(second)
                a[1].boundaries.append({'component_id': second.id, 'xyz_mm': list(second.ports[0]), 'other_pipeline': 'B'})

                plans = build_end_plans([a, b])
                self.assertEqual(plans, build_end_plans([b, a]))
                self.assertFalse(any(plan['additions'] or plan['suppressed_ports'] for plan in plans.values()))
                self.assertEqual(len(plans['A']['issues']), 2)
                self.assertTrue(all('同一个端口' in issue['reason'] for issue in plans['A']['issues']))

    def test_named_mismatched_end_uses_local_flange_weld_and_reports_a_note(self):
        for mode in ('platform', 'deal-end', 'idf-auto'):
            with self.subTest(mode=mode):
                local = endpoint('B', mode, 'flange', 'A')
                peer = endpoint('A', mode, other='B' if mode == 'idf-auto' else '')
                flange, reducer = local[1].components[0], peer[1].components[0]
                flange.skey = 'FLSO'
                flange.segments = [tuple(flange.ports)]
                reducer.kind, reducer.skey = 'reducer', 'RNSC'
                reducer.ports = [(0, 0, 0), (-100, 0, 0)]
                reducer.segments = [tuple(reducer.ports)]
                peer[0]['rules']['threaded_weld_mode'] = 'explicit'

                plans = build_end_plans([peer, local])
                self.assertEqual(plans, build_end_plans([local, peer]))
                record, = plans['B']['additions']
                self.assertEqual((record['kind'], record['pair_basis']), ('so', 'local-port-type'))
                self.assertEqual(record['peer']['job_id'], 'A')
                note, = plans['B']['notes']
                self.assertEqual((note['resolution'], note['local_port']['end_type'], note['other_port']['end_type']),
                                 ('retained-local', 'BW', 'SC'))
                self.assertFalse(plans['B']['issues'] or plans['A']['issues'] or plans['A']['additions'])
                row, = build_welds(local[1], WeldRules(), split_plan=[], boundaries=[record], number=False)[0]
                self.assertEqual((row['kind'], row['other_pipeline'], row['review_notes']), ('so', 'A', []))

    def test_mismatched_end_requires_unique_evidence_and_keeps_one_reciprocal_owner(self):
        first = endpoint('A', 'platform', other='B')
        second = endpoint('B', 'platform', other='A')
        second[1].components[0].skey = 'ELSW'
        plans = build_end_plans([first, second])
        row, = plans['A']['additions']
        self.assertEqual(row['kind'], 'bw')
        self.assertFalse(plans['B']['additions'])
        self.assertEqual(len(plans['B']['suppressed_ports']), 1)

        second[1].boundaries.clear()  # The ports face the same way.
        plan = build_end_plans([first, second])['A']
        self.assertFalse(plan['additions'])
        self.assertEqual(len(plan['issues']), 1)

    def test_threaded_end_in_explicit_mode_requires_a_weld_record(self):
        for mode in ('platform', 'idf-auto', 'deal-end'):
            with self.subTest(mode=mode):
                a = endpoint('A', mode, other='B')
                b = endpoint('B', mode, other='A')
                for job, model, _ in (a, b):
                    job['rules']['threaded_weld_mode'] = 'explicit'
                    model.components[0].end_types[1] = 'SC'
                plans = build_end_plans([a, b])
                self.assertFalse(any(plan['additions'] or plan['suppressed_ports'] for plan in plans.values()))

                b[1].components.append(part('B-W', 'weld', [0], 'SC'))
                plans = build_end_plans([a, b])
                self.assertFalse(plans['A']['additions'])
                record, = plans['B']['additions']
                self.assertEqual((record['kind'], record['status']), ('scw', 'confirmed'))
                weld, = build_welds(b[1], WeldRules(threaded_weld_mode='explicit'), split_plan=[],
                                    boundaries=[record], number=False)[0]
                self.assertEqual((weld['source'], weld['connection_role']), ('explicit', 'pipeline-end'))

    def test_reciprocal_same_point_pairs_even_with_different_saved_strategies(self):
        tube = endpoint('A', 'deal-end', 'pipe', 'B')
        fitting = endpoint('B', 'platform', other='A')
        tube[0]['zone_id'], fitting[0]['zone_id'] = 'zone-a', 'zone-b'
        fitting[1].components[0].skey = 'ELSW'
        plans = build_end_plans([tube, fitting])
        joint, = plans['B']['additions']
        self.assertEqual((joint['status'], joint['kind'], joint['peer']['job_id']), ('confirmed', 'sw', 'A'))
        self.assertFalse(plans['A']['issues'])
        self.assertFalse(plans['B']['issues'])
        fitting[1].boundaries.clear()
        plans = build_end_plans([tube, fitting])
        self.assertFalse(plans['B']['additions'])
        issue, = plans['A']['issues']
        self.assertEqual((issue['distance_mm'], issue['local_port']['end_type'], issue['other_port']['end_type']), (0, 'BW', 'SW'))

    def test_one_way_socket_match_uses_nominal_size_and_facing_ports(self):
        receiver = endpoint('A', 'deal-end', other='B')
        swage = endpoint('B', 'deal-end')
        receiver[1].components[0].skey = 'ELSW'
        receiver[1].materials[1]['description'] = 'Socket elbow DN25'
        reducer = swage[1].components[0]
        reducer.kind, reducer.skey = 'reducer', 'ESBW'
        reducer.ports = [(0,0,0), (-100,0,0)]
        reducer.segments = [tuple(reducer.ports)]
        swage[1].materials[1]['description'] = 'Swage nipple, BLE x PSE, DN40 x DN25'
        plan = build_end_plans([receiver, swage])['A']
        self.assertEqual(plan['additions'][0]['status'], 'confirmed')
        self.assertFalse(plan['issues'] or plan['notes'])
        for scenario in ('wrong orientation', 'wrong nominal size'):
            with self.subTest(scenario=scenario):
                reducer.ports = [(0,0,0), (100 if scenario == 'wrong orientation' else -100,0,0)]
                reducer.segments = [tuple(reducer.ports)]
                receiver[1].materials[1]['description'] = 'Socket elbow DN25' if scenario=='wrong orientation' else 'Socket elbow DN20'
                plan = build_end_plans([receiver, swage])['A']
                self.assertFalse(plan['issues'])
                self.assertEqual(plan['additions'][0]['status'], 'fitting-end')
                note, = plan['notes']
                self.assertEqual((note['resolution'], note['local_port']['end_type'], note['other_port']['end_type']),
                                 ('retained-local', 'SW', 'BW'))

    def test_idf_auto_needs_reciprocal_named_ports_under_half_a_millimetre(self):
        a = endpoint('A', 'idf-auto', other='B')
        for other, distance, expected in [('A', .49, 1), ('A', .5, 0), ('', 0, 0)]:
            with self.subTest(other=other, distance=distance):
                b = endpoint('B', 'idf-auto', 'pipe', other, offset=distance)
                plans = build_end_plans([a, b])
                self.assertEqual(sum(len(plan['additions']) for plan in plans.values()), expected)

    def test_deal_end_accepts_a_named_fitting_but_excludes_tube_and_flange(self):
        for kind, expected in [('elbow', 1), ('pipe', 0), ('flange', 0)]:
            with self.subTest(kind=kind):
                entry = endpoint('A', 'deal-end', kind, 'B')
                planned = build_end_plans([entry])['A']['additions']
                self.assertEqual(len(planned), expected)
                if planned:
                    self.assertEqual(planned[0]['status'], 'fitting-end')

    def test_socket_and_plain_end_are_paired_within_each_zone(self):
        first = endpoint('A', 'deal-end', other='B')
        second = endpoint('B', 'deal-end', other='A')
        swage, socket = first[1].components[0], second[1].components[0]
        swage.kind, swage.skey, socket.skey = 'reducer', 'ESBW', 'ELSW'
        first[1].materials[swage.material] = {'description':'Swage nipple, BLE x PSE, DN40 x DN25'}
        second[1].materials[socket.material] = {'description':'Socket elbow DN25'}
        first[0]['zone_id'] = second[0]['zone_id'] = 'production'
        copies = deepcopy([first, second])
        for job, _, _ in copies:
            job.update(id='copy-'+job['id'], zone_id='test')
        entries = [first, second, *copies]

        plans = build_end_plans(entries)
        for prefix in ('', 'copy-'):
            weld, = plans[prefix+'B']['additions']
            self.assertEqual((weld['kind'], weld['status'], weld['peer']['job_id']), ('sw', 'confirmed', prefix+'A'))
            self.assertFalse(plans[prefix+'A']['additions'])
        scoped = build_end_plans(entries, subjects={'A'})
        for key in ('copy-A', 'copy-B'):
            self.assertFalse(scoped[key]['additions'] or scoped[key]['issues'] or scoped[key]['suppressed_ports'])

        contexts = {pipeline_context(job, model.name) for job, model, _ in entries}
        mixed = build_end_plans([first, copies[1]], known_contexts=contexts)
        self.assertEqual([w['status'] for plan in mixed.values() for w in plan['additions']], ['fitting-end', 'fitting-end'])
        self.assertTrue(all(not plan['suppressed_ports'] for plan in mixed.values()))

    def test_deal_end_reuses_a_weld_strictly_within_one_millimetre(self):
        a = endpoint('A', 'deal-end', other='B')
        for distance, expected in [(.99, 1), (1., 2)]:
            with self.subTest(distance=distance):
                b = endpoint('B', 'deal-end', other='A', offset=distance)
                plans = build_end_plans([a, b])
                self.assertEqual(sum(len(plan['additions']) for plan in plans.values()), expected)

    def test_coincident_reciprocal_socket_and_plain_small_end_share_one_weld(self):
        for mode in ('platform', 'deal-end'):
            a = endpoint('A', mode, 'elbow', 'B')
            b = endpoint('B', mode, 'elbow', 'A')
            swage, receiver = a[1].components[0], b[1].components[0]
            swage.kind, swage.skey, receiver.skey = 'reducer', 'ESBW', 'ELSW'
            a[1].materials[swage.material] = {'description':'Swage nipple, BLE x PSE, DN40 x DN25'}
            b[1].materials[receiver.material] = {'description':'Socket elbow DN25'}
            for entries in ([a, b], [b, a]):
                with self.subTest(mode=mode):
                    plans = build_end_plans(entries)
                    self.assertFalse(plans['A']['additions'])
                    weld, = plans['B']['additions']
                    self.assertEqual((weld['kind'], weld['status'], weld['peer']['job_id']), ('sw', 'confirmed', 'A'))
                    self.assertEqual(weld['pair_basis'], 'matching-socket-and-plain-small-end')
            a[2].append({'weld_id':'manual-end','number':'H-7','number_source':'manual',
                         'source':'boundary','kind':'bw','xyz_mm':a[1].boundaries[0]['xyz_mm']})
            manually_owned = build_end_plans([a, b])
            self.assertEqual(len(manually_owned['A']['additions']), 1)
            self.assertFalse(manually_owned['B']['additions'])
            b[1].materials[receiver.material]['description'] = 'Socket elbow DN20'
            self.assertFalse(any(row.get('pair_basis') for plan in build_end_plans([a, b]).values() for row in plan['additions']))


class StockAndNumbersTests(unittest.TestCase):
    def test_remainder_and_support_use_original_100_mm_retreat(self):
        self.assertEqual(stock_clearance_cuts((0, 0, 0), (6100, 0, 0), 6000, 150, []), [5.9])
        self.assertEqual(stock_clearance_cuts((0, 0, 0), (6100, 0, 0), 6000, 150, [], minimum_mm=200), [])
        support = [((5963.09, 0, 0), 250)]
        self.assertEqual(stock_clearance_cuts((0, 0, 0), (6368.95, 0, 0), 6000, 150, support), [5.66309])
        branch = [((6030.15, 0, 0), 165)]
        self.assertEqual(stock_clearance_cuts((0, 0, 0), (8446.01, 0, 0), 6000, 150, branch), [5.8])

    def test_dn_boundary_does_not_depend_on_material_recognition(self):
        rules = WeldRules(short_remainder_mode='cut', joint_clearance_mm=150,
                          stock_by_dn=StockLengthsByDn(threshold_dn=50, small_length_m=2, large_length_m=4))
        model = pipeline([part('P', 'pipe', [0, 6100], 'NONE')])
        model.materials = {}
        for dn, coordinates in [(50, [2000, 4000, 5900]), (65, [4000])]:
            model.components[0].bore = dn
            rows, _ = build_welds(model, rules, boundaries=[])
            self.assertEqual([round(row['xyz_mm'][0], 2) for row in rows], coordinates)

    def test_branch_order_starts_with_through_or_branch_according_to_profile(self):
        model = parse_idf(branch_source('tee'))
        options = [('main-first', [[4700, 0, 0], [9000, 0, 0], [4600, 100, 0]]),
                   ('branch-first', [[4600, 100, 0], [4600, 2100, 0], [4700, 0, 0]])]
        for mode, prefix in options:
            rows, _ = build_welds(model, WeldRules(numbering_order=mode), boundaries=[])
            self.assertEqual([row['xyz_mm'] for row in rows[2:5]], prefix)

    def test_supplement_uses_neighbor_code_or_advances_the_counter(self):
        def rows():
            return [dict(weld_id=key, kind='bw', source='connection', sequence=0, number=number,
                         classification='unknown', **fields)
                    for key, number, fields in [('A','010',{'raw_number':10}), ('X','',{}),
                                                ('Y','',{}), ('B','011',{'raw_number':11})]]

        for mode, marker, expected in [('configured', 'Z', ['010','010Z1','010Z2','011']),
                                        ('none', 'Z', ['010','012','013','011'])]:
            values = rows()
            rules = WeldRules(weld_type_number_mode=mode, numbering_action='supplement', addition_suffix=marker, number_width=3)
            renumber_welds(values, rules, preserve_manual=True)
            self.assertEqual([row['number'] for row in values], expected)
            renumber_welds(values, rules, preserve_manual=True)
            self.assertEqual([row['number'] for row in values], expected)

    def test_hidden_marks_keep_settings_and_use_only_visible_marks_for_grouping(self):
        rows = [
            dict(weld_id=str(index), kind=kind, source='connection', sequence=0, number='', classification=classification)
            for index, (kind, classification) in enumerate([('bw', 'shop'), ('sw', 'field'), ('sw', 'shop')])
        ]
        rules = WeldRules(prefixes={'bw': 'B', 'sw': 'C'}, number_width=3, classification_position='before')
        renumber_welds(rows, rules)
        self.assertEqual([row['number'] for row in rows], ['SB001', 'FC001', 'SC002'])
        hidden_type = rules.model_copy(update={'type_position': 'hidden'})
        renumber_welds(rows, hidden_type)
        self.assertEqual([row['number'] for row in rows], ['S001', 'F002', 'S003'])
        hidden_sf = rules.model_copy(update={'classification_position': 'hidden'})
        renumber_welds(rows, hidden_sf)
        self.assertEqual([row['number'] for row in rows], ['B001', 'C001', 'C002'])
        self.assertEqual([row['classification'] for row in rows], ['shop', 'field', 'shop'])
        self.assertEqual((hidden_type.prefixes['sw'], hidden_sf.shop_suffix, hidden_sf.field_suffix), ('C', 'S', 'F'))

    def test_unified_rules_drive_import_segmentation_numbering_and_idf_delivery(self):
        with TemporaryDirectory() as temporary:
            jobs = Jobs(Path(temporary), start_worker=False)
            self.addCleanup(jobs.close)
            rules = WeldRules(cs_length_m=6, short_remainder_mode='cut', joint_clearance_mm=150,
                              number_width=3, type_position='after', classification_position='before', prefixes={'bw':'B'})
            source = idf([geometry(125, (6100, 0, 0), (6150, 0, 0), skey='CABW')], length=6100)
            job = jobs.create('restore', [('TEST.idf', source)], rules=rules)
            self.assertTrue(all(not row['number'] for row in job['welds']))
            saved = segment(jobs, job['id'])
            manual, cut, anchor = saved['welds']
            self.assertEqual([round(axis, 2) for axis in cut['xyz_mm']], [5900, 0, 0])
            saved = jobs.edit_weld(job['id'], manual['weld_id'], {'number':'H-9'}, saved['revision'])
            saved = jobs.edit_weld(job['id'], anchor['weld_id'], {'numbering_start':True, 'classification':'field'}, saved['revision'])
            saved, = jobs.number_welds_batch([job['id']])
            self.assertEqual([row['number'] for row in saved['welds']], ['F001B', '002B', 'H-9'])
            self.assertEqual({p.ports[0] for p in parse_idf(jobs.working_idf(job['id'])).components if p.kind=='weld'}, {(0,0,0),(5900,0,0)})

    def test_saved_weld_and_segmentation_snapshots_return_the_same_rule_shape(self):
        with TemporaryDirectory() as temporary:
            jobs = Jobs(Path(temporary), start_worker=False)
            self.addCleanup(jobs.close)
            job = jobs.create('restore', [('TEST.idf', idf())])
            saved = jobs.store.get(job['id'])
            legacy = {'ep3d': {'number_width': 3, 'end_weld_mode': 'deal-end'}}
            saved['rules'] = legacy
            saved['segmentation']['rules'] = legacy
            saved['weld_numbering']['rules'] = legacy
            public = public_job(saved)
            for rules in (public['rules'], public['segmentation']['rules'], public['weld_numbering']['rules']):
                self.assertNotIn('ep3d', rules)
                self.assertEqual((rules['number_width'], rules['end_weld_mode']), (3, 'deal-end'))
