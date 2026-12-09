import { useEffect,useState, type ReactNode } from 'react'
import { Download, FileOutput, FileUp, TriangleAlert,Workflow } from 'lucide-react'
import { toast } from 'sonner'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { api } from '@/lib/api'
import { busyStatuses, type Job, type Weld } from '@/lib/types'
import {objectLabels,type Project,type AnnotationFocus,type ComponentObject,type ObjectKind,type PlotTarget} from '@/lib/types'
import {ComponentTable} from '@/features/components/ComponentTable'
import {ComponentEditor} from '@/features/components/ComponentEditor'
import { WeldImportDialog } from '@/features/imports/WeldImportDialog'
import { DrawingPreview } from './DrawingPreview'
import { JobContext } from './JobContext'
import { WeldTable } from './WeldTable'
import { MaterialTable } from './MaterialTable'
import { CutTable } from './CutTable'
import { WeldEditor } from './WeldEditor'
import {JobChecks} from './JobChecks'

type Props = { treeManaged?:boolean; job: Job; project?: Project; working: boolean; onChange: (action: () => Promise<Job>) => Promise<Job | null>; onProjects: () => void; onMaterials: () => void; taskControls?: ReactNode; taskSummary?:ReactNode;pipelineControl?: ReactNode;focus?:AnnotationFocus|null;onComponentNumbering?:(kind:ObjectKind,enabled:boolean)=>void;numberingScopeLabel?:string }

