from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from threading import RLock

from app.domain.models import InputError
from app.services.annotations.index import ensure_annotation_schema,sync_annotations


ENTITY_TABLE_SQL = (
    'CREATE TABLE IF NOT EXISTS entities (kind TEXT NOT NULL, id TEXT NOT NULL, '
    'updated TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(kind,id))'
)


def timestamp():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, root: Path, *, read_only=False):
        self.root = root.resolve()
        self.read_only = read_only
        self.lock = RLock()
        if read_only:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        with self.connection() as database:
            database.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, updated TEXT NOT NULL, payload TEXT NOT NULL)')
            database.execute(ENTITY_TABLE_SQL)
            database.execute("""
                CREATE TABLE IF NOT EXISTS material_number_counters (
                    project_id TEXT NOT NULL, code TEXT NOT NULL,
                    last_number INTEGER NOT NULL, PRIMARY KEY (project_id, code)
                )
            """)
            database.execute("CREATE INDEX IF NOT EXISTS jobs_project_index ON jobs(json_extract(payload,'$.project_id'))")
            database.execute("CREATE INDEX IF NOT EXISTS jobs_project_updated ON jobs(json_extract(payload,'$.project_id'),updated)")
            database.execute("CREATE INDEX IF NOT EXISTS jobs_task_index ON jobs(json_extract(payload,'$.task_id'))")
            database.execute("CREATE INDEX IF NOT EXISTS jobs_zone_index ON jobs(json_extract(payload,'$.zone_id'))")
            database.execute("CREATE INDEX IF NOT EXISTS entities_site_index ON entities(kind,json_extract(payload,'$.site_id'))")
            database.execute("CREATE INDEX IF NOT EXISTS entities_project_index ON entities(kind,json_extract(payload,'$.project_id'))")
            ensure_annotation_schema(database)

    @contextmanager
    def connection(self, *, serial_stream=False):
        # A streaming iterator runs sequentially but may resume on another worker.
        path = self.root/'jobs.sqlite'
        database = sqlite3.connect(path.as_uri()+'?mode=ro' if self.read_only else path,
                                   uri=self.read_only, timeout=15, check_same_thread=not serial_stream)
        database.row_factory = sqlite3.Row
        database.execute('PRAGMA foreign_keys=ON')
        try:
            with database:
                yield database
        finally:
            database.close()

    def directory(self, job_id):
        if not re.fullmatch(r'[a-f0-9]{32}', job_id):
            raise InputError('任务编号无效。')
        return self.root/'jobs'/job_id

    def save(self, job):
        self.save_many([job])
        return job

    def save_many(self, jobs):
        """Publish a completed multi-pipeline calculation in one transaction."""
        with self.lock, self.connection() as database:
            self.write_jobs(database, jobs)
        return jobs

    def write_jobs(self, database, jobs):
        for job in jobs:
            job['updated_at'] = timestamp()
            database.execute('INSERT INTO jobs VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET updated=excluded.updated,payload=excluded.payload',
                             (job['id'], job['updated_at'], json.dumps(job, ensure_ascii=False)))
            sync_annotations(database,job)

    def get(self, job_id):
        self.directory(job_id)
        with self.connection() as database:
            row = database.execute('SELECT payload FROM jobs WHERE id=?', (job_id,)).fetchone()
        if row is None:
            raise InputError('找不到该任务。')
        return json.loads(row['payload'])

    def list(self):
        with self.connection() as database:
            rows = database.execute('SELECT payload FROM jobs ORDER BY updated DESC').fetchall()
        return [json.loads(row['payload']) for row in rows]

    def mutate(self, job_id, callback):
        with self.lock:
            job = self.get(job_id)
            callback(job)
            return self.save(job)

    def task_jobs(self, task_id, *, detail=True):
        with self.connection() as database:
            column = 'payload' if detail else "json_remove(payload,'$.welds','$.materials','$.imported_rows','$.engine_audit','$.events','$.component_objects') AS payload"
            rows = database.execute("SELECT "+column+" FROM jobs WHERE json_extract(payload,'$.task_id')=? ORDER BY json_extract(payload,'$.source_path'),id", (task_id,)).fetchall()
        return [json.loads(row['payload']) for row in rows]

    def attach_task(self, job_id, task_id):
        with self.lock, self.connection() as database:
            database.execute("UPDATE jobs SET payload=json_set(payload,'$.task_id',?) WHERE id=?", (task_id,job_id))
            database.execute('UPDATE annotation_objects SET task_id=?,payload=json_set(payload,\'$.task_id\',?) WHERE job_id=?',(task_id,task_id,job_id))

    def entities(self, kind):
        with self.connection() as database:
            return [json.loads(row['payload']) for row in database.execute('SELECT payload FROM entities WHERE kind=? ORDER BY updated DESC,id', (kind,))]

    def entity(self, kind, key, default=None):
        with self.connection() as database:
            row = database.execute('SELECT payload FROM entities WHERE kind=? AND id=?', (kind, key)).fetchone()
        if row is None:
            if default is not None:
                return default
            raise InputError('找不到对应记录，请刷新后重试。')
        return json.loads(row['payload'])

    def put_entity(self, kind, key, value):
        with self.lock, self.connection() as database:
            self.write_entity(database, kind, key, value)
        return value

    def write_entity(self, database, kind, key, value):
        database.execute('INSERT INTO entities VALUES(?,?,?,?) ON CONFLICT(kind,id) DO UPDATE SET updated=excluded.updated,payload=excluded.payload',
                         (kind, key, timestamp(), json.dumps(value, ensure_ascii=False)))
