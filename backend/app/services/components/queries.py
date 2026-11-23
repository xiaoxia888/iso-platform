"""Server-paged object tables; all reads and exports stay in job/task scope."""
import io,json,math,csv
from app.domain.models import InputError
from app.services.paging import search_value
from .tables import COLUMNS,write_table


def object_scope(object_type,job_id='',task_id='',search=''):
    if object_type not in COLUMNS:raise InputError('无效元件表类型。')
    terms=["json_extract(o.value,'$.object_type')=?"];values=[object_type]
    if job_id:terms.append('j.id=?');values.append(job_id)
    if task_id:terms.append("json_extract(j.payload,'$.task_id')=?");values.append(task_id)
    if search.strip():terms.append("CAST(o.value AS TEXT) LIKE ? ESCAPE '\\'");values.append(search_value(search))
    return 'jobs j,json_each(j.payload,\'$.component_objects\') o WHERE '+' AND '.join(terms),values


def object_page(store,*,object_type,job_id,search='',page=1,limit=10):
    source,values=object_scope(object_type,job_id=job_id,search=search)
    with store.connection() as db:
        total=db.execute('SELECT COUNT(*) FROM '+source,values).fetchone()[0]
        pages=max(1,math.ceil(total/limit));page=min(page,pages)
        rows=db.execute("SELECT o.value FROM "+source+" ORDER BY json_extract(o.value,'$.sequence') LIMIT ? OFFSET ?",
                        [*values,limit,(page-1)*limit]).fetchall()
    from app.services.annotations.catalog import project_objects
    annotations={r['object_id']:r for r in project_objects(store.get(job_id))[0] if r['object_type']==object_type}
    return {'items':[dict(json.loads(r[0]),annotation=annotations.get(json.loads(r[0])['object_id'])) for r in rows],'total':total,'filtered':total,'page':page,'limit':limit,
            'pages':pages,'columns':COLUMNS[object_type]}


def object_csv(store,object_type,**scope):
    source,values=object_scope(object_type,**scope)
    source+=" AND json_extract(o.value,'$.enabled')=1 AND json_extract(o.value,'$.number')!=''"
    stream=io.StringIO(newline='');yield '\ufeff'
    write_table(stream,object_type,[]);yield stream.getvalue();stream.seek(0);stream.truncate()
    with store.connection(serial_stream=True) as db:
        cursor=db.execute("SELECT o.value FROM "+source+" ORDER BY json_extract(j.payload,'$.name'),json_extract(o.value,'$.sequence')",values)
        writer=csv.writer(stream)
        for value in cursor:
            row=json.loads(value[0]);cells=row['cells']
            writer.writerow(["'"+str(cells.get(c,'')) if str(cells.get(c,'')).startswith(('=','+','-','@')) else cells.get(c,'') for c in COLUMNS[object_type]])
            yield stream.getvalue();stream.seek(0);stream.truncate()
