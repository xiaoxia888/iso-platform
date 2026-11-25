"""Read native design data without saving changes to the source PDMS project."""
from pathlib import Path
import hashlib
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from app.engines.source import model_macro, pipeline_inventory
from app.engines.native_bundle import (
    DISCONNECTED_BRANCH, collect_bundle, export_batch_macro, export_log_sections, export_macro,
)
from app.engines.batch import append_engine_messages, run_batch
from app.engines.diagnostics import pdms_error, read_engine_log
from app.engines.iso_options import isolated_options, project_option_files, read_option_file
from app.engines.pdms import validate_connection, validate_settings
from app.domain.models import InputError
from app.domain.models import ConflictError
from app.parsers.text import decode_text
from app.services.drawing_tree import DrawingTree
from app.services.storage import timestamp
from app.services.pdms_sync_state import PdmsSyncState
from app.services.pdms_templates import template_content, template_record
from app.services.paired_weld_recovery import source_options_path

EXPORT_BATCH_SIZE = 8


def settings(service, project):
    source = project.get('pdms_source') or {}
    if not source:
        raise InputError('请先为项目绑定 PDMS 工程及 MDB。')
    if not project['enabled']:
        raise InputError('项目已停用。')
    values = dict(service.settings.value, **source)
    values['options'] = source.get('options') or service.settings.value.get('options', '')
    return values


def run(service, project, values, install, module, macro, directory):
    password = service.settings.password()
    messages = directory/'isodraft-messages.txt' if module == 'IsoDraft' else directory/'scratch'/'mess'
    try:
        try:
            code, _ = run_batch(install, module, values, password, macro, directory)
        except InputError as error:
            raise pdms_error(str(error), append_engine_messages(directory, password, messages)) from error
        text = append_engine_messages(directory, password, messages)
        if code:
            message = 'PDMS 未完成模型读取。' if module == 'Design' else 'PDMS 未完成原生出图。'
            raise pdms_error(message, text)
    finally:
        log = directory/'engine.log'
        if log.exists():
            with service.store.lock:
                current = service.store.entity('project', project['id'], {})
                if current and not current.get('deleted_at'):
                    target = service.store.root/'pdms-source'/project['id']
                    target.mkdir(parents=True, exist_ok=True)
                    (target/'engine.log').write_bytes(log.read_bytes())


def inspect(service, project):
    values = settings(service, project)
    install = validate_connection(values)
    with TemporaryDirectory(prefix='pdms_source_') as temporary:
        directory = Path(temporary)
        macro = directory/'read.mac'
        macro.write_text(model_macro(directory/'model.xml'), encoding='utf-8')
        run(service, project, values, install, 'Design', macro, directory)
        try:
            root = ET.fromstring(decode_text((directory/'model.xml').read_bytes()))
        except (OSError, ET.ParseError) as error:
            raise pdms_error('PDMS 未返回有效模型清单。', read_engine_log(directory)) from error
    return pipeline_inventory(root)


def node(tree, kind, source_name, *, project_id='', site_id=''):
    name = source_name.lstrip('/')
    field, parent = ('project_id', project_id) if kind == 'site' else ('site_id', site_id)
    with tree.store.lock:
        with tree.store.connection() as db:
            found = db.execute("SELECT id FROM entities WHERE kind=? AND json_extract(payload,?)=? AND json_extract(payload,'$.name')=? COLLATE NOCASE",
                               ('drawing-'+kind, '$.'+field, parent, name)).fetchone()
        if found:
            return tree.site(found['id']) if kind == 'site' else tree.zone(found['id'])
        return tree.create(kind, name, project_id=project_id, site_id=site_id)


def selected_options(service, project, values):
    source = project['pdms_source']
    name = source.get('option_name')
    template_id = project.get('pdms_template_id')
    if name:
        install = validate_connection(values)
        path = next((item for item in project_option_files(install, values['project'])
                     if item.name.casefold() == name.casefold()), None)
        if path is None:
            raise InputError(f'PDMS 工程中找不到模板 {name}，请在项目设置中重新选择。')
    elif template_id and not source.get('options'):
        install = validate_connection(values)
        record = template_record(service.store, template_id)
        return install, record['name'], template_content(record)
    else:
        install, path = validate_settings(values)
    return install, str(path), read_option_file(path)


def export_group(service, project, values, install, base, options, group, *, branch=False):
    targets = []
    for index, row in enumerate(group):
        folder = 'branch' if branch else 'pipe'
        directory = base/f'{folder}-{index}' if len(group) > 1 else base
        if directory != base:
            directory.mkdir()
        targets.append((row, directory))

    sections, batch_error = {}, None
    if len(targets) > 1:
        macro = base/'export.mac'
        macro.write_text(export_batch_macro(options, targets, branch=branch), encoding='gb18030')
        try:
            run(service, project, values, install, 'IsoDraft', macro, base)
        except InputError as error:
            batch_error = error
        sections = export_log_sections(base/'engine.log')

    password = service.settings.password() if sections else ''
    for index, (row, directory) in enumerate(targets):
        try:
            if index in sections:
                (directory/'engine.log').write_text(sections[index], encoding='utf-8')
                append_engine_messages(directory, password, directory/'isodraft-messages.txt')
            elif batch_error and not sections:
                log = base/'engine.log'
                if log.is_file():
                    (directory/'engine.log').write_bytes(log.read_bytes())
                yield row, directory, None, batch_error, False
                continue
            else:
                # If a native error interrupted the batch, run unreached targets individually.
                macro = directory/'export.mac'
                macro.write_text(export_macro(row['name'], options, directory, reference=row['ref'], branch=branch),
                                 encoding='gb18030')
                run(service, project, values, install, 'IsoDraft', macro, directory)
            drawing = collect_bundle(directory, row['name'])
        except InputError as error:
            yield row, directory, None, error, bool(DISCONNECTED_BRANCH.search(read_engine_log(directory)))
        else:
            yield row, directory, drawing, None, False


