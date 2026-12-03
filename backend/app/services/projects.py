"""Engineering project identities and bindings to independently reusable profiles."""
import json
import uuid
from pydantic import BaseModel,ConfigDict,Field,field_validator,model_validator
from app.domain.models import InputError,ConflictError
from app.domain.rules import WeldRules
from app.domain.prefabrication import PrefabricationSettings
from app.domain.component_numbering import ComponentNumbering
from app.engines.iso_options import valid_option_name
from app.services.profiles import DrawingProfiles,DrawingProfileInput,OPTION_FIELDS,clean_name
from app.services.profile_migration import migrate_profiles
from app.services.settings import IDENTITY
from app.services.storage import timestamp
from app.services.paging import entity_page
from app.services.pipelines import WHOLE_PIPELINE_TASK, whole_pipeline_filter


class PdmsSource(BaseModel):
    model_config=ConfigDict(extra='forbid')
    connection_id: str | None = Field(default=None, pattern=r'^(?:[a-f0-9]{32}|legacy-default)$')
    project:str|None=Field(default=None,pattern=r"^[A-Z0-9_-]{2,10}$")
    mdb:str|None=Field(default=None,max_length=100,pattern=r"^/[-A-Za-z0-9_/]+$")
    user:str=Field(default='SYSTEM',max_length=100,pattern=r"^[A-Za-z0-9_-]+$")
    options:str|None=Field(default=None,max_length=4096)
    option_name:str|None=Field(default=None,max_length=180)

    @field_validator('option_name')
    @classmethod
    def standard_option_name(cls, value):
        if value and not valid_option_name(value):
            raise ValueError('请选择 PDMS 工程中的标准出图选项文件。')
        return value or None

    @model_validator(mode='after')
    def has_source(self):
        if not self.connection_id and (not self.project or not self.mdb):
            raise ValueError('请选择本机 PDMS 连接。')
        return self

class ProjectInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    pdms_source:PdmsSource|None=None
    name:str=Field(min_length=1,max_length=100)
    description:str=Field(default='',max_length=2000)
    profile_id:str|None=Field(default=None,max_length=100)
    revision:int|None=Field(default=None,ge=1)
    enabled:bool=True
    # Compatibility inputs for older integrations. These are never stored on projects.
    drawing_template:str|None=None
    rules:WeldRules|None=None
    prefabrication:PrefabricationSettings|None=None
    component_numbering:ComponentNumbering|None=None


