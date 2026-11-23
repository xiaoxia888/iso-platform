import {useRef} from 'react'
import {toast} from 'sonner'
import {Button} from '@/components/ui/button'
import {Alert,AlertTitle,AlertDescription} from '@/components/ui/alert'
import {api} from '@/lib/api'
import type {Job} from '@/lib/types'

export function PairedFileButton({job,disabled,onChange}:{job:Job;disabled:boolean;onChange:(action:()=>Promise<Job>)=>Promise<Job|null>}) {
  const input=useRef<HTMLInputElement>(null)
  return <><Button size="xs" variant="outline" disabled={disabled} onClick={()=>input.current?.click()}>补充图页</Button>
    <input ref={input} id="paired-page-files" aria-label="补充当前管线图页" className="sr-only" type="file" multiple accept=".plt,.hit,.pdf" disabled={disabled} onChange={event=>{
      const files=Array.from(event.target.files||[]);event.target.value=''
      if(files.length) void onChange(()=>api.pairedFiles(job,files)).then(next=>{if(next)toast.success('配套图页已更新，焊口编号与分类保留。')})
    }}/></>
}

export function PairedInputNotice({job}:{job:Job}) {
  if(job.mode!=='paired')return null
  const report=job.paired_input
  const located=job.welds.filter(w=>w.location).length,missing=job.welds.length-located
  const emptyResult=Boolean(job.result && job.welds.some(row=>row.number) && !job.result.annotated)
  const alignment=report?.geometry_alignment
  if(!missing && !report?.may_be_incomplete && !emptyResult&&!alignment?.suspect)return null
  const title=alignment?.suspect?'PLT／HIT 定位信息需要核对':report?.may_be_incomplete?'配套图页可能不完整':emptyResult?'当前结果没有焊口标注':'部分焊口需要定位'
  return <Alert variant={located===0 && missing>0?'destructive':'info'}><AlertTitle>{title}</AlertTitle><AlertDescription>
    <p>已识别 {job.welds.length} 个焊口 · 已定位 {located} 个 · 未定位 {missing} 个。</p>
    {alignment?.suspect?<p>HIT 中 {alignment.off_geometry}/{alignment.checked} 个管轴或支管根部定位点与 PLT 图元存在布局偏差。自动定位会结合连接顺序和原生轮廓核对，尚未匹配的对象保留待定位。</p>:null}
    {report?.missing_reference_count ? <p>IDF 有 {report.reference_count} 个定位引用，HIT 仅匹配 {report.matched_reference_count} 个。请使用“补充图页”选齐当前管线各页 PLT／HIT。</p>:null}
    {report?.missing_page_count ? <p>未提供的页号：{report.missing_page_numbers.join('、')}。</p>:null}
    {missing>0 ? <p>未定位焊口不会出现在标注图上；补齐文件后仍未定位的，可在焊口表中选择“定位”。</p>:null}
    {missing>0 && job.welds.some(w=>w.source==='split'&&!w.location) ? <p>部分切点缺少可用的管轴或定位控制点，尚未完成自动定位。</p>:null}
    {emptyResult ? <p>请补齐或更换配套图页后生成图纸。</p>:null}
  </AlertDescription></Alert>
}
