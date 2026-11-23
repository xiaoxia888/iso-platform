import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { PageControls } from '@/components/common/PageControls'
import { NativeSelect,NativeSelectOption } from '@/components/ui/native-select'
import { TableMessage } from '@/components/common/TableMessage'
import { usePageQuery } from '@/hooks/use-page-query'
import { api } from '@/lib/api'
import { statusLabels, type DrawingTask } from '@/lib/types'

export function PipelineListDialog({ task, onClose, onSelect,issuesOnly=false }: { task: DrawingTask; onClose: () => void; onSelect: (id: string) => void;issuesOnly?:boolean }) {
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [limit, setLimit] = useState(10)
  const [scope,setScope]=useState(issuesOnly?'issues':'all')
  const {data,loading}=usePageQuery(signal=>api.pipelines(task.id,search,scope==='issues',page,limit,signal),[task.id,task.updated_at,search,scope,page,limit])
  const rows=data?.items||[]
  const current=data?.page||1
  return <Dialog open onOpenChange={open=>{if(!open)onClose()}}><DialogContent className="pipeline-list-dialog"><DialogHeader><DialogTitle>任务管线</DialogTitle><DialogDescription>共 {task.summary.pipelines} 条管线，异常 {task.summary.annotation?.affected_pipelines||0} 条；分页查询。</DialogDescription></DialogHeader>
    <div className="annotation-filters"><Input aria-label="搜索任务管线" placeholder="搜索管线号或源文件路径" value={search} onChange={event=>{setSearch(event.target.value);setPage(1)}}/><NativeSelect aria-label="任务管线范围" value={scope} onChange={event=>{setScope(event.target.value);setPage(1)}}><NativeSelectOption value="all">全部管线</NativeSelectOption><NativeSelectOption value="issues">仅异常管线</NativeSelectOption></NativeSelect></div>
    <div className="pipeline-list-table"><Table><TableHeader><TableRow>{['管线号','源文件','焊口','未定位','异常对象','状态','操作'].map(name=><TableHead key={name}>{name}</TableHead>)}</TableRow></TableHeader><TableBody><TableMessage columns={7} loading={loading} empty={!rows.length}/>{!loading?rows.map(row=><TableRow key={row.id}><TableCell title={row.name}>{row.name}</TableCell><TableCell title={row.source_path}>{row.source_path||'—'}</TableCell><TableCell>{row.summary.welds}</TableCell><TableCell>{row.annotation_summary?.unlocated||0}</TableCell><TableCell>{row.annotation_summary?.issue_objects||0}</TableCell><TableCell title={row.error}>{row.annotation_summary?.incomplete_pipelines ? '图纸不完整' : statusLabels[row.status]||row.status}</TableCell><TableCell><Button size="sm" variant="link" onClick={()=>onSelect(row.id)}>查看</Button></TableCell></TableRow>):null}</TableBody></Table></div>
    <PageControls label="任务管线" page={current} total={data?.filtered||0} limit={limit} loading={loading} onPage={setPage} onLimit={value=>{setLimit(value);setPage(1)}}/>
  </DialogContent></Dialog>
}
