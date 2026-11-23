import { useState } from 'react'
import { Download, FileOutput, List, RefreshCw, Workflow } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { NativeSelect, NativeSelectOptGroup, NativeSelectOption } from '@/components/ui/native-select'
import { Spinner } from '@/components/ui/spinner'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { api } from '@/lib/api'
import { taskTitle } from '@/lib/tasks'
import { busyStatuses, statusLabels, type DrawingTask, type Job, type Project } from '@/lib/types'
import { JobWorkspace } from './JobWorkspace'
import { PipelineListDialog } from './PipelineListDialog'
import { AnnotationSummary } from '@/features/annotations/AnnotationSummary'
import { AnnotationIssues } from '@/features/annotations/AnnotationIssues'
import {ImportReportDialog} from '@/features/imports/ImportReportDialog'
import type {ImportReport} from '@/lib/types'
import {toast} from 'sonner'
import type { AnnotationFocus,AnnotationObject } from '@/lib/types'

type Props = { task: DrawingTask; job: Job; project?: Project; working: boolean; onChange: (action: () => Promise<Job>) => Promise<Job | null>; onTask: (action: () => Promise<DrawingTask>) => Promise<DrawingTask | null>; onPipeline: (id: string) => void; onProjects: () => void; onMaterials: () => void;focus:AnnotationFocus|null;onFocus:(focus:AnnotationFocus|null)=>void }

export function TaskWorkspace({ task, job, project, working, onChange, onTask, onPipeline, onProjects, onMaterials,focus,onFocus }: Props) {
  const [scope, setScope] = useState('all')
  const [listing, setListing] = useState(false)
  const [importReport,setImportReport]=useState<ImportReport|null>(null)
  const [reportLoading,setReportLoading]=useState(false)
  const openReport=async()=>{
    if(!task.import_report)return
    setReportLoading(true)
    try{setImportReport(await api.importReport(task.import_report.id))}catch(error){toast.error((error as Error).message)}finally{setReportLoading(false)}
  }
  const [issuesOnly,setIssuesOnly]=useState(false)
  const [view,setView]=useState<'detail'|'issues'>('detail')
  const busy = busyStatuses.has(task.status)
  const disabled = working || busy
  const openIssue=(row:AnnotationObject,locate:boolean)=>{onFocus({job_id:row.job_id,object_id:row.object_id,object_type:row.object_type,mode:locate?'locate':'view',key:Date.now()});onPipeline(row.job_id);setView('detail')}
  const run = (action: 'parse' | 'draw' | 'classify') => { void onTask(() => api.taskAction(task, action, scope === 'current' ? [job.id] : undefined)) }
  const controls = <div className="task-toolbar"><div className="task-identity"><h2>{taskTitle(task)}</h2><Badge variant="outline">{task.summary.pipelines} 条管线</Badge><Button size="icon-xs" variant="ghost" aria-label="查看本批管线" onClick={() => setListing(true)}><List /></Button></div><div className="action-row">
    {task.summary.pipelines > 1 ? <ToggleGroup type="single" variant="outline" size="sm" aria-label="操作范围" value={scope} disabled={disabled} onValueChange={value => { if (value) setScope(value) }}><ToggleGroupItem value="all">全部管线</ToggleGroupItem><ToggleGroupItem value="current">当前管线</ToggleGroupItem></ToggleGroup> : null}
    <Button variant="outline" size="sm" disabled={disabled} onClick={() => run('parse')}><RefreshCw data-icon="inline-start" />解析 IDF</Button><Button variant="outline" size="sm" disabled={disabled} onClick={()=>run('classify')}>{task.status==='classifying'?<Spinner data-icon="inline-start"/>:<Workflow data-icon="inline-start"/>}{task.status==='classifying'?`划分中 ${task.progress?.done ?? 0}/${task.progress?.total ?? task.summary.pipelines}`:'划分 S/F 口'}</Button><Button size="sm" disabled={disabled} onClick={() => run('draw')}>{busy && task.status!=='classifying' ? <Spinner data-icon="inline-start" /> : <FileOutput data-icon="inline-start" />}{busy && task.status!=='classifying' ? `${statusLabels[task.status]} ${task.progress?.done ?? 0}/${task.progress?.total ?? task.summary.pipelines}` : '生成图纸'}</Button>
    {task.import_report?<Button size="sm" variant="ghost" disabled={reportLoading} onClick={()=>{void openReport()}}>导入结果{task.import_report.failed?` · ${task.import_report.failed} 条失败`:''}</Button>:null}
    {task.result ? <Button size="sm" variant="outline" asChild><a href={api.taskFile(task, 'delivery.zip')} download><Download data-icon="inline-start" />下载结果</a></Button> : null}
  </div></div>
  const pipelineControl = <div className="pipeline-picker"><h2 className="sr-only">{job.name}</h2><label htmlFor="active-pipeline">管线</label><NativeSelect id="active-pipeline" value={job.id} disabled={working} onChange={event => onPipeline(event.target.value)}><NativeSelectOptGroup label="本批管线">{task.pipelines.map(pipeline => <NativeSelectOption key={pipeline.id} value={pipeline.id}>{pipeline.name} · {statusLabels[pipeline.status] || pipeline.status}</NativeSelectOption>)}</NativeSelectOptGroup></NativeSelect></div>
  const summary=<AnnotationSummary summary={task.summary.annotation} onIssues={()=>{onFocus(null);setView('issues')}} onPipelines={()=>{setIssuesOnly(true);setListing(true)}}/>
  return <>{importReport?<ImportReportDialog report={importReport} onClose={()=>setImportReport(null)}/>:null}{view==='issues'?<section className="panel job-panel">{controls}{summary}<AnnotationIssues task={task} disabled={disabled} onOpen={openIssue} onBack={()=>setView('detail')}/></section>:<JobWorkspace key={job.id} job={job} project={project} working={disabled} onChange={onChange} onProjects={onProjects} onMaterials={onMaterials} taskControls={controls} taskSummary={summary} pipelineControl={pipelineControl} focus={focus?.job_id===job.id?focus:null} numberingScopeLabel={scope==='all'&&task.summary.pipelines>1?'全部管线':'当前管线'} onComponentNumbering={(kind,enabled)=>{void onTask(()=>api.taskComponentNumbering(task,kind,enabled,scope==='current'?[job.id]:undefined))}} />}{listing ? <PipelineListDialog task={task} issuesOnly={issuesOnly} onClose={() => {setListing(false);setIssuesOnly(false)}} onSelect={id => { onPipeline(id); setListing(false);setIssuesOnly(false) }} /> : null}</>
}
