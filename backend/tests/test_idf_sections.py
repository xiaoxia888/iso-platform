from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import pymupdf

from app.domain.models import InputError
from app.engines.pipe_cuts import embed_pipe_cuts
from app.parsers.idf import parse_idf
from app.services.cut_table import cut_table_rows
from app.services.idf_sections import find_sections, split_transfers
from app.services.jobs import Jobs
from app.services.material_table import table_for_pipeline
from tests.fixtures import geometry, idf, numbered_job, plt, text


def disconnected_idf(*, mark_second=True):
    extra = [geometry(100, (8000, 0, 0), (11600, 0, 0), material=1), text(-39, 'LSTU_2/2')]
    if mark_second:
        extra.extend((geometry(120, (8000, 0, 0), (8000, 0, 0), skey='BW'), text(-39, '2/2')))
    return idf(extra=extra)


class SectionGeometryTests(unittest.TestCase):
    def test_a_tee_and_a_nonbillable_instrument_connect_their_runs(self):
        tail = (
            geometry(45, (4500, 0, 0), (4600, 0, 0), skey='TEBW'),
            geometry(46, (4600, 0, 0), (4600, 100, 0)),
            geometry(100, (4600, 100, 0), (4600, 900, 0), material=1),
            geometry(47, (4600, 0, 0), (4700, 0, 0)),
            geometry(90, (4700, 0, 0), (4800, 0, 0), skey='CVFL').replace('       0 ,', ' 1000000 ,'),
            geometry(93, (4800, 0, 0), (4900, 0, 0)),
            geometry(100, (4900, 0, 0), (6000, 0, 0), material=1),
        )
        self.assertEqual(find_sections(parse_idf(idf(extra=tail))), [])

        source = idf(extra=(*tail, geometry(100, (8000, 0, 0), (11000, 0, 0), material=1)))
        model = parse_idf(source)
        sections = find_sections(model)
        self.assertEqual(len(sections), 2)
        transfers = list(split_transfers(source, model, sections))
        self.assertEqual([len(transfer.part_ids) for transfer in transfers], [6, 1])
        self.assertEqual([parse_idf(transfer.data).materials for transfer in transfers], [model.materials] * 2)


class SectionDrawingTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.jobs = Jobs(self.root/'workspace', start_worker=False)
        self.addCleanup(self.jobs.close)
        self.source = disconnected_idf()
        self.job = numbered_job(self.jobs, 'restore', [('TEST.idf', self.source)])
        self.calls = []

    def engine(self, source, pipeline, settings, password, directory, *, welds, template_id, allow_empty_hits=False):
        model = parse_idf(source)
        self.assertEqual(pipeline, 'TEST')
        self.assertEqual(find_sections(model), [])
        local_ids = {part.id for part in model.components}
        self.assertTrue(all(set(weld['component_ids']) <= local_ids for weld in welds))
        self.assertEqual(allow_empty_hits, not welds)
        self.calls.append(source)
        directory.mkdir(parents=True)
        pages = 2 if len(self.calls) == 1 else 1
        references = {weld['weld_id']: 'WELD_'+weld['weld_id'] for weld in welds}
        for page in range(1, pages+1):
            stem = f'drawing{page:03d}'
            (directory/f'{stem}.plt').write_bytes(plt())
            hits = ''.join(f"20 30 ={reference} 'WELD'\n" for reference in references.values()) if page == 1 else ''
            (directory/f'{stem}.hit').write_text(hits, encoding='ascii')
        _, _, _, audit = embed_pipe_cuts(source, model, welds)
        return [], dict(audit, weld_references=references)

    def run_draw(self, engine):
        with (patch('app.services.jobs.restore_idf', side_effect=engine),
              patch('app.services.job_execution.read_cut_rows', return_value=[]),
              patch.object(self.jobs.settings, 'password', return_value='test'),
              patch.dict('os.environ', {'PDMS_ISO_ENGINE_ROOT': str(self.root/'engine')})):
            self.jobs.execute(self.job['id'], 'draw')
        return self.jobs.store.get(self.job['id'])

    def test_one_pipeline_with_original_weld_numbers_and_one_pdf(self):
        saved = self.run_draw(self.engine)
        self.assertEqual(saved['status'], 'completed', saved['error'])
        self.assertEqual(saved['idf_section_count'], 2)
        self.assertEqual([(page['number'], page['section']) for page in saved['pages']], [(1, 1), (2, 1), (3, 2)])
        self.assertEqual({row['location']['page'] for row in saved['welds']}, {1, 3})
        self.assertEqual({row['weld_id']: row['number'] for row in saved['welds']},
                         {row['weld_id']: row['number'] for row in self.job['welds']})
        self.assertEqual(len(self.jobs.store.list()), 1)
        with zipfile.ZipFile(self.jobs.artifact(saved['id'], 'delivery.zip')) as package:
            self.assertEqual([name for name in package.namelist() if name.endswith('.idf')], ['TEST/TEST.idf'])
            self.assertEqual(package.read('TEST/TEST.idf'), self.source)
            with pymupdf.open(stream=package.read('TEST/TEST.pdf')) as pdf:
                self.assertEqual(len(pdf), 3)
        lengths = [row['cells']['切割长度(mm)'] for row in cut_table_rows(self.jobs, [saved])]
        self.assertEqual(Counter(lengths), Counter({4500: 1, 3600: 1}))
        materials = list(table_for_pipeline(self.jobs.load_model(saved), saved, {}, 'summary'))
        self.assertEqual([row['cells']['数量'] for row in materials], [8.1])

    def test_second_section_failure_keeps_partial_sheets_out_of_the_job(self):
        def fail(data, *args, **options):
            if self.calls:
                raise InputError('原生出图错误')
            return self.engine(data, *args, **options)

        saved = self.run_draw(fail)
        self.assertEqual(saved['status'], 'failed')
        self.assertIn('连通段 2 出图失败', saved['error'])
        self.assertEqual(saved['pages'], [])
        self.assertFalse(saved['bundle_dir'])
        self.assertIsNone(saved['result'])

    def test_an_open_piece_of_pipe_can_have_an_empty_hit_file(self):
        self.job = numbered_job(self.jobs, 'restore', [('TEST.idf', disconnected_idf(mark_second=False))])
        saved = self.run_draw(self.engine)
        self.assertEqual(saved['status'], 'completed', saved['error'])
        self.assertEqual(saved['pages'][-1]['section'], 2)
        self.assertEqual(saved['pages'][-1]['hit_count'], 0)
        self.assertEqual(saved['result']['pages'], 3)
        self.assertEqual(saved['result']['annotated'], 1)
