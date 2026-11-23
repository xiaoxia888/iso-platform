"""Scoped SQL pagination and streaming CSV for the current anomaly projection."""
import csv
import io
import json
import math
from app.domain.weld_table import coordinate_text
from app.services.paging import search_value
from .catalog import PROVIDERS,CODES,combine_summaries

CSV_FIELDS=['管线号','对象类型','对象编号','定位状态','标注状态','异常类型','级别','异常原因','三维坐标','任务ID','对象ID']
LOCATION_LABELS={'located':'已定位','manual':'人工定位','inferred':'推算待复核','ambiguous':'有歧义','unresolved':'未定位','pending':'待准备底图','pending_refresh':'待更新定位','not_applicable':'不适用'}
LABEL_LABELS={'pending_number':'待编号','pending':'待生成','annotated':'已标注','not_annotated':'未标注','failed':'标注失败','unverified':'待核对'}
ISSUE_SOURCE="""CASE WHEN json_array_length(a.payload,'$.issues')>0 THEN json_extract(a.payload,'$.issues')
    ELSE json_array(json_object('code',a.code,'severity',a.severity,'reason',json_extract(a.payload,'$.reason'))) END"""


def matched_object(row,code='',severity='',**_):
    if not code and not severity:return row
    for issue in row.get('issues') or [row]:
        if (not code or issue['code']==code) and (not severity or issue['severity']==severity):
            return dict(row,code=issue['code'],severity=issue['severity'],reason=issue['reason'])
    return row


def issue_cells(row):
    cells=[row['pipeline'],row['object_label'],row['number'],LOCATION_LABELS.get(row['location_status'],row['location_status']),LABEL_LABELS.get(row['label_status'],row['label_status']),
           CODES.get(row['code'],row['code']),{'error':'需处理','warning':'需复核'}.get(row['severity'],row['severity']),row['reason'],coordinate_text(row.get('xyz_mm')),row['task_id'],row['object_id']]
    return ["'"+str(c) if str(c).startswith(('=','+','-','@')) else c for c in cells]


def write_issue_rows(stream,rows):
    writer=csv.writer(stream);writer.writerow(CSV_FIELDS)
    for row in rows:writer.writerow(issue_cells(row))


class AnnotationQueries:
    def __init__(self,store):self.store=store

    def filters(self,task_id='',job_id='',search='',object_type='',code='',severity='',**_):
        terms=['a.code<>\'\''];values=[]
        for name,value in [('task_id',task_id),('job_id',job_id),('object_type',object_type)]:
            if value:terms.append(f'a.{name}=?');values.append(value)
        issue_filters=[]
        for name,value in [('code',code),('severity',severity)]:
            if value:issue_filters.append(f"json_extract(x.value,'$.{name}')=?");values.append(value)
        if issue_filters:terms.append('EXISTS (SELECT 1 FROM json_each('+ISSUE_SOURCE+') x WHERE '+' AND '.join(issue_filters)+')')
        if search.strip():
            terms.append("(a.pipeline LIKE ? ESCAPE '\\' OR a.number LIKE ? ESCAPE '\\' OR json_extract(a.payload,'$.reason') LIKE ? ESCAPE '\\')")
            values.extend([search_value(search)]*3)
        return ' AND '.join(terms),values

    def page(self,*,page=1,limit=10,**filters):
        condition,values=self.filters(**filters)
        with self.store.connection() as db:
            source='annotation_objects a JOIN jobs j ON j.id=a.job_id WHERE '+condition
            total=db.execute('SELECT COUNT(*) FROM '+source,values).fetchone()[0]
            pages=max(1,math.ceil(total/limit));page=min(max(1,page),pages)
            rows=db.execute('SELECT a.payload FROM '+source+' ORDER BY a.pipeline,a.object_type,a.number,a.id LIMIT ? OFFSET ?',
                            [*values,limit,(page-1)*limit]).fetchall()
        return {'items':[matched_object(json.loads(row['payload']),**filters) for row in rows],'total':total,'filtered':total,
                'page':page,'limit':limit,'pages':pages,
                'object_types':[{'value':key,'label':value[0]} for key,value in PROVIDERS.items()],
                'codes':[{'value':key,'label':value} for key,value in CODES.items()]}

    def summaries(self,job_ids):
        if not job_ids:return {}
        result={}
        with self.store.connection() as db:
            for start in range(0,len(job_ids),500):
                keys=job_ids[start:start+500]
                rows=db.execute('SELECT job_id,payload FROM annotation_summaries WHERE job_id IN ('+','.join('?' for _ in keys)+')',keys)
                result.update((r['job_id'],json.loads(r['payload'])) for r in rows)
        return result

    def summary(self,job_ids):return combine_summaries(self.summaries(job_ids).values())

    def pipelines(self,task_id,*,search='',issues_only=False,page=1,limit=10):
        condition="json_extract(j.payload,'$.task_id')=?";values=[task_id]
        if issues_only:condition+=" AND COALESCE(json_extract(a.payload,'$.issue_objects'),0)>0"
        if search.strip():
            condition+=" AND (json_extract(j.payload,'$.name') LIKE ? ESCAPE '\\' OR json_extract(j.payload,'$.source_path') LIKE ? ESCAPE '\\')"
            values.extend([search_value(search)]*2)
        source='jobs j LEFT JOIN annotation_summaries a ON j.id=a.job_id WHERE '+condition
        with self.store.connection() as db:
            total=db.execute('SELECT COUNT(*) FROM '+source,values).fetchone()[0]
            pages=max(1,math.ceil(total/limit));page=min(max(1,page),pages)
            rows=db.execute("SELECT json_remove(j.payload,'$.welds','$.events','$.engine_audit','$.materials','$.imported_rows','$.component_objects') AS payload,a.payload AS annotation FROM "+source+
                            " ORDER BY json_extract(j.payload,'$.name'),j.id LIMIT ? OFFSET ?",[*values,limit,(page-1)*limit]).fetchall()
        items=[]
        for value in rows:
            job=json.loads(value['payload'])
            items.append(dict({key:job.get(key) for key in ('id','name','source_path','status','revision','summary','error','updated_at')},
                              annotation_summary=json.loads(value['annotation'] or '{}')))
        return {'items':items,'total':total,'filtered':total,'page':page,'limit':limit,'pages':pages}

    def csv(self,**filters):
        condition,values=self.filters(**filters)
        stream=io.StringIO(newline='');writer=csv.writer(stream)
        yield '\ufeff'
        writer.writerow(CSV_FIELDS)
        yield stream.getvalue();stream.seek(0);stream.truncate()
        with self.store.connection(serial_stream=True) as db:
            rows=db.execute('''SELECT a.payload FROM annotation_objects a JOIN jobs j ON j.id=a.job_id WHERE '''+condition+
                            ' ORDER BY a.pipeline,a.object_type,a.number,a.id',values)
            for value in rows:
                row=matched_object(json.loads(value['payload']),**filters)
                writer.writerow(issue_cells(row))
                yield stream.getvalue();stream.seek(0);stream.truncate()
