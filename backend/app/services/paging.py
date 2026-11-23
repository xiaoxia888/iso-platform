"""Shared SQLite paging for management screens; filter before LIMIT/OFFSET."""
import json
import math


def search_value(value):
    return '%'+value.strip().replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')+'%'


def page_query(store, source, parameters, *, page=1, limit=10, columns='payload', order='updated DESC,id'):
    with store.connection() as database:
        total = database.execute('SELECT COUNT(*) FROM '+source, parameters).fetchone()[0]
        pages = max(1, math.ceil(total/limit))
        page = min(page, pages)
        rows = database.execute('SELECT '+columns+' FROM '+source+' ORDER BY '+order+' LIMIT ? OFFSET ?',
                                [*parameters, limit, (page-1)*limit]).fetchall()
    return {'items': [dict(row) for row in rows], 'total': total, 'filtered': total,
            'page': page, 'limit': limit, 'pages': pages}


def entity_page(store, kind, *, search='', fields=('name',), condition='', values=(), page=1, limit=10, order='updated DESC,id'):
    source, parameters = 'entities WHERE kind=?', [kind]
    if search.strip():
        source += ' AND ('+' OR '.join("CAST(json_extract(payload,'$."+field+"') AS TEXT) LIKE ? ESCAPE '\\'" for field in fields)+')'
        parameters.extend([search_value(search)]*len(fields))
    if condition:
        source += ' AND ('+condition+')'
        parameters.extend(values)
    result = page_query(store, source, parameters, page=page, limit=limit, order=order)
    result['items'] = [json.loads(row['payload']) for row in result['items']]
    return result
