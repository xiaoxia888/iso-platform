from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.domain.models import InputError
from app.services.jobs import Jobs
from tests.fixtures import bundle


HEADER = 'ERROR detected in pipe /CWR-12401-350-QHA\n'
WARNING = '(35:1055) WARNING - Instrument name exceeds Balloon size\n'
OUTPUT = 'The following drawings are in plotfile drawing001.plt\n'


class EngineDiagnosticTests(unittest.TestCase):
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
