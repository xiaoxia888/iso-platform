import { useEffect, useMemo, useState } from 'react'
import { toast } from 'sonner'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { NativeSelect,NativeSelectOptGroup,NativeSelectOption } from '@/components/ui/native-select'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Progress } from '@/components/ui/progress'
import { Spinner } from '@/components/ui/spinner'
import { api } from '@/lib/api'
import type { PdmsPipeline, PdmsPull, PdmsSync, Project } from '@/lib/types'
import { syncLabels } from './PdmsSyncCell'
import { PdmsInventoryTree } from './PdmsInventoryTree'
import { usePdmsProjects } from './PdmsProjectField'

const MAX_SYNC_OBJECTS = 2000

function syncCounts(states: (PdmsSync|undefined)[]) {
  let success = 0, partial = 0, failed = 0
  for (const state of states) {
    if (state?.status === 'synced') success++
    if (state?.status === 'partial') partial++
    if (state?.status === 'failed') failed++
  }
  return { success, partial, failed, done: success + partial + failed, total: states.length }
}

export function PdmsDialog({ project, onClose, onDone }: { project:Project; onClose:()=>void; onDone:()=>Promise<void> }) {
  const catalogue = usePdmsProjects()
  const code = project.pdms_source?.project
  const projectName = catalogue?.find(item => item.code === code)?.name || code
  const [rows, setRows] = useState<PdmsPipeline[]>([])
  const [selected, setSelected] = useState(() => new Set<string>())
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [query, setQuery] = useState('')
  const [result, setResult] = useState<PdmsPull|null>(null)
  const [error, setError] = useState('')
  const [statusError, setStatusError] = useState('')
  const [status, setStatus] = useState('all')
  const syncing=busy||rows.some(row=>row.sync?.status==='syncing')
  const progress = useMemo(() => {
    const batch = rows.find(row => row.sync?.status === 'syncing')?.sync?.batch_id
    if (!batch) return null
    return syncCounts(rows.filter(row => row.sync?.batch_id === batch).map(row => row.sync))
  }, [rows])
  const outcome = result ? syncCounts(Object.values(result.sync)) : null
  useEffect(() => {
    let active = true
    void api.readPdms(project.id).then(data => { if (active) setRows(data.items) })
      .catch(error => { if (active) setError((error as Error).message) })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [project.id])
  useEffect(()=>{
    if(!syncing)return
    let active=true
    let timer:ReturnType<typeof setTimeout>
    const poll=async()=>{
      try {
        const data=await api.pdmsStatus(project.id)
        if(active){setRows(values=>values.map(row=>({...row,sync:data.items[row.ref]})));setStatusError('')}
      } catch(error) {if(active)setStatusError(`状态暂未刷新：${(error as Error).message}`)}
      if(active)timer=setTimeout(()=>{void poll()},2000)
    }
    timer=setTimeout(()=>{void poll()},1000)
    return()=>{active=false;clearTimeout(timer)}
  },[project.id,syncing])
  const keyword = query.trim().toLowerCase()
  const filtered = useMemo(() => rows.filter(row => (status === 'all' || (row.sync?.status || 'pending') === status)
    && `${row.name} ${row.site} ${row.zone}`.toLowerCase().includes(keyword)), [rows, status, keyword])
  const hasFilter = Boolean(keyword) || status !== 'all'
  const hiddenSelected = selected.size - filtered.reduce((count, row) => count + Number(selected.has(row.ref)), 0)
  const exceedsLimit = selected.size > MAX_SYNC_OBJECTS
  const selectionChanged = (objects: PdmsPipeline[], checked: boolean) => setSelected(values => {
    const next = new Set(values)
    for (const object of objects) {
      if (checked) next.add(object.ref)
      else next.delete(object.ref)
    }
    return next
  })
  const applyStates=(states:Record<string,PdmsSync>)=>setRows(values=>values.map(row=>({...row,sync:states[row.ref]||row.sync})))
  const submit = async () => {
    if (syncing || !selected.size || exceedsLimit) return
    setBusy(true); setError('')
    try {
      const value = await api.pullPdms(project.id, [...selected])
      setResult(value)
      setStatusError('')
      applyStates(value.sync)
      const states = Object.entries(value.sync)
      setSelected(new Set(states.filter(([, state]) => state.status === 'failed' || state.status === 'partial').map(([ref]) => ref)))
      const {success, partial, failed} = syncCounts(states.map(([, state]) => state))
      const message = `已同步 ${success} 个对象${partial ? `，部分出图 ${partial} 个` : ''}${failed ? `，${failed} 个失败` : ''}。`
      if (!partial && !failed) toast.success(message)
      else if (success || partial) toast.warning(message)
      else toast.error(`同步失败 ${failed} 个对象，请展开对应节点查看原因。`)
      try {await onDone()} catch(error) {setError(`同步结果已保存，项目列表刷新失败：${(error as Error).message}`)}
    } catch (error) {
      setError((error as Error).message)
      try {applyStates((await api.pdmsStatus(project.id)).items)} catch {setStatusError('状态暂未刷新，请重新打开窗口查看。')}
    }
    finally { setBusy(false) }
  }
  return <Dialog open onOpenChange={open => { if (!open && !busy) onClose() }}><DialogContent className="pdms-source-dialog">
    <DialogHeader><DialogTitle>读取 PDMS · {project.name}</DialogTitle><DialogDescription>
      {projectName} · {project.pdms_source?.mdb}。下方是 PDMS 源模型，可按 SITE、ZONE 或单个对象勾选。同一 ZONE 内同名对象会覆盖平台副本。
    </DialogDescription></DialogHeader>
    <div className="pdms-source-filters"><Input aria-label="搜索原生管线" value={query} onChange={event => setQuery(event.target.value)} placeholder="搜索 PIPE、SITE 或 ZONE" />
      <NativeSelect aria-label="筛选同步状态" value={status} onChange={event => setStatus(event.target.value)}><NativeSelectOptGroup label="同步状态"><NativeSelectOption value="all">全部状态</NativeSelectOption>{Object.entries(syncLabels).map(([key,label])=><NativeSelectOption key={key} value={key}>{label}</NativeSelectOption>)}</NativeSelectOptGroup></NativeSelect>
    </div>
    {error?<Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>:null}
    {statusError?<Alert><AlertDescription>{statusError}</AlertDescription></Alert>:null}
    <div className="pdms-sync-toolbar">
      <div className="pdms-sync-summary" aria-live="polite">
        {hasFilter ? <p>筛出 {filtered.length}/{rows.length} 个对象。节点按当前筛选结果勾选。</p> : <p>{rows.length} 个原生 PIPE 对象</p>}
        {progress ? <><Progress aria-label="PDMS 同步进度" value={Math.floor(progress.done / progress.total * 100)} />
          <p>已处理 {progress.done}/{progress.total} · 成功 {progress.success}{progress.partial ? ` · 部分出图 ${progress.partial}` : ''} · 失败 {progress.failed}</p></>
          : syncing ? <p>正在同步，可展开节点查看进度。</p> : outcome ? <p>本次成功 {outcome.success} 个，{outcome.partial ? `部分出图 ${outcome.partial} 个，` : ''}失败 {outcome.failed} 个。</p> : null}
        {hiddenSelected > 0 ? <p>{hiddenSelected} 个已选对象在筛选范围外。</p> : null}
      </div>
      {selected.size ? <Button size="sm" variant="ghost" disabled={syncing} onClick={() => setSelected(new Set())}>清空勾选</Button> : null}
    </div>
    <PdmsInventoryTree key={JSON.stringify([keyword, status])} objects={filtered} loading={loading} projectId={project.id}
      selected={selected} disabled={syncing} onSelect={selectionChanged} revealMatches={hasFilter && filtered.length <= 100} />
    {exceedsLimit ? <Alert variant="destructive"><AlertDescription>每次最多同步 {MAX_SYNC_OBJECTS} 个对象，请缩小勾选范围。</AlertDescription></Alert> : null}
    <DialogFooter><Button variant="outline" disabled={busy} onClick={onClose}>关闭</Button><Button disabled={loading||syncing||!selected.size||exceedsLimit} onClick={()=>{void submit()}}>{syncing?<Spinner data-icon="inline-start"/>:null}同步选中对象（{selected.size}）</Button></DialogFooter>
  </DialogContent></Dialog>
}
