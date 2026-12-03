import base64
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.domain.models import ConflictError, InputError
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

    def test_migrated_credentials_and_saved_connections_keep_separate_passwords(self):
        with (tempfile.TemporaryDirectory() as temporary,
              patch.dict(os.environ, {}, clear=True),
              patch('app.services.settings.protect', side_effect=lambda value, decrypt=False: value[::-1]),
              patch('app.services.settings.validate_settings', return_value=(Path('C:/PDMS'), Path('C:/basic.met')))):
            root = Path(temporary)
            legacy = dict(install='C:/PDMS', project='SAM', user='SYSTEM', mdb='/SAMPLE',
                          password_encrypted=base64.b64encode(b'old-secret'[::-1]).decode('ascii'))
            (root/'settings.json').write_text(json.dumps(legacy), encoding='utf-8')
            settings = Settings(root)
            original, = settings.public()['connections']
            self.assertEqual(original['id'], settings.public()['default_connection_id'])
            legacy_source = dict(project='ABC', mdb='/PIPING', user='DESIGN')
            self.assertEqual(settings.password(legacy_source), 'old-secret')

            draft = dict(legacy_source, name='现场工程', password='new-secret')
            added = next(row for row in settings.save_connection(draft)['connections'] if row['name'] == draft['name'])
            settings.set_default_connection(added['id'])
            settings = Settings(root)
            self.assertEqual(settings.password(), 'new-secret')
            self.assertEqual(settings.password(dict(original, connection_id=original['id'])), 'old-secret')
            self.assertEqual(settings.password(dict(legacy_source, project='DEF')), 'old-secret')
            for secret in ('old-secret', 'new-secret', 'password_encrypted'):
                self.assertNotIn(secret, json.dumps(settings.public()))

    def test_connection_status_requires_a_verified_password_and_draft_is_saved_explicitly(self):
        with (tempfile.TemporaryDirectory() as temporary,
              patch.dict(os.environ, {}, clear=True),
              patch('app.services.settings.protect', side_effect=lambda value, decrypt=False: value[::-1]),
              patch('app.services.settings.validate_settings', return_value=(Path('C:/PDMS'), Path('C:/basic.met'))),
              patch('app.services.settings.probe_connection') as probe):
            settings = Settings(Path(temporary))
            draft = dict(install='C:/PDMS', name='验证连接', project='SAM', mdb='/SAMPLE', user='SYSTEM', password='test-secret')
            settings.verify_connection(draft)
            self.assertEqual(probe.call_args.args[1], 'test-secret')
            self.assertFalse(settings.path.exists())
            saved, = settings.save_connection(draft)['connections']
            self.assertTrue(saved['verified'])

            probe.side_effect = InputError('当前连接登录失败')
            with self.assertRaises(InputError):
                settings.verify_connection(dict(draft, id=saved['id'], password=''))
            self.assertFalse(settings.public()['connections'][0]['verified'])

            updated, = settings.save_connection(dict(draft, id=saved['id'], password='changed-secret'))['connections']
            self.assertFalse(updated['verified'])
            self.assertEqual(settings.password(), 'changed-secret')

    def test_removing_default_connection_replaces_it_atomically_and_clears_old_password(self):
        with (tempfile.TemporaryDirectory() as temporary,
              patch.dict(os.environ, {}, clear=True),
              patch('app.services.settings.protect', side_effect=lambda value, decrypt=False: value[::-1]),
              patch('app.services.settings.validate_settings', return_value=(Path('C:/PDMS'), Path('C:/basic.met')))):
            root = Path(temporary)
            legacy_cipher = base64.b64encode(b'old-secret'[::-1]).decode('ascii')
            (root/'settings.json').write_text(json.dumps({'install': 'C:/PDMS', 'password_encrypted': legacy_cipher}),
                                             encoding='utf-8')
            settings = Settings(root)
            original = settings.public()['default_connection_id']
            added = settings.save_connection(dict(name='现场工程', project='ABC', mdb='/PIPING', user='DESIGN',
                                                  password='new-secret'))['connections'][-1]['id']
            before = settings.path.read_bytes()
            with self.assertRaises(InputError):
                settings.delete_connection(original, expected_default_id=original)
            with self.assertRaises(ConflictError):
                settings.delete_connection(original, expected_default_id=added, replacement_id=added)
            self.assertEqual(settings.path.read_bytes(), before)

            result = settings.delete_connection(original, expected_default_id=original, replacement_id=added)
            self.assertEqual(result['default_connection_id'], added)
            self.assertNotIn(legacy_cipher, settings.path.read_text(encoding='utf-8'))
            self.assertEqual(settings.password(), 'new-secret')
            self.assertEqual(settings.password(dict(project='OLD', mdb='/OLD', user='SYSTEM')), '')

            empty = settings.delete_connection(added, expected_default_id=added)
            self.assertEqual(empty['connections'], [])
            self.assertIsNone(empty['default_connection_id'])
            with patch.dict(os.environ, {'PDMS_PASSWORD': 'old-environment-password'}):
                restored = Settings(root)
                self.assertFalse(restored.public()['password_configured'])
                self.assertEqual(restored.password(), '')
