"""Provider contract: stable object identity and independent position/label states."""
from .welds import weld_objects,pipeline_objects
from .components import valve_objects,flange_objects,support_objects
import hashlib
import json

PROJECTION_VERSION=8
PROVIDERS={'weld':('焊口',weld_objects),'pipeline':('管线',pipeline_objects),
           'valve':('阀门',valve_objects),'flange':('法兰',flange_objects),'support':('支架',support_objects)}
PROVIDER_VERSIONS=dict.fromkeys(PROVIDERS,1)
CODES={'unlocated':'未定位','ambiguous':'定位有歧义','inferred':'推算位置待复核',
       'label_failed':'已定位但未标注','label_unverified':'旧标注待核对','layout_review':'标注排布待复核',
       'run_failed':'管线运行失败','source_review':'来源信息待复核','end_weld_review':'跨管线接口待核对'}
COUNT_FIELDS=('objects','welds','issue_objects','errors','warnings','unlocated','ambiguous','inferred','unannotated','pending')


def register_provider(name,label,provider,*,version=1):
    """A future support/component adapter returns the same object dictionaries."""
    previous=PROVIDERS.get(name)
    previous_version=PROVIDER_VERSIONS.get(name)
    PROVIDERS[name]=(label,provider)
    PROVIDER_VERSIONS[name]=version
    def unregister():
        if previous is None:
            PROVIDERS.pop(name,None);PROVIDER_VERSIONS.pop(name,None)
        else:
            PROVIDERS[name]=previous;PROVIDER_VERSIONS[name]=previous_version
    return unregister


def projection_version():
    descriptor=json.dumps([PROJECTION_VERSION,sorted((key,PROVIDER_VERSIONS[key]) for key in PROVIDERS)])
    return int(hashlib.sha256(descriptor.encode()).hexdigest()[:15],16)


def project_objects(job):
    objects=[]
    for name,(_,provider) in PROVIDERS.items():
        for record in provider(job):
            row=dict({'kind':'','xyz_mm':None,'location':None,'issues':[],'notes':[]},**record)
            row.update(object_type=name,job_id=job['id'],task_id=job.get('task_id') or job['id'],
                     pipeline=job['name'],revision=job['revision'])
            row['id']=':'.join((job['id'],name,str(row['object_id'])))
            row['object_label']=PROVIDERS[name][0]
            objects.append(row)
    summary={name:0 for name in COUNT_FIELDS}
    summary.update(objects=len(objects),welds=sum(row['object_type']=='weld' for row in objects))
    for row in objects:
        summary['issue_objects']+=bool(row['code'])
        issues=row['issues'] or [row]
        summary['errors']+=any(issue['severity']=='error' for issue in issues)
        summary['warnings']+=any(issue['severity']=='warning' for issue in issues)
        summary['unlocated']+=row['location_status'] in {'unresolved','ambiguous'}
        summary['ambiguous']+=row['location_status']=='ambiguous'
        summary['inferred']+=row['location_status']=='inferred'
        summary['unannotated']+=row['label_status'] in {'failed','not_annotated'} and row['object_type']!='pipeline'
        summary['pending']+=row['location_status'] in {'pending','pending_refresh'}
    summary['affected_pipelines']=int(bool(summary['issue_objects']))
    summary['incomplete_pipelines']=int(bool(job.get('result')) and (summary['unannotated']>0 or job['result'].get('annotated',0)<sum(bool(row.get('number')) for row in job.get('welds',[]))))
    return objects,summary


def combine_summaries(items):
    items=list(items)
    fields=(*COUNT_FIELDS,'affected_pipelines','incomplete_pipelines')
    return {name:sum(row.get(name,0) for row in items) for name in fields}
