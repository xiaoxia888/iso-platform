import { Fragment,useState,useEffect } from 'react'
import { Download } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { NativeSelect,NativeSelectOption } from '@/components/ui/native-select'
import { Table,TableHead,TableHeader,TableRow,TableBody,TableCell } from '@/components/ui/table'
import { TableMessage } from '@/components/common/TableMessage'
import { PageControls } from '@/components/common/PageControls'
import { usePageQuery } from '@/hooks/use-page-query'
import { api } from '@/lib/api'
import { objectLabels,type ObjectKind,type Job,type ComponentObject,type AnnotationFocus } from '@/lib/types'
import { locationLabels,labelLabels } from '@/features/annotations/states'

export function ComponentTable({managed=false,job,kind,onKind,disabled,onEdit,onLocate,onView,onProjects,onRenumber,scopeLabel,focus}:{managed?:boolean;job:Job;kind:ObjectKind;onKind:(kind:ObjectKind)=>void;disabled:boolean;onEdit:(row:ComponentObject)=>void;onLocate:(row:ComponentObject)=>void;onView:(row:ComponentObject)=>void;onProjects:()=>void;onRenumber:(enabled:boolean)=>void;scopeLabel:string;focus?:AnnotationFocus|null}){
  const [search,setSearch]=useState(''),[page,setPage]=useState(1),[limit,setLimit]=useState(10)
  const {data,loading}=usePageQuery(signal=>api.componentPage(job,kind,search,page,limit,signal),[job.id,job.revision,kind,search,page,limit])
  useEffect(()=>{setPage(1);setSearch('')},[kind,job.id])
  useEffect(()=>{
    if(!focus||focus.object_type!==kind||focus.mode==='locate')return
    let active=true
    void api.componentObject(job,focus.object_id).then(row=>{if(active){setSearch('');setPage(Math.floor((row.sequence-1)/limit)+1)}}).catch(()=>{})
    return()=>{active=false}
  },[focus?.key,job.id,kind,limit])
  const label=objectLabels[kind],enabled=job.component_selection?.[kind],numbered=job.component_numbered?.[kind]??0
  const columns=data?.columns||[]
  return <div className="weld-table-content component-table-content" aria-label={`${label}表`}>
    <div className="component-table-toolbar"><NativeSelect aria-label="元件表类型" size="sm" value={kind} onChange={e=>onKind(e.target.value as ObjectKind)}>{(['valve','flange','support'] as const).map(type=><NativeSelectOption key={type} value={type}>{objectLabels[type]}表（{job.component_summary?.[type]??0}）</NativeSelectOption>)}</NativeSelect><Badge variant={enabled?'outline':'secondary'}>{enabled?'本次出图包含此类':'本次不标注此类'}</Badge><Button size="xs" variant="link" onClick={onProjects}>编号规则</Button>
      {!managed?<><Button size="sm" variant="outline" disabled={disabled} title={`范围：${scopeLabel}；保留人工编号`} onClick={()=>onRenumber(true)}>{numbered?'更新':'生成'}{label}编号</Button>{enabled?<Button size="xs" variant="ghost" disabled={disabled} onClick={()=>onRenumber(false)}>取消{label}标注</Button>:null}<span className="component-scope">{scopeLabel}</span></>:null}<Input aria-label={`搜索${label}表`} placeholder="搜索编号、材料或描述" value={search} onChange={e=>{setSearch(e.target.value);setPage(1)}}/>
      {!managed && (job.component_summary?.[kind] ?? 0) > 0 ? <Button size="sm" variant="outline" asChild><a href={api.componentCsv(job,kind,false,search)} download><Download data-icon="inline-start"/>当前管线</a></Button>:null}{job.task_id&&!managed?<Button size="sm" variant="outline" asChild><a href={api.componentCsv(job,kind,true)} download>任务合并表</a></Button>:null}
    </div>
    <div className="weld-table-scroll"><Table><TableHeader><TableRow>{columns.map((c,i)=><Fragment key={c}><TableHead>{c}</TableHead>{i===3?<TableHead>标注检查</TableHead>:null}</Fragment>)}<TableHead>操作</TableHead></TableRow></TableHeader><TableBody>
      <TableMessage loading={loading} empty={!data?.items.length} columns={columns.length+2}/>
      {!loading?data?.items.map(row=><TableRow key={row.object_id} data-focused={focus?.object_id===row.object_id||undefined}>{columns.map((c,i)=><Fragment key={c}><TableCell className={i===3?'weld-number':undefined} title={String(row.cells[c]??'')}>{row.cells[c]===''||row.cells[c]==null?'—':row.cells[c]}{i===3&&row.members.length>1?<small>{row.object_type==='support'?`${row.members.length} 个同位置元件`:row.pair_kind==='FLANGED-COMPONENT-JOINT'?'垫片定位':'连接组'}</small>:null}</TableCell>{i===3?<TableCell className="weld-annotation" title={row.annotation?.reason||row.review_notes.join('；')}><div><Badge variant={row.annotation?.severity==='error'?'destructive':row.annotation?.severity==='warning'?'warning':'outline'}>{locationLabels[row.annotation?.location_status||row.location_status]||row.location_status}</Badge><span>{row.enabled?labelLabels[row.annotation?.label_status||'pending']:'未启用'}</span></div>{row.annotation?.reason?<small>{row.annotation.reason}</small>:null}</TableCell>:null}</Fragment>)}
        <TableCell><div className="row-actions"><Button size="xs" variant="link" disabled={disabled} aria-label={`编辑${label} ${row.number||'未编号元件'}`} onClick={()=>onEdit(row)}>编辑</Button><Button size="xs" variant="link" disabled={!row.location} onClick={()=>onView(row)}>查看位置</Button><Button size="xs" variant="link" disabled={disabled||!job.pages.length} onClick={()=>onLocate(row)}>人工定位</Button></div></TableCell></TableRow>):null}
    </TableBody></Table></div><PageControls label={label} total={data?.filtered||0} page={data?.page||1} limit={limit} loading={loading} onPage={setPage} onLimit={value=>{setLimit(value);setPage(1)}}/>
  </div>
}
