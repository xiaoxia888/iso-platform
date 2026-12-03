import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from '@/components/ui/dialog'
import { Field, FieldLabel, FieldGroup, FieldDescription } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { NativeSelect, NativeSelectOption } from '@/components/ui/native-select'
import { Switch } from '@/components/ui/switch'
import { api } from '@/lib/api'
import type { Project, DrawingProfile, EngineSettings, PdmsIdentity, PdmsSource } from '@/lib/types'
import { PdmsConnectionSelect } from '@/features/settings/PdmsConnectionSelect'
import { usePdmsProjects } from './PdmsProjectField'

const ORIGINAL_SOURCE = ':original:'

function sameSource(first: PdmsIdentity, second: PdmsIdentity) {
  return first.project === second.project && first.mdb === second.mdb && first.user === second.user
}

function ProjectOptions({ source, onChange }: { source: PdmsSource; onChange: (source: PdmsSource) => void }) {
  const code = source.project.trim()
  const validCode = /^[A-Z0-9_-]{2,10}$/.test(code)
  const [result, setResult] = useState<{ code: string; names: string[]; error?: string } | null>(null)
  const [refresh, setRefresh] = useState(0)
  const active = result?.code === code ? result : null
  useEffect(() => {
    if (!validCode) return
    const controller = new AbortController()
    const timer = window.setTimeout(async () => {
      try {
        const { items } = await api.pdmsProjectTemplates(code, controller.signal)
        if (!controller.signal.aborted) setResult({ code, names: items.map(item => item.name) })
      } catch (error) {
        if (!controller.signal.aborted) setResult({ code, names: [], error: (error as Error).message })
      }
    }, 250)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [code, validCode, refresh])
  const selected = source.option_name || (source.options ? ':legacy:' : '')
  const names = active?.names ?? []
  const currentName = names.find(name => name.toLowerCase() === selected.toLowerCase()) || selected
  const note = !validCode ? '选择 PDMS 工程后读取模板。' : !active ? '正在读取工程模板…' : active.error || (names.length ? '' : '此工程的标准出图目录中未找到模板。')
  return <Field>
    <FieldLabel htmlFor="pdms-options">PDMS 工程出图模板</FieldLabel>
    <div className="flex min-w-0 items-center gap-2">
      <NativeSelect id="pdms-options" className="min-w-0 flex-1" value={currentName} onChange={event => {
        const name = event.target.value
        onChange({ ...source, option_name: name === ':legacy:' ? null : name || null, options: name === ':legacy:' ? source.options : null })
      }}>
        <NativeSelectOption value="">沿用平台出图配置</NativeSelectOption>
        {source.options ? <NativeSelectOption value=":legacy:">{source.options.split(/[/\\]/).at(-1)}（已配置路径）</NativeSelectOption> : null}
        {source.option_name && !names.includes(currentName) ? <NativeSelectOption value={currentName}>{currentName}{active && !active.error ? '（未找到）' : ''}</NativeSelectOption> : null}
        {names.map(name => <NativeSelectOption key={name} value={name}>{name}</NativeSelectOption>)}
      </NativeSelect>
      <Button type="button" size="sm" variant="outline" disabled={!validCode || !active} onClick={() => { setResult(null); setRefresh(value => value+1) }}>刷新</Button>
    </div>
    {note ? <FieldDescription aria-live="polite">{note}</FieldDescription> : null}
  </Field>
}

export function ProjectEditor({ project, profiles, settings, onClose, onSaved }: {
  project?: Project; profiles: DrawingProfile[]; settings: EngineSettings | null; onClose: () => void; onSaved: (value: Project) => Promise<void>
}) {
  const [draft, setDraft] = useState({name:project?.name||'',description:project?.description||'',profile_id:project?.profile_id||profiles[0]?.id||'',enabled:project?.enabled??true})
  const [linked, setLinked] = useState(Boolean(project?.pdms_source))
  const original = project?.pdms_source
  const [selection, setSelection] = useState<string | null>(null)
  const [template, setTemplate] = useState({ option_name: original?.option_name ?? null, options: original?.options ?? null })
  const [busy, setBusy] = useState(false)
  const connections = settings?.connections ?? []
  const matched = original && (connections.find(row => row.id === original.connection_id && sameSource(row, original)) ||
    connections.find(row => sameSource(row, original)))
  const choice = selection ?? (original ? matched?.id ?? ORIGINAL_SOURCE : settings?.default_connection_id ?? '')
  const connection = connections.find(row => row.id === choice)
  const source = connection ? {
    connection_id: connection.id, project: connection.project, mdb: connection.mdb, user: connection.user, ...template,
  } : choice === ORIGINAL_SOURCE && original ? { ...original, ...template } : null
  const installedProjects = usePdmsProjects(linked && settings?.install ? 'saved' : false)
  const projectLabel = installedProjects?.find(row => row.code === source?.project)?.name
  const displayProject = projectLabel && projectLabel !== source?.project ? `${projectLabel}（${source?.project}）` : source?.project

  function selectConnection(id: string) {
    const targetProject = id === ORIGINAL_SOURCE ? original?.project : connections.find(row => row.id === id)?.project
    setSelection(id)
    if (targetProject !== source?.project) setTemplate({ option_name: null, options: null })
  }

  const submit = async (event:React.FormEvent) => {
    event.preventDefault(); setBusy(true)
    try {
      const result = await api.saveProject({ ...draft, pdms_source: linked ? source : undefined, revision: project?.revision }, project?.id)
      await onSaved(result); toast.success('项目已保存。'); onClose()
    } catch (error) { toast.error((error as Error).message) }
    finally { setBusy(false) }
  }
  return <Dialog open onOpenChange={open=>{if(!open&&!busy)onClose()}}><DialogContent className="project-editor-dialog">
    <DialogHeader><DialogTitle>{project?'编辑项目':'新建项目'}</DialogTitle><DialogDescription>绑定出图配置，并设置 PDMS 同步来源。</DialogDescription></DialogHeader>
    <form onSubmit={submit}><FieldGroup>
      <Field><FieldLabel htmlFor="project-name">项目名称</FieldLabel><Input id="project-name" required maxLength={100} value={draft.name} onChange={event=>setDraft({...draft,name:event.target.value})}/></Field>
      <Field><FieldLabel htmlFor="project-description">项目说明</FieldLabel><Textarea id="project-description" value={draft.description} onChange={event=>setDraft({...draft,description:event.target.value})}/></Field>
      <Field><FieldLabel htmlFor="project-profile">出图配置</FieldLabel><NativeSelect id="project-profile" value={draft.profile_id} onChange={event=>setDraft({...draft,profile_id:event.target.value})}>
        <NativeSelectOption value="" disabled>请选择出图配置</NativeSelectOption>{profiles.filter(profile=>!profile.deleted_at&&(profile.enabled||profile.id===project?.profile_id)).map(profile=><NativeSelectOption key={profile.id} value={profile.id}>{profile.name}{profile.enabled?'':'（停用）'}</NativeSelectOption>)}
      </NativeSelect><FieldDescription>多个项目可以共用出图配置。</FieldDescription></Field>
      <Field orientation="horizontal"><FieldLabel htmlFor="pdms-linked">绑定 PDMS 工程</FieldLabel><Switch id="pdms-linked" checked={linked} onCheckedChange={setLinked}/></Field>
      {linked?<>
        <Field>
          <FieldLabel htmlFor="pdms-connection">同步连接</FieldLabel>
          <PdmsConnectionSelect id="pdms-connection" label="同步连接" value={choice} connections={connections}
            defaultId={settings?.default_connection_id} disabled={busy} onChange={selectConnection}
            original={original && !matched ? {
              value: ORIGINAL_SOURCE, label: original.connection_id ? '原有连接（待重新绑定）' : '原有连接',
            } : undefined} />
          {source ? <div className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-muted p-2.5">
            <FieldDescription className="break-all" aria-label="PDMS 连接信息">{displayProject} · {source.mdb} · {source.user}</FieldDescription>
            {connection?.verified ? <Badge variant="success">连接通过</Badge> : null}
          </div> : <FieldDescription>先在引擎设置保存一套本机 PDMS 连接。</FieldDescription>}
          {choice === ORIGINAL_SOURCE && original?.connection_id ?
            <FieldDescription>继续同步前，请选择可用连接，或在引擎设置中保存与原账号一致的连接。</FieldDescription> : null}
        </Field>
        {source ? <ProjectOptions source={source} onChange={value => setTemplate({
          option_name: value.option_name ?? null, options: value.options ?? null,
        })} /> : null}
      </>:null}
      <Field orientation="horizontal"><FieldLabel htmlFor="project-enabled">项目启用</FieldLabel><Switch id="project-enabled" checked={draft.enabled} onCheckedChange={enabled=>setDraft({...draft,enabled})}/></Field>
    </FieldGroup><DialogFooter><Button variant="outline" type="button" disabled={busy} onClick={onClose}>取消</Button><Button disabled={busy||!draft.profile_id||(linked&&!source)}>保存项目</Button></DialogFooter></form>
  </DialogContent></Dialog>
}
