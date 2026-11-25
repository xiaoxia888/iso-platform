import {Button} from '@/components/ui/button'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {Progress} from '@/components/ui/progress'
import {Alert,AlertTitle,AlertDescription} from '@/components/ui/alert'
import {Download} from 'lucide-react'
import type {ScopeOperation} from '@/lib/types'

export const scopeActionLabels={parse:'解析 IDF',classify:'划分 S/F 口',segment:'管线分段',draw:'生成图纸',number:'元件编号','weld-number':'焊口编号','locate-welds':'焊口定位'}

export function scopeProgressDisplay(operation: ScopeOperation) {
  const busy = ['queued', 'running'].includes(operation.status)
  const progress = operation.progress
  const phase = busy ? operation.phase_progress : undefined
  const percent = phase
    ? Math.min(99, (phase.step - 1 + (phase.total ? phase.done / phase.total : 0)) / phase.steps * 100)
    : progress.total ? progress.done / progress.total * 100 : 0
  const count = phase
    ? `${operation.phase} · ${phase.done}/${phase.total} 条`
    : `已处理 ${progress.done}/${progress.total} 条管线`
  return { busy, percent, count, phase }
}

export function ScopeProgressDialog({operation,exporting,onClose,onDownload}:{operation:ScopeOperation;exporting:boolean;onClose:()=>void;onDownload:()=>void}){
  const {busy,percent,count,phase}=scopeProgressDisplay(operation),p=operation.progress
  const locations=operation.location_summary
  return <Dialog open onOpenChange={open=>{if(!open)onClose()}}><DialogContent className="scope-progress-dialog"><DialogHeader><DialogTitle>{scopeActionLabels[operation.action]}进度</DialogTitle><DialogDescription>{busy?'正在处理所选范围，可转入后台继续运行。':'本次范围操作已结束。'}</DialogDescription></DialogHeader>
    <div className="scope-operation-progress" aria-live="polite">
      <strong>{count}</strong>
      <Progress aria-label="范围操作进度" aria-valuetext={count} value={percent}/>
      {phase ? <p>第 {phase.step}/{phase.steps} 阶段</p> : locations
        ? <p>已核对 {p.success} 条 · 运行失败 {p.failed} 条</p>
        : <p>成功 {p.success} · 失败 {p.failed}</p>}
      {locations?<p>已补定位 {locations.found} 个 · 仍待定位 {locations.remaining} 个 · 跳过 {locations.skipped} 条管线</p>:null}
      {operation.current_pipeline?<p>当前管线 {operation.current_pipeline}</p>:null}
    </div>
    {operation.error?<Alert variant="destructive"><AlertTitle>操作未完成</AlertTitle><AlertDescription>{operation.error}</AlertDescription></Alert>:null}
    {operation.action==='segment'&&p.failed>0?<Alert><AlertTitle>部分管线的材质需要维护</AlertTitle><AlertDescription>可下载一个 Excel 错误清单，维护材质库后重新执行管线分段。失败管线的原焊口表保留。</AlertDescription></Alert>:null}
    {!busy&&locations?.remaining?<p className="text-sm text-muted-foreground">在焊口表按「未定位／有歧义」筛选，可在「标注检查」列查看原因。</p>:null}
    <DialogFooter>{operation.action==='segment'?<Button variant="outline" disabled={exporting} onClick={onDownload}><Download data-icon="inline-start"/>{exporting?'导出中…':'下载错误清单'}</Button>:null}<Button onClick={onClose}>{busy?'后台运行':'完成'}</Button></DialogFooter>
  </DialogContent></Dialog>
}