def export_branches(service, project, values, install, directory, options, branches):
    drawings, failures = [], []
    for start in range(0, len(branches), EXPORT_BATCH_SIZE):
        base = directory/f'branches-{start}'
        base.mkdir()
        for branch, work, drawing, error, _ in export_group(
                service, project, values, install, base, options, branches[start:start+EXPORT_BATCH_SIZE], branch=True):
            with (directory/'engine.log').open('a', encoding='utf-8') as log:
                log.write(f'\n--- DETAIL BRANCH {branch["name"]} ---\n')
                log.write(read_engine_log(work) or str(error or ''))
            if error:
                failures.append(f'{branch["name"]} · {error}')
            else:
                drawings.append((branch, *drawing))
    return drawings, '\n\n'.join(failures)


def export_native(service, project, values, install, state, rows, options_data):
    for start in range(0, len(rows), EXPORT_BATCH_SIZE):
        group = rows[start:start+EXPORT_BATCH_SIZE]
        with TemporaryDirectory(prefix='pdms_source_') as temporary:
            base = Path(temporary)
            options = base/'options.met'
            options.write_bytes(options_data)
            for row in group:
                state.update(row, phase='exporting')
            for row, directory, drawing, error, disconnected in export_group(
                    service, project, values, install, base, options, group):
                drawings, branch_errors = [], ''
                try:
                    if drawing:
                        drawings = [(None, *drawing)]
                    elif disconnected and row.get('branches'):
                        state.update(row, phase='branches')
                        drawings, branch_errors = export_branches(
                            service, project, values, install, directory, options, row['branches'])
                finally:
                    state.save_log(row['ref'], directory)
                yield row, drawings, branch_errors, error


def pull(service, tasks, project, refs):
    values = settings(service, project)
    requested = set(refs)
    if not refs or len(requested) != len(refs) or len(refs) > 2000:
        raise InputError('请选择 1 至 2000 条不重复的管线。')
    install, options_file, options_data = selected_options(service, project, values)
    run_options = isolated_options(options_data)
    rows = [row for row in inspect(service, project) if row['ref'] in requested]
    if {row['ref'] for row in rows} != requested:
        raise InputError('部分所选对象已不在当前 MDB 的模型树中，请重新读取后选择。')
    options_hash = hashlib.sha256(options_data).hexdigest()
    tree = DrawingTree(service.store, service.projects)
    state = PdmsSyncState(service.store, project)
    with service.store.lock:
        service.projects.get(project['id'])
        snapshot = source_options_path(service.store, project['id'], options_hash)
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        if not snapshot.exists():
            staged = snapshot.with_suffix('.tmp')
            staged.write_bytes(options_data)
            staged.replace(snapshot)
        state.begin(rows)
    imported, failed = [], []
    try:
        for row, drawings, branch_errors, failure in export_native(service, project, values, install, state, rows, run_options):
            try:
                if not drawings:
                    if branch_errors:
                        raise InputError(f'{failure}\n\n逐支路出图失败\n{branch_errors}')
                    raise failure
                state.update(row, phase='importing')
                site = node(tree, 'site', row['site'], project_id=project['id'])
                zone = node(tree, 'zone', row['zone'], site_id=site['id'])
                origin = {'kind': 'pdms', 'project': values['project'], 'mdb': values['mdb'],
                          **{key: value for key, value in row.items() if key != 'branches'},
                          'user': values['user'], 'format': 'idf+plt+hit', 'exported_at': timestamp(),
                          'options_file': options_file, 'options_sha256': options_hash}
                records = []
                for branch, files, bundle in drawings:
                    drawing_origin = dict(origin, bundle=bundle)
                    if branch:
                        drawing_origin.update(branch=branch, branch_count=len(row['branches']))
                    records.append((files, drawing_origin))
                with service.store.lock:
                    replaces = state.replaced_jobs(row['ref'], zone['id'], records, branch_errors)
                    task = tasks.create_native(records, project['id'], zone['id'],
                                               title=row['name'].lstrip('/')[:100] if failure else '',
                                               replaces=replaces, source_error=branch_errors,
                                               on_locating=lambda *_: state.update(row, phase='locating'))
                imported.extend(task['pipelines'])
                state.update(row, status='partial' if branch_errors else 'synced', phase='', error=branch_errors,
                             finished_at=timestamp())
            except (InputError, ConflictError) as error:
                failed.append(dict({key: value for key, value in row.items() if key != 'branches'}, error=str(error)))
                state.update(row, status='failed', phase='', error=str(error), finished_at=timestamp())
    except Exception:
        for current in state.records().values():
            if current['status'] == 'syncing':
                state.update(current, status='failed', phase='', error='同步异常中断，请重新同步。', finished_at=timestamp())
        raise
    return {'items': imported, 'failed': failed, 'source_format': 'idf+plt+hit', 'sync':state.listing(rows)}
