import {useEffect,useMemo,useRef,useState} from 'react'
import {toast} from 'sonner'
import {api} from '@/lib/api'
import type {DrawingSite,DrawingZone,TreeScope,TreeHealth,ScopeNode,ScopeOperation,TreePipeline} from '@/lib/types'

const emptyHealth:TreeHealth={pipelines:{},sites:{},zones:{},since:'',import_report:null}

export function useTreeScope(projectId:string,structureVersion:number,jobUpdate:string,onFinished:()=>Promise<unknown>){
  const [node,setNode]=useState<ScopeNode>({kind:'project',id:'',name:'当前项目'})
  const [listingNode,setListingNode]=useState<ScopeNode>({kind:'project',id:'',name:'当前项目'})
  const [manualIds,setManualIds]=useState<Set<string>>(()=>new Set())
  const [mode,setMode]=useState<'none'|'node'|'pipeline'|'manual'>('none')
  const [listingIds,setListingIds]=useState<{signature:string;ids:string[]}>({signature:'',ids:[]})
  const [health,setHealth]=useState<TreeHealth>(emptyHealth)
  const [operation,setOperation]=useState<ScopeOperation|null>(null)
  const [submitting,setSubmitting]=useState(false)
  const [generation,setGeneration]=useState(0)
  const since=useRef(''),finish=useRef(onFinished)
  finish.current=onFinished
  const busy=submitting||operation?.status==='queued'||operation?.status==='running'
  const listingScope=useMemo<TreeScope>(()=>({project_id:projectId,kind:listingNode.kind,node_id:listingNode.id}),[projectId,listingNode])
  const listingSignature=JSON.stringify(listingScope)
  const checked=useMemo(()=>mode==='node'?new Set(listingIds.signature===listingSignature?listingIds.ids:[]):mode==='pipeline'?new Set([node.id]):mode==='manual'?manualIds:new Set<string>(),[mode,node.id,manualIds,listingIds,listingSignature])
  const hasSelection=mode==='node'&&Boolean(node.id)||checked.size>0
  const scope=useMemo<TreeScope>(()=>mode==='node'?{project_id:projectId,kind:node.kind,node_id:node.id}:{project_id:projectId,kind:'pipelines',job_ids:[...checked].sort()},[projectId,node,mode,checked])
  const signature=JSON.stringify(scope)
  useEffect(()=>{const initial:ScopeNode={kind:'project',id:projectId,name:'当前项目'};setNode(initial);setListingNode(initial);setMode('none');setManualIds(new Set());setListingIds({signature:'',ids:[]});setOperation(null);setHealth(emptyHealth);since.current=''},[projectId])
  useEffect(()=>{
    if(!projectId)return
    const controller=new AbortController()
    void api.currentScopeOperation(projectId,controller.signal).then(setOperation).catch(()=>{})
    return()=>controller.abort()
  },[projectId])
  useEffect(()=>{
    if(!projectId)return
    const controller=new AbortController()
    void api.treeHealth(projectId,since.current,controller.signal).then(value=>{
      since.current=value.since;setHealth(old=>({...value,pipelines:{...old.pipelines,...value.pipelines}}))
    }).catch(()=>{})
    return()=>controller.abort()
  },[projectId,structureVersion,jobUpdate,operation?.id,operation?.status,operation?.progress.done,generation])
  useEffect(()=>{
    if(!operation||!['queued','running'].includes(operation.status))return
    const controller=new AbortController()
    const refreshInterval=operation.action==='weld-number'?350:800
    const timer=setInterval(()=>{void api.scopeOperation(operation.id,controller.signal).then(async value=>{
      setOperation(value)
      if(!['queued','running'].includes(value.status)){
        clearInterval(timer);await finish.current();setGeneration(v=>v+1)
        if(value.location_summary){
          const {found,remaining}=value.location_summary
          const message=`已补定位 ${found} 个焊口，仍待定位 ${remaining} 个。`
          if(remaining||value.progress.failed)toast.warning(message)
          else toast.success(message)
        }
        else if(value.status==='completed')toast.success('所选范围操作已完成。')
        else toast.warning(`本次成功 ${value.progress.success} 条，失败 ${value.progress.failed} 条，请查看异常管线。`)
      }
    }).catch(error=>{if(error.name!=='AbortError')toast.error(error.message)})},refreshInterval)
    return()=>{clearInterval(timer);controller.abort()}
  },[operation?.id,operation?.status,operation?.action])
  const pick=(value:ScopeNode)=>{setNode(value);setListingNode(value);setMode('node');setManualIds(new Set())}
  const toggle=(ids:string[],selected:boolean)=>{const next=new Set(checked);ids.forEach(id=>selected?next.add(id):next.delete(id));setManualIds(next);setMode('manual')}
  const run=async(action:ScopeOperation['action'],objectType='',enabled=true)=>{
    if(!hasSelection){toast.info('请先选择节点或勾选管线。');return null}
    setSubmitting(true)
    try{const next=await api.scopeAction(scope,action,objectType,enabled);setOperation(next);return next}catch(error){toast.error((error as Error).message);return null}finally{setSubmitting(false)}
  }
  return {scope,signature,listingScope,listingSignature,node,checked,health,operation,busy,generation,structureVersion,hasSelection,mode,
    syncListingIds:(key:string,ids:string[])=>setListingIds(previous=>previous.signature===key&&previous.ids.join(',')===ids.join(',')?previous:{signature:key,ids}),
    pickSite:(site:DrawingSite)=>pick({kind:'site',id:site.id,name:site.name}),
    pickZone:(zone:DrawingZone)=>pick({kind:'zone',id:zone.id,name:zone.name}),
    pickPipeline:(row:Pick<TreePipeline,'id'|'name'>,_force=false)=>{setNode({kind:'pipelines',id:row.id,name:row.name});setMode('pipeline');setManualIds(new Set([row.id]))},
    pickProject:()=>pick({kind:'project',id:projectId,name:'当前项目'}),toggle,clearChecked:()=>{setManualIds(new Set());setMode('manual')},clearSelection:()=>{setManualIds(new Set());setMode('none')},run,
    browseRange:()=>{if(mode==='pipeline'){setManualIds(new Set([node.id]));setNode(listingNode);setMode('manual')}},
    afterDeletion:()=>{setMode('none');setManualIds(new Set());if(node.kind==='pipelines')setNode(listingNode);setOperation(null);since.current='';setGeneration(v=>v+1)},
    afterTableImport:()=>{setOperation(null);setGeneration(v=>v+1)},
    refresh:()=>setGeneration(v=>v+1),label:!hasSelection?'请选择节点或勾选管线':mode==='manual'?`已勾选 ${checked.size} 条管线`:node.kind==='project'?'当前项目全部管线':`${node.kind==='pipelines'?'管线':node.kind.toUpperCase()} ${node.name}`}
}
