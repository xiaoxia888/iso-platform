"""Last native synchronization state, independent of drawing/annotation status."""
import hashlib
import json
from pathlib import Path

from app.domain.models import ConflictError, InputError
from app.services.storage import timestamp

KIND = 'pdms-pipeline-sync'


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
        return hashlib.sha256(json.dumps([self.project['id'], *self.source, ref]).encode()).hexdigest()[:32]

    def records(self):
        with self.store.connection() as db:
            rows = db.execute("SELECT payload FROM entities WHERE kind=? AND json_extract(payload,'$.project_id')=?",
                              (KIND, self.project['id'])).fetchall()
        return {row['ref']: row for item in rows if self.matches(row := json.loads(item['payload']))}

    def matches(self, row):
        return (row.get('pdms_project', '').casefold(), row.get('pdms_mdb', '').casefold()) == self.source

    def available(self):
        # Read only synchronization fields; thousands of weld tables stay in SQLite.
        with self.store.connection() as db:
            rows = db.execute("SELECT id,json_extract(payload,'$.source_origin') AS origin,"
                "json_extract(payload,'$.mode') AS mode FROM jobs WHERE json_extract(payload,'$.project_id')=? "
                "AND json_extract(payload,'$.source_origin.kind')='pdms' ORDER BY updated DESC",
                (self.project['id'],)).fetchall()
        result = {}
        for item in rows:
            origin = json.loads(item['origin'])
            if (origin.get('project', '').casefold(), origin.get('mdb', '').casefold()) != self.source:
                continue
            ref = origin.get('ref')
            if not ref or ref in result:
                continue
            files = origin.get('bundle', {}).get('files', [])
            extensions = {Path(file['name']).suffix.casefold() for file in files}
            complete = item['mode'] == 'paired' and origin.get('format') == 'idf+plt+hit' and {'.idf', '.plt', '.hit'} <= extensions
            result[ref] = dict(job_id=item['id'], last_synced_at=origin.get('exported_at'), available=complete,
                               pages=origin.get('bundle', {}).get('pages', 0))
        return result

    def listing(self, inventory=None):
        records, available = self.records(), self.available()
        refs = [row['ref'] for row in inventory] if inventory is not None else sorted(records.keys() | available.keys())
        result = {}
        for ref in refs:
            row, current = records.get(ref, {}), available.get(ref, {})
            status = row.get('status')
            if status not in {'syncing', 'failed'}:
                status = 'synced' if current.get('available') else 'incomplete' if current else 'pending'
            result[ref] = dict(status=status, phase=row.get('phase', ''), error=row.get('error', ''),
                attempted_at=row.get('attempted_at'), finished_at=row.get('finished_at'),
                log_available=self.log_path(ref).is_file(), **current)
        return result

    def begin(self, rows):
        with self.store.lock:
            if any(row['status'] == 'syncing' for row in self.records().values()):
                raise ConflictError('该项目正在同步，请等待完成后再重试。')
            for row in rows:
                self.update(row, status='syncing', phase='queued', error='', attempted_at=timestamp(), finished_at=None)
                self.log_path(row['ref']).unlink(missing_ok=True)

    def update(self, row, **changes):
        key = self.key(row['ref'])
        previous = self.store.entity(KIND, key, {})
        value = dict(previous, **row, **changes, id=key, project_id=self.project['id'],
                     pdms_project=self.source[0], pdms_mdb=self.source[1])
        return self.store.put_entity(KIND, key, value)

    def log_path(self, ref):
        return self.store.root/'pdms-source'/self.project['id']/self.key(ref)/'engine.log'

    def save_log(self, ref, directory):
        source = directory/'engine.log'
        if source.is_file():
            target = self.log_path(ref)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())

    def log(self, ref):
        if ref not in self.records() or not self.log_path(ref).is_file():
            raise InputError('本条管线暂无引擎日志，请重新同步后查看。')
        return self.log_path(ref)
