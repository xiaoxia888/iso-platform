import {Alert,AlertDescription,AlertTitle} from '@/components/ui/alert'
import {Badge} from '@/components/ui/badge'
import {Button} from '@/components/ui/button'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import type {Job,Project,Weld} from '@/lib/types'
import {EndInterfaceDetails} from './EndInterfaceDetails'
import {PairedInputNotice} from './PairedFiles'
import {PrefabricationSummary,prefabricationNotice} from './PrefabricationSummary'

type Props={job:Job;project?:Project;open:boolean;disabled:boolean;onOpenChange:(open:boolean)=>void;onWelds:()=>void;onLog:()=>void;onRecheck:()=>void;onViewWeld:(weld:Weld)=>void}

export function JobChecks({job,project,open,disabled,onOpenChange,onWelds,onLog,onRecheck,onViewWeld}:Props){
  const prefab=job.prefabrication_result,notice=prefabricationNotice(job,project)
  const awaiting=job.mode==='restore'&&!job.pages.length
  const pendingNumber=job.welds.filter(row=>!row.number).length
  const missing=awaiting?0:job.welds.filter(row=>['unresolved','ambiguous'].includes(row.location_status)).length
  const paired=job.mode==='paired'&&Boolean(job.paired_input?.may_be_incomplete||job.paired_input?.geometry_alignment?.suspect)
  const ends=job.end_weld_report
  const supplements=job.welds.filter(row=>row.cross_line_supplement).length
  const endIssues=ends?.issues ?? [], endNotes=ends?.notes ?? []
  const annotations=Math.max(0,(job.annotation_summary?.warnings ?? 0)-endIssues.length)
  const visible=Boolean(supplements||ends?.suppressed||endIssues.length||endNotes.length||pendingNumber||prefab||missing||paired||job.error||job.table_errors?.length||job.location_update_required||job.warnings.length||annotations)
  const navigate=(action:()=>void)=>{onOpenChange(false);action()}
  return <>
    {visible?<div className="job-check-summary" aria-label="管线提示摘要">
      <div className="job-check-statuses">
        <span>{awaiting?'待准备底图':`已定位 ${job.summary.located}/${job.welds.length}`}</span>
        {pendingNumber?<Badge variant="outline" title="点击焊口编号，按出图配置统一编号">待编号 {pendingNumber}</Badge>:null}
        {supplements?<Badge variant="outline">跨线补焊 {supplements}</Badge>:null}
        {ends?.suppressed?<Badge variant="outline">相邻侧接口 {ends.suppressed}</Badge>:null}
        {prefab?<span aria-label="预制划分结果">S {prefab.shop} · F {prefab.field}{prefab.unknown?` · 未分类 ${prefab.unknown}`:''}</span>:null}
        {job.error?<Badge variant="destructive">运行失败</Badge>:null}
        {missing?<Badge variant="destructive">未定位 {missing}</Badge>:null}
        {job.table_errors?.length?<Badge variant="destructive">表格错误 {job.table_errors.length}</Badge>:null}
        {notice?<Badge variant="warning">S/F 待更新</Badge>:null}
        {paired?<Badge variant="warning">图页信息待核对</Badge>:null}
        {job.location_update_required?<Badge variant="warning">定位待更新</Badge>:null}
        {endIssues.length?<Badge variant="warning">接口待核对 {endIssues.length}</Badge>:null}
        {endNotes.length?<Badge variant="outline">接口说明 {endNotes.length}</Badge>:null}
        {annotations?<Badge variant="warning">标注提示 {annotations}</Badge>:null}
        {job.warnings.length?<Badge variant="outline">规则提示 {job.warnings.length}</Badge>:null}
      </div>
      <Button size="xs" variant="link" onClick={()=>onOpenChange(true)}>提示详情</Button>
    </div>:null}
    <Dialog open={open} onOpenChange={onOpenChange}><DialogContent className="job-check-dialog">
      <DialogHeader><DialogTitle>管线提示</DialogTitle><DialogDescription className="truncate" title={job.name}>{job.name}</DialogDescription></DialogHeader>
      <div className="job-check-details">
        {pendingNumber?<p>有 {pendingNumber} 个焊口待编号。点击「焊口编号」会复核跨线接口，然后按配置统一编号。</p>:null}
        {missing&&job.mode==='restore'?<p>有 {missing} 个焊口尚未定位，可在焊口表筛选“未定位／有歧义”并选择“定位”。</p>:null}
        {missing&&job.mode==='paired'?<p>有 {missing} 个焊口尚未定位，可在焊口表的「标注检查」查看原因。</p>:null}
        {ends?.suppressed?<p>已处理 {ends.suppressed} 个相邻侧重复口。同一接口按已确认的归属编号一次。</p>:null}
        <PrefabricationSummary job={job} project={project}/>
        <PairedInputNotice job={job}/>
        {job.error?<Alert variant="destructive"><AlertTitle>操作未完成</AlertTitle><AlertDescription>{job.error}</AlertDescription></Alert>:null}
        {job.table_errors?.length?<Alert variant="destructive"><AlertTitle>焊口表需要修正</AlertTitle><AlertDescription>{job.table_errors.map(message=><p key={message}>{message}</p>)}</AlertDescription></Alert>:null}
        {job.location_update_required?<Alert variant="info"><AlertTitle>定位需要更新</AlertTitle><AlertDescription>生成图纸时会更新连接与定位信息。</AlertDescription></Alert>:null}
        {job.warnings.length?<Alert><AlertTitle>来源与规则说明</AlertTitle><AlertDescription><ul>{job.warnings.map(message=><li key={message}>{message}</li>)}</ul></AlertDescription></Alert>:null}
        {annotations?<p>标注提示 {annotations} 项，可在焊口表或元件表的“标注检查”列查看具体对象。</p>:null}
        {endIssues.length||endNotes.length?<EndInterfaceDetails items={[...endIssues,...endNotes]} welds={job.welds} onView={weld=>navigate(()=>onViewWeld(weld))}/>:null}
        {!pendingNumber&&!job.error&&!job.table_errors?.length&&!missing&&!paired&&!notice&&!job.location_update_required&&!job.warnings.length&&!annotations&&!endIssues.length&&!endNotes.length?<p>当前没有需要处理的管线提示。</p>:null}
      </div>
      <DialogFooter>{endIssues.length||endNotes.length?<Button variant="outline" disabled={disabled} onClick={onRecheck}>自动核对接口</Button>:null}<Button variant="outline" onClick={()=>navigate(onLog)}>运行记录</Button><Button variant="outline" onClick={()=>navigate(onWelds)}>焊口表</Button><Button onClick={()=>onOpenChange(false)}>关闭</Button></DialogFooter>
    </DialogContent></Dialog>
  </>
}
