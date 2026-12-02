import {useEffect,useState} from 'react'
import {ArrowLeft,Download,FileOutput,Scissors,Workflow,ChevronDown,CheckCheck,Trash2,FileUp,Hash,Tags} from 'lucide-react'
import {toast} from 'sonner'
import {Button} from '@/components/ui/button'
import {Badge} from '@/components/ui/badge'
import {Progress} from '@/components/ui/progress'
import {Checkbox} from '@/components/ui/checkbox'
import {Input} from '@/components/ui/input'
import {ToggleGroup,ToggleGroupItem} from '@/components/ui/toggle-group'
import {DropdownMenu,DropdownMenuTrigger,DropdownMenuContent,DropdownMenuGroup,DropdownMenuItem,DropdownMenuSeparator,DropdownMenuLabel} from '@/components/ui/dropdown-menu'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {Table,TableHeader,TableHead,TableBody,TableRow,TableCell} from '@/components/ui/table'
import {PageControls} from '@/components/common/PageControls'
import {TableMessage} from '@/components/common/TableMessage'
import {usePageQuery} from '@/hooks/use-page-query'
import type {useTreeScope} from '@/hooks/use-tree-scope'
import {api} from '@/lib/api'
import {objectLabels,scopeOperationActive,type Job,type Project,type TreePipeline,type AnnotationFocus,type ImportReport,type TreeScope} from '@/lib/types'
import {ImportReportDialog} from '@/features/imports/ImportReportDialog'
import {JobWorkspace} from './JobWorkspace'
import {ScopeDeleteDialog} from '@/features/tree/ScopeDeleteDialog'
import {ScopeTableImportDialog} from '@/features/imports/ScopeTableImportDialog'
import {ScopeProgressDialog,scopeActionLabels as actions,scopeProgressDisplay} from './ScopeProgressDialog'

type Tree=ReturnType<typeof useTreeScope>
type Props={tree:Tree;job:Job|null;project?:Project;working:boolean;browsing:boolean;onBrowse:()=>void;onOpen:(row:TreePipeline)=>void;onDelete:(row:TreePipeline)=>void;onDeleted:(ids:string[])=>Promise<void>;onTablesImported:()=>Promise<void>;onChange:(action:()=>Promise<Job>)=>Promise<Job|null>;onProjects:()=>void;onMaterials:()=>void;focus:AnnotationFocus|null;onFocus:(value:AnnotationFocus|null)=>void}

const scopeKey=(scope:TreeScope)=>JSON.stringify([scope.project_id,scope.kind,scope.node_id||'',[...(scope.job_ids||[])].sort()])

