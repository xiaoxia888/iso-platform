"""Draw each fabrication assembly and package its own takeoff."""
from collections import defaultdict
import csv
from dataclasses import replace
from functools import partial
from io import StringIO
import json
from pathlib import Path
from tempfile import SpooledTemporaryFile, TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from app.domain.file_names import pipeline_stem
from app.domain.models import ConflictError, InputError
from app.engines.pdms import restore_idf
from app.engines.workspace import engine_workspace_root
from app.rendering.export import render_drawings
from app.rendering.workbook import table_workbook
from app.services.cut_table import CUT_COLUMNS
from app.services.fabrication_details import partition_details
from app.services.fabrication_idf import detail_transfer, prepare_spool_source
from app.services.fabrication_paired import PairedFabrication
from app.services.job_execution import verified_native_cut_table
from app.services.locating import locate_welds
from app.services.material_table import DETAIL_COLUMNS
from app.services.pdms_templates import read_template, synchronized_options, synchronized_settings


INDEX_COLUMNS = ('SITE', 'ZONE', '管线号', '管段号', '现场焊口', '预制焊口', '页数', '文件', '说明')
DETAIL_CUT_COLUMNS = ('管段号', '页码', *CUT_COLUMNS)
DETAIL_MATERIAL_COLUMNS = ('管段号', *DETAIL_COLUMNS)
WIDTHS = {'现场焊口': 30, '预制焊口': 30, '说明': 50, '文件': 42, '备注': 36}


def add_workbook(archive, path, title, columns, records):
    rows = ([row.get(column, '') for column in columns] for row in records)
    archive.writestr(path, table_workbook(title, columns, [WIDTHS.get(column, 18) for column in columns], rows))


def reserve_pipeline_folder(name, used):
    stem = pipeline_stem(name)
    folder, number = stem, 1
    while folder.casefold() in used:
        number += 1
        folder = f'{stem}_{number}'
    used.add(folder.casefold())
    return folder


def check_snapshot(service, expected, operation_id):
    from app.services.jobs import require_idle

    job = service.store.get(expected['id'])
    if operation_id is None:
        require_idle(job, expected['revision'])
    elif job.get('bulk_operation_id') != operation_id or job['revision'] != expected['revision']:
        raise ConflictError('管线已更新，请重新生成预制管段图。')
    return job


def drawing_settings(service, job):
    values = dict(service.settings.value)
    origin = job.get('source_origin') or {}
    if origin.get('kind') == 'pdms':
        return synchronized_settings(values, job), {'source_options': synchronized_options(service.store, job)}

    project = service.projects.get(job['project_id'])
    profile_template = project.get('pdms_template_id')
    source = project.get('pdms_source') or {}
    if source and (source.get('option_name') or source.get('options') or profile_template):
        from app.services.pdms_sync import selected_options, settings
        values = settings(service, project)
        _, _, options = selected_options(service, dict(project, pdms_template_id=profile_template), values)
        return values, {'source_options': options}
    if profile_template:
        _, data = read_template(service.store, profile_template)
        return values, {'source_options': data}
    return values, {'template_id': job.get('drawing_template', 'source')}


