"""Delete only the pipeline identities and revisions the user reviewed."""
from app.domain.models import InputError,ConflictError
from app.services.workspace_scope import selected_ids
from app.services.pipelines import require_retirable,retire


def preview(service,scope):
    with service.store.lock:
        ids=selected_ids(service,scope)
        if not ids:raise InputError('当前选择范围没有管线。')
        jobs=require_retirable(service.store,ids)
        return {'scope':scope.model_dump(),'count':len(jobs),'versions':{j['id']:j['revision'] for j in jobs},
                'sample':[{'name':j['name'],'zone':j.get('hierarchy',{}).get('zone_name','')} for j in jobs[:8]]}


def delete(service,scope,versions):
    with service.store.lock:
        if not versions:raise InputError('请选择需要删除的管线。')
        selected=set(selected_ids(service,scope))
        if not set(versions)<=selected:raise ConflictError('选择中的管线已被删除或替换，请重新确认。')
        jobs=require_retirable(service.store,list(versions))
        if any(j['revision']!=versions[j['id']] for j in jobs):raise ConflictError('部分管线已更新，请重新确认后删除。')
        retire(service.store,list(versions))
        return {'deleted':len(jobs),'job_ids':list(versions),'project_id':scope.project_id}
