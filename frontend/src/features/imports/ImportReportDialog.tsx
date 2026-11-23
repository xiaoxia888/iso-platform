import {useState} from 'react'
import {Download} from 'lucide-react'
import {Button} from '@/components/ui/button'
import {Badge} from '@/components/ui/badge'
import {Alert,AlertDescription} from '@/components/ui/alert'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {Table,TableHeader,TableHead,TableBody,TableRow,TableCell} from '@/components/ui/table'
import {NativeSelect,NativeSelectOptGroup,NativeSelectOption} from '@/components/ui/native-select'
import {PageControls} from '@/components/common/PageControls'
import {api} from '@/lib/api'
import type {ImportReport} from '@/lib/types'

export function ImportReportDialog({report,onClose}:{report:ImportReport;onClose:()=>void}){
  const [status,setStatus]=useState(report.failed?'failed':'all')
  const [page,setPage]=useState(1),[limit,setLimit]=useState(10)
  const rows=report.rows.filter(row=>status==='all'||row.status===status)
  const current=Math.min(page,Math.max(1,Math.ceil(rows.length/limit)))
  return <Dialog open onOpenChange={open=>{if(!open)onClose()}}><DialogContent className="import-report-dialog">
    <DialogHeader><DialogTitle>导入结果</DialogTitle><DialogDescription>有效 IDF {report.total} 个 · 成功 {report.imported} 条 · 失败 {report.failed} 条 · 忽略系统辅助文件 {report.ignored} 个</DialogDescription></DialogHeader>
    {report.unmatched.length?<Alert><AlertDescription>另有 {report.unmatched.length} 个配套文件无法确认所属管线，未导入。{report.unmatched.slice(0,3).map(row=><p key={row.path}>{row.path}：{row.reason}</p>)}</AlertDescription></Alert>:null}
    <div className="listing-toolbar"><NativeSelect aria-label="导入结果筛选" value={status} onChange={event=>{setStatus(event.target.value);setPage(1)}}><NativeSelectOptGroup label="导入状态"><NativeSelectOption value="all">全部管线</NativeSelectOption><NativeSelectOption value="failed">导入失败</NativeSelectOption><NativeSelectOption value="imported">导入成功</NativeSelectOption></NativeSelectOptGroup></NativeSelect>{report.failed?<Button variant="outline" size="sm" asChild><a href={api.importFailures(report.id)} download><Download data-icon="inline-start"/>下载失败清单</a></Button>:null}</div>
    <div className="import-result-table"><Table><TableHeader><TableRow><TableHead>管线 / IDF</TableHead><TableHead>状态</TableHead><TableHead>原因</TableHead></TableRow></TableHeader><TableBody>{rows.slice((current-1)*limit,current*limit).map(row=><TableRow key={row.path}><TableCell className="source-path"><strong>{row.pipeline||'未解析'}</strong><small className="cell-description source-path">{row.path}</small></TableCell><TableCell><Badge variant={row.status==='imported'?'secondary':'destructive'}>{row.status==='imported'?'成功':'失败'}</Badge></TableCell><TableCell className="source-path">{row.reason||'IDF 与配套文件已归入同一管线。'}</TableCell></TableRow>)}{!rows.length?<TableRow><TableCell colSpan={3}>没有符合条件的记录。</TableCell></TableRow>:null}</TableBody></Table></div>
    <PageControls label="管线" total={rows.length} page={current} limit={limit} onPage={setPage} onLimit={value=>{setLimit(value);setPage(1)}}/>
    <DialogFooter><Button onClick={onClose}>完成</Button></DialogFooter>
  </DialogContent></Dialog>
}
