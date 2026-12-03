"""Export the reusable configuration in a workspace for new desktop installs."""
import argparse
from base64 import b64encode
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from app.services.materials import SEEDS, SIZES
from app.services.pdms_templates import KIND as PDMS_TEMPLATE_KIND, template_content
from app.services.storage import ENTITY_TABLE_SQL


CONFIGURATION_FILENAME = 'configuration.sqlite'
CONFIGURATION_MARKER = 'desktop-initial-configuration'
MATERIAL_METADATA = "kind = 'meta' AND id IN ('materials-seed-v1', 'materials-version', 'material-match-protocol')"
CONFIGURATION_ROWS = f"""
    SELECT kind, id, updated,
           CASE WHEN kind = 'native-material' THEN json_remove(payload, '$.source')
                ELSE payload END
    FROM entities
    WHERE kind IN ('material', 'native-material', 'dimension', 'pdms-template')
       OR (kind = 'drawing-profile' AND json_extract(payload, '$.deleted_at') IS NULL)
       OR ({MATERIAL_METADATA})
    ORDER BY kind, id
"""
INSERT_ENTITY = 'INSERT INTO entities (kind, id, updated, payload) VALUES (?, ?, ?, ?)'


def read_only(path):
    return sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=15)


def export_configuration(source: Path, destination: Path):
    if destination.exists():
        raise FileExistsError(f'配置数据库已存在：{destination}')
    with closing(read_only(source)) as workspace, closing(sqlite3.connect(destination)) as target, target:
        target.execute(ENTITY_TABLE_SQL)
        target.executemany(INSERT_ENTITY, configuration_rows(workspace, source.parent))
        return dict(target.execute("SELECT kind, count(*) FROM entities WHERE kind <> 'meta' GROUP BY kind"))


def configuration_rows(workspace, root):
    for kind, key, updated, payload in workspace.execute(CONFIGURATION_ROWS):
        if kind == PDMS_TEMPLATE_KIND:
            record = json.loads(payload)
            data = template_content(root, record)
            record.update(size=len(data), data=b64encode(data).decode('ascii'))
            payload = json.dumps(record, ensure_ascii=False)
        yield kind, key, updated, payload


def seed_configuration(store, source: Path):
    with store.lock, store.connection() as workspace:
        # Decide whether to seed and insert the configuration in the same transaction.
        workspace.execute('BEGIN IMMEDIATE')
        if workspace.execute("SELECT 1 FROM entities WHERE kind = 'meta' AND id = ?", (CONFIGURATION_MARKER,)).fetchone():
            return
        _load_configuration(workspace, source)
        store.write_entity(workspace, 'meta', CONFIGURATION_MARKER, {'done': True})


def _load_configuration(workspace, source):
    if workspace.execute('SELECT 1 FROM jobs LIMIT 1').fetchone():
        return
    initialized = workspace.execute('SELECT 1 FROM entities LIMIT 1').fetchone() is not None
    if initialized and not _has_untouched_defaults(workspace):
        return
    with closing(read_only(source)) as seed:
        if initialized:
            # The legacy workspace already has a project bound to this profile.
            if not seed.execute("""
                SELECT 1 FROM entities
                WHERE kind = 'drawing-profile' AND id = 'default'
                  AND json_extract(payload, '$.enabled') = 1
                  AND json_extract(payload, '$.deleted_at') IS NULL
            """).fetchone():
                return
            workspace.execute(f"""
                DELETE FROM entities
                WHERE kind IN ('material', 'dimension', 'drawing-profile') OR ({MATERIAL_METADATA})
            """)
        workspace.executemany(INSERT_ENTITY, seed.execute(CONFIGURATION_ROWS))


def _has_untouched_defaults(workspace):
    counts = dict(workspace.execute("SELECT kind, count(*) FROM entities WHERE kind <> 'meta' GROUP BY kind"))
    if counts != {'material': len(SEEDS), 'dimension': len(SIZES), 'drawing-profile': 1, 'project': 1}:
        return False
    # The built-in materials each bump the revision once, followed by the match protocol.
    revision = workspace.execute("""
        SELECT json_extract(payload, '$.revision') FROM entities
        WHERE kind = 'meta' AND id = 'materials-version'
    """).fetchone()
    if revision is None or revision[0] != len(SEEDS) + 1:
        return False
    return workspace.execute("""
        SELECT count(*) FROM entities
        WHERE kind IN ('drawing-profile', 'project') AND id = 'default'
          AND json_extract(payload, '$.revision') = 1
          AND json_extract(payload, '$.enabled') = 1
          AND json_extract(payload, '$.deleted_at') IS NULL
          AND (kind = 'drawing-profile' OR json_extract(payload, '$.profile_id') = 'default')
    """).fetchone()[0] == 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Source workspace jobs.sqlite')
    parser.add_argument('destination', type=Path, help='New configuration.sqlite for the installer')
    args = parser.parse_args()
    counts = export_configuration(args.source, args.destination)
    print('Packaged configuration records ' + ', '.join(f'{kind}={count}' for kind, count in counts.items()))


if __name__ == '__main__':
    main()
