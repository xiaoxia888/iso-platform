"""Read native design data without saving changes to the source PDMS project."""
from pathlib import Path
import hashlib
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from app.engines.source import model_macro
from app.engines.native_bundle import export_macro, collect_bundle
from app.engines.batch import run_batch
from app.engines.pdms import validate_settings
from app.domain.models import InputError
from app.domain.models import ConflictError
from app.parsers.text import decode_text
from app.services.drawing_tree import DrawingTree
from app.services.storage import timestamp
from app.services.pdms_sync_state import PdmsSyncState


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
    try:
        code, _ = run_batch(install, module, values, service.settings.password(), macro, directory)
        if code:
            raise InputError('PDMS 读取未完成，请检查工程、MDB 和登录用户。')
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
    install, _ = validate_settings(values)
    with TemporaryDirectory(prefix='pdms_source_') as temporary:
        directory = Path(temporary)
        macro = directory/'read.mac'
        macro.write_text(model_macro(directory/'model.xml'), encoding='utf-8')
        run(service, project, values, install, 'Design', macro, directory)
        try:
            root = ET.fromstring(decode_text((directory/'model.xml').read_bytes()))
        except (OSError, ET.ParseError) as error:
            raise InputError('PDMS 未返回有效模型清单，请检查工程、MDB 和访问权限。') from error
        rows = [{key: item.findtext(key, '') for key in ('name', 'ref', 'site', 'zone')} for item in root]
    return sorted((row for row in rows if row['site'] and row['zone']), key=lambda row: (row['site'], row['zone'], row['name']))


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


def pull(service, tasks, project, refs):
    values = settings(service, project)
    install, options = validate_settings(values)
    requested = set(refs)
    if not refs or len(requested) != len(refs) or len(refs) > 2000:
        raise InputError('请选择 1 至 2000 条不重复的管线。')
    rows = [row for row in inspect(service, project) if row['ref'] in requested]
    if {row['ref'] for row in rows} != requested:
        raise InputError('选择中包含当前 MDB 以外的引用，请重新读取。')
    options_hash = hashlib.sha256(options.read_bytes()).hexdigest()
    tree = DrawingTree(service.store, service.projects)
    state = PdmsSyncState(service.store, project)
    with service.store.lock:
        service.projects.get(project['id'])
        state.begin(rows)
    imported, failed = [], []
    for row in rows:
        try:
            state.update(row, status='syncing', phase='exporting')
            with TemporaryDirectory(prefix='pdms_source_') as temporary:
                directory = Path(temporary)
                macro = directory/'export.mac'
                macro.write_text(export_macro(row['name'], options, directory), encoding='gb18030')
                try:
                    run(service, project, values, install, 'IsoDraft', macro, directory)
                    files, bundle = collect_bundle(directory, row['name'])
                finally:
                    state.save_log(row['ref'], directory)
            state.update(row, status='syncing', phase='importing')
            site = node(tree, 'site', row['site'], project_id=project['id'])
            zone = node(tree, 'zone', row['zone'], site_id=site['id'])
            task = tasks.create('paired', files, project_id=project['id'], zone_id=zone['id'])
            for child in task['pipelines']:
                job=service.store.get(child['id'])
                job.update(source_path=f'PDMS {values["project"]} {values["mdb"]} {row["name"]}',
                           source_origin={'kind':'pdms','project':values['project'],'mdb':values['mdb'],**row,
                               'user':values['user'],
                               'format':'idf+plt+hit','exported_at':timestamp(),'options_file':str(options),
                               'options_sha256':options_hash,'bundle':bundle})
                if bundle['warnings']:
                    job['source_warnings'] = bundle['warnings']
                    job['warnings'] = list(dict.fromkeys([*job['warnings'],*bundle['warnings']]))
                service.rebuild(job)
                service.store.save(job)
            imported.extend(task['pipelines'])
            state.update(row, status='synced', phase='', error='', finished_at=timestamp())
        except (InputError, ConflictError) as error:
            failed.append(dict(row, error=str(error)))
            state.update(row, status='failed', phase='', error=str(error), finished_at=timestamp())
        except Exception:
            # Never leave queued rows apparently running after an unexpected failure.
            for pending in rows:
                current = state.records().get(pending['ref'], {})
                if current.get('status') == 'syncing':
                    state.update(pending, status='failed', phase='', error='同步异常中断，请重新同步。', finished_at=timestamp())
            raise
    return {'items': imported, 'failed': failed, 'source_format': 'idf+plt+hit', 'sync':state.listing(rows)}
