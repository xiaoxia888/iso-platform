import {useEffect,useState} from 'react'
import {ChevronRight,ChevronDown,Folder,FolderOpen,FileText,Plus,Trash2,RefreshCw,CircleCheck,TriangleAlert,Clock} from 'lucide-react'
import {toast} from 'sonner'
import {Button} from '@/components/ui/button'
import {Checkbox} from '@/components/ui/checkbox'
import {Input} from '@/components/ui/input'
import {Skeleton} from '@/components/ui/skeleton'
import {Empty,EmptyHeader,EmptyTitle,EmptyDescription} from '@/components/ui/empty'
import {usePageQuery} from '@/hooks/use-page-query'
import {api} from '@/lib/api'
import {statusLabels,type DrawingSite,type DrawingZone,type TreePipeline,type TreeHealth,type ScopeNode,type PipelineHealth} from '@/lib/types'
import {TreeNodeDialog} from './TreeNodeDialog'

function TreePages({page,pages,onPage}:{page:number;pages:number;onPage:(page:number)=>void}){
  return pages>1?<div className="tree-pages"><Button size="xs" variant="ghost" disabled={page<=1} onClick={()=>onPage(page-1)}>上一页</Button><span>{page}/{pages}</span><Button size="xs" variant="ghost" disabled={page>=pages} onClick={()=>onPage(page+1)}>下一页</Button></div>:null
}

export function HealthIcon({health}:{health?:PipelineHealth}){
  const Icon=health?.state==='ok'?CircleCheck:health?.state==='error'||health?.state==='review'?TriangleAlert:Clock
  return <span className="pipeline-state" data-state={health?.state||'pending'} title={health?`${health.label}${health.reason?'：'+health.reason:''}`:'待检查'}><Icon aria-hidden="true"/></span>
}

function NodeCount({value}:{value?:{total:number;issues:number}}){
  return value?<small className="tree-node-count" data-issues={value.issues>0} title={`${value.total} 条管线，${value.issues} 条有异常或待复核`}>{value.issues?`${value.issues}/${value.total}`:value.total}</small>:null
}

type SelectionProps={checked?:Set<string>;onToggle?:(ids:string[],selected:boolean)=>void;health?:TreeHealth;scopeNode?:ScopeNode}
type PipelineProps=SelectionProps&{zone:DrawingZone;selected:string;version:string;disabled:boolean;onOpen:(row:TreePipeline)=>void;onDelete:(row:TreePipeline)=>void}

function Pipelines({zone,selected,version,disabled,onOpen,onDelete,checked,onToggle,health}:PipelineProps){
  const [page,setPage]=useState(1),[search,setSearch]=useState('')
  useEffect(()=>{
    if(!selected)return
    const controller=new AbortController()
    void api.treePipelinePage(zone.id,selected,controller.signal).then(data=>{setSearch('');setPage(data.page)}).catch(()=>{})
    return()=>controller.abort()
  },[zone.id,selected])
  const {data,loading}=usePageQuery(signal=>api.treePipelines(zone.id,search,page,signal),[zone.id,search,page,version])
  return <div className="tree-pipelines"><Input aria-label="搜索单元管线" placeholder="搜索管线" value={search} onChange={e=>{setSearch(e.target.value);setPage(1)}}/>
    {loading&&!data?<Skeleton className="h-10 w-full"/>:data?.items.length?data.items.map(row=><div className="tree-node" key={row.id}>
      {onToggle?<Checkbox aria-label={`选择管线 ${row.name}`} checked={checked?.has(row.id)||false} onCheckedChange={value=>onToggle([row.id],value===true)}/>:null}
      <Button variant={selected===row.id?'secondary':'ghost'} className="tree-pipeline" aria-current={selected===row.id?'true':undefined} title={`${row.name}\n${health?.pipelines[row.id]?.label||statusLabels[row.status]||row.status}`} onClick={()=>onOpen(row)}>
        {health?<HealthIcon health={health.pipelines[row.id]}/>:<FileText data-icon="inline-start"/>}<span className="truncate">{row.name}</span>
      </Button><Button disabled={disabled} className="tree-node-action" size="icon-xs" variant="ghost" aria-label={`删除管线 ${row.name}`} onClick={()=>onDelete(row)}><Trash2/></Button>
    </div>):<p className="tree-hint">{search?'无匹配管线':'选中此 ZONE 后导入 IDF'}</p>}
    <TreePages page={data?.page||1} pages={data?.pages||1} onPage={setPage}/>
  </div>
}