def drawn_piece_numbers(job):
    result = job.get('result') or {}
    if not (result.get('pipe_cuts') or {}).get('verified_table') or 'pipe-cuts.json' not in job['artifacts']:
        return {}
    try:
        audit = json.loads((Path(job['artifact_dir']) / 'pipe-cuts.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return {row['physical_key']: row['piece'] for row in audit.get('drawing_pieces', ())}


def prepare_pipeline(service, expected, inch_sizes, operation_id):
    with service.store.lock:
        job = check_snapshot(service, expected, operation_id)
        paired = job['mode'] == 'paired'
        if paired:
            model, sheets = service.load(job)
            numbers = drawn_piece_numbers(job)
        else:
            data = (service.store.directory(job['id'])/'source.idf').read_bytes()
            model = service.load_model(job)
    details = list(partition_details(model, job, inch_sizes))
    if not details:
        raise InputError('没有包含有效预制焊口的管段。')
    if paired:
        draw = PairedFabrication(model, sheets, job, numbers).draw
    else:
        settings, options = drawing_settings(service, job)
        password = service.settings.password()
        if not password:
            raise InputError('请先在引擎设置中配置 PDMS 登录信息。')
        source = prepare_spool_source(data, job['welds'])
        draw = partial(draw_engine_detail, source, (settings, password, options), engine_workspace_root())
    with service.store.lock:
        current = check_snapshot(service, expected, operation_id)
        previous = current.get('fabrication_numbers', {})
        numbers = previous.copy()
        next_number = max(numbers.values(), default=0) + 1
        for index, detail in enumerate(details):
            if detail.identity not in numbers:
                numbers[detail.identity] = next_number
                next_number += 1
            if detail.sequence != numbers[detail.identity]:
                details[index] = replace(detail, sequence=numbers[detail.identity])
        if numbers != previous:
            service.store.save(dict(current, fabrication_numbers=numbers))
    return details, draw


def published_cuts(model, rows, sheets, detail):
    if not detail.cuts:
        return []
    printed = verified_native_cut_table(model, {'welds': rows}, sheets)
    def size(cut):
        return cut.cells['DN(mm)'], cut.length

    expected = sorted(map(size, detail.cuts))
    actual = sorted((row['dn_mm'], row['length_mm']) for row in printed)
    if len(expected) != len(actual) or any(a != b or abs(x - y) > 1 for (a, x), (b, y) in zip(expected, actual)):
        raise InputError('原生图纸切管表与管段的净长或口径不一致。')
    remarks = defaultdict(set)
    for cut in detail.cuts:
        remarks[size(cut)].add(cut.cells['备注'])
    printed_order = sorted(range(len(printed)), key=lambda index: (printed[index]['dn_mm'], printed[index]['length_mm']))
    for index, dimensions in zip(printed_order, expected):
        notes = remarks[dimensions]
        if len(notes) == 1 and not printed[index]['remark']:
            printed[index]['remark'] = next(iter(notes))
    return [{'管段号': detail.number, '页码': row['page'], '件号': row['piece'], '切割长度(mm)': row['length_mm'],
             'DN(mm)': row['dn_mm'], '备注': row['remark']}
            for row in printed]


def draw_detail(source, engine, detail, directory, check_cancel):
    data, parsed, rows = detail_transfer(source[0], source[1], detail, source[2])
    settings, password, options = engine
    sheets, audit = restore_idf(data, parsed.name, settings, password, directory/'native',
                                welds=rows, locator_probe=True, check_cancel=check_cancel,
                                suppress_weld_numbers=True, **options)
    parsed.options = audit.get('effective_options', parsed.options)
    parsed.locators.update(audit.get('locators', {}))
    for component in parsed.components:
        component.reference = audit.get('references', {}).get(component.id, component.reference)
    locate_welds(parsed, sheets, rows, audit.get('weld_references'))
    numbered = [row for row in rows if row['number']]
    missing = [row['number'] for row in numbered if not row['location']]
    if missing:
        raise InputError('原生图纸无法确认以下焊口的位置 ' + '、'.join(missing[:8]))
    cuts = published_cuts(parsed, rows, sheets, detail)
    destination = directory/'rendered'
    result = render_drawings(sheets, rows, destination, {'pipeline': parsed.name})
    if set(result['rendered_weld_ids']) != {row['weld_id'] for row in numbered}:
        raise InputError('管段图的焊口标注未全部生成。')
    return (destination/'drawing.pdf').read_bytes(), cuts, len(sheets)


def draw_engine_detail(source, engine, root, detail, check_cancel):
    with TemporaryDirectory(dir=root, prefix='spool_') as temporary:
        return draw_detail(source, engine, detail, Path(temporary), check_cancel)


def write_pipeline(archive, folder, details, draw, step, check_cancel):
    material_rows, cut_rows = [], []
    for index, detail in enumerate(details, 1):
        step(detail.number, index, len(details))
        context = {'管段号': detail.number,
                   '现场焊口': ' / '.join(weld.label for weld in detail.welds
                                     if weld.label and weld.row['classification'] == 'field'),
                   '预制焊口': ' / '.join(weld.label for weld in detail.welds
                                     if weld.label and weld.row['classification'] == 'shop')}
        try:
            pdf, cuts, count = draw(detail, check_cancel)
        except (InputError, OSError) as error:
            yield {**context, '说明': str(error)}
            continue
        path = f'{folder}/{detail.number}.pdf'
        archive.writestr(path, pdf)
        material_rows.extend({'管段号': detail.number, **row} for row in detail.materials)
        cut_rows.extend(cuts)
        yield {**context, '页数': count, '文件': path}
    if material_rows:
        with StringIO(newline='') as stream:
            writer = csv.DictWriter(stream, DETAIL_MATERIAL_COLUMNS, extrasaction='ignore')
            writer.writeheader()
            writer.writerows(material_rows)
            archive.writestr(f'{folder}/材料表.csv', stream.getvalue().encode('utf-8-sig'))
        add_workbook(archive, f'{folder}/切管表.xlsx', '切管表', DETAIL_CUT_COLUMNS, cut_rows)


def export_fabrication_details(service, jobs, *, operation_id=None,
                               progress=lambda *_: None, finished=lambda *_: None, check_cancel=None):
    inch_sizes = {size['dn']: size['nps'] for size in service.materials.dimensions()}
    stream = SpooledTemporaryFile(max_size=8*1024**2)
    folders, index, failures = set(), [], []
    try:
        with ZipFile(stream, 'w', ZIP_DEFLATED) as archive:
            for expected in jobs:
                hierarchy = expected.get('hierarchy') or {}
                context = {'管线号': expected['name'], 'SITE': hierarchy.get('site_name', ''),
                           'ZONE': hierarchy.get('zone_name', '')}
                progress(expected, '', 0, 0)
                try:
                    details, draw = prepare_pipeline(service, expected, inch_sizes, operation_id)
                    folder = reserve_pipeline_folder(expected['name'], folders)
                    written = list(write_pipeline(archive, folder, details, draw,
                                   lambda number, row, total: progress(expected, number, row, total), check_cancel))
                except (InputError, OSError, ConflictError) as error:
                    written = [{'说明': str(error) if not isinstance(error, OSError) else '管线源文件无法读取。'}]
                index.extend({**context, **row} for row in written)
                reason = next((row['说明'] for row in written if '说明' in row), '')
                if reason:
                    failures.append(f'{expected["name"]}  {reason}')
                finished(expected, any('文件' in row for row in written), reason)
            if not any(row.get('文件') for row in index):
                reasons = '。'.join(failures[:3])
                raise InputError(f'没有可导出的预制管段图。{reasons}')
            add_workbook(archive, '管段索引.xlsx', '管段索引', INDEX_COLUMNS, index)
        stream.seek(0)
        return stream, len(failures)
    except BaseException:
        stream.close()
        raise
