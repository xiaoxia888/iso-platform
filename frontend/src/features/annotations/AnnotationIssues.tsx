import { useState } from 'react'
import { Download,ArrowLeft } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { NativeSelect,NativeSelectOption } from '@/components/ui/native-select'
import { Table,TableHeader,TableHead,TableRow,TableBody,TableCell } from '@/components/ui/table'
import { PageControls } from '@/components/common/PageControls'
import { TableMessage } from '@/components/common/TableMessage'
import { usePageQuery } from '@/hooks/use-page-query'
import { api } from '@/lib/api'
import { coordinateText } from '@/lib/coordinates'
import type { AnnotationObject,DrawingTask } from '@/lib/types'
import { locationLabels,labelLabels } from './states'

export function AnnotationIssues({task,disabled,onOpen,onBack}:{task:DrawingTask;disabled:boolean;onOpen:(row:AnnotationObject,locate:boolean)=>void;onBack:()=>void}) {
  const [search,setSearch]=useState(''),[type,setType]=useState(''),[code,setCode]=useState(''),[severity,setSeverity]=useState('')
  const [page,setPage]=useState(1),[limit,setLimit]=useState(10)
  const filters={search,object_type:type,code,severity}
  const {data,loading}=usePageQuery(signal=>api.annotationPage(task.id,filters,page,limit,signal),[task.id,task.updated_at,task.summary.annotation?.issue_objects,search,type,code,severity,page,limit])
  return <div className="annotation-issues" aria-label="批量标注异常清单">
    <div className="annotation-heading"><Button size="sm" variant="ghost" onClick={onBack}><ArrowLeft data-icon="inline-start"/>返回管线详情</Button><span>按当前任务查询 · {data?.filtered ?? '—'} 个异常对象</span><Button size="sm" variant="outline" asChild><a href={api.annotationCsv(task.id,filters)} download><Download data-icon="inline-start"/>导出异常清单</a></Button></div>
    <div className="annotation-filters"><Input aria-label="搜索标注异常" placeholder="搜索管线号、编号或原因" value={search} onChange={event=>{setSearch(event.target.value);setPage(1)}}/>
      <NativeSelect aria-label="异常对象类型" value={type} onChange={event=>{setType(event.target.value);setPage(1)}}><NativeSelectOption value="">全部对象</NativeSelectOption>{data?.object_types.map(option=><NativeSelectOption key={option.value} value={option.value}>{option.label}</NativeSelectOption>)}</NativeSelect>
      <NativeSelect aria-label="标注异常类型" value={code} onChange={event=>{setCode(event.target.value);setPage(1)}}><NativeSelectOption value="">全部异常</NativeSelectOption>{data?.codes.map(option=><NativeSelectOption key={option.value} value={option.value}>{option.label}</NativeSelectOption>)}</NativeSelect>
      <NativeSelect aria-label="异常级别" value={severity} onChange={event=>{setSeverity(event.target.value);setPage(1)}}><NativeSelectOption value="">全部级别</NativeSelectOption><NativeSelectOption value="error">需处理</NativeSelectOption><NativeSelectOption value="warning">需复核</NativeSelectOption></NativeSelect>
    </div>
    <div className="annotation-table"><Table><TableHeader><TableRow>{['管线号','对象类型','对象编号','定位状态','标注状态','异常原因','操作'].map(name=><TableHead key={name}>{name}</TableHead>)}</TableRow></TableHeader><TableBody>
      <TableMessage columns={7} loading={loading} empty={!data?.items.length}/>
      {!loading?data?.items.map(row=><TableRow key={row.id}><TableCell title={row.pipeline}>{row.pipeline}</TableCell><TableCell>{row.object_label}</TableCell><TableCell><strong>{row.number || '—'}</strong><small className="cell-description">{row.kind.toUpperCase()}</small></TableCell>
        <TableCell><Badge variant={row.severity==='error'?'destructive':'warning'}>{locationLabels[row.location_status]||row.location_status}</Badge></TableCell><TableCell>{labelLabels[row.label_status]||row.label_status}</TableCell>
        <TableCell className="annotation-reason"><span>{row.reason}</span>{row.xyz_mm?<small className="cell-description">{coordinateText(row.xyz_mm)}</small>:null}</TableCell>
        <TableCell><div className="row-actions"><Button size="xs" variant="link" onClick={()=>onOpen(row,false)}>查看{row.object_label}</Button>{row.object_type!=='pipeline'&&row.code!=='layout_review'?<Button size="xs" variant="outline" disabled={disabled} onClick={()=>onOpen(row,true)}>人工定位</Button>:null}</div></TableCell>
      </TableRow>):null}
    </TableBody></Table></div>
    <PageControls label="标注异常" total={data?.filtered||0} page={data?.page||1} limit={limit} loading={loading} onPage={setPage} onLimit={value=>{setLimit(value);setPage(1)}}/>
  </div>
}
