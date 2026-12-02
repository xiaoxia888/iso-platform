import {Button} from '@/components/ui/button'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {Progress} from '@/components/ui/progress'
import {Alert,AlertTitle,AlertDescription} from '@/components/ui/alert'
import {Download,LoaderCircle} from 'lucide-react'
import {api} from '@/lib/api'
import {scopeOperationActive,type ScopeOperation} from '@/lib/types'

export const scopeActionLabels={parse:'解析 IDF',classify:'划分 S/F 口',segment:'管线分段',draw:'生成图纸',fabrication:'生成预制管段图',number:'专项标注','weld-number':'焊口编号','material-number':'元件编号','locate-welds':'焊口定位'}

export function scopeProgressDisplay(operation: ScopeOperation) {
  const busy = scopeOperationActive(operation.status)
  const progress = operation.progress
  const phase = operation.phase_progress
  const committed = progress.total ? progress.done / progress.total * 100 : 0
  let percent = committed
  if (busy && phase && committed<100) {
    const fraction = (phase.step - 1 + (phase.total ? phase.done / phase.total : 0)) / phase.steps
    const staged = progress.total ? ((phase.offset ?? 0) + fraction * (phase.pipelines ?? progress.total)) / progress.total * 100 : 0
    percent = Math.max(committed, Math.min(99,staged))
  }
  const count = `已处理 ${progress.done}/${progress.total} 条管线`
  const status = ({
    queued:'排队中',running:'处理中',stopping:'正在停止',stopped:'已停止',
    completed:'已完成',partial:'部分完成',failed:'执行失败',timed_out:'超时停止',interrupted:'已中断',
  } as Record<string,string>)[operation.status] || '已结束'
  const phaseUnit = operation.action==='fabrication' ? '个管段'
    : operation.action==='classify'&&phase?.step===2 ? '条规则' : '条管线'
  const phaseText = operation.phase && phase?.total && (operation.action==='classify'||operation.current_pipeline)
    ? `${operation.phase} · ${phase.done}/${phase.total} ${phaseUnit}`
    : operation.phase
  return {busy,percent,count,status,phaseText}
}

type Props = {
  operation:ScopeOperation
  exporting:boolean
  stopping:boolean
  pollUnavailable:boolean
  onStop:()=>void
  onClose:()=>void
  onDownload:()=>void
}

export function ScopeProgressDialog({operation,exporting,stopping,pollUnavailable,onStop,onClose,onDownload}:Props){
  const {busy,percent,count,status,phaseText}=scopeProgressDisplay(operation),p=operation.progress
  const locations=operation.location_summary
  const stopPending=stopping||operation.status==='stopping'
  const activeLabel=operation.status==='running'?(phaseText||status):status
  return <Dialog open onOpenChange={open=>{if(!open)onClose()}}><DialogContent className="scope-progress-dialog"><DialogHeader><DialogTitle>{scopeActionLabels[operation.action]}进度</DialogTitle><DialogDescription>{activeLabel}</DialogDescription></DialogHeader>
    <div className="scope-operation-progress" aria-live="polite">
      <div className="scope-progress-count"><strong>{count}</strong>{busy?<LoaderCircle aria-hidden className="size-4 animate-spin motion-reduce:animate-none"/>:null}</div>
      <Progress aria-label="范围操作进度" aria-valuetext={count} value={percent}/>
      {locations
        ? <p>已核对 {p.success} 条 · 运行失败 {p.failed} 条</p>
        : <p>成功 {p.success} · 失败 {p.failed}</p>}
      {locations?<p>已补定位 {locations.found} 个 · 仍待定位 {locations.remaining} 个 · 跳过 {locations.skipped} 条管线</p>:null}
      {operation.current_pipeline?<p className="scope-progress-pipeline">{busy?'当前管线':'结束时所在管线'} {operation.current_pipeline}</p>:null}
      {!busy&&operation.error&&phaseText?<p className="text-muted-foreground">最后进展 · {phaseText}</p>:null}
      {pollUnavailable&&busy?<p className="text-muted-foreground">暂时无法读取进度，正在重试。</p>:null}
    </div>
    {operation.error?<Alert variant="destructive"><AlertDescription>{operation.error}</AlertDescription></Alert>:null}
    {operation.action==='fabrication'&&operation.status==='partial'?<p className="text-sm text-muted-foreground">部分管段未完成，原因见下载包中的管段索引。</p>:null}
    {operation.action==='segment'&&p.failed>0?<Alert><AlertTitle>部分管线的材质需要维护</AlertTitle><AlertDescription>可下载一个 Excel 错误清单，维护材质库后重新执行管线分段。失败管线的原焊口表保留。</AlertDescription></Alert>:null}
    {!busy&&locations?.remaining?<p className="text-sm text-muted-foreground">在焊口表按「未定位／有歧义」筛选，可在「标注检查」列查看原因。</p>:null}
    <DialogFooter>
      {operation.action==='segment'&&p.failed>0?<Button variant="outline" disabled={exporting} onClick={onDownload}><Download data-icon="inline-start"/>{exporting?'导出中…':'下载错误清单'}</Button>:null}
      {operation.artifacts.includes('fabrication.zip')?<Button variant="outline" asChild>
        <a href={api.scopeOperationFile(operation.id,'fabrication.zip')} download><Download data-icon="inline-start"/>下载预制管段图</a>
      </Button>:null}
      {busy&&(operation.can_stop||stopPending)?<Button variant="destructive" disabled={stopPending} onClick={onStop}>{stopPending?'正在停止…':'停止任务'}</Button>:null}
      <Button onClick={onClose}>{busy?'后台运行':'完成'}</Button>
    </DialogFooter>
  </DialogContent></Dialog>
}