class Projects:
    def __init__(self,store,settings=None):
        self.store=store
        self.settings=settings
        if not store.read_only:
            migrate_profiles(store)
        self.profiles=DrawingProfiles(store)
        if store.read_only:
            return
        seeded = store.entity('meta', 'default-project-seeded', {}).get('done')
        if not seeded:
            if not store.entities('project') and (profile_id := self.profiles.default_id()):
                self.save(ProjectInput(name='默认项目', profile_id=profile_id), key='default')
            store.put_entity('meta', 'default-project-seeded', {'done': True})

    def present(self,row,profiles=None):
        profile=profiles[row['profile_id']] if profiles is not None else self.profiles.get(row['profile_id'],include_deleted=True)
        # Resolved option aliases retain API compatibility; SQLite holds only profile_id.
        return dict(row,profile_name=profile['name'],profile_revision=profile['revision'],profile_enabled=profile['enabled'],
                    profile_deleted=bool(profile.get('deleted_at')),pdms_template_id=profile.get('pdms_template_id'),
                    **{field:profile[field] for field in OPTION_FIELDS})

    def list(self,include_deleted=False):
        profiles={r['id']:r for r in self.profiles.list(include_deleted=True)}
        return [self.present(r,profiles) for r in self.store.entities('project') if not r.get('deleted_at')]

    def page(self,search='',status='all',page=1,limit=10):
        condition="json_extract(payload,'$.deleted_at') IS NULL";values=[]
        if status in {'enabled','disabled'}:condition+=" AND json_extract(payload,'$.enabled')=?";values.append(status=='enabled')
        result=entity_page(self.store,'project',search=search,fields=('name','description'),condition=condition,values=values,page=page,limit=limit)
        profiles={r['id']:r for r in self.profiles.list(include_deleted=True)}
        ids=[r['id'] for r in result['items']]
        maps={kind:{} for kind in ['jobs','tasks','sites','zones']}
        if ids:
            marker=','.join('?' for _ in ids)
            with self.store.connection() as db:
                categories = [('jobs', 'jobs', f'{whole_pipeline_filter()} AND '),
                              ('tasks', 'entities', f"kind='drawing-task' AND json_extract(payload,'$.deleted_at') IS NULL AND {WHOLE_PIPELINE_TASK} AND "),
                              ('sites', 'entities', "kind='drawing-site' AND "),
                              ('zones', 'entities', "kind='drawing-zone' AND ")]
                for key,source,extra in categories:
                    query="SELECT json_extract(payload,'$.project_id') AS project_id,COUNT(*) AS count FROM "+source+' WHERE '+extra+"json_extract(payload,'$.project_id') IN ("+marker+') GROUP BY project_id'
                    maps[key]={r['project_id']:r['count'] for r in db.execute(query,ids)}
        result['items']=[dict(self.present(r,profiles),job_count=maps['jobs'].get(r['id'],0),task_count=maps['tasks'].get(r['id'],0),site_count=maps['sites'].get(r['id'],0),zone_count=maps['zones'].get(r['id'],0)) for r in result['items']]
        return result

    def get(self,key,include_deleted=False):
        row=self.store.entity('project',key)
        if row.get('deleted_at'):raise InputError('项目已删除。')
        return self.present(row)

    def _legacy_profile(self,payload,old,key):
        options=payload.model_dump(include=set(OPTION_FIELDS),exclude_none=True)
        if payload.rules is not None:
            options['rules'] = payload.rules
        if not options:
            profile_id = payload.profile_id or old.get('profile_id') or self.profiles.default_id()
            if not profile_id:
                raise InputError('请先启用一套出图配置。')
            return profile_id
        if payload.profile_id:raise InputError('项目只绑定出图配置，请到出图配置菜单维护规则。')
        profile=self.profiles.get(old['profile_id']) if old else None
        if profile and self.profiles.counts([profile['id']]).get(profile['id'],0)>1:
            raise InputError('此配置由多个项目共用，请在出图配置菜单修改，或先绑定独立配置。')
        if profile:
            values={k:v for k,v in profile.items() if k in DrawingProfileInput.model_fields}
            values.update(options)
            return self.profiles.save(DrawingProfileInput(**values),profile['id'])['id']
        base=payload.name.strip()[:85]+'出图配置';name=base;index=2
        used={r['name'].casefold() for r in self.profiles.list()}
        while name.casefold() in used:name=base[:85]+f'（{index}）';index+=1
        return self.profiles.save(DrawingProfileInput(name=name,**options),key=key)['id']

    def save(self,payload,key=None):
        name=clean_name(payload.name,'项目')
        source = payload.pdms_source.model_dump() if payload.pdms_source else None
        with self.store.lock:
            old=self.store.entity('project',key,{}) if key else {}
            if key and not old and self.store.entity('meta', 'default-project-seeded', {}).get('done'):
                raise InputError('项目不存在或已删除。')
            if old.get('deleted_at'):raise InputError('项目已删除。')
            if old and payload.revision!=old['revision']:raise ConflictError('项目已变化，请刷新后再保存。')
            if source is not None:
                connection = source.get('connection_id')
                previous = old.get('pdms_source') or {}
                if not connection:
                    del source['connection_id']
                elif any(source.get(field) != previous.get(field) for field in ('connection_id', *IDENTITY)):
                    if self.settings is None:
                        raise InputError('本机 PDMS 连接不可用。')
                    source.update(self.settings.connection_identity(connection))
            if any(r['id']!=key and r['name'].casefold()==name.casefold() for r in self.list()):raise InputError('项目名称已存在。')
            key=key or uuid.uuid4().hex
            profile_id=self._legacy_profile(payload,old,key)
            profile=self.profiles.get(profile_id)
            if not profile['enabled']:raise InputError('所选出图配置已停用，请选择启用的配置。')
            row={'pdms_source':source,'id':key,'name':name,'description':payload.description,'profile_id':profile_id,'enabled':payload.enabled,
                 'revision':old.get('revision',0)+1,'created_at':old.get('created_at',timestamp()),'updated_at':timestamp()}
            return self.present(self.store.put_entity('project',key,row))

    def delete(self,key,revision):
        with self.store.lock:
            row=self.store.entity('project',key)
            if row.get('deleted_at'):raise InputError('项目已删除。')
            if row['revision']!=revision:raise ConflictError('项目已变化，请刷新后再删除。')
            from app.services.project_deletion import delete_project
            return delete_project(self.store, row)

    def migrate(self):
        if self.store.entity('meta','project-migration-v1',{}).get('done'):return
        fingerprints={self.fingerprint(p['rules'],p['drawing_template']):p for p in self.list()}
        for job in reversed(self.store.list()):
            if job.get('project_id'):continue
            signature=self.fingerprint(job['rules'],job.get('drawing_template','source'))
            if signature not in fingerprints:
                fingerprints[signature]=self.save(ProjectInput(name=f'历史项目 {len(fingerprints)}',rules=WeldRules.model_validate(job['rules']),drawing_template=job.get('drawing_template','source')))
            project=fingerprints[signature]
            job.update(project_id=project['id'],project_name=project['name'],project_revision=project['revision'],
                       profile_id=project['profile_id'],profile_name=project['profile_name'],profile_revision=project['profile_revision'])
            self.store.save(job)
        self.store.put_entity('meta','project-migration-v1',{'done':True})

    @staticmethod
    def fingerprint(rules,template):return json.dumps([WeldRules.model_validate(rules).model_dump(),template],sort_keys=True,ensure_ascii=False)
