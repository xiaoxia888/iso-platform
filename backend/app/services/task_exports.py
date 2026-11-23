"""Assemble versioned batch deliveries while retaining each pipeline's own audit."""
import json
from pathlib import Path
import re
import uuid
import zipfile

import pymupdf

from app.rendering.export import write_weld_table
from app.services.storage import timestamp
from app.services.annotations.catalog import project_objects,combine_summaries
from app.services.annotations.query import write_issue_rows
from app.services.components.tables import export_tables


def result_versions(jobs):
    return {job['id']: [job['revision'], job.get('artifact_dir', ''), job['status']] for job in jobs}


def export_task(root, task, jobs, *, category='tasks'):
    output = Path(root)/category/task['id']/'outputs'/f'r{task["revision"]}-{uuid.uuid4().hex[:8]}'
    output.mkdir(parents=True, exist_ok=False)
    valid = [job for job in jobs if job.get('result') and job.get('artifact_dir') and job['status'] in {'completed','review'}]
    summary = {'task_id': task['id'], 'revision': task['revision'], 'created_at': timestamp(),
               'pipelines': [{'job_id':job['id'],'pipeline':job['name'],'source':job.get('source_path',''),
                              'status':job['status'],'error':job.get('error',''),'result':job.get('result')}
                             for job in jobs]}
    (output/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    write_weld_table(output/'welds.csv', [row for job in jobs for row in job['welds']])
    projections=[project_objects(job) for job in jobs]
    annotation=combine_summaries(summary for _,summary in projections)
    with (output/'annotation-issues.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        write_issue_rows(stream,(row for objects,_ in projections for row in objects if row['code']))
    summary['annotation']=annotation
    (output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    files = ['welds.csv', 'annotation-issues.csv', 'summary.json', 'delivery.zip']
    files.extend(export_tables(output,[row for job in jobs for row in job.get('component_objects',[])]))
    pages, annotated, contents = 0, 0, []
    if valid:
        with pymupdf.open() as combined:
            for job in valid:
                contents.append([1, job['name'], len(combined)+1])
                with pymupdf.open(Path(job['artifact_dir'])/'drawing.pdf') as document:
                    combined.insert_pdf(document)
                annotated += job['result']['annotated']
            pages = len(combined)
            combined.set_toc(contents)
            combined.set_metadata({'title': task.get('title') or '管道出图任务', 'subject': '管道出图汇总'})
            combined.save(output/'drawing.pdf', deflate=True, garbage=4)
        files.insert(0, 'drawing.pdf')
    with zipfile.ZipFile(output/'delivery.zip', 'w', zipfile.ZIP_DEFLATED) as archive:
        for name in files:
            if name != 'delivery.zip':archive.write(output/name, name)
        for index, job in enumerate(valid, 1):
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', job['name'])[:140].strip(' .') or job['id']
            archive.write(Path(job['artifact_dir'])/'delivery.zip', f'pipelines/{index:03}-{name}/delivery.zip')
    return {'artifact_dir':str(output),'artifacts':files,'versions':result_versions(jobs),
            'result':{'pages':pages,'annotated':annotated,'pipelines':len(valid),'total':len(jobs),
                      'component_annotations':sum(j['result'].get('component_annotations',0) for j in valid),
                      'total_annotated':sum(j['result'].get('total_annotated',j['result']['annotated']) for j in valid),
                      'annotation':annotation,
                      'incomplete':annotation['incomplete_pipelines']>0 or len(valid)<len(jobs),
                      'failed':sum(job['status']=='failed' for job in jobs)}}
