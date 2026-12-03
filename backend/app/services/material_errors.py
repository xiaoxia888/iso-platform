"""Group material issues for the workbench and its CSV export."""
from collections import OrderedDict

COLUMNS=['管线号','材料代码','材料描述','错误原因','候选材质','受影响元件数']


def material_rows(jobs):
    grouped=OrderedDict()
    for job in jobs:
        for issue in job.get('segmentation',{}).get('issues') or []:
            key=(job['id'],issue['code'],issue['description'],issue['reason'],tuple(issue['matches']))
            row=grouped.setdefault(key,[job['name'],issue['code'],issue['description'],issue['reason'],'、'.join(issue['matches']),0])
            row[-1]+=1
    return list(grouped.values())


def material_csv_rows(jobs):
    for row in material_rows(jobs):
        # Keep formula-like IDF text literal when the CSV opens in a spreadsheet.
        yield [
            "'" + value if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')) else value
            for value in row
        ]
