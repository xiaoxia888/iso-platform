"""Explicit pipe segmentation; every invocation resolves a fresh material snapshot."""
from copy import deepcopy
from app.domain.rules import WeldRules
from app.services.storage import timestamp
from app.services.welds import build_welds, stock_cut_candidates
from app.services.weld_details import dn_mm

REASONS = {'unknown':'未识别材质', 'ambiguous':'匹配到多个材质', 'unclassified':'材质尚未设置 CS／SS',
           'disabled':'关联的标准材质已停用', 'review':'PDMS 原生描述已变化，关联需要复核'}


def material_errors(model, resolver, rules):
    result = []
    for run, _, _ in stock_cut_candidates(model, rules):
        item = model.materials.get(run[0].material, {})
        match = resolver.resolve(item.get('description',''), item.get('code',''), item.get('native_ref',''))
        if match['status'] == 'matched':continue
        result.extend({'component_id':part.id, 'reference':part.reference, 'skey':part.skey, 'idf_line':part.line,
                       'dn':dn_mm(part.bore, model.bore_unit), 'code':item.get('code',''),
                       'description':item.get('description',''), 'reason':REASONS.get(match['status'], match['status']),
                       'status':match['status'], 'matches':match.get('matches',[])} for part in run)
    return result


def segment_job(service, job, resolver, rules=None):
    model = service.load_model(job)
    rules = rules or WeldRules.model_validate(service.projects.get(job['project_id'])['rules'])
    issues = [] if rules.stock_by_dn else material_errors(model, resolver, rules)
    previous = job.get('segmentation', {})
    checked = {'material_version':resolver.version, 'checked_at':timestamp(), 'issues':issues}
    if issues:
        job['segmentation'] = dict(previous, **checked, status='failed',
                                   cuts=previous.get('cuts',[r for r in job['welds'] if r['source']=='split']))
        job.update(status='ready' if job['pages'] else 'needs_engine', error='')
        job['events'].append({'time':timestamp(),'message':f'管线分段未更新：{len(issues)} 个直管元件的材质需要维护，已保留原焊口表。'})
        return job
    proposed, _ = build_welds(model, rules, job['welds'], resolver=resolver, number=False,
                              boundaries=job.get('end_weld_plan', []))
    cuts = [deepcopy(row) for row in proposed if row['source']=='split']
    job['segmentation'] = dict(checked, status='completed', cuts=cuts, rules=rules.model_dump())
    job['rules'] = rules.model_dump()
    service.rebuild(job, material_resolver=resolver, model=model)
    job.update(revision=job['revision']+1, status='ready' if job['pages'] else 'needs_engine', error='')
    if job.get('prefabrication_result'):job['prefabrication_result']['stale'] = True
    current_cuts=[r for r in job['welds'] if r['source']=='split'];located=sum(bool(r.get('location')) for r in current_cuts)
    job['events'].append({'time':timestamp(),'message':f'管线分段完成，已生成 {len(current_cuts)} 个分段焊口。已定位 {located} 个，待定位 {len(current_cuts)-located} 个。'})
    return job
