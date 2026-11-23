"""Preview and atomically replace tables within the user's tree selection."""
from collections import defaultdict
from copy import deepcopy
import uuid
from app.domain.models import InputError,ConflictError
from app.domain.rules import WeldRules
from app.engines.pipe_cuts import pipe_cut_rows
from app.services.storage import timestamp
from app.services.workspace_scope import Scope,selected_ids
from app.services.weld_imports import parse_csv,pipeline_key,reconcile
from app.services.welds import build_welds
from app.services.components.build import build_objects
from app.services.components.imports import parse_table,reconcile_components
from app.services.components.state import job_unit
from app.services.jobs import require_idle

KIND='workspace-table-import'


def replace_table(service,job,kind,items,import_id,filename):
    model,_=service.load(job)
    if kind=='welds':
        cuts=job.get('segmentation',{}).get('cuts',pipe_cut_rows(job['welds']))
        generated,_=build_welds(model,WeldRules.model_validate(job['rules']),resolver=service.materials.resolver(),
                                split_plan=cuts,boundaries=job.get('end_weld_plan', []))
        comparison=reconcile(model,generated,items,authoritative=True)
        if comparison['errors']:raise InputError('；'.join(comparison['errors'][:8]))
        old={r['weld_id']:r for r in job['welds']}
        for row in comparison['rows']:
            prior=old.get(row['weld_id'],{})
            if prior.get('location_status')=='manual':row.update(location=deepcopy(prior['location']),location_status='manual')
        job.update(imported_rows=deepcopy(items),weld_table_authoritative=True,table_import_id=import_id,welds=comparison['rows'])
    else:
        candidates=build_objects(model,job.get('component_numbering',{}),job.get('component_objects',[]),active_types=[kind],unit_no=job_unit(job))
        current=dict(job,component_objects=candidates)
        imported=reconcile_components(current,kind,items)
        job.setdefault('component_table_overrides',{})[kind]={'rows':deepcopy(imported),'import_id':import_id,'filename':filename}
        job.setdefault('component_selection',{})[kind]=True
        job['component_objects']=[r for r in job.get('component_objects',[]) if r['object_type']!=kind]+imported
    if job['mode']=='restore' and kind=='welds':job.update(bundle_dir='',generated_inputs=[],engine_audit={})
    service.rebuild(job)
    job.update(revision=job['revision']+1,status='ready' if job['pages'] else 'needs_engine',error='')
    if job.get('prefabrication_result') and kind=='welds':job['prefabrication_result']['stale']=True
    job['events'].append({'time':timestamp(),'message':f'已覆盖导入{filename}，以表内清单及编号为准。'})
    return job


def stage(service,scope,kind,filename,data):
    if not filename.lower().endswith(('.csv','.tsv')):raise InputError('请选择平台导出的 CSV／TSV 表格。')
    items=parse_csv(data)['rows'] if kind=='welds' else parse_table(data,kind)
    with service.store.lock:
        ids=selected_ids(service,scope)
        jobs=[service.store.get(key) for key in ids]
        for job in jobs:require_idle(job)
        by_name=defaultdict(list)
        for job in jobs:by_name[pipeline_key(job['name']).casefold()].append(job)
        grouped=defaultdict(list);errors=[];ignored=0
        for item in items:
            raw=item['raw'];name=item['cells']['管线号']
            choices=by_name[pipeline_key(name).casefold()]
            for column,field in [('SITE','site_name'),('ZONE','zone_name'),('单元号','zone_name')]:
                if raw.get(column):choices=[j for j in choices if (job_unit(j) if column=='单元号' else j.get('hierarchy',{}).get(field,'')).casefold()==raw[column].casefold()]
            if not choices:ignored+=1;continue
            if len(choices)!=1:errors.append({'pipeline':name,'reason':f'第 {item["line"]} 行对应多个 ZONE，请缩小范围或填写 SITE／ZONE。'});continue
            local=deepcopy(item);local['cells']['管线号']=choices[0]['name'];grouped[choices[0]['id']].append(local)
        key=uuid.uuid4().hex;plans=[];summary=[]
        for job in jobs:
            if job['id'] not in grouped:continue
            rows=grouped[job['id']]
            try:
                candidate=replace_table(service,deepcopy(job),kind,rows,key,filename)
                old_count=len(job['welds']) if kind=='welds' else sum(r['object_type']==kind for r in job.get('component_objects',[]))
                count=len(candidate['welds']) if kind=='welds' else sum(r['object_type']==kind for r in candidate['component_objects'])
                summary.append({'pipeline':job['name'],'zone':job.get('hierarchy',{}).get('zone_name',''),'before':old_count,'after':count})
                plans.append({'id':job['id'],'revision':job['revision'],'rows':rows})
            except InputError as error:errors.append({'pipeline':job['name'],'reason':str(error)})
        if not grouped and not errors:raise InputError('表中没有能匹配所选范围的管线，请核对管线号和单元号。')
        record={'id':key,'project_id':scope.project_id,'scope':scope.model_dump(),'kind':kind,'filename':filename,'created_at':timestamp(),
                'plans':plans,'rows':summary,'errors':errors,'ignored_rows':ignored,'unchanged_pipelines':len(jobs)-len(grouped),'count':len(items),'applied':False}
        folder=service.store.root/'workspace-table-imports'/key;folder.mkdir(parents=True)
        (folder/'source.csv').write_bytes(data)
        service.store.put_entity(KIND,key,record)
        return public(record)


def public(record):
    return {k:v for k,v in record.items() if k not in {'plans'}}


def commit(service,key):
    service.store.directory(key)
    with service.store.lock:
        record=service.store.entity(KIND,key)
        if record['applied']:raise ConflictError('此预览已经导入，请重新预览。')
        if record['errors'] or not record['plans']:raise InputError('请修正预览中的错误后再导入。')
        selected=set(selected_ids(service,Scope.model_validate(record['scope'])))
        jobs=[]
        for plan in record['plans']:
            if plan['id'] not in selected:raise ConflictError('预览中的管线已被删除或替换，请重新预览。')
            job=service.store.get(plan['id']);require_idle(job,plan['revision'])
            jobs.append(replace_table(service,job,record['kind'],plan['rows'],key,record['filename']))
        service.store.save_many(jobs)
        from app.services.workspace_operations import invalidate_parents
        invalidate_parents(service.store,jobs)
        record.update(applied=True,applied_at=timestamp());service.store.put_entity(KIND,key,record)
        return {'updated':len(jobs),'job_ids':[j['id'] for j in jobs]}
