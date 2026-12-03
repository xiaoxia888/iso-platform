import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.domain.models import InputError
from app.services.jobs import Jobs
from tests.fixtures import bundle, geometry, idf, text


HEADER = 'ERROR detected in pipe /CWR-12401-350-QHA\n'
WARNING = '(35:1055) WARNING - Instrument name exceeds Balloon size\n'
OUTPUT = 'The following drawings are in plotfile drawing001.plt\n'


class EngineDiagnosticTests(unittest.TestCase):
    def test_pdms_child_uses_its_workspace_as_windows_temp(self):
        from app.engines.batch import batch_environment

        user_temp = r'C:\Users\工程用户\AppData\Local\Temp'
        scratch = Path('C:/ProgramData/PDMSIsoWorkbench-test/scratch')
        with patch.dict(os.environ, {'TEMP': user_temp, 'TMP': user_temp}):
            environment = batch_environment(scratch)
            self.assertEqual(os.environ['TEMP'], user_temp)
            self.assertEqual(os.environ['TMP'], user_temp)
        self.assertEqual(environment['TEMP'], str(scratch))
        self.assertEqual(environment['TMP'], str(scratch))

    def test_known_instrument_warning_and_confirmed_underlay_fallback_are_visible(self):
        from app.engines.diagnostics import native_diagnostics
        log = HEADER + '\n' + WARNING + '\n' + OUTPUT + '\nERROR opening underlay plotfileDNF:Directory not found\nThe underlay option has been switched off\n'
        warnings = native_diagnostics(log)
        self.assertEqual(len(warnings), 2)
        self.assertTrue(any('35:1055' in w for w in warnings))
        self.assertTrue(any('图框' in w for w in warnings))

    def test_unknown_pipe_errors_and_mixed_severe_errors_remain_failures(self):
        from app.engines.diagnostics import native_diagnostics
        for message in ['', 'Unknown fitting problem\n',
                        'ERROR 121 severity 2 location FE\n', 'User defined fitting error :-\n',
                        '(35:1019) doubleback pipe\n', 'Run terminated\n']:
            with self.subTest(message=message), self.assertRaises(InputError):
                native_diagnostics(HEADER + WARNING + message + OUTPUT if message else HEADER + OUTPUT)

    def test_fitting_default_shape_requires_the_native_fallback_confirmation(self):
        from app.engines.diagnostics import native_diagnostics

        warning = '(35:1004) WARNING - Fitting shape not found\n- Record id = 95 Key = "DR"\n'
        self.assertIn('DR', native_diagnostics(HEADER + warning + '- Default shape used\n' + OUTPUT)[0])
        for block in (warning, warning + '- Default shape used\n(98:765) Unknown record.\n'):
            with self.subTest(block=block), self.assertRaisesRegex(InputError, '35:1004'):
                native_diagnostics(HEADER + block + OUTPUT)

    def test_reported_tap_direction_fallback_is_exposed_as_a_warning(self):
        from app.engines.diagnostics import native_diagnostics

        warning = '(35:1061) WARNING - No direction given for undeveloped fitting tap\n'
        fallback = '- Direction assumed from co-ordinate data\n'
        self.assertIn('35:1061', native_diagnostics(HEADER + warning + fallback + OUTPUT)[0])
        for block in (warning, warning + fallback + '(98:765) Unknown problem\n'):
            with self.subTest(block=block), self.assertRaisesRegex(InputError, '35:1061'):
                native_diagnostics(HEADER + block + OUTPUT)

    def test_plain_log_has_no_warnings_and_unconfirmed_underlay_error_still_fails(self):
        from app.engines.diagnostics import native_diagnostics
        self.assertEqual(native_diagnostics('Drawing plotted successfully'), [])
        with self.assertRaises(InputError):
            native_diagnostics('ERROR opening underlay plotfile\n')

    def test_placement_errors_report_the_failed_annotation(self):
        from app.engines.diagnostics import native_diagnostics
        for code, label in [('1057', '支架'), ('1099', '图纸注释')]:
            with self.subTest(code=code), self.assertRaisesRegex(InputError, label+'定位失败'):
                native_diagnostics(HEADER + f'(35:{code}) ERROR - Unable to position item\n' + OUTPUT)

    def test_restore_identifies_a_failed_platform_marker_without_mislabeling_source_comments(self):
        from app.engines import pdms

        point = (1000.24, -2.6, 0)
        support = [geometry(150, point, material=1), text(-39, '1/150')]
        source_comment = [geometry(149, point), text(-73, 'Original drawing comment')]
        comment_error = '(35:1099) ERROR - Unable to position comment using co-ordinates given'
        log = ('Plotted\nERROR detected in pipe /TEST\n'
               '(35:1057) ERROR - Unable to position support using co-ordinates given\n'
               f'{comment_error}\n\n- Comment record co-ords are  1000  -3  0\n' + OUTPUT)

        def run(*args):
            (args[-2]/'engine.log').write_text(log, encoding='utf-8')
            return 0, 0.1

        with (TemporaryDirectory() as temp,
              patch.object(pdms, 'validate_settings', return_value=(Path('C:/PDMS'), Path('C:/PDMS/options.met'))),
              patch.object(pdms, 'run_batch', side_effect=run)):
            for include_source_comment in (False, True):
                extra = support + (source_comment if include_source_comment else [])
                with self.subTest(include_source_comment=include_source_comment), self.assertRaises(InputError) as error:
                    pdms.restore_idf(idf(extra=extra), 'TEST', {}, 'test-credential', Path(temp)/str(include_source_comment))
                message = str(error.exception)
                self.assertIn('支架定位失败（35:1057）', message)
                self.assertIn(comment_error, message)
                label = '图纸注释定位失败' if include_source_comment else '平台定位标记放置失败'
                self.assertIn(f'{label}（35:1099）', message)

    def test_pipe_geometry_errors_expose_the_native_reason(self):
        from app.engines.diagnostics import native_diagnostics
        log = (HEADER + '(35:1019) Fittings overlap which cannot be cut back\n' + OUTPUT
               + 'WARNING - Data fault, doubleback pipe!\n')
        with self.assertRaisesRegex(InputError, '管件重叠.*35:1019.*管段折返'):
            native_diagnostics(log)

    def test_unrecognized_native_errors_keep_the_original_code_and_text(self):
        from app.engines.diagnostics import native_diagnostics

        lines = ['(98:765) Catalogue record is missing from this MDB',
                 '(99:812) ERROR - Native specification could not be resolved']
        for log, diagnostic in [(HEADER + lines[0] + '\n' + OUTPUT, lines[0]),
                                (lines[1] + '\n' + OUTPUT, lines[1])]:
            with self.subTest(diagnostic=diagnostic), self.assertRaises(InputError) as error:
                native_diagnostics(log)
            self.assertIn(diagnostic, str(error.exception))

    def test_restore_includes_error_from_message_file_before_plotting(self):
        from app.engines import pdms

        secret = 'unit-test-credential'
        raw_error = '(98:765) ERROR - Missing native catalogue component /TEST/FIT1'

        def run(*args):
            directory = args[-2]
            (directory/'engine.log').write_text('Starting native process\n', encoding='utf-8')
            (directory/'messages.txt').write_text(raw_error+f' ({secret})\n', encoding='utf-8')
            return 1, 0.1

        with (TemporaryDirectory() as temp,
              patch.object(pdms, 'validate_settings', return_value=(Path('C:/PDMS'), Path('C:/PDMS/options.met'))),
              patch.object(pdms, 'run_batch', side_effect=run)):
            folder = Path(temp)/'restore'
            with self.assertRaises(InputError) as error:
                pdms.restore_idf(idf(), 'TEST', {}, secret, folder)
            self.assertIn(raw_error, str(error.exception))
            self.assertNotIn(secret, str(error.exception))
            self.assertNotIn(secret, (folder/'engine.log').read_text(encoding='utf-8'))

    def test_native_warnings_are_exposed_after_rebuild(self):
        with TemporaryDirectory() as temp:
            jobs = Jobs(Path(temp), start_worker=False)
            self.addCleanup(jobs.close)
            public = jobs.create('paired', bundle())
            job = jobs.store.get(public['id'])
            job['engine_audit'] = {'warnings': ['仪表气泡警告35:1055']}
            jobs.rebuild(job)
            self.assertIn('仪表气泡警告35:1055', job['warnings'])

    def test_unrecognized_error_summary_remains_fatal(self):
        from app.engines.diagnostics import native_diagnostics
        with self.assertRaises(InputError):
            native_diagnostics('ERROR detected while processing data\n' + WARNING + OUTPUT)


if __name__ == '__main__':
    unittest.main()
