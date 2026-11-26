"""Project -> SITE -> ZONE -> current pipeline."""
import json
import math
import uuid
from app.domain.models import InputError
from app.services.paging import entity_page,search_value
from app.services.pipelines import cleanup_retired, require_retirable, retire_records, whole_pipeline_filter
from app.services.storage import timestamp


class DrawingTree:
    def __init__(self,store,projects):self.store,self.projects=store,projects

    def site(self,key):
        self.store.directory(key)
        return self.store.entity('drawing-site',key)

    def zone(self,key):
        self.store.directory(key)
        return self.store.entity('drawing-zone',key)

    def create(self,kind,name,*,project_id='',site_id=''):
        name=name.strip()
        if not name or len(name)>100 or any(ord(c)<32 or c == '\\' for c in name):
            raise InputError('名称需为1至100个字符，不能包含换行或反斜杠。')
        if kind=='site':
            project=self.projects.get(project_id)
        else:
            parent=self.site(site_id);project_id=parent['project_id'];project=self.projects.get(project_id)
        if not project['enabled']:raise InputError('该项目已停用。')
        with self.store.lock:
            self.projects.get(project_id)
            field,value=('project_id',project_id) if kind=='site' else ('site_id',site_id)
            with self.store.connection() as db:
                siblings=db.execute("SELECT payload FROM entities WHERE kind=? AND json_extract(payload,?)=?",
                                    ('drawing-'+kind,'$.'+field,value)).fetchall()
            if any(json.loads(row[0])['name'].casefold()==name.casefold() for row in siblings):
                raise InputError('同一级下名称已存在。')
            record={'id':uuid.uuid4().hex,'name':name,'project_id':project_id,'created_at':timestamp()}
            if kind=='zone':record['site_id']=site_id
            return self.store.put_entity('drawing-'+kind,record['id'],record)

    def sites(self,project_id,page=1,limit=100):
        self.projects.get(project_id,include_deleted=True)
        return entity_page(self.store,'drawing-site',condition="json_extract(payload,'$.project_id')=?",values=[project_id],page=page,limit=limit,
                           order="json_extract(payload,'$.name') COLLATE NOCASE,id")

    def zones(self,site_id,page=1,limit=100):
        self.site(site_id)
        return entity_page(self.store,'drawing-zone',condition="json_extract(payload,'$.site_id')=?",values=[site_id],page=page,limit=limit,
                           order="json_extract(payload,'$.name') COLLATE NOCASE,id")

    def binding(self,zone_id,project_id):
        if not zone_id:return {}
        zone=self.zone(zone_id);site=self.site(zone['site_id'])
        if zone['project_id']!=project_id:raise InputError('ZONE 不属于所选项目。')
        return {'site_id':site['id'],'zone_id':zone['id'],'site_name':site['name'],'zone_name':zone['name']}

    def pipelines(self,zone_id,search='',page=1,limit=20,selected_id=''):
        self.zone(zone_id)
        # Rank also handles legacy duplicates until that pipeline is imported again.
        base=f"""WITH ranked AS (
            SELECT j.id,j.updated,j.payload,ROW_NUMBER() OVER (
                PARTITION BY json_extract(j.payload,'$.name') COLLATE NOCASE
                ORDER BY json_extract(j.payload,'$.created_at') DESC,j.id DESC) AS position
            FROM jobs j JOIN entities t ON t.kind='drawing-task' AND t.id=json_extract(j.payload,'$.task_id')
            WHERE json_extract(j.payload,'$.zone_id')=? AND json_extract(t.payload,'$.deleted_at') IS NULL
              AND {whole_pipeline_filter('j.payload')}
        ) """
        where='position=1';values=[zone_id]
        if search.strip():
            where += " AND json_extract(payload,'$.name') LIKE ? ESCAPE '\\'"
            values.append(search_value(search))
        with self.store.connection() as db:
            if selected_id and not search.strip():
                focus=db.execute(base+"SELECT row_no FROM (SELECT id,ROW_NUMBER() OVER (ORDER BY json_extract(payload,'$.name') COLLATE NOCASE,id) AS row_no FROM ranked WHERE position=1) WHERE id=?",[zone_id,selected_id]).fetchone()
                if focus:page=math.ceil(focus[0]/limit)
            total=db.execute(base+'SELECT COUNT(*) FROM ranked WHERE '+where,values).fetchone()[0]
            pages=max(1,math.ceil(total/limit));page=min(page,pages)
            rows=db.execute(base+'SELECT payload FROM ranked WHERE '+where+" ORDER BY json_extract(payload,'$.name') COLLATE NOCASE LIMIT ? OFFSET ?",
                            [*values,limit,(page-1)*limit]).fetchall()
        fields=('id','name','task_id','source_path','status','revision','created_at','zone_id','site_id','project_id','hierarchy')
        return {'items':[{k:json.loads(row[0]).get(k) for k in fields} for row in rows],
                'total':total,'filtered':total,'page':page,'limit':limit,'pages':pages}

    def delete(self,kind,key):
        from app.services.pdms_sync_state import cleanup_attempt_logs, detach_node_attempts

        with self.store.lock:
            legacy = []
            with self.store.connection() as db:
                if kind=='site':
                    site,zone=self.site(key),None
                    count=db.execute("SELECT COUNT(*) FROM entities WHERE kind='drawing-zone' AND json_extract(payload,'$.site_id')=?",(key,)).fetchone()[0]
                else:
                    node=self.zone(key)
                    site,zone=self.site(node['site_id']),node['name']
                    scope = "json_extract(payload,'$.zone_id')=?"
                    count = db.execute(f'SELECT COUNT(*) FROM jobs WHERE {scope} AND {whole_pipeline_filter()}', (key,)).fetchone()[0]
                    if not count:
                        ids = [row[0] for row in db.execute(
                            f'SELECT id FROM jobs WHERE {scope} AND NOT ({whole_pipeline_filter()})', (key,))]
                        legacy = require_retirable(self.store, ids)
                if count:raise InputError('该节点仍有下级节点或管线，请先删除下级。')
                attempts=detach_node_attempts(db,site['project_id'],site['name'],zone)
                retire_records(self.store, db, legacy)
                db.execute('DELETE FROM entities WHERE kind=? AND id=?',('drawing-'+kind,key))
            cleanup_retired(self.store, legacy)
            cleanup_attempt_logs(self.store,attempts)
        return {'deleted':True}
