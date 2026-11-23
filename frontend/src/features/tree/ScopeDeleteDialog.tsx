import {useEffect,useState} from 'react'
import {toast} from 'sonner'
import {Button} from '@/components/ui/button'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {Alert,AlertTitle,AlertDescription} from '@/components/ui/alert'
import {Spinner} from '@/components/ui/spinner'
import {api} from '@/lib/api'
import type {TreeScope,ScopeDeletionPreview} from '@/lib/types'

export function ScopeDeleteDialog({scope,label,onClose,onDeleted}:{scope:TreeScope;label:string;onClose:()=>void;onDeleted:(ids:string[])=>Promise<void>}){
  const [preview,setPreview]=useState<ScopeDeletionPreview|null>(null),[loading,setLoading]=useState(true),[busy,setBusy]=useState(false),[error,setError]=useState('')
  const inspect=async()=>{setLoading(true);setError('');setPreview(null);try{setPreview(await api.previewScopeDeletion(scope))}catch(e){setError((e as Error).message)}finally{setLoading(false)}}
  useEffect(()=>{void inspect()},[])
  const submit=async()=>{
    if(!preview)return
    setBusy(true);setError('')
    try{const result=await api.deleteScope(preview);await onDeleted(result.job_ids);toast.success(`已永久删除 ${result.deleted} 条管线。`);onClose()}
    catch(e){setError((e as Error).message);setPreview(null)}finally{setBusy(false)}
  }
  return <Dialog open onOpenChange={open=>{if(!open&&!busy)onClose()}}><DialogContent><DialogHeader><DialogTitle>批量删除管线</DialogTitle><DialogDescription>{label}。确认后永久删除所选管线的源文件、表格及图纸，SITE／ZONE 目录保留，删除后无法恢复。</DialogDescription></DialogHeader>
    {loading?<p className="flex items-center gap-2"><Spinner/>正在核对删除范围…</p>:null}
    {preview?<div className="scope-delete-preview"><strong>本次删除 {preview.count} 条管线</strong><ul>{preview.sample.map((row,i)=><li key={i}>{row.name}{row.zone?` · ${row.zone}`:''}</li>)}</ul>{preview.count>preview.sample.length?<p>另有 {preview.count-preview.sample.length} 条管线</p>:null}</div>:null}
    {error?<Alert variant="destructive"><AlertTitle>尚未删除</AlertTitle><AlertDescription>{error}</AlertDescription></Alert>:null}
    <DialogFooter><Button variant="outline" disabled={busy} onClick={onClose}>取消</Button>{error?<Button variant="outline" onClick={()=>{void inspect()}}>重新核对</Button>:null}<Button variant="destructive" disabled={busy||loading||!preview} onClick={()=>{void submit()}}>{busy?<Spinner data-icon="inline-start"/>:null}确认删除 {preview?.count||0} 条管线</Button></DialogFooter>
  </DialogContent></Dialog>
}
