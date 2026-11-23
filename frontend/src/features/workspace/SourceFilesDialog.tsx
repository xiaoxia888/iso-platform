import {useEffect,useState} from 'react'
import {Download,Files} from 'lucide-react'
import {Button} from '@/components/ui/button'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {Table,TableHeader,TableHead,TableBody,TableRow,TableCell} from '@/components/ui/table'
import {Alert,AlertDescription} from '@/components/ui/alert'
import {api} from '@/lib/api'
import type {Job,SourceFile} from '@/lib/types'

export function SourceFilesButton({job}:{job:Job}){
  const [open,setOpen]=useState(false)
  return <><Button size="xs" variant="outline" onClick={()=>setOpen(true)}><Files data-icon="inline-start"/>源文件</Button>{open?<SourceFilesDialog key={job.id} job={job} onClose={()=>setOpen(false)}/>:null}</>
}

function SourceFilesDialog({job,onClose}:{job:Job;onClose:()=>void}){
  const [items,setItems]=useState<SourceFile[]|null>(null),[error,setError]=useState('')
  useEffect(()=>{const controller=new AbortController();void api.sourceFiles(job.id,controller.signal).then(data=>setItems(data.items)).catch(error=>{if(error.name!=='AbortError')setError(error.message)});return()=>controller.abort()},[job.id])
  return <Dialog open onOpenChange={open=>{if(!open)onClose()}}><DialogContent className="source-files-dialog"><DialogHeader><DialogTitle>管线源文件</DialogTitle><DialogDescription className="source-path">{job.name} · 同一管线的 IDF、各页 PLT／HIT 与可选 PDF 集中查看；下载文件组会放入同一个管线文件夹。</DialogDescription></DialogHeader>
    {error?<Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>:null}
    <div className="import-result-table"><Table><TableHeader><TableRow><TableHead>原始文件</TableHead><TableHead>页码 / 匹配依据</TableHead><TableHead>大小</TableHead><TableHead>操作</TableHead></TableRow></TableHeader><TableBody>{items?.map(file=><TableRow key={file.name}><TableCell className="source-path"><strong>{file.source_path}</strong>{file.source_path.split('/').at(-1)!==file.name?<small className="cell-description">平台配对名称：{file.name}</small>:null}</TableCell><TableCell>{file.page?`第 ${file.page} 页`:'—'}<small className="cell-description">{file.matching||'原始文件'}</small></TableCell><TableCell>{(file.size/1024).toFixed(1)} KB</TableCell><TableCell><Button size="sm" variant="link" asChild><a href={api.sourceFile(job.id,file.name)} download>下载</a></Button></TableCell></TableRow>)}{!items&&!error?<TableRow><TableCell colSpan={4}>正在读取源文件…</TableCell></TableRow>:null}</TableBody></Table></div>
    <DialogFooter><Button variant="outline" onClick={onClose}>关闭</Button><Button asChild disabled={!items?.length}><a href={api.sourceBundle(job.id)} download><Download data-icon="inline-start"/>下载文件组</a></Button></DialogFooter>
  </DialogContent></Dialog>
}
