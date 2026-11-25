"""Last native synchronization state, independent of drawing/annotation status."""
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import uuid

from app.domain.models import ConflictError, InputError
from app.services.storage import timestamp

KIND = 'pdms-pipeline-sync'


def sync_key(project_id, project, mdb, ref):
    return hashlib.sha256(json.dumps([project_id, project.casefold(), mdb.casefold(), ref]).encode()).hexdigest()[:32]


def remove_attempts(database, attempts):
    if any(row['status'] == 'syncing' for row in attempts):
        raise ConflictError('该范围正在同步 PDMS，请等待同步完成。')
    database.executemany('DELETE FROM entities WHERE kind=? AND id=?', [(KIND, row['id']) for row in attempts])
    return attempts


def project_attempts(database, project_id):
    rows = database.execute("SELECT payload FROM entities WHERE kind=? AND json_extract(payload,'$.project_id')=?",
                            (KIND, project_id))
    return [json.loads(row[0]) for row in rows]


def native_jobs(database, project_id, *, ref=None, zone_id=None):
    # Read only synchronization fields; thousands of weld tables stay in SQLite.
    query = """SELECT j.id, json_extract(j.payload,'$.source_origin') AS origin,
                      json_extract(j.payload,'$.mode') AS mode, task.id AS task_id,
                      json_extract(task.payload,'$.deleted_at') AS deleted_at
               FROM jobs j LEFT JOIN entities task
                 ON task.kind='drawing-task' AND task.id=json_extract(j.payload,'$.task_id')
               WHERE json_extract(j.payload,'$.project_id')=?
                 AND json_extract(j.payload,'$.source_origin.kind')='pdms'"""
    values = [project_id]
    if ref is None:
        query += " AND json_extract(task.payload,'$.deleted_at') IS NULL"
    else:
        query += " AND json_extract(j.payload,'$.source_origin.ref')=? AND json_extract(j.payload,'$.zone_id')=?"
        values.extend((ref, zone_id))
    query += " ORDER BY json_extract(j.payload,'$.source_origin.exported_at') DESC, j.updated DESC"
    return database.execute(query, values).fetchall()


def has_native_bundle(item, origin):
    files = origin.get('bundle', {}).get('files', [])
    extensions = {Path(file['name']).suffix.casefold() for file in files}
    return item['mode'] == 'paired' and origin.get('format') == 'idf+plt+hit' and {'.idf', '.plt', '.hit'} <= extensions


def source_scope(project, mdb, row):
    return (project.casefold(), mdb.casefold(), row.get('site', '').lstrip('/').casefold(),
            row.get('zone', '').lstrip('/').casefold())


def detach_pipeline_attempts(database, jobs):
    """Clear attempts for removed copies and any native ZONE they emptied."""
    keys, scopes = set(), defaultdict(set)
    for job in jobs:
        origin = job.get('source_origin') or {}
        if origin.get('kind') != 'pdms' or not origin.get('ref'):
            continue
        project, mdb = origin.get('project', ''), origin.get('mdb', '')
        project_id = job['project_id']
        keys.add(sync_key(project_id, project, mdb, origin['ref']))
        affected = scopes[project_id]
        scope = source_scope(project, mdb, origin)
        if all(scope):
            affected.add(scope)

    attempts = []
    for project_id, affected in scopes.items():
        origins = [json.loads(row['origin']) for row in native_jobs(database, project_id)]
        remaining = {source_scope(origin.get('project', ''), origin.get('mdb', ''), origin) for origin in origins}
        emptied = affected - remaining
        attempts.extend(row for row in project_attempts(database, project_id)
                        if row['id'] in keys or source_scope(row.get('pdms_project', ''), row.get('pdms_mdb', ''), row) in emptied)
    return remove_attempts(database, attempts)


