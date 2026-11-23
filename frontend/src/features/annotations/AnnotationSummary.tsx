import { Button } from '@/components/ui/button'
import type { AnnotationSummary as Summary } from '@/lib/types'

export function AnnotationSummary({summary,onIssues,onPipelines}:{summary?:Summary;onIssues:()=>void;onPipelines:()=>void}) {
  if(!summary)return null
  return <div className="annotation-summary" aria-label="标注检查汇总">
    <Button size="xs" variant="link" onClick={onPipelines}>异常管线 {summary.affected_pipelines}</Button>
    <Button size="xs" variant="link" onClick={onIssues}>异常对象 {summary.issue_objects}</Button>
    <span>未定位 {summary.unlocated}</span><span>待复核 {summary.warnings}</span>
    {summary.unannotated>0?<span>未标注 {summary.unannotated}</span>:null}
    {summary.incomplete_pipelines>0?<strong>图纸不完整 {summary.incomplete_pipelines} 条</strong>:summary.errors>0?<strong>存在未处理项</strong>:summary.pending>0?<span>待定位 {summary.pending} 个</span>:summary.issue_objects===0?<span>当前无标注异常</span>:null}
  </div>
}
