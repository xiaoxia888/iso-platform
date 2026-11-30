import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import {objectLabels,type Job,type Project} from '@/lib/types'
import {PairedFileButton} from './PairedFiles'
import {SourceFilesButton} from './SourceFilesDialog'

type Props = { job: Job; project?: Project; disabled: boolean; onProjects: () => void; onImport?:()=>void; onChange: (action: () => Promise<Job>) => Promise<Job | null> }

export function JobContext({ job, project, disabled, onProjects, onImport, onChange }: Props) {
  const files = job.mode==='paired' ? job.inputs : [...job.inputs,...(job.generated_inputs||[])]
  const fileSummary = ['IDF', 'PLT', 'HIT'].map(extension => `${extension} ${(extension === 'IDF' ? job.inputs : files).filter(file => file.name.toLowerCase().endsWith(`.${extension.toLowerCase()}`)).length}`).join(' · ')
  const template = job.mode==='paired'?(job.source_origin?.kind==='pdms'?'沿用 PDMS 原生图纸':'沿用上传图纸'):job.drawing_templates.find(template => template.id === job.drawing_template)?.name
  const diameter = job.rules.stock_by_dn
  const stock = diameter ? `DN ≤ ${diameter.threshold_dn} 用 ${diameter.small_length_m} m / 大径 ${diameter.large_length_m} m` : `CS ${job.rules.cs_length_m} m / SS ${job.rules.ss_length_m} m`
  const locatedCuts=job.pipe_cuts?.located??job.welds.filter(row=>row.source==='split'&&row.location).length
  const unlocatedCuts=job.pipe_cuts?.unlocated??Math.max(0,(job.pipe_cuts?.count||0)-locatedCuts)
  const cutStatus = job.pipe_cuts?.native ? '已写入交付文件'
    : job.pipe_cuts?.pending || !job.result ? '待生成切管图'
    : '切管图待复核'
  return <div className="job-context">
    {job.hierarchy?.zone_name?<span title={`${job.hierarchy.site_name} / ${job.hierarchy.zone_name}`}>ZONE {job.hierarchy.zone_name}{job.unit_no!==job.hierarchy.zone_name?` · 单元 ${job.unit_no}`:''}</span>:null}
    <span aria-label="本次出图标注">本次标注：焊口{(['valve','flange','support'] as const).filter(kind=>job.component_selection?.[kind]).map(kind=>`＋${objectLabels[kind]}`).join('')}</span>
    <div className="job-configuration" title={`${job.profile_name} · ${template} · ${stock}`}><Button size="xs" variant="link" aria-label="管理出图配置" onClick={onProjects}>{job.profile_name}</Button><span>{template} · {stock}</span></div>
    {!onImport?<span className="input-summary" aria-label="任务文件">{fileSummary}</span>:<Button size="xs" variant="ghost" disabled={disabled} onClick={onImport}>导入已有表</Button>}
    <SourceFilesButton job={job}/>
    {job.pipe_cuts?.count?<span aria-label="切管口定位">{job.pipe_cuts.count} 个切管口 · {cutStatus} · 已定位 {locatedCuts} / 未定位 {unlocatedCuts}</span>:null}
    {job.pipe_cuts?.count?<Button asChild size="xs" variant="outline" disabled={disabled}><a href={api.workingIdf(job.id)} download aria-disabled={disabled} onClick={event=>{if(disabled)event.preventDefault()}}>下载切管 IDF</a></Button>:null}
    {job.mode==='paired'?<PairedFileButton job={job} disabled={disabled} onChange={onChange}/>:null}
    {project && !project.deleted_at && (project.profile_id !== job.profile_id || project.profile_revision !== job.profile_revision) ? <Button size="xs" variant="outline" disabled={disabled} onClick={() => { void onChange(() => api.applyProject(job, project.id)) }}>应用最新配置</Button> : null}
  </div>
}
