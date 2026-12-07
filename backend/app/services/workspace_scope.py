"""One scope contract for tree selection, bulk actions and table exports."""
import json
import math
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal
from app.domain.models import InputError
from app.services.paging import search_value
from app.services.pipelines import whole_pipeline_filter


class Scope(BaseModel):
    model_config = ConfigDict(extra='forbid')
    project_id: str
    kind: Literal['project','site','zone','pipelines'] = 'project'
    node_id: str = ''
    job_ids: list[str] = Field(default_factory=list, max_length=10000)


def selected_ids(service, scope):
    service.projects.get(scope.project_id)
    values = [scope.project_id]
    where = "json_extract(j.payload,'$.project_id')=? AND json_extract(t.payload,'$.deleted_at') IS NULL"
    where += ' AND ' + whole_pipeline_filter('j.payload')
    if scope.kind in {'site','zone'}:
        service.store.directory(scope.node_id)
        node = service.store.entity('drawing-'+scope.kind, scope.node_id)
        if node['project_id'] != scope.project_id:raise InputError('选择的目录不属于当前项目。')
        where += f" AND json_extract(j.payload,'$.{scope.kind}_id')=?"
        values.append(scope.node_id)
    elif scope.kind == 'pipelines':
        if not scope.job_ids or len(set(scope.job_ids)) != len(scope.job_ids):raise InputError('请选择不重复的管线。')
        for key in scope.job_ids:service.store.directory(key)
        where += ' AND j.id IN ('+','.join('?' for _ in scope.job_ids)+')'
        values.extend(scope.job_ids)
    query = """WITH ranked AS (SELECT j.id,j.payload,ROW_NUMBER() OVER (
        PARTITION BY COALESCE(json_extract(j.payload,'$.zone_id'),''),json_extract(j.payload,'$.name') COLLATE NOCASE
        ORDER BY json_extract(j.payload,'$.created_at') DESC,j.id DESC) AS rank
        FROM jobs j LEFT JOIN entities t ON t.kind='drawing-task' AND t.id=json_extract(j.payload,'$.task_id')
        WHERE """+where+") SELECT id FROM ranked WHERE rank=1 ORDER BY json_extract(payload,'$.hierarchy.site_name'),json_extract(payload,'$.hierarchy.zone_name'),json_extract(payload,'$.name') COLLATE NOCASE,id"
    with service.store.connection() as db:ids=[row[0] for row in db.execute(query,values)]
    if scope.kind == 'pipelines' and set(ids) != set(scope.job_ids):
        raise InputError('部分管线已被删除、替换或不属于当前项目，请刷新选择。')
    return ids


def health(job, annotations=None):
    annotations = annotations or {}
    segmentation=job.get('segmentation') or {}
    issues=segmentation.get('issue_count',len(segmentation.get('issues',[])))
    status = job['status']
    if status in {'failed','interrupted'}:
        state, label, reason = 'error', '运行失败', job.get('error','')
    elif issues:
        state, label, reason = 'error', '分段材质异常', f'{issues} 个直管元件的材质需要维护'
    elif annotations.get('errors',0):
        state, label, reason = 'error', '标注异常', f"{annotations['errors']} 个对象需要处理"
        if (job.get('paired_input') or {}).get('geometry_alignment',{}).get('suspect'):
            reason+='；HIT 与原生图元存在布局偏差，部分对象尚未定位'
    elif annotations.get('warnings',0):
        state, label, reason = 'review', '待复核', f"{annotations['warnings']} 个对象需要复核"
    elif status in {'queued','parsing','rendering','restoring','classifying','segmenting','numbering'}:
        state, label, reason = 'pending', '处理中', ''
    elif (job.get('weld_numbering') or {}).get('pending',0):
        state,label,reason='pending','待编号',f"{job['weld_numbering']['pending']} 个焊口尚未编号"
    elif annotations.get('pending',0) or not job.get('result'):
        state, label, reason = 'pending', '待出图', ''
    else:
        state, label, reason = 'ok', '正常', ''
    if (sections := job.get('idf_section_count') or 0) > 1:
        reason = '；'.join(filter(None, (reason, f'已识别 {sections} 个连通段')))
    return {'state':state,'label':label,'reason':reason,'issues':annotations.get('issue_objects',0),
            'material_issues':issues,'status':status,'updated_at':job.get('updated_at','')}


