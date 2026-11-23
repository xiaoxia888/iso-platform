import { useState } from 'react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter } from '@/components/ui/dialog'
import { Field,FieldLabel,FieldDescription,FieldGroup } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { api } from '@/lib/api'
import type { DrawingSite,DrawingZone } from '@/lib/types'

export function TreeNodeDialog({kind,projectId,site,onClose,onCreated}:{kind:'site'|'zone';projectId:string;site?:DrawingSite;onClose:()=>void;onCreated:(node:DrawingSite|DrawingZone)=>void}){
  const [name,setName]=useState(''),[busy,setBusy]=useState(false)
  const submit=async(e:React.FormEvent)=>{
    e.preventDefault();setBusy(true)
    try{const node=kind==='site'?await api.createSite(projectId,name):await api.createZone(site!.id,name);onCreated(node);onClose()}
    catch(error){toast.error((error as Error).message)}finally{setBusy(false)}
  }
  return <Dialog open onOpenChange={open=>{if(!open&&!busy)onClose()}}><DialogContent><DialogHeader><DialogTitle>新建 {kind.toUpperCase()}</DialogTitle><DialogDescription>{kind==='site'?'在当前项目下建立装置或区域，随后创建 ZONE。':`所属 SITE：${site?.name}。导入的管线归入这个 ZONE。`}</DialogDescription></DialogHeader><form onSubmit={submit}><FieldGroup><Field><FieldLabel htmlFor="tree-node-name">{kind.toUpperCase()} 名称</FieldLabel><Input id="tree-node-name" required autoFocus maxLength={100} value={name} disabled={busy} placeholder={kind==='site'?'例如：北海项目':'例如：PD20'} onChange={e=>setName(e.target.value)}/>{kind==='zone'?<FieldDescription>该名称将作为下级管线的默认单元号。</FieldDescription>:null}</Field></FieldGroup><DialogFooter><Button type="button" variant="outline" disabled={busy} onClick={onClose}>取消</Button><Button disabled={busy||!name.trim()} type="submit">创建 {kind.toUpperCase()}</Button></DialogFooter></form></DialogContent></Dialog>
}