type ZoneProps=SelectionProps&{site:DrawingSite;zone:DrawingZone|null;selected:string;version:string;disabled:boolean;onZone:(zone:DrawingZone)=>void;onOpen:(row:TreePipeline)=>void;onDeletePipeline:(row:TreePipeline)=>void;onDelete:(kind:'site'|'zone',id:string)=>void}
function Zones({site,zone,selected,version,disabled,onZone,onOpen,onDeletePipeline,onDelete,...selection}:ZoneProps){
  const [page,setPage]=useState(1)
  const [opened,setOpened]=useState<Set<string>>(()=>new Set(zone?.site_id===site.id?[zone.id]:[]))
  useEffect(()=>{if(zone?.site_id===site.id)setOpened(previous=>new Set(previous).add(zone.id))},[zone?.id,site.id])
  const toggle=(id:string)=>setOpened(previous=>{const next=new Set(previous);if(next.has(id))next.delete(id);else next.add(id);return next})
  const {data,loading}=usePageQuery(signal=>api.treeZones(site.id,page,signal),[site.id,page,version])
  return <div className="tree-zones">{loading&&!data?<Skeleton className="h-10 w-full"/>:data?.items.length?data.items.map(item=><div key={item.id}>
    <div className="tree-node"><Button size="icon-xs" variant="ghost" aria-label={`${opened.has(item.id)?'折叠':'展开'} ZONE ${item.name}`} onClick={()=>toggle(item.id)}>{opened.has(item.id)?<ChevronDown/>:<ChevronRight/>}</Button><Button variant={selection.scopeNode?.kind==='zone'&&selection.scopeNode.id===item.id?'secondary':'ghost'} className="tree-node-button" aria-expanded={opened.has(item.id)} aria-label={`ZONE ${item.name}`} onClick={()=>{setOpened(previous=>new Set(previous).add(item.id));onZone(item)}}>
      <Folder data-icon="inline-start"/><span className="truncate">{item.name}</span><small>ZONE</small><NodeCount value={selection.health?.zones[item.id]}/>
    </Button><Button size="icon-xs" variant="ghost" className="tree-node-action" disabled={disabled} aria-label={`删除空 ZONE ${item.name}`} onClick={()=>onDelete('zone',item.id)}><Trash2/></Button></div>
    {opened.has(item.id)?<Pipelines zone={item} selected={selected} version={version} disabled={disabled} onOpen={onOpen} onDelete={onDeletePipeline} {...selection}/>:null}
  </div>):<p className="tree-hint">点击 SITE 右侧＋创建 ZONE</p>}<TreePages page={data?.page||1} pages={data?.pages||1} onPage={setPage}/></div>
}

