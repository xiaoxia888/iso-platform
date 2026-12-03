import { useState } from 'react'
import { CheckCircle2, ChevronLeft, ChevronRight, FolderOpen, Plus, Save, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardFooter } from '@/components/ui/card'
import { Field, FieldDescription, FieldGroup, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/spinner'
import { PdmsProjectField } from '@/features/projects/PdmsProjectField'
import { api } from '@/lib/api'
import { browsePdmsFolder, canBrowseFolders } from '@/lib/desktop'
import { filterConnections, sortConnections } from '@/lib/pdms-connections'
import type { EngineRuntime, EngineSettings as Settings, PdmsConnection, PdmsConnectionDraft } from '@/lib/types'
import { DeleteConnectionDialog } from './DeleteConnectionDialog'

const PAGE_SIZE = 8

export function EngineSettings({ settings, onSaved }: { settings: Settings | null; onSaved: (settings: Settings) => void }) {
  const [selected, setSelected] = useState<string | null>(null)
  const [runtimeDraft, setRuntimeDraft] = useState<EngineRuntime | null>(null)
  const [connectionDraft, setConnectionDraft] = useState<PdmsConnectionDraft | null>(null)
  const [verified, setVerified] = useState(false)
  const [busy, setBusy] = useState<'test' | 'save' | 'default' | 'browse' | null>(null)
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [deleting, setDeleting] = useState<PdmsConnection | null>(null)

  const connections = settings?.connections ?? []
  const connection = connections.find(row => row.id === (selected ?? settings?.default_connection_id))
  const filtered = filterConnections(sortConnections(connections, settings?.default_connection_id), search)
  const pages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))
  const currentPage = Math.min(page, pages)
  const first = (currentPage - 1) * PAGE_SIZE
  const runtime = runtimeDraft ?? {
    install: settings?.install ?? '', options: settings?.options ?? '', timeout_seconds: settings?.timeout_seconds ?? 180,
  }
  const draft = connectionDraft ?? {
    id: connection?.id,
    name: connection?.name ?? (connections.length ? '' : '常用连接'),
    project: connection?.project ?? settings?.project ?? 'SAM',
    mdb: connection?.mdb ?? settings?.mdb ?? '/SAMPLE',
    user: connection?.user ?? settings?.user ?? 'SYSTEM',
    password: '',
  }
  const storedPassword = connection?.password_configured && draft.project === connection.project && draft.user === connection.user

  function updateRuntime(changes: Partial<EngineRuntime>) {
    setRuntimeDraft({ ...runtime, ...changes })
    setVerified(false)
  }

  function updateConnection(changes: Partial<PdmsConnectionDraft>) {
    setConnectionDraft({ ...draft, ...changes })
    setVerified(false)
  }

  function select(id: string) {
    setSelected(id)
    setConnectionDraft(null)
    setVerified(false)
  }

  function reveal(next: Settings, id: string) {
    const sorted = sortConnections(next.connections, next.default_connection_id)
    const index = sorted.findIndex(row => row.id === id)
    setSearch('')
    setPage(index >= 0 ? Math.floor(index / PAGE_SIZE) + 1 : 1)
    select(id)
  }

  function afterDelete(next: Settings) {
    const remaining = filterConnections(sortConnections(next.connections, next.default_connection_id), search)
    const removedIndex = filtered.findIndex(row => row.id === deleting?.id)
    const index = Math.min(Math.max(first, removedIndex), remaining.length - 1)
    onSaved(next)
    setDeleting(null)
    if (index >= 0) {
      setPage(Math.floor(index / PAGE_SIZE) + 1)
      select(remaining[index].id)
    } else {
      reveal(next, next.default_connection_id ?? '')
    }
  }

  async function perform(action: NonNullable<typeof busy>, run: () => Promise<void>) {
    setBusy(action)
    try { await run() }
    catch (error) { toast.error((error as Error).message) }
    finally { setBusy(null) }
  }

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    await perform('save', async () => {
      const next = await api.saveConnection({ ...runtime, ...draft })
      onSaved(next)
      setRuntimeDraft(null)
      reveal(next, draft.id ?? next.connections.find(row => row.name === draft.name.trim())?.id ?? '')
      toast.success('PDMS 连接已保存。')
    })
  }

  async function test(event: React.MouseEvent<HTMLButtonElement>) {
    if (!event.currentTarget.form?.reportValidity()) return
    setVerified(false)
    await perform('test', async () => {
      try {
        onSaved(await api.testConnection({ ...runtime, ...draft }))
      } catch (error) {
        const current = await api.settings().catch(() => null)
        if (current) onSaved(current)
        throw error
      }
      setVerified(true)
      toast.success('ISODRAFT 登录通过。')
    })
  }

  const connectionPassed = verified || (!runtimeDraft && !connectionDraft && connection?.verified)

  return <div className="settings-page">
    <div className="page-heading"><h1>引擎设置</h1></div>
    <form onSubmit={save}>
      <Card>
        <CardContent className="engine-settings-content">
          <FieldGroup className="engine-settings-fields">
            <Field>
              <FieldLabel htmlFor="engine-install">PDMS 安装目录</FieldLabel>
              <div className="flex gap-2">
                <Input id="engine-install" placeholder="D:\AVEVA\PDMS12.1.SP4" required disabled={Boolean(busy)}
                  value={runtime.install} onChange={event => updateRuntime({ install: event.target.value })} />
                {canBrowseFolders() ? <Button type="button" variant="outline" disabled={Boolean(busy)} onClick={() => {
                  void perform('browse', async () => {
                    const folder = await browsePdmsFolder()
                    if (folder) updateRuntime({ install: folder })
                  })
                }}><FolderOpen data-icon="inline-start" />浏览</Button> : null}
              </div>
            </Field>
            <details className="rounded-md border border-border px-3.5 py-2.5">
              <summary className="cursor-pointer text-sm font-medium">引擎选项</summary>
              <div className="settings-two-columns mt-3">
                <Field>
                  <FieldLabel htmlFor="engine-options">默认 ISODRAFT 配置文件</FieldLabel>
                  <Input id="engine-options" placeholder="留空使用 basic.met" disabled={Boolean(busy)}
                    value={runtime.options} onChange={event => updateRuntime({ options: event.target.value })} />
                </Field>
                <Field>
                  <FieldLabel htmlFor="engine-timeout">引擎超时（秒）</FieldLabel>
                  <Input id="engine-timeout" type="number" min={10} max={1800} required disabled={Boolean(busy)}
                    value={runtime.timeout_seconds} onChange={event => updateRuntime({ timeout_seconds: Number(event.target.value) })} />
                </Field>
              </div>
            </details>
            <div className="engine-connection-workspace border-t border-border pt-4">
              <section aria-labelledby="local-connections" className="engine-connection-directory grid min-w-0 gap-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 id="local-connections" className="text-base font-semibold">本机 PDMS 连接</h2>
                  <Button type="button" variant="outline" size="sm" disabled={Boolean(busy)} onClick={() => select('')}>
                    <Plus data-icon="inline-start" />新建连接
                  </Button>
                </div>
                <Input type="search" aria-label="搜索本机连接" placeholder="搜索连接、工程、MDB 或用户" value={search}
                  onKeyDown={event => { if (event.key === 'Enter' && !event.nativeEvent.isComposing) event.preventDefault() }}
                  onChange={event => { setSearch(event.target.value); setPage(1) }} />
                {filtered.length ? <ul key={`${search}:${currentPage}`} className="engine-connection-list grid gap-1.5" aria-label="本机 PDMS 连接列表">
                  {filtered.slice(first, first + PAGE_SIZE).map(row => <li key={row.id} className="min-w-0">
                    <Button type="button" variant={row.id === connection?.id ? 'secondary' : 'outline'}
                      className="h-auto min-h-11 w-full min-w-0 justify-between gap-2 px-2.5 py-1.5 text-left"
                      aria-pressed={row.id === connection?.id} onClick={() => select(row.id)} disabled={Boolean(busy)}>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate font-semibold" title={row.name}>{row.name}</span>
                        <span className="block truncate text-xs text-muted-foreground" title={`${row.project} · ${row.mdb} · ${row.user}`}>
                          {row.project} · {row.mdb} · {row.user}
                        </span>
                      </span>
                      {row.verified ? <CheckCircle2 className="size-4 shrink-0 text-green-700" aria-label="连接通过"><title>连接通过</title></CheckCircle2> : null}
                      {row.id === settings?.default_connection_id ? <Badge variant="outline">默认</Badge> : null}
                    </Button>
                  </li>)}
                </ul> : <p className="py-3 text-sm text-muted-foreground">
                  {search.trim() ? '没有符合条件的连接' : '还没有保存连接'}
                </p>}
                <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-muted-foreground">
                  <span aria-live="polite">{filtered.length} 条连接</span>
                  {pages > 1 ? <nav className="flex items-center gap-2" aria-label="连接分页">
                    <Button type="button" variant="outline" size="icon-sm" disabled={currentPage <= 1}
                      aria-label="连接上一页" onClick={() => setPage(currentPage - 1)}><ChevronLeft /></Button>
                    <span className="tabular-nums" aria-live="polite">{currentPage} / {pages}</span>
                    <Button type="button" variant="outline" size="icon-sm" disabled={currentPage >= pages}
                      aria-label="连接下一页" onClick={() => setPage(currentPage + 1)}><ChevronRight /></Button>
                  </nav> : null}
                </div>
              </section>
              <section aria-labelledby="connection-editor" className="engine-connection-editor grid min-w-0 gap-3 rounded-md border border-border p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 id="connection-editor" className="text-base font-semibold">{connection ? '编辑连接' : '新建连接'}</h2>
                  {connection ? <div className="flex flex-wrap items-center gap-2">
                    {connection.id !== settings?.default_connection_id ? <Button type="button" variant="outline" size="sm"
                      disabled={Boolean(busy)} aria-label={`设为默认连接 ${connection.name}`} onClick={() => {
                        void perform('default', async () => {
                          const next = await api.setDefaultConnection(connection.id)
                          onSaved(next)
                          setSearch('')
                          setPage(1)
                        })
                      }}>设为默认</Button> : null}
                    <Button type="button" variant="outline" size="sm" disabled={Boolean(busy)}
                      aria-label={`删除连接 ${connection.name}`} onClick={() => setDeleting(connection)}>
                      <Trash2 data-icon="inline-start" />删除连接
                    </Button>
                  </div> : null}
                </div>
                <fieldset disabled={Boolean(busy)} className="min-w-0">
                  <FieldGroup>
                    <Field>
                      <FieldLabel htmlFor="connection-name">连接名称</FieldLabel>
                      <Input id="connection-name" required maxLength={80} value={draft.name}
                        onChange={event => updateConnection({ name: event.target.value })} />
                    </Field>
                    <div className="settings-two-columns">
                      <PdmsProjectField id="engine-project" value={draft.project} installation={runtime.install.trim() || false}
                        onChange={project => updateConnection({ project })} />
                      <Field>
                        <FieldLabel htmlFor="engine-mdb">MDB</FieldLabel>
                        <Input id="engine-mdb" required value={draft.mdb} onChange={event => updateConnection({ mdb: event.target.value })} />
                      </Field>
                      <Field>
                        <FieldLabel htmlFor="engine-user">用户</FieldLabel>
                        <Input id="engine-user" required value={draft.user} onChange={event => updateConnection({ user: event.target.value })} />
                      </Field>
                      <Field>
                        <FieldLabel htmlFor="engine-password">密码</FieldLabel>
                        <Input id="engine-password" type="password" autoComplete="new-password" required={!storedPassword}
                          placeholder={storedPassword ? '已保存，留空保留' : '输入 PDMS 密码'} value={draft.password}
                          onChange={event => updateConnection({ password: event.target.value })} />
                      </Field>
                    </div>
                  </FieldGroup>
                </fieldset>
              </section>
            </div>
          </FieldGroup>
        </CardContent>
        <CardFooter className="flex flex-wrap justify-end gap-2">
          {connectionPassed ? <FieldDescription role="status" aria-label="PDMS 登录测试结果" className="mr-auto flex items-center gap-1.5">
            <CheckCircle2 className="size-4 text-green-700" />ISODRAFT 登录通过
          </FieldDescription> : null}
          <Button type="button" variant="outline" disabled={Boolean(busy)} onClick={event => { void test(event) }}>
            {busy === 'test' ? <><Spinner data-icon="inline-start" />测试中…</> : '测试连接'}
          </Button>
          <Button type="submit" disabled={Boolean(busy)}>
            {busy === 'save' ? <Spinner data-icon="inline-start" /> : <Save data-icon="inline-start" />}保存连接
          </Button>
        </CardFooter>
      </Card>
    </form>
    {deleting ? <DeleteConnectionDialog key={deleting.id} connection={deleting} onClose={() => setDeleting(null)} onDeleted={afterDelete} /> : null}
  </div>
}
