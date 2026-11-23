import { useState } from 'react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from '@/components/ui/dialog'
import { Field, FieldLabel, FieldGroup, FieldDescription } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { NativeSelect, NativeSelectOption } from '@/components/ui/native-select'
import { Switch } from '@/components/ui/switch'
import { api } from '@/lib/api'
import type { Project, DrawingProfile } from '@/lib/types'

export function ProjectEditor({ project, profiles, onClose, onSaved }: {project?:Project;profiles:DrawingProfile[];onClose:()=>void;onSaved:(value:Project)=>Promise<void>}) {
  const [draft, setDraft] = useState({name:project?.name||'',description:project?.description||'',profile_id:project?.profile_id||profiles[0]?.id||'',enabled:project?.enabled??true})
  const [linked, setLinked] = useState(Boolean(project?.pdms_source))
  const [source, setSource] = useState<NonNullable<Project['pdms_source']>>(project?.pdms_source||{project:'',mdb:'/SAMPLE',user:'SYSTEM'})
  const [busy, setBusy] = useState(false)
  const submit = async (event:React.FormEvent) => {
    event.preventDefault(); setBusy(true)
    try {
      const result = await api.saveProject({...draft,pdms_source:linked?source:undefined,revision:project?.revision},project?.id)
      await onSaved(result); toast.success('项目已保存。'); onClose()
    } catch (error) { toast.error((error as Error).message) }
    finally { setBusy(false) }
  }
  return <Dialog open onOpenChange={open=>{if(!open&&!busy)onClose()}}><DialogContent className="project-editor-dialog">
    <DialogHeader><DialogTitle>{project?'编辑项目':'新建项目'}</DialogTitle><DialogDescription>项目维护工程信息与模型目录，模板和编号规则由绑定的出图配置提供。</DialogDescription></DialogHeader>
    <form onSubmit={submit}><FieldGroup>
      <Field><FieldLabel htmlFor="project-name">项目名称</FieldLabel><Input id="project-name" required maxLength={100} value={draft.name} onChange={event=>setDraft({...draft,name:event.target.value})}/></Field>
      <Field><FieldLabel htmlFor="project-description">项目说明</FieldLabel><Textarea id="project-description" value={draft.description} onChange={event=>setDraft({...draft,description:event.target.value})}/></Field>
      <Field><FieldLabel htmlFor="project-profile">出图配置</FieldLabel><NativeSelect id="project-profile" value={draft.profile_id} onChange={event=>setDraft({...draft,profile_id:event.target.value})}>
        <NativeSelectOption value="" disabled>请选择出图配置</NativeSelectOption>{profiles.filter(profile=>!profile.deleted_at&&(profile.enabled||profile.id===project?.profile_id)).map(profile=><NativeSelectOption key={profile.id} value={profile.id}>{profile.name}{profile.enabled?'':'（停用）'}</NativeSelectOption>)}
      </NativeSelect><FieldDescription>多个项目可以共用配置；已有管线重新解析后应用配置更新。</FieldDescription></Field>
      <Field orientation="horizontal"><FieldLabel htmlFor="pdms-linked">绑定 PDMS 工程</FieldLabel><Switch id="pdms-linked" checked={linked} onCheckedChange={setLinked}/></Field>
      {linked?<>
        <Field><FieldLabel htmlFor="pdms-project">PDMS 工程代码</FieldLabel><Input id="pdms-project" required placeholder="例如 SAM" value={source.project} onChange={event=>setSource({...source,project:event.target.value.toUpperCase()})}/></Field>
        <Field><FieldLabel htmlFor="pdms-mdb">PDMS MDB</FieldLabel><Input id="pdms-mdb" required value={source.mdb} onChange={event=>setSource({...source,mdb:event.target.value})}/></Field>
        <Field><FieldLabel htmlFor="pdms-user">PDMS 登录用户</FieldLabel><Input id="pdms-user" required value={source.user} onChange={event=>setSource({...source,user:event.target.value})}/><FieldDescription>读取该 MDB 可见的设计管线，密码使用引擎设置中保存的凭据。</FieldDescription></Field>
        <Field><FieldLabel htmlFor="pdms-options">PDMS 原生出图选项文件</FieldLabel><Input id="pdms-options" placeholder="可选，填写设计人员使用的 .met 文件路径" value={source.options||''} onChange={event=>setSource({...source,options:event.target.value})}/><FieldDescription>留空沿用引擎选项。同步原生底图使用这份选项文件，平台出图模板不参与重排；要还原原项目图纸，需使用相同的选项和图框资源。</FieldDescription></Field>
      </>:null}
      <Field orientation="horizontal"><FieldLabel htmlFor="project-enabled">项目启用</FieldLabel><Switch id="project-enabled" checked={draft.enabled} onCheckedChange={enabled=>setDraft({...draft,enabled})}/></Field>
    </FieldGroup><DialogFooter><Button variant="outline" type="button" disabled={busy} onClick={onClose}>取消</Button><Button disabled={busy||!draft.profile_id}>保存项目</Button></DialogFooter></form>
  </DialogContent></Dialog>
}
