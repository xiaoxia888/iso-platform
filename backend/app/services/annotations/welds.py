"""Explain missing paper positions separately from missing rendered labels."""
from app.domain.location_state import effective_location_status, ends_missing_from_native_base, location_notes


def weld_objects(job):
    result=job.get('result')
    rendered=set(result.get('rendered_weld_ids',[])) if result and 'rendered_weld_ids' in result else None
    located_count=sum(bool(w.get('number') and w.get('location')) for w in job.get('welds',[]))
    layout={}
    for item in (result or {}).get('annotation_issues',[]):
        layout.setdefault(item['weld_id'],[]).append(item)
    awaiting=job['mode']=='restore' and not job.get('pages')
    pending_ends = ends_missing_from_native_base(job)
    for row in job.get('welds',[]):
        location=row.get('location');state=effective_location_status(row)
        pending_number=not row.get('number')
        updating = not location and row['weld_id'] in pending_ends
        if awaiting:
            state = 'pending'
        elif updating:
            state = 'pending_refresh'
        elif not location and state != 'ambiguous':
            state = 'unresolved'
        label='pending_number' if pending_number else 'not_annotated' if result else 'pending'
        issues=[]
        def add(code,reason,severity='error'):
            issues.append({'code':code,'reason':reason,'severity':severity})
        if not awaiting and not updating and not location:
            reason = row.get('location_recovery_issue')
            if state=='ambiguous':add('ambiguous',reason or '当前图页存在多个候选位置，无法可靠确定焊口归属。')
            elif row.get('xyz_mm') is None: add('unlocated', '导入的编号待定位，请在图纸上点击实际位置。')
            else:add('unlocated',reason or '未在当前图页中找到可靠的焊口位置，请核对配套定位信息或人工定位。')
        if location and not pending_number:
            if result:
                # Legacy complete counts can confirm labels; partial legacy
                # counts cannot identify which individual label is missing.
                if rendered is not None:
                    label='annotated' if row['weld_id'] in rendered else 'failed'
                elif result.get('annotated')==located_count:
                    label='annotated'
                else:label='unverified'
                if label=='failed':add('label_failed','已有纸面位置，但本次出图未生成该对象的标注。')
                elif label=='unverified':add('label_unverified','旧结果缺少逐对象标注记录，请重新生成后核对。','warning')
        if location and state=='inferred':
            add('inferred','当前位置由管段两端推算，需要人工确认。','warning')
        for item in layout.get(row['weld_id'],[]):
            if item.get('code')!='label_failed':add(item.get('code','layout_review'),item['reason'],'warning')
        primary=next((issue for issue in issues if issue['severity']=='error'),issues[0] if issues else {})
        yield {'object_type':'weld','object_id':row['weld_id'],'number':row['number'],'kind':row['kind'],
               'xyz_mm':row.get('xyz_mm'),'location':location,'location_status':state,'label_status':label,
               'code':primary.get('code',''),'severity':primary.get('severity',''),
               'reason':primary.get('reason', '此焊口在上次出图后新增，生成图纸时会更新定位。' if updating else ''),
               'issues':issues,'notes':location_notes(row)}


def pipeline_objects(job):
    if job.get('status') in {'failed','interrupted'}:
        yield {'object_type':'pipeline','object_id':job['id'],'number':job['name'],'kind':'',
               'xyz_mm':None,'location':None,'location_status':'not_applicable','label_status':'failed',
               'code':'run_failed','reason':job.get('error') or '管线操作未完成，请检查运行记录。',
               'severity':'error','issues':[],'notes':[]}
    for index,item in enumerate(job.get('end_weld_report',{}).get('issues',[])):
        yield {'object_type':'pipeline','object_id':f'end-{index}','number':job['name'],'kind':'',
               'xyz_mm':item.get('xyz_mm'),'location':None,'location_status':'not_applicable','label_status':'pending',
               'code':'end_weld_review','reason':item['reason']+' 相邻管线：'+item.get('other_pipeline',''),
               'severity':'warning','issues':[],'notes':[]}
