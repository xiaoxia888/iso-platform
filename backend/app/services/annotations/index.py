"""An index of the current object states, updated in the job transaction."""
import json
from .catalog import projection_version,project_objects


def ensure_annotation_schema(database):
    database.execute('''CREATE TABLE IF NOT EXISTS annotation_objects (
        id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        task_id TEXT NOT NULL, object_type TEXT NOT NULL, object_id TEXT NOT NULL,
        pipeline TEXT NOT NULL, number TEXT NOT NULL, code TEXT NOT NULL, severity TEXT NOT NULL,
        payload TEXT NOT NULL)''')
    database.execute('CREATE INDEX IF NOT EXISTS annotation_task ON annotation_objects(task_id,code,object_type,id)')
    database.execute('CREATE INDEX IF NOT EXISTS annotation_job ON annotation_objects(job_id,id)')
    database.execute('''CREATE TABLE IF NOT EXISTS annotation_summaries (
        job_id TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE, version INTEGER NOT NULL,
        payload TEXT NOT NULL)''')
    # Side tables are safe to rebuild; historical jobs keep versions and dates.
    last_id=''
    version=projection_version()
    while True:
        rows=database.execute('''SELECT j.id,j.payload FROM jobs j LEFT JOIN annotation_summaries a ON a.job_id=j.id
                                 WHERE j.id>? AND (a.job_id IS NULL OR a.version<>?)
                                 ORDER BY j.id LIMIT 25''',(last_id,version)).fetchall()
        if not rows:break
        for row in rows:sync_annotations(database,json.loads(row['payload']))
        last_id=rows[-1]['id']


def sync_annotations(database,job):
    objects,summary=project_objects(job)
    database.execute('DELETE FROM annotation_objects WHERE job_id=?',(job['id'],))
    database.executemany('INSERT INTO annotation_objects VALUES(?,?,?,?,?,?,?,?,?,?)',
        [(r['id'],job['id'],r['task_id'],r['object_type'],str(r['object_id']),r['pipeline'],str(r['number']),
          r['code'],r['severity'],json.dumps(r,ensure_ascii=False)) for r in objects])
    database.execute('''INSERT INTO annotation_summaries VALUES(?,?,?) ON CONFLICT(job_id)
                        DO UPDATE SET version=excluded.version,payload=excluded.payload''',
                     (job['id'],projection_version(),json.dumps(summary,ensure_ascii=False)))