export function JobWorkspace({ treeManaged=false, job, project, working, onChange, onProjects, onMaterials, taskControls,taskSummary, pipelineControl,focus,onComponentNumbering,numberingScopeLabel='当前管线' }: Props) {
  const [tab, setTab] = useState('welds')
  const [selectedWeld, setSelectedWeld] = useState<PlotTarget | null>(null)
  const [viewTarget,setViewTarget]=useState<PlotTarget|null>(null)
  const [componentKind,setComponentKind]=useState<ObjectKind>('valve')
  const [editingComponent,setEditingComponent]=useState<ComponentObject|null>(null)
  const locateComponent=(row:ComponentObject)=>{setViewTarget(null);setSelectedWeld({...row,weld_id:row.object_id});setTab('preview')}
  const viewComponent=(row:ComponentObject)=>{setSelectedWeld(null);setViewTarget({...row,weld_id:row.object_id});setTab('preview')}
  const numberComponents=(enabled:boolean)=>{
    setViewTarget(null)
    if(onComponentNumbering)onComponentNumbering(componentKind,enabled)
    else void onChange(()=>api.renumberComponents(job,componentKind,enabled))
  }
  const [importing, setImporting] = useState(false)
  const [editing, setEditing] = useState<Weld | null>(null)
  const [checksOpen,setChecksOpen]=useState(false)
  const recheckInterfaces=async()=>{
    const next=await onChange(()=>api.recheckInterfaces(job))
    if(!next)return
    const pending=next.end_weld_report?.issues.length ?? 0
    if(pending)toast.info(`已核对接口，仍有 ${pending} 处接口待处理。`)
    else toast.success('跨线接口核对完成。')
  }
  useEffect(()=>{
    if(!focus||focus.job_id!==job.id)return
    if(focus.object_type!=='weld'){
      if(focus.object_type==='pipeline'){setTab('log');return}
      setComponentKind(focus.object_type as ObjectKind)
      if(focus.mode==='locate'&&job.pages.length)void api.componentObject(job,focus.object_id).then(locateComponent).catch(error=>toast.error((error as Error).message))
      else {setSelectedWeld(null);setTab('components')}
      return
    }
    const weld=job.welds.find(row=>row.weld_id===focus.object_id)
    if(weld&&focus.mode==='locate'&&job.pages.length){setSelectedWeld(weld);setTab('preview')}
    else {setSelectedWeld(null);setTab('welds')}
  },[focus?.key,job.id])
  const disabled = working || busyStatuses.has(job.status)
  const boundaryCount = job.welds.filter(weld => weld.source === 'boundary' || Boolean(weld.other_pipeline)).length
  const blocked = Boolean(job.table_errors?.length)

  return <>
    <section className="panel job-panel" aria-label={`${job.name} 任务详情`}>
      {taskControls}
      {treeManaged?<h2 className="sr-only">{job.name}</h2>:<div className="job-heading">{pipelineControl || <h2 title={job.name}>{job.name}</h2>}<div className="action-row">{tab!=='components'?<><Button size="sm" variant="ghost" title="可选：复用已有编号与预制／安装分类" disabled={disabled || Boolean(project?.deleted_at)} onClick={() => setImporting(true)}><FileUp data-icon="inline-start" />导入已有表</Button><Button size="sm" variant="outline" asChild><a href={`/api/jobs/${job.id}/welds.csv`} download><Download data-icon="inline-start" />导出焊口表</a></Button></>:null}{!taskControls ? <><Button size="sm" variant="outline" disabled={disabled} onClick={() => { void onChange(() => api.submit(job, 'parse')) }}>解析 IDF</Button><Button size="sm" disabled={disabled || blocked} onClick={() => { void onChange(() => api.submit(job, 'draw')) }}><FileOutput data-icon="inline-start" />生成图纸</Button></> : null}</div></div>}
      {!taskControls?<div className="action-row"><Button variant="outline" size="sm" disabled={disabled} onClick={()=>{void onChange(()=>api.submit(job,'classify'))}}><Workflow data-icon="inline-start"/>划分 S/F 口</Button></div>:null}
      <JobContext job={job} project={project} disabled={disabled} onProjects={onProjects} onImport={treeManaged?()=>setImporting(true):undefined} onChange={onChange} />
      <JobChecks job={job} project={project} open={checksOpen} disabled={disabled} onOpenChange={setChecksOpen} onWelds={()=>setTab('welds')} onLog={()=>setTab('log')}
        onRecheck={()=>{void recheckInterfaces()}} onViewWeld={weld=>{setSelectedWeld(null);setViewTarget(weld);setTab('preview')}}/>
      <Tabs className="job-tabs" value={tab} onValueChange={value => { setTab(value); if (value !== 'preview') {setSelectedWeld(null);setViewTarget(null)} }}>
        <div className="job-tabs-heading"><TabsList variant="line"><TabsTrigger value="welds">焊口表</TabsTrigger><TabsTrigger value="materials">材料表</TabsTrigger><TabsTrigger value="cuts">切管表</TabsTrigger><TabsTrigger value="components">元件表</TabsTrigger><TabsTrigger value="preview">图纸预览</TabsTrigger><TabsTrigger value="log">运行记录</TabsTrigger></TabsList>{taskSummary}</div>
        <TabsContent value="welds"><WeldTable job={job} disabled={disabled} focus={focus} onEdit={setEditing} onReset={() => { void onChange(() => api.resetWelds(job)) }} onClassify={(weld, classification) => { void onChange(() => api.weld(job, weld.weld_id, { classification })) }} onLocate={weld => { setSelectedWeld(weld); setTab('preview') }} /></TabsContent>
        <TabsContent value="components"><ComponentTable managed={treeManaged} job={job} kind={componentKind} onKind={setComponentKind} disabled={disabled} onEdit={setEditingComponent} onLocate={locateComponent} onView={viewComponent} onProjects={onProjects} onRenumber={numberComponents} scopeLabel={numberingScopeLabel} focus={focus}/></TabsContent>
        <TabsContent value="materials"><MaterialTable key={job.id} job={job} disabled={disabled}/></TabsContent>
        <TabsContent value="cuts"><CutTable key={job.id} job={job} disabled={disabled}/></TabsContent>
        <TabsContent value="preview"><DrawingPreview job={job} selectedWeld={selectedWeld} viewTarget={viewTarget} disabled={disabled} onCancel={() => {setSelectedWeld(null);setViewTarget(null)}} onLocate={async (weld, location) => {
          const next = await onChange(() => weld.object_type?api.editComponent(job,weld.weld_id,{location}):api.weld(job, weld.weld_id, { location }))
          if (next) { setSelectedWeld(null); toast.success(`${weld.object_type?objectLabels[weld.object_type]:'焊口'} ${weld.number} 的人工定位已保存。`) }
        }} /></TabsContent>
        <TabsContent value="log"><div className="run-log">
          {job.events.map((event, index) => <div className="log-entry" key={`${event.time}-${index}`}><time>{new Date(event.time).toLocaleTimeString('zh-CN', { hour12: false })}</time><p>{event.message}</p></div>)}
          {job.prefabrication_result?.warnings.length?<Alert><AlertTitle>预制划分数据说明</AlertTitle><AlertDescription>{job.prefabrication_result.warnings.map(message=><p key={message}>{message}</p>)}</AlertDescription></Alert>:null}
          {job.warnings.length ? <Alert><TriangleAlert /><AlertTitle>源文件与规则复核</AlertTitle><AlertDescription><ul>{job.warnings.map(message => <li key={message}>{message}</li>)}</ul></AlertDescription></Alert> : null}
          {job.result ? <div className="result-files"><Button size="sm" variant="outline" asChild><a href={api.file(job, 'delivery.zip')} download><Download data-icon="inline-start" />下载图纸交付包</a></Button><Button size="sm" variant="outline" asChild><a href={api.file(job, 'issues.json')} download>复核清单</a></Button></div> : null}
          {job.engine_attempted ? <Button size="sm" variant="outline" asChild><a href={`/api/jobs/${job.id}/engine-log`} download>下载引擎日志</a></Button> : null}
        </div></TabsContent>
      </Tabs>
      <div className="job-status"><span>{job.result ? `${job.result.incomplete ? '图纸不完整 · ' : ''}当前管线 ${job.result.pages} 页 · 标注 ${job.result.annotated} 个焊口${job.result.component_annotations ? ` · ${job.result.component_annotations} 个专项标注` : ''} · 未定位 ${job.result.unresolved} 个` : `${job.welds.length} 个焊口 · 已定位 ${job.summary.located} 个 · 可编辑编号与分类`}</span><div className="action-row">{boundaryCount || job.warnings.length || job.result?.issues ? <Button size="xs" variant="link" onClick={() => setChecksOpen(true)}>查看提示</Button> : null}{job.result ? <Button asChild size="sm" variant="outline"><a href={api.file(job, 'delivery.zip')} download><Download data-icon="inline-start" />当前管线结果</a></Button> : null}</div></div>
    </section>
    <WeldImportDialog open={importing} onOpenChange={setImporting} job={job} onImported={next => { setSelectedWeld(null); void onChange(() => Promise.resolve(next)) }} />
    {editing ? <WeldEditor key={editing.weld_id} weld={editing} disabled={disabled} numberingStart={job.numbering_start_weld_id === editing.weld_id} onClose={() => setEditing(null)} onSave={async values => Boolean(await onChange(() => api.weld(job, editing.weld_id, values)))} /> : null}
    {editingComponent?<ComponentEditor key={editingComponent.object_id} row={editingComponent} disabled={disabled} onClose={()=>setEditingComponent(null)} onSave={async number=>Boolean(await onChange(()=>api.editComponent(job,editingComponent.object_id,{number})))}/>:null}
  </>
}