type Props=SelectionProps&{projectId:string;disabled:boolean;zone:DrawingZone|null;selected:string;version:string;onSite?:(site:DrawingSite)=>void;onZone:(zone:DrawingZone)=>void;onOpen:(row:TreePipeline)=>void;onRefresh:()=>void;onZoneDeleted:()=>void;onDeletePipeline:(row:TreePipeline)=>void}
export function DrawingTreePanel({projectId,disabled,zone,selected,version,onSite,onZone,onOpen,onRefresh,onZoneDeleted,onDeletePipeline,...selection}:Props){
  const [page,setPage]=useState(1),[epoch,setEpoch]=useState(0)
  const [opened,setOpened]=useState<Set<string>>(()=>new Set(zone?[zone.site_id]:[]))
  const [creating,setCreating]=useState<{kind:'site'|'zone';site?:DrawingSite}|null>(null)
  useEffect(()=>{if(zone)setOpened(current=>new Set(current).add(zone.site_id))},[zone?.site_id])
  const refreshVersion=`${version}:${epoch}`
  const {data,loading}=usePageQuery(signal=>api.treeSites(projectId,page,signal),[projectId,page,refreshVersion])
  const toggleSite=(id:string)=>setOpened(current=>{const next=new Set(current);if(next.has(id))next.delete(id);else next.add(id);return next})
  const remove=async(kind:'site'|'zone',id:string)=>{
    try{await api.deleteTreeNode(kind,id);if(zone?.id===id)onZoneDeleted();setEpoch(v=>v+1)}catch(error){toast.error((error as Error).message)}
  }
  return <aside className="panel drawing-tree" aria-label="模型结构树"><div className="tree-heading"><h2>模型结构</h2><Button size="xs" variant="outline" disabled={disabled||!projectId} onClick={()=>setCreating({kind:'site'})}><Plus data-icon="inline-start"/>新建 SITE</Button></div>
    {selection.health?<div className="tree-health-legend"><span data-state="ok">● 正常</span><span data-state="review">● 复核</span><span data-state="error">● 异常</span><span>○ 待出图</span></div>:null}
    <nav aria-label="SITE 与 ZONE" className="tree-scroll">{loading&&!data?<Skeleton className="h-16 w-full"/>:data?.items.length?data.items.map(site=><div key={site.id} className="tree-site"><div className="tree-node">
      {onSite?<Button variant="ghost" size="icon-xs" aria-label={`${opened.has(site.id)?'折叠':'展开'} SITE ${site.name}`} onClick={()=>toggleSite(site.id)}>{opened.has(site.id)?<ChevronDown/>:<ChevronRight/>}</Button>:null}
      <Button className="tree-node-button" variant={selection.scopeNode?.kind==='site'&&selection.scopeNode.id===site.id?'secondary':'ghost'} aria-label={`SITE ${site.name}`} aria-expanded={opened.has(site.id)} onClick={()=>{if(onSite){onSite(site);setOpened(current=>new Set(current).add(site.id))}else toggleSite(site.id)}}>
        {!onSite?(opened.has(site.id)?<ChevronDown data-icon="inline-start"/>:<ChevronRight data-icon="inline-start"/>):null}{opened.has(site.id)?<FolderOpen data-icon="inline-start"/>:<Folder data-icon="inline-start"/>}<span className="truncate">{site.name}</span><small>SITE</small><NodeCount value={selection.health?.sites[site.id]}/>
      </Button><Button size="icon-xs" variant="ghost" disabled={disabled} aria-label={`在 SITE ${site.name} 下新建 ZONE`} onClick={()=>setCreating({kind:'zone',site})}><Plus/></Button><Button size="icon-xs" variant="ghost" className="tree-node-action" disabled={disabled} aria-label={`删除空 SITE ${site.name}`} onClick={()=>{void remove('site',site.id)}}><Trash2/></Button></div>
      {opened.has(site.id)?<Zones disabled={disabled} site={site} zone={zone} selected={selected} version={refreshVersion} onZone={onZone} onOpen={onOpen} onDeletePipeline={onDeletePipeline} onDelete={(kind,id)=>{void remove(kind,id)}} {...selection}/>:null}
    </div>):<Empty><EmptyHeader><EmptyTitle>先创建 SITE</EmptyTitle><EmptyDescription>在 SITE 下创建 ZONE，再向 ZONE 导入管线。</EmptyDescription></EmptyHeader></Empty>}<TreePages page={data?.page||1} pages={data?.pages||1} onPage={setPage}/></nav>
    <Button size="sm" variant="ghost" onClick={onRefresh}><RefreshCw data-icon="inline-start"/>刷新结构</Button>
    {creating?<TreeNodeDialog kind={creating.kind} projectId={projectId} site={creating.site} onClose={()=>setCreating(null)} onCreated={node=>{setEpoch(v=>v+1);setOpened(current=>new Set(current).add(creating.kind==='site'?node.id:creating.site!.id));if(creating.kind==='zone')onZone(node as DrawingZone)}}/>:null}
  </aside>
}
