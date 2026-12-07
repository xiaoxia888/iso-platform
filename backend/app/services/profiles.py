"""Reusable drawing rules. Projects bind profiles; profiles own all options."""
import uuid
from pydantic import BaseModel,ConfigDict,Field,model_validator
from app.domain.models import InputError,ConflictError
from app.domain.rules import DEFAULT_STOCK_CLEARANCES, WeldRules
from app.domain.templates import drawing_template
from app.domain.prefabrication import PrefabricationSettings
from app.domain.component_numbering import ComponentNumbering
from app.services.storage import timestamp
from app.services.paging import entity_page
from app.services.pdms_templates import is_synced_idf, template_record

OPTION_FIELDS=('drawing_template','rules','prefabrication','component_numbering')

def profile_snapshot(project):
    return {key:project[key] for key in ('profile_id','profile_name','profile_revision')}


def profile_changed(job, project):
    return (job.get('profile_id'), job.get('profile_revision')) != (project['profile_id'], project['profile_revision'])


def project_drawing_template(job, project, *, reset_override=False):
    if job['mode'] != 'restore' or is_synced_idf(job):
        return 'source'
    if reset_override or (not job.get('drawing_template_overridden') and profile_changed(job, project)):
        return project['drawing_template']
    return job.get('drawing_template', 'source')


class DrawingProfileInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    name:str=Field(min_length=1,max_length=100)
    description:str=Field(default='',max_length=2000)
    drawing_template:str='source'
    pdms_template_id:str|None=Field(default=None,max_length=100)
    rules:WeldRules=Field(default_factory=WeldRules)
    prefabrication:PrefabricationSettings=Field(default_factory=PrefabricationSettings)
    component_numbering:ComponentNumbering=Field(default_factory=ComponentNumbering)
    revision:int|None=Field(default=None,ge=1)
    enabled:bool=True

    @model_validator(mode='before')
    @classmethod
    def apply_new_profile_defaults(cls, values):
        if isinstance(values, dict) and values.get('revision') is None:
            rules = values.get('rules', {})
            if isinstance(rules, dict):
                defaults = DEFAULT_STOCK_CLEARANCES | {'threaded_weld_mode': 'explicit'}
                return dict(values, rules=defaults | rules)
        return values


def clean_name(value,label):
    value=value.strip()
    if not value or any(ord(c)<32 for c in value):raise InputError(label+'名称需要为非空单行文本。')
    return value


def normalized(row):
    return dict(row,rules=WeldRules.model_validate(row.get('rules',{})).model_dump(),
                prefabrication=PrefabricationSettings.model_validate(row.get('prefabrication',{})).model_dump(),
                component_numbering=ComponentNumbering.model_validate(row.get('component_numbering',{})).model_dump())


class DrawingProfiles:
    def __init__(self,store):
        self.store=store
        if not store.read_only and not store.entities('drawing-profile'):
            self.save(DrawingProfileInput(name='默认出图配置'),key='default')

    def list(self,include_deleted=False):
        return [normalized(r) for r in self.store.entities('drawing-profile') if include_deleted or not r.get('deleted_at')]

    def get(self,key,include_deleted=False):
        row=normalized(self.store.entity('drawing-profile',key))
        if row.get('deleted_at') and not include_deleted:raise InputError('出图配置已删除，请恢复或重新选择。')
        return row

    def default_id(self):
        enabled = [row['id'] for row in self.store.entities('drawing-profile')
                   if row['enabled'] and not row.get('deleted_at')]
        if 'default' in enabled:
            return 'default'
        return next(iter(enabled), None)

    def counts(self,ids):
        if not ids:return {}
        with self.store.connection() as db:
            rows=db.execute("SELECT json_extract(payload,'$.profile_id') AS profile_id,COUNT(*) AS count FROM entities WHERE kind='project' AND json_extract(payload,'$.profile_id') IN ("+','.join('?' for _ in ids)+") GROUP BY profile_id",ids).fetchall()
        return {r['profile_id']:r['count'] for r in rows}

    def page(self,search='',status='all',page=1,limit=10):
        condition="json_extract(payload,'$.deleted_at') IS "+('NOT NULL' if status=='deleted' else 'NULL');values=[]
        if status in {'enabled','disabled'}:condition+=" AND json_extract(payload,'$.enabled')=?";values.append(status=='enabled')
        result=entity_page(self.store,'drawing-profile',search=search,fields=('name','description'),condition=condition,values=values,page=page,limit=limit)
        counts=self.counts([r['id'] for r in result['items']])
        result['items']=[dict(normalized(r),project_count=counts.get(r['id'],0)) for r in result['items']]
        return result

    def save(self,payload,key=None):
        values=payload.model_dump();values['name']=clean_name(values['name'],'出图配置');drawing_template(values['drawing_template'])
        with self.store.lock:
            old=self.store.entity('drawing-profile',key,{}) if key else {}
            if old.get('deleted_at'):raise InputError('出图配置已删除，请先恢复。')
            if old and payload.revision!=old['revision']:raise ConflictError('出图配置已变化，请刷新后再保存。')
            if any(r['id']!=key and r['name'].casefold()==values['name'].casefold() for r in self.list()):raise InputError('出图配置名称已存在。')
            if old:
                if 'pdms_template_id' not in payload.model_fields_set:
                    values['pdms_template_id'] = old.get('pdms_template_id')
                saved_rules = WeldRules.model_validate(old.get('rules', {}))
                optional_rules = {*DEFAULT_STOCK_CLEARANCES, 'threaded_weld_mode'}
                for field in optional_rules - payload.rules.model_fields_set:
                    values['rules'][field] = getattr(saved_rules, field)
            if values['pdms_template_id']:
                template_record(self.store, values['pdms_template_id'])
            key=key or uuid.uuid4().hex
            values.update(id=key,revision=old.get('revision',0)+1,created_at=old.get('created_at',timestamp()),updated_at=timestamp())
            return self.store.put_entity('drawing-profile',key,values)

    def delete(self,key,revision):
        with self.store.lock:
            row=self.get(key)
            if row['revision']!=revision:raise ConflictError('出图配置已变化，请刷新后再删除。')
            if self.counts([key]).get(key):raise InputError('仍有项目绑定此配置，请先为这些项目更换配置。')
            row.update(deleted_at=timestamp(),enabled_before_delete=row['enabled'],enabled=False,revision=row['revision']+1,updated_at=timestamp())
            return self.store.put_entity('drawing-profile',key,row)

    def restore(self,key,revision):
        with self.store.lock:
            row=self.get(key,include_deleted=True)
            if row['revision']!=revision:raise ConflictError('出图配置已变化，请刷新后再恢复。')
            if not row.get('deleted_at'):raise InputError('出图配置未删除。')
            names={r['name'].casefold() for r in self.list()};name=row['name'];suffix=1
            while name.casefold() in names:name=row['name'][:85]+f'（恢复 {suffix}）';suffix+=1
            row.update(name=name,enabled=row.pop('enabled_before_delete',True),revision=row['revision']+1,updated_at=timestamp());row.pop('deleted_at')
            return self.store.put_entity('drawing-profile',key,row)
