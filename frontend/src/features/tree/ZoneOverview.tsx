import { useState } from 'react'
import { Upload } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Table,TableHeader,TableBody,TableHead,TableCell,TableRow } from '@/components/ui/table'
import { TableMessage } from '@/components/common/TableMessage'
import { PageControls } from '@/components/common/PageControls'
import { usePageQuery } from '@/hooks/use-page-query'
import { api } from '@/lib/api'
import { statusLabels,type DrawingZone,type TreePipeline } from '@/lib/types'

export function ZoneOverview({zone,disabled,version,onImport,onOpen,onDelete}:{zone:DrawingZone;disabled:boolean;version:string;onImport:()=>void;onOpen:(row:TreePipeline)=>void;onDelete:(row:TreePipeline)=>void}){
  const [search,setSearch]=useState(''),[page,setPage]=useState(1),[limit,setLimit]=useState(20)
  const {data,loading}=usePageQuery(signal=>api.treePipelines(zone.id,search,page,signal,limit),[zone.id,search,page,limit,version])
  return <section className="panel zone-overview" aria-label={`ZONE ${zone.name} 管线`}><div className="zone-heading"><div><h2>{zone.name}</h2><p>ZONE · 默认单元号 {zone.name} · {data?.total??0} 条管线</p></div><Button disabled={disabled} onClick={onImport}><Upload data-icon="inline-start"/>导入 IDF</Button></div><Input aria-label="筛选单元管线" placeholder="搜索管线号" value={search} onChange={e=>{setSearch(e.target.value);setPage(1)}}/><div className="zone-table"><Table><TableHeader><TableRow><TableHead>管线号</TableHead><TableHead>源文件</TableHead><TableHead>状态</TableHead><TableHead>操作</TableHead></TableRow></TableHeader><TableBody><TableMessage columns={4} loading={loading} empty={!data?.items.length}/>{!loading?data?.items.map(row=><TableRow key={row.id}><TableCell title={row.name}>{row.name}</TableCell><TableCell title={row.source_path}>{row.source_path}</TableCell><TableCell>{statusLabels[row.status]||row.status}</TableCell><TableCell><Button size="xs" variant="link" onClick={()=>onOpen(row)}>打开管线</Button><Button size="xs" variant="link" disabled={disabled} onClick={()=>onDelete(row)}>删除</Button></TableCell></TableRow>):null}</TableBody></Table></div><PageControls label="单元管线" page={data?.page||1} total={data?.filtered||0} limit={limit} loading={loading} onPage={setPage} onLimit={value=>{setLimit(value);setPage(1)}}/></section>
}
