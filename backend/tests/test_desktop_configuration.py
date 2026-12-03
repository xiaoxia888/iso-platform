from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from app.domain.materials import MaterialInput
from app.services.desktop_configuration import export_configuration, seed_configuration
from app.services.jobs import Jobs
from app.services.pdms_templates import template_content, upload_template
from app.services.profiles import DrawingProfileInput
from app.services.projects import ProjectInput
from app.services.storage import Store


class DesktopConfigurationTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.seed = self.root / 'configuration.sqlite'
        self.source = Jobs(self.root / 'source', start_worker=False)
        self.addCleanup(self.source.close)
        self.store = self.source.store

        self.material = self.source.materials.save(MaterialInput(name='Packaged steel', group='SS'))
        self.source.materials.merge_native(
            [{'name': '/STEEL', 'ref': '=100/1', 'catalogue': 'PDMSPIPE', 'xtext': 'Packaged steel'}],
            {'project': 'source-project', 'mdb': '/SOURCE', 'seconds': 12},
        )
        self.native = self.store.entities('native-material')[0]
        self.source.materials.bind([self.native['id']], self.material['id'])
        self.source.materials.save_dimension(25, '1', 35.5, revision=1)
        self.contents = b'OPTIONS DEFAULT\nSIZE A2\n'
        self.template = upload_template(self.store, 'plant.met', self.contents)
        self.profile = self.source.profiles.save(DrawingProfileInput(
            name='Packaged drawing profile', pdms_template_id=self.template['id'],
        ))
        deleted = self.source.profiles.save(DrawingProfileInput(name='Deleted profile'))
        self.source.profiles.delete(deleted['id'], deleted['revision'])
        self.source.projects.save(ProjectInput(name='Source project'))
        self.store.put_entity('workspace-operation', 'old-operation', {'status': 'done'})
        with self.store.connection() as database:
            database.execute('INSERT INTO jobs VALUES (?, ?, ?)', ('old-job', '', '{}'))
        (self.store.root / 'settings.json').write_text('{"install":"native-engine"}', encoding='utf-8')

    def export(self):
        return export_configuration(self.store.root / 'jobs.sqlite', self.seed)

    def test_configuration_is_extracted_without_workspace_history_and_seeded(self):
        counts = self.export()
        self.assertEqual(counts['drawing-profile'], 2)
        self.assertEqual(counts['pdms-template'], 1)
        self.assertEqual(counts['native-material'], 1)
        self.assertIn('source', self.store.entities('native-material')[0])
        self.assertEqual(len(self.store.entities('project')), 2)
        with closing(sqlite3.connect(self.seed)) as database:
            tables = database.execute("SELECT name FROM sqlite_schema WHERE type='table'").fetchall()
            self.assertEqual(tables, [('entities',)])
            kinds = {row[0] for row in database.execute('SELECT DISTINCT kind FROM entities')}
            self.assertEqual(kinds, set(counts) | {'meta'})
            metadata = {row[0] for row in database.execute("SELECT id FROM entities WHERE kind='meta'")}
            self.assertNotIn('last-catalogue-sync', metadata)

        # A previous attempt may already have created the empty SQLite schema.
        installed = Store(self.root / '中文工作区')
        result = Jobs(installed.root, start_worker=False, initial_configuration=self.seed)
        self.addCleanup(result.close)
        self.assertEqual([project['id'] for project in result.projects.list()], ['default'])
        self.assertEqual(result.store.list(), [])
        self.assertFalse(result.store.entities('workspace-operation'))
        self.assertFalse(result.store.entity('meta', 'last-catalogue-sync', {}))
        self.assertFalse((installed.root / 'settings.json').exists())
        self.assertEqual(result.profiles.get(self.profile['id'])['pdms_template_id'], self.template['id'])
        self.assertEqual(template_content(result.store.root, result.store.entities('pdms-template')[0]), self.contents)
        installed_template, = (installed.root / 'pdms-templates').glob('*.met')
        self.assertEqual(installed_template.read_bytes(), self.contents)
        self.assertNotIn('data', result.store.entity('pdms-template', self.template['id']))
        self.assertNotIn('source', result.store.entities('native-material')[0])
        self.assertEqual(result.materials.resolver().resolve('', '', '=100/1')['material_id'], self.material['id'])
        self.assertEqual(result.store.entity('dimension', '25')['od_mm'], 35.5)

    def test_upgrade_keeps_local_configuration_and_projects(self):
        self.export()
        prior = Jobs(self.root / 'existing', start_worker=False)
        local = prior.materials.save(MaterialInput(name='Local-only steel', group='CS'))
        project = prior.projects.save(ProjectInput(name='Local project'))
        prior.close()

        updated = Jobs(prior.store.root, start_worker=False, initial_configuration=self.seed)
        self.addCleanup(updated.close)
        self.assertEqual(updated.store.entity('material', local['id']), local)
        self.assertEqual(updated.projects.get(project['id'])['name'], project['name'])
        self.assertFalse(updated.store.entity('material', self.material['id'], {}))
        self.assertEqual(updated.store.entities('pdms-template'), [])

    def test_upgrade_provisions_an_unmodified_workspace(self):
        self.export()
        prior = Jobs(self.root / 'existing', start_worker=False)
        project = prior.store.entity('project', 'default')
        prior.close()

        updated = Jobs(prior.store.root, start_worker=False, initial_configuration=self.seed)
        self.addCleanup(updated.close)
        self.assertEqual(updated.store.entity('project', 'default'), project)
        self.assertEqual(updated.store.entity('material', self.material['id']), self.material)
        self.assertEqual(template_content(updated.store.root, updated.store.entities('pdms-template')[0]), self.contents)

    def test_fresh_workspace_uses_an_enabled_profile_if_default_is_disabled(self):
        default = self.source.profiles.get('default')
        self.source.profiles.save(DrawingProfileInput(
            name=default['name'], enabled=False, revision=default['revision'],
        ), 'default')
        self.export()

        result = Jobs(self.root / 'installed', start_worker=False, initial_configuration=self.seed)
        self.addCleanup(result.close)
        self.assertFalse(result.profiles.get('default')['enabled'])
        self.assertEqual(result.projects.get('default')['profile_id'], self.profile['id'])

    def test_existing_jobs_alone_prevent_seeding(self):
        self.export()
        installed = Store(self.root / 'old-install')
        with installed.connection() as database:
            database.execute('INSERT INTO jobs VALUES (?, ?, ?)', ('old-job', '', '{}'))

        seed_configuration(installed, self.seed)

        self.assertFalse(installed.entities('drawing-profile'))
        self.assertFalse(installed.entities('material'))
        self.assertEqual(installed.list(), [{}])