export function ScopeWorkspace({tree,job,project,working,browsing,onBrowse,onOpen,onDelete,onDeleted,onTablesImported,onChange,onProjects,onMaterials,focus}:Props){
  const [search,setSearch]=useState(''),[filter,setFilter]=useState('all'),[page,setPage]=useState(1),[limit,setLimit]=useState(20)
  const [exporting,setExporting]=useState(false),[errors,setErrors]=useState(false),[report,setReport]=useState<ImportReport|null>(null)
  const [deletion,setDeletion]=useState<{scope:TreeScope;label:string}|null>(null),[importing,setImporting]=useState<{scope:TreeScope;label:string}|null>(null),[progressOpen,setProgressOpen]=useState(false)
  useEffect(()=>{if(scopeOperationActive(tree.operation?.status))setProgressOpen(true)},[tree.operation?.id])
  const disabled=working||tree.busy||!project?.enabled
  const {data:pageData,loading}=usePageQuery(async signal=>({...await api.scopePage(tree.listingScope,search,filter==='all'?'':filter,page,limit,signal),scopeSignature:tree.listingSignature}),[tree.listingSignature,search,filter,page,limit,tree.operation?.progress.done,tree.generation,tree.structureVersion,job?.id,job?.revision])
  const data=pageData?.scopeSignature===tree.listingSignature?pageData:null
  useEffect(()=>{if(data)tree.syncListingIds(tree.listingSignature,data.job_ids)},[data?.job_ids,tree.listingSignature])
  const summary=data?.summary||{total:0,error:0,review:0,pending:0,ok:0}
  const targetCount=tree.hasSelection?(tree.mode==='node'?summary.total:tree.checked.size):0
  const exportScope=async(kind:string,scope=tree.scope,operationId?:string)=>{
    setExporting(true)
    try {
      await api.scopeExport(scope,kind,operationId)
    } catch(error) {
      toast.error((error as Error).message)
    } finally {
      setExporting(false)
    }
  }
  const openReport=async()=>{if(tree.health.import_report)try{setReport(await api.importReport(tree.health.import_report.id))}catch(error){toast.error((error as Error).message)}}
  const ids=data?.items.map(row=>row.id)||[]
  const checked=ids.length>0&&ids.every(id=>tree.checked.has(id))?true:ids.some(id=>tree.checked.has(id))?'indeterminate':false
  const operation=tree.operation
  const progress=operation?.progress
  const displayProgress=operation?scopeProgressDisplay(operation):null
  const progressText=operation?.location_summary
    ? `${progress?.done}/${progress?.total} · 已补定位 ${operation.location_summary.found} 个 · 仍待定位 ${operation.location_summary.remaining} 个`
    : progress ? `${progress.done}/${progress.total} · 成功 ${progress.success} · 失败 ${progress.failed}` : ''
  const toolbar=<div className="panel scope-toolbar" aria-label="所选范围操作">
    <div className="scope-heading"><strong title={tree.label}>{tree.label}</strong><Badge variant="outline">{targetCount} 条管线</Badge>{tree.checked.size?<Button size="xs" variant="link" onClick={tree.clearChecked}>清除勾选</Button>:null}<Button variant="link" size="xs" onClick={()=>{tree.pickProject();onBrowse()}}>选择整个项目</Button>{job&&!browsing?<Button variant="ghost" size="xs" onClick={onBrowse}><ArrowLeft data-icon="inline-start"/>范围列表</Button>:null}<Button size="xs" variant="outline" className="ml-auto" disabled={disabled||!targetCount} onClick={()=>setImporting({scope:tree.scope,label:tree.label})}><FileUp data-icon="inline-start"/>导入表格</Button><Button size="xs" variant="destructive" disabled={disabled||!targetCount} onClick={()=>setDeletion({scope:tree.scope,label:tree.label})}><Trash2 data-icon="inline-start"/>批量删除</Button></div>
    <div className="scope-actions">
      <Button size="sm" variant="outline" disabled={disabled||!targetCount} onClick={()=>{void tree.run('segment')}}><Scissors data-icon="inline-start"/>管线分段</Button>
      <Button size="sm" variant="outline" disabled={disabled||!targetCount} onClick={()=>{void tree.run('classify')}}><Workflow data-icon="inline-start"/>划分 S/F 口</Button>
      <Button size="sm" variant="outline" disabled={disabled||!targetCount} onClick={()=>{void tree.run('weld-number')}}><Hash data-icon="inline-start"/>焊口编号</Button>
      <Button size="sm" variant="outline" disabled={disabled||!targetCount} onClick={()=>{void tree.run('material-number')}}><Tags data-icon="inline-start"/>元件编号</Button>
      <DropdownMenu><DropdownMenuTrigger asChild><Button size="sm" variant="outline" disabled={disabled||!targetCount}><CheckCheck data-icon="inline-start"/>专项标注<ChevronDown data-icon="inline-end"/></Button></DropdownMenuTrigger><DropdownMenuContent><DropdownMenuGroup><DropdownMenuLabel>作用于当前选择范围</DropdownMenuLabel>{(['support','valve','flange'] as const).map(kind=><DropdownMenuItem key={kind} onSelect={()=>{void tree.run('number',kind,true)}}>生成／更新{objectLabels[kind]}编号</DropdownMenuItem>)}</DropdownMenuGroup><DropdownMenuSeparator/><DropdownMenuGroup>{(['support','valve','flange'] as const).map(kind=><DropdownMenuItem key={kind} onSelect={()=>{void tree.run('number',kind,false)}}>取消{objectLabels[kind]}标注</DropdownMenuItem>)}</DropdownMenuGroup></DropdownMenuContent></DropdownMenu>
      <Button size="sm" disabled={disabled||!targetCount} onClick={()=>{void tree.run('draw')}}><FileOutput data-icon="inline-start"/>生成图纸</Button>
      <Button size="sm" variant="outline" disabled={disabled||!targetCount} onClick={()=>{void tree.run('fabrication')}}>生成预制管段图</Button>
      <DropdownMenu><DropdownMenuTrigger asChild><Button size="sm" variant="outline" disabled={disabled||exporting||!targetCount}><Download data-icon="inline-start"/>{exporting?'导出中…':'导出'}<ChevronDown data-icon="inline-end"/></Button></DropdownMenuTrigger>
        <DropdownMenuContent>
          <DropdownMenuGroup>{([['welds-xlsx','焊口表（Excel）'],['welds','焊口表（CSV）'],['materials-xlsx','材料表（Excel）'],['materials','材料表（CSV）'],['cuts-xlsx','切管表（Excel）'],['cuts','切管表（CSV）'],['support','支架表'],['valve','阀门表'],['flange','法兰表'],['drawings','图纸与交付包']] as const).map(([kind,label])=>
            <DropdownMenuItem key={kind} onSelect={()=>{void exportScope(kind)}}>{label}</DropdownMenuItem>)}
          </DropdownMenuGroup>
          <DropdownMenuSeparator/>
          <DropdownMenuGroup><DropdownMenuItem onSelect={()=>{void exportScope('material-errors')}}>材质错误清单.xlsx</DropdownMenuItem></DropdownMenuGroup>
        </DropdownMenuContent>
      </DropdownMenu>

      <Button size="sm" variant="ghost" disabled={!tree.hasSelection} onClick={()=>setErrors(true)}>材质错误清单</Button>{tree.health.import_report?<Button size="xs" variant="link" onClick={()=>{void openReport()}}>导入结果{tree.health.import_report.failed?` · ${tree.health.import_report.failed} 条失败`:''}</Button>:null}
      {operation?.action==='draw'&&operation.progress.success>0&&operation.artifacts.includes('delivery.zip')&&scopeKey(operation.scope)===scopeKey(tree.scope)?<Button size="sm" variant="outline" asChild><a href={api.scopeOperationFile(operation.id,'delivery.zip')} download>下载本次图纸</a></Button>:null}
    </div>
    {operation&&displayProgress?<div className="scope-progress">
      <span>{scopeKey(operation.scope)!==scopeKey(tree.scope)&&!displayProgress.busy?'上次操作 · ':''}{actions[operation.action]} · {displayProgress.status} · {progressText}</span>
      {displayProgress.busy?<Progress value={displayProgress.percent} aria-label="后台操作进度" aria-valuetext={displayProgress.count}/>:null}
      <Button size="xs" variant="link" onClick={()=>setProgressOpen(true)}>查看进度</Button>
    </div>:null}
  </div>
  const statusFilter=<ToggleGroup type="single" variant="outline" size="sm" aria-label="管线检查状态" value={filter} onValueChange={value=>{if(value){setFilter(value);setPage(1);if(!browsing)onBrowse()}}}>{([['all','全部',summary.total],['error','异常',summary.error],['review','待复核',summary.review],['pending','待出图',summary.pending],['ok','正常',summary.ok]] as const).map(([value,label,count])=><ToggleGroupItem key={value} value={value}>{label} {count}</ToggleGroupItem>)}</ToggleGroup>
  return <div className="scope-workspace">{toolbar}{browsing||!job?<section className="panel scope-overview" aria-label="所选范围管线"><div className="scope-overview-tools">{statusFilter}<Input aria-label="搜索范围管线" placeholder="搜索管线号或异常原因" value={search} onChange={e=>{setSearch(e.target.value);setPage(1)}}/></div><div className="scope-table" aria-busy={loading}><Table><TableHeader><TableRow><TableHead><Checkbox aria-label="选择本页管线" checked={checked} onCheckedChange={value=>tree.toggle(ids,value===true)}/></TableHead><TableHead>管线号</TableHead><TableHead>SITE / ZONE</TableHead><TableHead>检查状态</TableHead><TableHead>说明</TableHead><TableHead>操作</TableHead></TableRow></TableHeader><TableBody><TableMessage columns={6} loading={loading&&!data} empty={!data?.items.length}/>{data?.items.map(row=><TableRow key={row.id} data-selected={tree.checked.has(row.id)||undefined}><TableCell><Checkbox aria-label={`勾选管线 ${row.name}`} checked={tree.checked.has(row.id)} onCheckedChange={value=>tree.toggle([row.id],value===true)}/></TableCell><TableCell title={row.name}><strong>{row.name}</strong></TableCell><TableCell>{row.hierarchy?.site_name||'—'}<small className="cell-description">{row.hierarchy?.zone_name||'—'}</small></TableCell><TableCell><Badge variant={row.health.state==='error'?'destructive':row.health.state==='review'?'warning':row.health.state==='ok'?'success':'outline'}>{row.health.label}</Badge></TableCell><TableCell className="scope-reason">{row.health.reason||'—'}</TableCell><TableCell><Button size="xs" variant="link" onClick={()=>onOpen(row)}>查看管线</Button><Button size="xs" variant="link" disabled={disabled} onClick={()=>onDelete(row)}>删除</Button></TableCell></TableRow>)}</TableBody></Table></div><PageControls label="范围管线" total={data?.filtered||0} page={data?.page||1} limit={limit} loading={loading&&!data} onPage={setPage} onLimit={value=>{setLimit(value);setPage(1)}}/></section>:<JobWorkspace key={job.id} treeManaged job={job} project={project} working={working||tree.busy} onChange={onChange} onProjects={onProjects} onMaterials={onMaterials} taskControls={<></>} focus={focus}/>}
    {errors?<MaterialErrors scope={tree.scope} signature={tree.signature} version={operation?.updated_at||''} exporting={exporting} onExport={()=>{void exportScope('material-errors')}} onMaterials={onMaterials} onClose={()=>setErrors(false)}/>:null}
    {deletion?<ScopeDeleteDialog {...deletion} onClose={()=>setDeletion(null)} onDeleted={async ids=>{await onDeleted(ids);tree.afterDeletion();onBrowse()}}/>:null}
    {importing?<ScopeTableImportDialog {...importing} onClose={()=>setImporting(null)} onImported={async()=>{await onTablesImported();tree.afterTableImport()}}/>:null}
    {progressOpen&&operation?<ScopeProgressDialog operation={operation} exporting={exporting} stopping={tree.stopPending} pollUnavailable={tree.pollUnavailable}
      onStop={()=>{void tree.stopOperation()}} onClose={()=>setProgressOpen(false)} onDownload={()=>{void exportScope('material-errors',operation.scope,operation.id)}}/>:null}
    {report?<ImportReportDialog report={report} onClose={()=>setReport(null)}/>:null}
  </div>
}

