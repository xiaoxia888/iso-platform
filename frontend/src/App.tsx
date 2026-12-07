import { useCallback, useEffect, useRef, useState } from 'react'
import { BookOpen, CircleCheck, Folder, FolderKanban, Layers3, Plus, Settings2, Upload, Workflow } from 'lucide-react'
import { toast } from 'sonner'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from '@/components/ui/empty'
import { NativeSelect, NativeSelectOptGroup, NativeSelectOption } from '@/components/ui/native-select'
import { Skeleton } from '@/components/ui/skeleton'
import { Toaster } from '@/components/ui/sonner'
import { NewJobDialog } from '@/features/imports/NewJobDialog'
import {ImportReportDialog} from '@/features/imports/ImportReportDialog'
import type {ImportReport,TaskImportResult} from '@/lib/types'
import { MaterialsPage } from '@/features/materials/MaterialsPage'
import { ProjectsPage } from '@/features/projects/ProjectsPage'
import { ProfilesPage } from '@/features/profiles/ProfilesPage'
import { EngineSettings } from '@/features/settings/EngineSettings'
import { ScopeWorkspace } from '@/features/workspace/ScopeWorkspace'
import {useTreeScope} from '@/hooks/use-tree-scope'
import type {ImportProgress,DrawingSite} from '@/lib/types'
import { DeletePipelineDialog } from '@/features/tree/DeletePipelineDialog'
import { DrawingTreePanel } from '@/features/tree/DrawingTreePanel'
import { useWorkspace } from '@/hooks/use-workspace'
import { api } from '@/lib/api'
import { ProjectEditor } from '@/features/projects/ProjectEditor'
import type { AnnotationFocus,DrawingTemplate,DrawingZone,TreePipeline, EngineSettings as Settings, Project } from '@/lib/types'

type View = 'workspace' | 'projects' | 'profiles' | 'materials' | 'settings'
const navigation = [{ id: 'workspace', name: '出图工作台', icon: Layers3 }, { id: 'projects', name: '项目管理', icon: FolderKanban }, { id: 'profiles', name: '出图配置', icon: Settings2 }, { id: 'materials', name: '全局材质库', icon: BookOpen }, { id: 'settings', name: '引擎设置', icon: Settings2 }] as const

