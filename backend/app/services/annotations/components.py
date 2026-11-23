"""Component adapters reuse the same position/output diagnostic contract."""
from .welds import weld_objects
from app.services.components.state import selection


def component_objects(job,kind):
    selected=[r for r in job.get('component_objects',[]) if r['object_type']==kind and r.get('enabled') and selection(job)[kind]]
    result=job.get('result')
    if result:
        result=dict(result,rendered_weld_ids=[r['object_id'] for r in result.get('rendered_objects',[]) if r['object_type']==kind],
                    annotation_issues=[dict(r,weld_id=r['object_id']) for r in result.get('annotation_issues',[]) if r.get('object_type')==kind])
    projected=dict(job,welds=[dict(r,weld_id=r['object_id'],source='component') for r in selected],result=result)
    for row in weld_objects(projected):
        row['object_type']=kind
        row['reason']=row['reason'].replace('焊口','对象')
        for issue in row['issues']:issue['reason']=issue['reason'].replace('焊口','对象')
        for note in row['notes']:
            issue={'code':'source_review','reason':note,'severity':'warning'}
            row['issues'].append(issue)
            if not row['code']:row.update(code=issue['code'],reason=note,severity='warning')
        yield row

def valve_objects(job):return component_objects(job,'valve')
def flange_objects(job):return component_objects(job,'flange')
def support_objects(job):return component_objects(job,'support')