function MaterialErrors({scope,signature,version,exporting,onExport,onMaterials,onClose}:{scope:TreeScope;signature:string;version:string;exporting:boolean;onExport:()=>void;onMaterials:()=>void;onClose:()=>void}){
  const [search,setSearch]=useState(''),[page,setPage]=useState(1),[limit,setLimit]=useState(10)
  const {data,loading}=usePageQuery(signal=>api.scopeMaterialErrors(scope,search,page,limit,signal),[signature,version,search,page,limit])
  return <Dialog open onOpenChange={open=>{if(!open)onClose()}}><DialogContent className="material-error-dialog"><DialogHeader><DialogTitle>材质错误清单</DialogTitle><DialogDescription>同一管线的相同材料问题合并显示。维护材质后重新执行管线分段，会自动使用当前材质库。</DialogDescription></DialogHeader><Input aria-label="搜索材质错误" placeholder="搜索管线、材料代码或描述" value={search} onChange={e=>{setSearch(e.target.value);setPage(1)}}/><div className="scope-table"><Table><TableHeader><TableRow>{['管线号','材料代码','材料描述','错误原因','候选材质','受影响元件数'].map(label=><TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader><TableBody><TableMessage columns={6} loading={loading} empty={!data?.items.length}/>{!loading?data?.items.map((row,index)=><TableRow key={index}><TableCell>{row.pipeline}</TableCell><TableCell>{row.code||'—'}</TableCell><TableCell className="scope-reason">{row.description}</TableCell><TableCell>{row.reason}</TableCell><TableCell>{row.matches||'—'}</TableCell><TableCell>{row.count}</TableCell></TableRow>):null}</TableBody></Table></div><PageControls label="材质问题" total={data?.filtered||0} page={data?.page||1} limit={limit} loading={loading} onPage={setPage} onLimit={value=>{setLimit(value);setPage(1)}}/><DialogFooter><Button variant="outline" onClick={()=>{onClose();onMaterials()}}>维护材质库</Button><Button disabled={exporting} onClick={onExport}><Download data-icon="inline-start"/>导出错误清单.xlsx</Button></DialogFooter></DialogContent></Dialog>
}
