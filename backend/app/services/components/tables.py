"""Business columns for component tables and spreadsheet exchange."""
import csv
from app.domain.weld_table import coordinate_text

COLUMNS={
 'valve':['单元号','管线号','页码','阀门号','材料代码','材料描述','规格','UCI'],
 'flange':['单元号','管线号','页码','法兰编号','材料代码','材料描述','规格','压力','密封面形式',
           '螺栓材料描述','螺栓规格','螺栓数量','垫片材料描述','垫片规格','垫片数量','UCI'],
 'support':['单元号','管线号','页码','支架编号','支架坐标','材料代码','材料描述','支架图集号','支架设计编号','支架规格','UCI']}
NUMBER_COLUMNS={'valve':'阀门号','flange':'法兰编号','support':'支架编号'}


def refresh_cells(row):
    row['cells']['页码']=row['location']['page'] if row.get('location') else ''
    row['cells'][NUMBER_COLUMNS[row['object_type']]]=row['number']
    if row['object_type']=='support':row['cells']['支架坐标']=coordinate_text(row['xyz_mm'])
    return row


def table_values(row, columns, *, round_trip=False):
    cells = refresh_cells(row)['cells']
    if round_trip:
        cells = dict(cells, 匹配标识=row['object_id'], 元件坐标=coordinate_text(row['xyz_mm']))
    values = [cells.get(column, '') for column in columns]
    return ["'" + str(value) if str(value).startswith(('=', '+', '-', '@')) else value for value in values]


def write_table(stream, object_type, rows, *, round_trip=False):
    columns = COLUMNS[object_type] + (['匹配标识', '元件坐标'] if round_trip else [])
    writer = csv.writer(stream)
    writer.writerow(columns)
    writer.writerows(table_values(row, columns, round_trip=round_trip) for row in rows)


def export_tables(output,rows):
    files=[]
    for kind in COLUMNS:
        selected=[r for r in rows if r['object_type']==kind and r.get('enabled') and r['number']]
        if not selected:continue
        name=kind+'s.csv';files.append(name)
        with (output/name).open('w',encoding='utf-8-sig',newline='') as stream:
            write_table(stream,kind,selected)
    return files