def detach_node_attempts(database, project_id, site, zone=None):
    condition = "kind=? AND json_extract(payload,'$.project_id')=? AND ltrim(json_extract(payload,'$.site'),'/')=? COLLATE NOCASE"
    values = [KIND, project_id, site.lstrip('/')]
    if zone is not None:
        condition += " AND ltrim(json_extract(payload,'$.zone'),'/')=? COLLATE NOCASE"
        values.append(zone.lstrip('/'))
    attempts = [json.loads(row[0]) for row in database.execute('SELECT payload FROM entities WHERE ' + condition, values)]
    return remove_attempts(database, attempts)


def cleanup_attempt_logs(store, attempts):
    from app.services.pipelines import cleanup

    for row in attempts:
        store.directory(row['id'])
        root = store.root/'pdms-source'
        cleanup(root/row['project_id']/row['id'], root)


def recover_syncs(store):
    for row in store.entities(KIND):
        if row['status'] == 'syncing':
            store.put_entity(KIND, row['id'], dict(row, status='failed', phase='',
                error='服务重启中断了同步，请重新同步。', finished_at=timestamp()))


class PdmsSyncState:
    def __init__(self, store, project):
        self.store, self.project = store, project
        source = project.get('pdms_source') or {}
        self.source = (source.get('project', '').casefold(), source.get('mdb', '').casefold())

    def key(self, ref):
        return sync_key(self.project['id'], *self.source, ref)

    def records(self):
        with self.store.connection() as db:
            rows = project_attempts(db, self.project['id'])
        return {row['ref']: row for row in rows if self.matches(row)}

    def matches(self, row):
        return (row.get('pdms_project', '').casefold(), row.get('pdms_mdb', '').casefold()) == self.source

    def matches_origin(self, origin):
        return (origin.get('project', '').casefold(), origin.get('mdb', '').casefold()) == self.source

    def replaced_jobs(self, ref, zone_id, drawings, branch_errors):
        with self.store.connection() as db:
            rows = native_jobs(db, self.project['id'], ref=ref, zone_id=zone_id)
        previous = [(item, json.loads(item['origin'])) for item in rows]
        previous = [(item, origin) for item, origin in previous if self.matches_origin(origin)]
        if branch_errors:
            succeeded = {origin['branch']['ref'] for _, origin in drawings}
            if any(not item['deleted_at'] and has_native_bundle(item, origin)
                   and (origin.get('branch') or {}).get('ref') not in succeeded for item, origin in previous):
                raise InputError(f'本次支路出图不完整，已保留上次同步的数据。\n\n{branch_errors}')
        return tuple(item['id'] for item, _ in previous)

    def available(self):
        with self.store.connection() as db:
            rows = native_jobs(db, self.project['id'])
        result, task_ids = {}, {}
        for item in rows:
            origin = json.loads(item['origin'])
            if not self.matches_origin(origin):
                continue
            ref = origin.get('ref')
            if not ref:
                continue
            complete = has_native_bundle(item, origin)
            pages = origin.get('bundle', {}).get('pages', 0)
            if ref not in result:
                task_ids[ref] = item['task_id']
                result[ref] = dict(job_id=item['id'], last_synced_at=origin.get('exported_at'), available=complete, pages=pages)
                if origin.get('branch'):
                    result[ref].update(branches=int(complete), branch_count=origin['branch_count'])
            elif origin.get('branch') and task_ids[ref] == item['task_id'] and 'branches' in result[ref] and complete:
                result[ref]['branches'] += 1
                result[ref]['pages'] += pages
                result[ref]['available'] = True
        return result

    def current_records(self, available, attempts=None):
        records = self.records() if attempts is None else attempts.copy()
        removed = [row for ref, row in records.items() if ref not in available and row['status'] in {'synced', 'partial'}]
        for row in removed:
            records.pop(row['ref'])
        if not removed:
            return records

        # Older versions left failed attempts behind even after their local
        # SITE/ZONE was removed. A missing successful import is proof that the
        # local subtree had existed. Compare it with the current node lifetime.
        with self.store.connection() as db:
            nodes = [json.loads(row[0]) for row in db.execute("SELECT payload FROM entities WHERE kind IN ('drawing-site','drawing-zone') "
                "AND json_extract(payload,'$.project_id')=?", (self.project['id'],))]
        names = {row['id']: row['name'].casefold() for row in nodes if not row.get('site_id')}
        sites = {names[row['id']]: row['created_at'] for row in nodes if row['id'] in names}
        zones = {(names[row['site_id']], row['name'].casefold()): row['created_at']
                 for row in nodes if row.get('site_id') in names}

        def scope(row):
            return tuple(row.get(field, '').lstrip('/').casefold() for field in ('site','zone'))

        removed_scopes = {scope(row) for row in removed}
        removed_sites = {site for site, _ in removed_scopes}
        for ref, row in list(records.items()):
            if ref in available or row['status'] != 'failed' or row.get('batch_id'):
                continue
            site, zone = scope(row)
            finished = row.get('finished_at') or row.get('attempted_at') or ''
            site_removed = site in removed_sites and (site not in sites or finished < sites[site])
            zone_removed = (site, zone) in removed_scopes and ((site, zone) not in zones or finished < zones[(site, zone)])
            if site_removed or zone_removed:
                del records[ref]
        return records

    def reconcile_removed(self):
        """Retire old attempts before a new sync can replace the deletion evidence."""
        with self.store.lock:
            attempts = self.records()
            current = self.current_records(self.available(), attempts)
            retired = [row for ref, row in attempts.items() if ref not in current]
            if retired:
                with self.store.connection() as db:
                    remove_attempts(db, retired)
                cleanup_attempt_logs(self.store, retired)
            return current

    def listing(self, inventory=None):
        available = self.available()
        records = self.current_records(available)
        refs = [row['ref'] for row in inventory] if inventory is not None else sorted(records.keys() | available.keys())
        result = {}
        for ref in refs:
            row, current = records.get(ref, {}), available.get(ref, {})
            status = row.get('status')
            if status not in {'syncing', 'failed'}:
                if current.get('available'):
                    status = 'partial' if current.get('branches', 0) < current.get('branch_count', 0) else 'synced'
                else:
                    status = 'incomplete' if current else 'pending'
            result[ref] = dict(status=status, phase=row.get('phase', ''), error=row.get('error', ''), batch_id=row.get('batch_id'),
                attempted_at=row.get('attempted_at'), finished_at=row.get('finished_at'),
                log_available=bool(row) and self.log_path(ref).is_file(), **current)
        return result

    def begin(self, rows):
        with self.store.lock:
            attempts = self.reconcile_removed()
            if any(row['status'] == 'syncing' for row in attempts.values()):
                raise ConflictError('该项目正在同步，请等待完成后再重试。')
            for row in rows:
                self.log_path(row['ref']).unlink(missing_ok=True)
            started = timestamp()
            batch = uuid.uuid4().hex
            with self.store.connection() as db:
                for row in rows:
                    value = self.record(row, attempts.get(row['ref'], {}), status='syncing', phase='queued',
                                        error='', attempted_at=started, finished_at=None, batch_id=batch)
                    self.store.write_entity(db, KIND, value['id'], value)

    def record(self, row, previous, **changes):
        return {**previous, **{key: value for key, value in row.items() if key != 'branches'},
                **changes, 'id': self.key(row['ref']), 'project_id': self.project['id'],
                'pdms_project': self.source[0], 'pdms_mdb': self.source[1]}

    def update(self, row, **changes):
        key = self.key(row['ref'])
        with self.store.lock:
            previous = self.store.entity(KIND, key, {})
            return self.store.put_entity(KIND, key, self.record(row, previous, **changes))

    def log_path(self, ref):
        return self.store.root/'pdms-source'/self.project['id']/self.key(ref)/'engine.log'

    def save_log(self, ref, directory):
        source = directory/'engine.log'
        if source.is_file():
            target = self.log_path(ref)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())

    def log(self, ref):
        if ref not in self.current_records(self.available()) or not self.log_path(ref).is_file():
            raise InputError('本条管线暂无引擎日志，请重新同步后查看。')
        return self.log_path(ref)
