from copy import deepcopy
import csv
import io
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from app.domain.weld_table import FIELDS, coordinate_text, table_cells
from app.main import create_app
from app.rendering.export import write_weld_table
from app.services.weld_imports import parse_csv
from tests.fixtures import bundle


class CoordinateDisplayTests(unittest.TestCase):
    def test_two_decimals_with_no_spaces_and_no_negative_zero(self):
        for source, expected in [([5431, 113350, 11386.5], '5431.00,113350.00,11386.50'),
                                 (' 5431.0 , 113350 , 11386.5000 ', '5431.00,113350.00,11386.50'),
                                 ([-.001, 0., -25.1251], '0.00,0.00,-25.13')]:
            self.assertEqual(coordinate_text(source), expected)

    def test_all_three_public_coordinate_columns_are_formatted_without_mutating_stored_geometry(self):
        row = {'pipeline': 'TEST', 'number': '1', 'kind': 'bw', 'classification': 'unknown',
               'xyz_mm': [5431.12345, 113350, 11386.5], 'location': None,
               'details': {'元件1坐标': '5431,113350.0,11386.50', '元件2坐标': '1.23456, 2, 3'}}
        original = deepcopy(row)
        cells = table_cells(row)
        self.assertEqual(cells['元件1坐标'], '5431.00,113350.00,11386.50')
        self.assertEqual(cells['元件2坐标'], '1.23,2.00,3.00')
        self.assertEqual(cells['焊点位置'], '5431.12,113350.00,11386.50')
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)/'welds.csv'
            write_weld_table(target, [row])
            exported = next(csv.DictReader(io.StringIO(target.read_text(encoding='utf-8-sig'))))
            self.assertEqual(exported, {**{key: str(value) for key, value in cells.items()},
                                        '接口类型': '', '相邻管线号': ''})
        self.assertEqual(row, original)

    def test_import_display_is_normalized_but_matching_uses_full_source_precision(self):
        cells = {key:'' for key in FIELDS}
        cells.update(管线号='TEST', 焊点编号='1', 焊接类型='scw', 焊点位置='1.23456,2.34567,3.45678', 元件1坐标='0,0,0')
        stream = io.StringIO(newline=''); writer = csv.DictWriter(stream, FIELDS); writer.writeheader(); writer.writerow(cells)
        imported = parse_csv(stream.getvalue().encode('utf-8'))['rows'][0]
        self.assertEqual(imported['xyz_mm'], [1.23456, 2.34567, 3.45678])
        self.assertEqual(imported['cells']['焊点位置'], '1.23,2.35,3.46')
        self.assertEqual(imported['cells']['元件1坐标'], '0.00,0.00,0.00')

    def test_api_generates_a_table_without_import_and_does_not_accept_project_only_commit(self):
        with tempfile.TemporaryDirectory() as directory, TestClient(create_app(directory, start_worker=False)) as client:
            response = client.post('/api/jobs', data={'mode':'paired'},
                files=[('files',(name,data)) for name,data in bundle()])
            self.assertEqual(response.status_code, 201, response.text)
            job = response.json()
            self.assertIsNone(job['table_import_id'])
            self.assertEqual(job['welds'][0]['cells']['焊点位置'], '0.00,0.00,0.00')
            self.assertFalse(job['welds'][0]['number'])
            job=client.post(f"/api/jobs/{job['id']}/number-welds",json={'revision':job['revision']}).json()
            stream = io.StringIO(newline=''); writer = csv.DictWriter(stream, FIELDS); writer.writeheader(); writer.writerow(job['welds'][0]['cells'])
            preview = client.post('/api/projects/default/weld-table/preview', files={'file':('existing.csv',stream.getvalue().encode())}).json()
            rejected = client.post('/api/projects/default/weld-table/import', json={'import_id':preview['id']})
            self.assertEqual(rejected.status_code, 400)
            self.assertIn('任务', rejected.json()['detail'])