def scope_page(service, scope, search='', state='', page=1, limit=20):
    ids = selected_ids(service,scope)
    if not ids:return {'items':[],'job_ids':[],'total':0,'filtered':0,'page':1,'pages':1,'limit':limit,'summary':dict.fromkeys(['total','ok','review','error','pending'],0)}
    placeholders=','.join('?' for _ in ids)
    # Project only the fields needed by the overview; thousands of welds stay in SQLite.
    fields=('id','name','task_id','source_path','status','revision','zone_id','site_id','hierarchy','error','updated_at','segmentation','result','summary','paired_input','weld_numbering','idf_section_count')
    def field_value(key):
        if key=='weld_numbering':return "json_object('pending',json_extract(j.payload,'$.weld_numbering.pending'),'enabled',json_extract(j.payload,'$.weld_numbering.enabled'))"
        if key=='segmentation':
            return "json_object('status',json_extract(j.payload,'$.segmentation.status'),'material_version',json_extract(j.payload,'$.segmentation.material_version'),'issue_count',COALESCE(json_array_length(j.payload,'$.segmentation.issues'),0))"
        if key=='result':return "CASE WHEN json_type(j.payload,'$.result') NOT IN ('null') THEN 1 ELSE NULL END"
        return "json_extract(j.payload,'$."+key+"')"
    projection="json_object("+','.join("'"+key+"',"+field_value(key) for key in fields)+')'
    state_sql="""CASE
      WHEN json_extract(j.payload,'$.status') IN ('failed','interrupted') OR COALESCE(json_array_length(j.payload,'$.segmentation.issues'),0)>0 OR COALESCE(json_extract(a.payload,'$.errors'),0)>0 THEN 'error'
      WHEN COALESCE(json_extract(a.payload,'$.warnings'),0)>0 THEN 'review'
      WHEN json_extract(j.payload,'$.status') IN ('queued','parsing','rendering','restoring','classifying','segmenting','numbering') OR COALESCE(json_extract(a.payload,'$.pending'),0)>0 OR json_type(j.payload,'$.result') IS NULL OR json_type(j.payload,'$.result')='null' THEN 'pending'
      ELSE 'ok' END"""
    base='SELECT '+projection+' AS payload,a.payload AS annotations,'+state_sql+' AS state FROM jobs j LEFT JOIN annotation_summaries a ON a.job_id=j.id WHERE j.id IN ('+placeholders+')'
    condition='1=1';parameters=list(ids)
    if search.strip():
        condition+=" AND (COALESCE(json_extract(payload,'$.name'),'')||' '||COALESCE(json_extract(payload,'$.error'),'')||CASE WHEN json_extract(payload,'$.segmentation.issue_count')>0 THEN ' 材质 分段' ELSE '' END) LIKE ? ESCAPE '\\'"
        parameters.append(search_value(search))
    if state:condition+=' AND state=?';parameters.append(state)
    summary=dict.fromkeys(['total','ok','review','error','pending'],0)
    with service.store.connection() as db:
        for group in db.execute('SELECT state,COUNT(*) AS count FROM ('+base+') GROUP BY state',ids):
            summary[group['state']]=group['count'];summary['total']+=group['count']
        count=db.execute('SELECT COUNT(*) FROM ('+base+') WHERE '+condition,parameters).fetchone()[0]
        pages=max(1,math.ceil(count/limit));page=min(page,pages)
        rows=db.execute('SELECT payload,annotations FROM ('+base+') WHERE '+condition+" ORDER BY json_extract(payload,'$.name') COLLATE NOCASE,json_extract(payload,'$.id') LIMIT ? OFFSET ?",[*parameters,limit,(page-1)*limit]).fetchall()
    items=[]
    for entry in rows:
        row=json.loads(entry['payload']);annotations=json.loads(entry['annotations'] or '{}')
        row['health']=health(row,annotations)
        row['segmentation']={k:v for k,v in (row.get('segmentation') or {}).items() if k not in {'cuts','issues'}}
        row.pop('result',None)
        items.append(row)
    return {'items':items,'job_ids':ids,'total':len(ids),'filtered':count,'page':page,'pages':pages,'limit':limit,'summary':summary}


def project_health(service, project_id, since=''):
    service.projects.get(project_id)
    current_ids=selected_ids(service,Scope(project_id=project_id))
    current_condition='j.id IN ('+','.join('?' for _ in current_ids)+')' if current_ids else '0=1'
    with service.store.connection() as db:
        rows=db.execute("SELECT j.id,j.updated,json_object('status',json_extract(j.payload,'$.status'),'error',json_extract(j.payload,'$.error'),'weld_numbering',json_extract(j.payload,'$.weld_numbering'),'segmentation',json_object('issue_count',COALESCE(json_array_length(j.payload,'$.segmentation.issues'),0)),'result',CASE WHEN json_type(j.payload,'$.result') NOT IN ('null') THEN 1 ELSE NULL END) AS payload,a.payload AS annotations FROM jobs j LEFT JOIN annotation_summaries a ON a.job_id=j.id WHERE json_extract(j.payload,'$.project_id')=? AND j.updated>?",(project_id,since)).fetchall()
        nodes=db.execute("SELECT json_extract(j.payload,'$.site_id') AS site_id,json_extract(j.payload,'$.zone_id') AS zone_id,COUNT(*) AS total,SUM(CASE WHEN j.id IN (SELECT job_id FROM annotation_summaries WHERE COALESCE(json_extract(payload,'$.issue_objects'),0)>0) OR json_extract(j.payload,'$.status') IN ('failed','interrupted') OR json_extract(j.payload,'$.segmentation.status')='failed' THEN 1 ELSE 0 END) AS issues FROM jobs j WHERE "+current_condition+" GROUP BY site_id,zone_id",current_ids).fetchall()
        report=db.execute("SELECT payload FROM entities WHERE kind='task-import' AND json_extract(payload,'$.project_id')=? ORDER BY updated DESC LIMIT 1",(project_id,)).fetchone()
    sites,zones={},{}
    for node in nodes:
        for key,mapping in [(node['site_id'],sites),(node['zone_id'],zones)]:
            if key:
                value=mapping.setdefault(key,{'total':0,'issues':0});value['total']+=node['total'];value['issues']+=node['issues']
    import_report=json.loads(report[0]) if report else None
    return {'pipelines':{r['id']:dict(health(json.loads(r['payload']),json.loads(r['annotations'] or '{}')),updated_at=r['updated']) for r in rows},
            'sites':sites,'zones':zones,'since':max([since,*[r['updated'] for r in rows]]),
            'import_report':{key:import_report[key] for key in ['id','total','imported','failed','ignored']} if import_report else None}