export default function App() {
  const [creatingProject,setCreatingProject]=useState(false)
  const [deletingPipeline,setDeletingPipeline]=useState<TreePipeline|null>(null)
  const [view, setView] = useState<View>('workspace')
  const [importing, setImporting] = useState(false)
  const [importProgress,setImportProgress]=useState<ImportProgress|null>(null)
  const [importReport,setImportReport]=useState<ImportReport|null>(null)
  const [settings, setSettings] = useState<Settings | null>(null)
  const [projects, setProjects] = useState<Project[]>([])
  const [profiles,setProfiles]=useState<import('./lib/types').DrawingProfile[]>([])
  const [templates, setTemplates] = useState<DrawingTemplate[]>([])
  const [projectId, setProjectId] = useState('')
  const [annotationFocus,setAnnotationFocus]=useState<AnnotationFocus|null>(null)
  const [zone,setZone]=useState<DrawingZone|null>(null),[zoneBrowsing,setZoneBrowsing]=useState(true),[treeVersion,setTreeVersion]=useState(0)
  const [openingPipeline,setOpeningPipeline]=useState('')
  const pipelineRequest=useRef(0),currentProject=useRef(projectId)
  currentProject.current=projectId
  const workspace = useWorkspace(projectId)
  const treeScope=useTreeScope(projectId,treeVersion,workspace.job?`${workspace.job.id}:${workspace.job.updated_at}`:'',async()=>{
    if(workspace.task)await workspace.refreshPipelines(workspace.task.id)
    await workspace.refreshCurrent()
  })
  const reloadProjects = useCallback(async (signal?:AbortSignal) => {
    const [data, options] = await Promise.all([api.projects(signal), api.profiles(signal)])
    if (signal?.aborted) return
    setProjects(data.items);setTemplates(data.templates);setProfiles(options.items)
  }, [])
  const { refreshCurrent } = workspace
  useEffect(() => {
    void api.settings().then(setSettings).catch(error => toast.error(error.message))
  }, [])
  useEffect(() => {
    if (view !== 'workspace') return
    const controller = new AbortController()
    void reloadProjects(controller.signal).catch(error => { if (!controller.signal.aborted) toast.error(error.message) })
    void refreshCurrent(controller.signal)
    return () => controller.abort()
  }, [view, reloadProjects, refreshCurrent])
  useEffect(() => {
    if (workspace.loading) return
    if(projectId&&!projects.some(value=>value.id===projectId)){workspace.clearPipeline();setProjectId(projects.find(value=>value.enabled)?.id||'');return}
    if (!projects.length || projectId) return
    const saved = localStorage.getItem('pdms-iso-project-v1')
    const initial = projects.find(project => project.id === saved) || projects.find(project => project.id === workspace.tasks[0]?.project_id) || projects.find(project => project.enabled)
    if (initial) setProjectId(initial.id)
  }, [projects, workspace.loading, projectId, workspace.tasks])
  useEffect(()=>{
    setZone(null);setZoneBrowsing(true);setOpeningPipeline('')
    if(!projectId)return
    const controller=new AbortController(),saved=localStorage.getItem(`pdms-iso-zone-v1:${projectId}`)
    if(saved)void api.treeZone(saved,controller.signal).then(value=>{if(value.project_id===projectId)setZone(value)}).catch(()=>{})
    return()=>controller.abort()
  },[projectId])
  useEffect(() => {
    if (!projectId) return
    localStorage.setItem('pdms-iso-project-v1', projectId)
  }, [projectId])
  const project = projects.find(project => project.id === projectId)
  const job = workspace.job?.project_id === projectId ? workspace.job : null
  const task = workspace.task?.project_id === projectId ? workspace.task : null
  useEffect(()=>{
    if(!job?.zone_id||treeScope.mode!=='pipeline'||treeScope.node.id!==job.id)return
    const controller=new AbortController()
    void api.treeZone(job.zone_id,controller.signal).then(setZone).catch(()=>{})
    return()=>controller.abort()
  },[job?.id,treeScope.mode,treeScope.node.id])
  const chooseZone=(value:DrawingZone)=>{pipelineRequest.current++;setOpeningPipeline('');treeScope.pickZone(value);setZone(value);setZoneBrowsing(true);localStorage.setItem(`pdms-iso-zone-v1:${projectId}`,value.id)}
  const chooseSite=(value:DrawingSite)=>{pipelineRequest.current++;setOpeningPipeline('');treeScope.pickSite(value);setZone(null);setZoneBrowsing(true)}
  const openPipeline=async(row:TreePipeline)=>{
    const generation=++pipelineRequest.current;setOpeningPipeline(row.id)
    try{
      const [parent,child]=await Promise.all([api.task(row.task_id),api.get(row.id)])
      if(generation!==pipelineRequest.current||parent.project_id!==currentProject.current)return
      workspace.selectPipeline(parent,row.id,child);treeScope.pickPipeline(row);setAnnotationFocus(null);setZoneBrowsing(false)
    }catch(error){if(generation===pipelineRequest.current)toast.error((error as Error).message)}
    finally{if(generation===pipelineRequest.current)setOpeningPipeline('')}
  }
  const importFiles=()=>{if(zone)setImporting(true);else{setView('workspace');toast.info('请先创建 SITE 和 ZONE，并选中要导入的 ZONE。')}}
  const loadExample=async()=>{
    if(!zone)return
    const next=await workspace.runTask(()=>api.taskExample(projectId,zone.id),true)
    if(next){treeScope.pickPipeline(next.pipelines[0],true);setZoneBrowsing(false);setTreeVersion(v=>v+1)}
  }
  const treeEpoch=String(treeVersion)
  const activeProjects = projects.filter(value => !value.deleted_at)
  const configured = settings?.available && settings.password_configured

  return <div className="app-shell">
    <aside className="sidebar"><a className="brand" href="#" onClick={event => { event.preventDefault(); setView('workspace') }}><Workflow aria-hidden="true" /><span>管道出图</span></a>
      <nav aria-label="主导航">{navigation.map(item => <Button key={item.id} aria-label={item.name} variant={view === item.id ? 'secondary' : 'ghost'} onClick={() => setView(item.id)}><item.icon data-icon="inline-start" /><span>{item.name}</span></Button>)}</nav>
      <div className="sidebar-footer"><Folder aria-hidden="true" /><span>本地工作空间</span></div>
    </aside>
    <div className="app-content"><header className="topbar"><div className="breadcrumbs"><span>工作台</span><span>/</span><strong>{navigation.find(item => item.id === view)?.name}</strong></div><div className="engine-indicator"><Button size="icon-sm" variant="ghost" aria-label="打开引擎设置" onClick={() => setView('settings')}><Settings2 /></Button><Badge variant={configured ? 'success' : 'warning'}>{configured ? <CircleCheck data-icon="inline-start" /> : null}{configured ? 'PDMS 已配置' : '引擎未配置'}</Badge></div></header>
      <main className={view === 'workspace' ? 'workspace-page' : undefined}>
        {view === 'settings' ? <EngineSettings settings={settings} onSaved={setSettings} /> : null}
        {view === 'projects' ? <ProjectsPage projects={projects} profiles={profiles} settings={settings} selected={projectId} onOpenPipeline={(id,row)=>{setProjectId(id);setView('workspace');void openPipeline(row)}} onSelect={id => { setProjectId(id); setView('workspace') }} onSaved={async () => { await reloadProjects(); await workspace.reload(); setTreeVersion(v=>v+1) }} /> : null}
        {view === 'profiles' ? <ProfilesPage selected={project?.profile_id||''} templates={templates} onSaved={async()=>{await reloadProjects()}}/> : null}
        {view === 'materials' ? <MaterialsPage /> : null}
        {view === 'workspace' ? <>
          <h1 className="sr-only">出图工作台</h1>
          <div className="workspace-toolbar"><div className="project-picker"><label htmlFor="workspace-project">当前项目</label><NativeSelect id="workspace-project" className="project-select" value={projectId} onChange={event => setProjectId(event.target.value)}><NativeSelectOptGroup label="项目">{activeProjects.map(project => <NativeSelectOption key={project.id} value={project.id}>{project.name}{project.enabled ? '' : '（停用）'}</NativeSelectOption>)}</NativeSelectOptGroup></NativeSelect></div><div className="action-row"><Button variant="outline" size="sm" onClick={()=>setCreatingProject(true)}>新建项目</Button><Button variant="outline" size="sm" disabled={workspace.working || treeScope.busy || !zone || !projectId || !project?.enabled} onClick={()=>{void loadExample()}}><Upload data-icon="inline-start" />载入示例</Button><Button size="sm" disabled={treeScope.busy||!zone||!projectId || !project?.enabled || Boolean(project.deleted_at)} onClick={importFiles}><Plus data-icon="inline-start" />导入 IDF</Button></div></div>
          {workspace.error ? <Alert variant="destructive"><AlertDescription>{workspace.error}<Button variant="link" size="sm" onClick={() => { void workspace.reload() }}>重新连接</Button></AlertDescription></Alert> : null}
          <div className="workspace-grid">{projectId?<DrawingTreePanel key={projectId} projectId={projectId} disabled={workspace.working||treeScope.busy||!project?.enabled||Boolean(project.deleted_at)} health={treeScope.health} scopeNode={treeScope.node} onSite={chooseSite} zone={zone} selected={treeScope.mode==='pipeline'?treeScope.node.id:''} version={treeEpoch} onZone={chooseZone} onOpen={row=>{void openPipeline(row)}} onRefresh={()=>setTreeVersion(v=>v+1)} onDeletePipeline={setDeletingPipeline} onZoneDeleted={()=>{treeScope.clearSelection();setZone(null);setZoneBrowsing(false);localStorage.removeItem(`pdms-iso-zone-v1:${projectId}`)}}/>:<div className="panel"><Skeleton className="h-16 w-full"/></div>}
            {projectId?<ScopeWorkspace tree={treeScope} job={job} project={project} working={workspace.working||Boolean(openingPipeline)} browsing={zoneBrowsing||!job} onBrowse={()=>{treeScope.browseRange();setZoneBrowsing(true)}} onOpen={row=>{void openPipeline(row)}} onDelete={setDeletingPipeline} onDeleted={async ids=>{if(job&&ids.includes(job.id))workspace.clearPipeline();else if(task)await workspace.refreshPipelines(task.id);await workspace.reload();setZoneBrowsing(true);setTreeVersion(v=>v+1)}} onTablesImported={async()=>{if(task)await workspace.refreshPipelines(task.id);await workspace.refreshCurrent()}} onChange={workspace.run} focus={annotationFocus} onFocus={setAnnotationFocus} onProjects={()=>setView('profiles')} onMaterials={()=>setView('materials')}/>:null}
          </div>
        </> : null}
      </main>
    </div>
    <NewJobDialog open={importing} onOpenChange={setImporting} busy={workspace.working} progress={importProgress} projects={projects} projectId={projectId} zone={zone} onProject={setProjectId} onCreate={async (mode, files, selectedProject, title,ignored) => {
      if(!zone)return false
      setView('workspace')
      setImportProgress({phase:'preparing',status:'running',done:0,total:0,success:0,failed:0,current:''})
      const result:{value:TaskImportResult|null}={value:null}
      await workspace.runTask(async()=>{result.value=await api.importTask(mode,files,selectedProject,title,zone.id,ignored,setImportProgress);return result.value.task},true)
      if(!result.value)return false
      if(result.value.task){treeScope.pickPipeline(result.value.task.pipelines[0],true);setZoneBrowsing(false);setTreeVersion(v=>v+1)}
      if(result.value.report.failed||result.value.report.unmatched.length)setImportReport(result.value.report)
      else toast.success(`已导入 ${result.value.report.imported} 条管线${result.value.report.ignored?`，忽略 ${result.value.report.ignored} 个系统辅助文件`:''}。`)
      return true
    }} />
    {creatingProject?<ProjectEditor onSaved={async value=>{await reloadProjects();setProjectId(value.id)}} profiles={profiles} settings={settings} onClose={()=>setCreatingProject(false)}/>:null}
    {deletingPipeline?<DeletePipelineDialog pipeline={deletingPipeline} onClose={()=>setDeletingPipeline(null)} onDeleted={async row=>{await workspace.refreshPipelines(row.task_id);treeScope.toggle([row.id],false);if(row.id===job?.id){workspace.clearPipeline();if(zone)treeScope.pickZone(zone);else treeScope.pickProject();setZoneBrowsing(true)}setTreeVersion(v=>v+1)}}/>:null}
    {importReport?<ImportReportDialog report={importReport} onClose={()=>setImportReport(null)}/>:null}
    <Toaster theme="light" position="bottom-right" richColors />
  </div>
}
