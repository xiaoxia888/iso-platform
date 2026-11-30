"""Publish a complete PDF and standard sheet names for each pipeline."""
from pathlib import Path
import uuid
import zipfile

import pymupdf

from app.domain.file_names import pipeline_stem
from app.domain.models import InputError

DELIVERY_FORMAT = 4


def pdf_page_bytes(document, index):
    with pymupdf.open() as page:
        page.insert_pdf(document, from_page=index, to_page=index)
        return page.tobytes(garbage=4, deflate=True)


def page_pdf(job, number):
    page_index = next((index for index, page in enumerate(job['pages']) if page['number'] == number), None)
    if not job.get('result') or not job.get('artifact_dir'):
        raise InputError('请先生成图纸，再下载 PDF。')
    if page_index is None:
        raise InputError('找不到对应图页。')
    with pymupdf.open(Path(job['artifact_dir']) / 'drawing.pdf') as document:
        if page_index >= len(document):
            raise InputError('PDF 图页与当前任务不一致，请重新生成图纸。')
        return pdf_page_bytes(document, page_index)


def delivery_jobs(jobs):
    return [job for job in jobs if job.get('result') and job.get('artifact_dir')
            and job['status'] in {'completed', 'review'}]


def write_delivery(root, target, jobs):
    target = Path(target)
    staged = target.with_name(f'.{target.name}.{uuid.uuid4().hex}.tmp')
    used, groups = set(), {}

    def reserve_folder(stem, parent=''):
        prefix = f'{parent}/' if parent else ''
        folder, copy = prefix+stem, 1
        while folder.casefold() in used:
            copy += 1
            folder = f'{prefix}{stem}_{copy}'
        used.add(folder.casefold())
        return folder

    try:
        with zipfile.ZipFile(staged, 'w', zipfile.ZIP_DEFLATED) as archive:
            for job in jobs:
                stem = pipeline_stem(job['name'])
                origin = job.get('source_origin') or {}
                parent = ''
                if origin.get('branch'):
                    key = (job['project_id'], job.get('zone_id'), origin['project'], origin['mdb'], origin['ref'])
                    if key not in groups:
                        groups[key] = reserve_folder(pipeline_stem(origin['name'].lstrip('/')))
                    parent = groups[key]
                folder = reserve_folder(stem, parent)
                artifact = Path(job['artifact_dir'])
                bundle = Path(job['bundle_dir'])
                edits = artifact/'paired-cuts'
                # The cut IDF is delivered only with the matching revised plots and references.
                idf = (Path(root)/'jobs'/job['id']/'source.idf'
                       if job['mode'] == 'paired' and not edits.is_dir() else artifact/'drawing.idf')
                archive.write(idf, f'{folder}/{stem}.idf')
                paired = {(path.stem.casefold(), path.suffix.casefold()): path for path in bundle.iterdir()
                          if path.is_file() and path.suffix.lower() in {'.plt', '.hit'}}
                pdf = artifact / 'drawing.pdf'
                with pymupdf.open(pdf) as document:
                    if len(document) != len(job['pages']):
                        raise InputError(f'{job["name"]} 的 PDF 图页与当前任务不一致，请重新生成图纸。')
                archive.write(pdf, f'{folder}/{stem}.pdf')
                for page in job['pages']:
                    for suffix in ('.plt', '.hit'):
                        source = paired.get((page['stem'].casefold(), suffix))
                        if source is None:
                            raise InputError(f'{job["name"]} 第 {page["number"]} 页缺少 {suffix[1:].upper()} 文件。')
                        edited = edits/source.name
                        if edited.is_file():
                            source = edited
                        archive.write(source, f'{folder}/{stem}_Sht_{page["number"]}{suffix}')
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)
    return target


def archive_path(root, directory, jobs, result):
    """Allow saved drawings to download in the current format without replotting."""
    directory = Path(directory)
    if result.get('delivery_format') == DELIVERY_FORMAT:
        return directory / 'delivery.zip'
    target = directory / 'sheet-delivery.zip'
    return target if target.is_file() else write_delivery(root, target, jobs)
