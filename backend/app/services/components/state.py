"""Numbering rules belong to projects; drawing selections belong to each job."""
from pathlib import PurePosixPath
from app.domain.component_numbering import OBJECT_LABELS


def selection(job):
    values=job.get('component_selection',{})
    return {kind:bool(values.get(kind,False)) for kind in OBJECT_LABELS}


def source_unit(source_path):
    return PurePosixPath(str(source_path or '').replace('\\','/')).parent.name


def job_unit(job):
    # A managed ZONE is the direct parent; folders are the fallback for older uploads.
    if job.get('zone_id'):return job.get('hierarchy',{}).get('zone_name','')
    return source_unit(job.get('source_path',''))
