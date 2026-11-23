"""Idempotent, transactional split of old combined project/configuration records."""
import json
from app.services.profiles import DrawingProfileInput
from app.services.storage import timestamp


def migrate_profiles(store):
    key='drawing-profile-separation-v1'
    with store.lock,store.connection() as db:
        if db.execute("SELECT 1 FROM entities WHERE kind='meta' AND id=?",(key,)).fetchone():return
        for entry in db.execute("SELECT id,updated,payload FROM entities WHERE kind='project'").fetchall():
            old=json.loads(entry['payload'])
            if 'profile_id' in old and 'rules' not in old:continue
            fields={k:v for k,v in old.items() if k in DrawingProfileInput.model_fields}
            fields.update(enabled=True,revision=None)
            profile=DrawingProfileInput(**fields).model_dump()
            profile.update(id=old['id'],revision=old.get('revision',1),created_at=old.get('created_at',entry['updated']),updated_at=old.get('updated_at',entry['updated']))
            existing=db.execute("SELECT 1 FROM entities WHERE kind='drawing-profile' AND id=?",(old['id'],)).fetchone()
            if not existing:db.execute('INSERT INTO entities VALUES(?,?,?,?)',('drawing-profile',old['id'],entry['updated'],json.dumps(profile,ensure_ascii=False)))
            project={k:v for k,v in old.items() if k in {'id','name','description','enabled','revision','created_at','updated_at','deleted_at','enabled_before_delete'}}
            project['profile_id']=old['id']
            db.execute("UPDATE entities SET payload=? WHERE kind='project' AND id=?",(json.dumps(project,ensure_ascii=False),old['id']))
        db.execute('INSERT INTO entities VALUES(?,?,?,?)',('meta',key,timestamp(),json.dumps({'done':True})))
