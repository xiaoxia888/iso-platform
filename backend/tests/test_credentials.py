import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.domain.models import InputError
from app.engines.pdms import copy_redacted_output
from app.services.settings import Settings


class CredentialTests(unittest.TestCase):
    def test_engine_log_is_redacted_before_it_is_written(self):
        source = io.BytesIO(b'iss BATCH SAM SYSTEM/example-secret /SAMPLE\nPlotted\n')
        destination = io.StringIO()
        copy_redacted_output(source, destination, 'example-secret')
        self.assertNotIn('example-secret', destination.getvalue())
        self.assertIn('SYSTEM/[REDACTED]', destination.getvalue())

    def test_unreadable_migrated_credentials_are_not_reported_as_configured(self):
        with tempfile.TemporaryDirectory() as temporary:
            settings = Settings(Path(temporary))
            settings.value['password_encrypted'] = 'eA=='
            with patch.dict('os.environ', {}, clear=True), patch('app.services.settings.protect', side_effect=InputError('凭据需要重新保存')):
                public = settings.public()
            self.assertFalse(public['password_configured'])
            self.assertNotIn('password_encrypted', public)
