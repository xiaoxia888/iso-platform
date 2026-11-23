import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { NativeSelect,NativeSelectOptGroup,NativeSelectOption } from '@/components/ui/native-select'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Spinner } from '@/components/ui/spinner'
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from '@/components/ui/table'
import { TableMessage } from '@/components/common/TableMessage'
import { PageControls } from '@/components/common/PageControls'
import { api } from '@/lib/api'
import type { PdmsPipeline, PdmsPull, PdmsSync, Project } from '@/lib/types'
import { PdmsSyncCell,syncLabels } from './PdmsSyncCell'

export function PdmsDialog({ project, onClose, onDone }: { project:Project; onClose:()=>void; onDone:()=>Promise<void> }) {
  const [rows, setRows] = useState<PdmsPipeline[]>([])
  const [selected, setSelected] = useState<string[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(1)
  const [limit, setLimit] = useState(20)
  const [result, setResult] = useState<PdmsPull|null>(null)
  const [error, setError] = useState('')
  const [statusError, setStatusError] = useState('')
  const [status, setStatus] = useState('all')
  const syncing=busy||rows.some(row=>row.sync?.status==='syncing')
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
        if(active){setRows(values=>values.map(row=>({...row,sync:data.items[row.ref]||row.sync})));setStatusError('')}
      } catch(error) {if(active)setStatusError(`状态暂未刷新：${(error as Error).message}`)}
      if(active)timer=setTimeout(()=>{void poll()},2000)
    }
    timer=setTimeout(()=>{void poll()},1000)
    return()=>{active=false;clearTimeout(timer)}
  },[project.id,syncing])
  const filtered = rows.filter(row => (status==='all'||(row.sync?.status||'pending')===status)&&`${row.name} ${row.site} ${row.zone}`.toLowerCase().includes(query.trim().toLowerCase()))
  const currentPage = Math.min(page, Math.max(1, Math.ceil(filtered.length/limit)))
  const visible = filtered.slice((currentPage-1)*limit, currentPage*limit)
  const applyStates=(states:Record<string,PdmsSync>)=>setRows(values=>values.map(row=>({...row,sync:states[row.ref]||row.sync})))
  const submit = async () => {
    setBusy(true); setError('')
    try {
      const value = await api.pullPdms(project.id, selected)
      setResult(value)
      setStatusError('')
      applyStates(value.sync)
      setSelected(value.failed.map(row => row.ref))
      const message=`已同步 ${value.items.length} 条管线${value.failed.length ? `，${value.failed.length} 条失败` : ''}。`
      if(!value.failed.length)toast.success(message)
      else if(value.items.length)toast.warning(message)
      else toast.error(`同步失败：${value.failed.length} 条管线，请查看列表中的原因。`)
      try {await onDone()} catch(error) {setError(`同步结果已保存，项目列表刷新失败：${(error as Error).message}`)}
    } catch (error) {
      setError((error as Error).message)
      try {applyStates((await api.pdmsStatus(project.id)).items)} catch {setStatusError('状态暂未刷新，请重新打开窗口查看。')}
    }
    finally { setBusy(false) }
  }
  return <Dialog open onOpenChange={open => { if (!open && !busy) onClose() }}><DialogContent className="pdms-source-dialog">
    <DialogHeader><DialogTitle>读取 PDMS · {project.name}</DialogTitle><DialogDescription>
      {project.pdms_source?.project} · {project.pdms_source?.mdb}。读取原生 IDF、PLT／HIT 和 PDF，同一 ZONE 内同名管线覆盖。“已同步”表示文件已校验并保存；生成平台编号图纸请到出图工作台操作。
    </DialogDescription></DialogHeader>
    <div className="pdms-source-filters"><Input aria-label="搜索原生管线" value={query} onChange={event => { setQuery(event.target.value); setPage(1) }} placeholder="搜索管线、SITE 或 ZONE" />
      <NativeSelect aria-label="筛选同步状态" value={status} onChange={event=>{setStatus(event.target.value);setPage(1)}}><NativeSelectOptGroup label="同步状态"><NativeSelectOption value="all">全部状态</NativeSelectOption>{Object.entries(syncLabels).map(([key,label])=><NativeSelectOption key={key} value={key}>{label}</NativeSelectOption>)}</NativeSelectOptGroup></NativeSelect>
    </div>
    {error?<Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>:null}
    {statusError?<Alert><AlertDescription>{statusError}</AlertDescription></Alert>:null}
    <p className="pdms-sync-summary" aria-live="polite">{syncing?'正在逐条同步，可搜索、翻页查看进度。':result?`本次：${result.items.length} 条成功，${result.failed.length} 条失败。${result.failed.length?'失败项已保留勾选，可直接重试。':'可关闭窗口前往出图工作台。'}`:'同步状态及失败原因会保留；可勾选已同步管线重新读取。'}</p>
    <div className="pdms-source-table" aria-busy={loading}><Table><TableHeader><TableRow>
      <TableHead><Checkbox aria-label="选择本页管线" disabled={loading||syncing||!visible.length} checked={visible.length>0&&visible.every(row=>selected.includes(row.ref))} onCheckedChange={checked=>setSelected(values=>checked?[...new Set([...values,...visible.map(row=>row.ref)])]:values.filter(value=>!visible.some(row=>row.ref===value)))}/></TableHead>
      <TableHead>管线</TableHead><TableHead>SITE／ZONE</TableHead><TableHead>同步状态</TableHead>
    </TableRow></TableHeader><TableBody><TableMessage columns={4} loading={loading} empty={!filtered.length}/>
      {!loading ? visible.map(row => <TableRow key={row.ref}><TableCell><Checkbox disabled={syncing} aria-label={`选择 ${row.name}`} checked={selected.includes(row.ref)} onCheckedChange={checked=>setSelected(values=>checked?[...values,row.ref]:values.filter(value=>value!==row.ref))}/></TableCell><TableCell>{row.name}</TableCell><TableCell>{row.site}<small className="cell-description">{row.zone}</small></TableCell><TableCell><PdmsSyncCell sync={row.sync} projectId={project.id} pipeRef={row.ref}/></TableCell></TableRow>) : null}
    </TableBody></Table></div>
    <PageControls label="原生管线" total={filtered.length} page={currentPage} limit={limit} loading={loading} onPage={setPage} onLimit={value=>{setLimit(value);setPage(1)}}/>
    <DialogFooter><Button variant="outline" disabled={busy} onClick={onClose}>关闭</Button><Button disabled={loading||syncing||!selected.length} onClick={()=>{void submit()}}>{syncing?<Spinner data-icon="inline-start"/>:null}同步选中管线（{selected.length}）</Button></DialogFooter>
  </DialogContent></Dialog>
}
