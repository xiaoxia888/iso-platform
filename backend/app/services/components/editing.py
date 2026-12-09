"""Apply manual object fields through the same revision/transaction rules as welds."""
import math
from app.domain.models import InputError
from app.services.storage import timestamp


def edit_object(service,key,object_id,values,revision):
    from app.services.jobs import require_idle,public_job
    def change(job):
        require_idle(job,revision)
        row=next((r for r in job.get('component_objects',[]) if r['object_id']==object_id),None)
        if row is None:raise InputError('该元件对象不存在，请重新解析或刷新表格。')
        if 'number' in values:
            number=values['number']
            if not isinstance(number,str) or any(ord(c)<32 for c in number):raise InputError('编号需要为不含控制字符的文本。')
            if number:
                if any(other['object_type']==row['object_type'] and other['object_id']!=row['object_id'] and other['number']==number for other in job['component_objects']):
                    raise InputError('当前管线的同类标注编号不能重复。')
                row.update(number=number,manual_number=number,number_source='manual')
            else:row.pop('manual_number',None);row.update(number='',number_source='none')
        if 'location' in values:
            location=values['location']
            if location is None:row.update(location=None,location_status='unresolved')
            else:
                page=next((p for p in job['pages'] if p['number']==location.get('page')),None)
                if not page or not all(isinstance(location.get(k),(int,float)) and math.isfinite(location[k]) for k in ['x_mm','y_mm']):raise InputError('图页或坐标无效。')
                if not(0<=location['x_mm']<=page['width_mm'] and 0<=location['y_mm']<=page['height_mm']):raise InputError('人工定位坐标超出图幅。')
                row.update(location={k:location[k] for k in ['page','x_mm','y_mm']}|{'method':'manual'},location_status='manual')
                if row.get('xyz_mm') is None:
                    from app.services.table_locations import bind_imported_component
                    bind_imported_component(service, job, row)
        service.rebuild(job)
        job.update(revision=job['revision']+1,status='ready' if job['pages'] else 'needs_engine',error='')
        job['events'].append({'time':timestamp(),'message':f'已更新专项标注编号 {row["number"]}，请重新生成图纸。'})
    return public_job(service.store.mutate(key,change))


def update_numbering(service,job,object_type,enabled):
    from copy import deepcopy
    from app.domain.component_numbering import OBJECT_LABELS
    from .state import selection
    if object_type not in OBJECT_LABELS:raise InputError('请选择阀门、法兰或支架。')
    selected=selection(job);selected[object_type]=enabled;job['component_selection']=selected
    if enabled:
        project=service.projects.get(job['project_id'])
        options=deepcopy(job.get('component_numbering',{}))
        options[object_type]=deepcopy(project['component_numbering'][object_type])
        job['component_numbering']=options
    service.rebuild(job,renumber_types=[object_type] if enabled else [])
    job.update(revision=job['revision']+1,status='ready' if job['pages'] else 'needs_engine',error='')
    label=OBJECT_LABELS[object_type]
    message=f'已按规则更新{label}编号并加入本次出图，保留人工编号与定位。' if enabled else f'本次不标注{label}编号，已有编号与人工定位保留。'
    job['events'].append({'time':timestamp(),'message':message})


def renumber_objects(service,key,revision,object_type,enabled=True):
    from app.services.jobs import require_idle,public_job
    def change(job):
        require_idle(job,revision)
        update_numbering(service,job,object_type,enabled)
    return public_job(service.store.mutate(key,change))
