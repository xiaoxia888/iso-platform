"""One small, formula-free Excel workbook for material maintenance."""
from collections import OrderedDict

from app.rendering.workbook import table_workbook

COLUMNS=['管线号','材料代码','材料描述','错误原因','候选材质','受影响元件数']


def material_rows(jobs):
    grouped=OrderedDict()
    for job in jobs:
        for issue in job.get('segmentation',{}).get('issues') or []:
            key=(job['id'],issue['code'],issue['description'],issue['reason'],tuple(issue['matches']))
            row=grouped.setdefault(key,[job['name'],issue['code'],issue['description'],issue['reason'],'、'.join(issue['matches']),0])
            row[-1]+=1
    return list(grouped.values())


def workbook_bytes(rows):
    return table_workbook('材质错误清单', COLUMNS, [32, 22, 70, 30, 32, 18], rows)
