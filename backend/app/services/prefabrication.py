"""Apply an audited S/F result to a job only after all rules succeed."""
from collections import Counter,defaultdict
import hashlib
import json

from app.domain.location_state import model_rows
from app.domain.models import InputError
from app.domain.prefabrication import PrefabricationSettings
from app.domain.rules import WeldRules
from app.services.numbering import refresh_number_labels
from app.services.storage import timestamp

VERSION='prefab-260818-v1'


def weld_signature(welds):
    values=[{key:row.get(key) for key in ('weld_id','component_ids','xyz_mm','bore_raw','bore_unit','stock_ends_mm')}
            for row in welds]
    return hashlib.sha256(json.dumps(values,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def public_report(job):
    if not job.get('prefabrication_result'):return None
    rows=job['welds'];report=dict(job['prefabrication_result'])
    report.update(shop=sum(r['classification']=='shop' for r in rows),
                  field=sum(r['classification']=='field' for r in rows),
                  unknown=sum(r['classification']=='unknown' for r in rows),
                  manual=sum(r.get('classification_source') in {'manual','external','imported'} and r['classification']!='unknown' for r in rows),
                  stale=report.get('weld_signature')!=weld_signature(rows))
    report['rules']=dict(Counter(row.get('prefabrication_rule','') for row in rows))
    report['segments']=len({row.get('prefabrication_segment') for row in rows if row.get('prefabrication_segment')})
    return report


def refresh_segments(job):
    """Recompute connected shop pieces after a manual S/F edit, without rerunning rules."""
    if not job.get('prefabrication_result'):return
    from app.prefabrication.runner import label_segments
    import pandas as pd
    welds = model_rows(job['welds'])
    if not welds:
        return
    rows=[]
    for row in welds:
        owners=row.get('prefabrication_owners')
        if not owners:
            for weld in welds:weld['prefabrication_segment']=''
            return
        rows.append({'管线号':row['pipeline'],'焊点类型':'S' if row['classification']=='shop' else 'F',
                     '材料唯一码1':owners[0],'材料唯一码2':owners[1]})
    frame=pd.DataFrame(rows);label_segments(frame)
    for index,row in enumerate(welds):
        value=frame.at[index,'管段编号'];row['prefabrication_segment']=value if isinstance(value,str) else ''


def classify_job(service,job):
    return classify_jobs(service,[job])[0]


def classify_jobs(service,jobs,*,on_invalid=None,progress=None):
    # Heavy numerical dependencies are loaded only when the user invokes S/F.
    from app.prefabrication.adapter import build_input
    from app.prefabrication.runner import run_rules
    from app.prefabrication.registry import RULES

    if not jobs:raise InputError('请选择需要划分的管线。')
    if len({job['project_id'] for job in jobs})!=1:raise InputError('批量预制划分需要使用同一项目，请分别划分不同项目的管线。')
    if len({job['name'] for job in jobs})!=len(jobs):raise InputError('本次选择包含重复管线号，请选择当前管线分别划分。')
    project=service.projects.get(jobs[0]['project_id'],include_deleted=True)
    settings=PrefabricationSettings.model_validate(project['prefabrication'])
    resolver = service.materials.resolver()
    dimensions = service.materials.dimensions()
    rows=[];locked={};slices=[]
    for index,job in enumerate(jobs):
        if progress:
            progress('准备焊口数据',job['name'],done=index,total=len(jobs),step=1,steps=3)
        try:
            service.ensure_current_analysis(job)
            if job.get('table_errors'):raise InputError('导入焊口表尚未通过校验，请先修正后划分。')
            model=service.load_model(job)
            current,preserved=build_input(job,model,resolver,dimensions)
            if not current and job['welds']:
                raise InputError('当前焊口尚未与模型连接点关联，无法自动划分 S/F。')
        except InputError as error:
            if on_invalid is None:raise
            on_invalid(job,error);continue
        start=len(rows);rows.extend(current)
        locked.update({start+i:value for i,value in preserved.items()})
        slices.append((job,start,len(current),len(preserved)))
    if not slices:return []
    pipeline=slices[0][0]['name'] if len(slices)==1 else ''
    rule_progress=None
    if progress:
        def rule_progress(done,total):
            progress('计算 S/F 规则',pipeline,done=done,total=total,step=2,steps=3)
    result=run_rules(rows,settings,locked=locked,progress=rule_progress)
    if len(result.frame)!=len(rows) or not set(result.frame['焊点类型'])<={'S','F'}:
        raise InputError('预制算法返回的焊口数量或 S/F 类型无效，未写入分类。')
    traces=defaultdict(list)
    for trace in result.trace:traces[trace['index']].append(trace)
    for job,start,count,manual in slices:
        apply_result(job,result,settings,project,start,count,manual,locked,traces,len(RULES))
    return [item[0] for item in slices]


def apply_result(job,result,settings,project,start,count,manual,locked,traces,rule_count):
    for local,row in enumerate(model_rows(job['welds'])):
        index=start+local
        record=result.frame.iloc[index]
        if index not in locked:
            row['classification']='shop' if record['焊点类型']=='S' else 'field'
            row['classification_source']='algorithm'
        segment=record.get('管段编号')
        row.update(prefabrication_rule=str(record['规则']),
                   prefabrication_segment=segment if isinstance(segment,str) else '',
                   prefabrication_owners=[str(record['材料唯一码1']),str(record['材料唯一码2'])],
                   prefabrication_trace=traces[index])
    refresh_number_labels(job['welds'],WeldRules.model_validate(job['rules']))
    classes = Counter(row['classification'] for row in job['welds'])
    report={'version':VERSION,'created_at':timestamp(),'settings':settings.model_dump(),
            'project_revision':project['revision'],'rule_count':rule_count,
            'shop':classes['shop'],'field':classes['field'],'unknown':classes['unknown'],'manual':manual,
            'segments':len({(r['pipeline'],r['prefabrication_segment']) for r in job['welds'] if r.get('prefabrication_segment')}),
            'rules':dict(Counter(str(r) for r in result.frame.iloc[start:start+count]['规则'])),
            'weld_signature':weld_signature(job['welds']),
            'warnings':['未提供设备口坐标与设备位号关联，设备连接专用规则 S-F010、S-F031 未参与本次判断。']}
    job.update(prefabrication=settings.model_dump(),prefabrication_result=report,
               classification_version=VERSION,revision=job['revision']+1,
               artifacts=[],artifact_dir='',result=None,error='',status='ready' if job['pages'] else 'needs_engine')
    job['summary']['unclassified']=classes['unknown']
    return job
