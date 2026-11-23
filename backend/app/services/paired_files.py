"""Stage a versioned merge of plot inputs before atomically updating a job."""
from contextlib import contextmanager
import hashlib
from pathlib import Path
import shutil
import uuid

from app.domain.models import InputError
from app.services.task_inputs import MAX_FILE,MAX_BATCH,upload_path,remove_owned_directory
from app.services.storage import timestamp

ALLOWED={'.plt','.hit','.pdf'}


def restore_source_underlay(service, job):
    """Retire an earlier local-redraw bundle when the route uses supplied PLT."""
    if job['mode']!='paired' or not job.get('native_working'):
        return False
    job['bundle_dir']=job.pop('native_source_bundle_dir',None) or str(service.store.directory(job['id'])/'uploads')
    job.pop('native_working',None)
    job.update(generated_inputs=[],engine_audit={},result=None,artifacts=[],artifact_dir='')
    for row in [*job['welds'],*job.get('component_objects',[])]:
        row.update(location=None,location_status='unresolved')
    service.rebuild(job)
    job['revision']+=1
    job.update(status='ready',error='')
    job['events'].append({'time':timestamp(),
        'message':'已恢复原始同步 PLT 底图；切管焊口仅以引线标注，编号与分类保留。'})
    return True


@contextmanager
def staged_paired_files(directory,bundle,files):
    if not files:raise InputError('请选择当前管线需要补充的 PLT／HIT 文件。')
    merged={p.name.casefold():(p.name,p) for p in Path(bundle).iterdir() if p.is_file() and p.suffix.lower() in ALLOWED}
    changed=set();changed_plots=set();seen=set()
    for name,data in files:
        relative=upload_path(name)
        if len(relative.parts)!=1 or relative.suffix.lower() not in ALLOWED:
            raise InputError('补充图页仅接收当前管线的 PLT／HIT／PDF，不能替换 IDF。')
        key=name.casefold()
        if key in seen:raise InputError('补充文件存在重名：'+name)
        if len(data)>MAX_FILE:raise InputError('单文件不能超过 80 MB。')
        seen.add(key)
        if key in merged and hashlib.sha256(merged[key][1].read_bytes()).digest()!=hashlib.sha256(data).digest():
            changed.add(relative.stem.casefold())
            if relative.suffix.lower()=='.plt':changed_plots.add(relative.stem.casefold())
        merged[key]=(name,data)
    # A PDF registered against the previous plot is no longer a verified
    # background. Reuse it only when that PDF is explicitly supplied again.
    for key,(name,_) in list(merged.items()):
        if Path(name).suffix.lower()=='.pdf' and Path(name).stem.casefold() in changed_plots and key not in seen:
            del merged[key]
    root=Path(directory)/'paired-inputs';stage=root/uuid.uuid4().hex
    stage.mkdir(parents=True,exist_ok=False)
    try:
        manifest=[];total=0
        for name,value in merged.values():
            target=stage/name
            if isinstance(value,Path):shutil.copy2(value,target)
            else:target.write_bytes(value)
            size=target.stat().st_size;total+=size
            if size>MAX_FILE or total>MAX_BATCH:raise InputError('配套文件大小超出限制。')
            manifest.append({'name':name,'size':size,'sha256':hashlib.sha256(target.read_bytes()).hexdigest()})
        yield stage,manifest,changed
    except BaseException:
        remove_owned_directory(stage,root)
        raise
