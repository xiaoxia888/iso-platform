import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter } from '@/components/ui/dialog'
import { Field,FieldLabel,FieldDescription,FieldGroup } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { coordinateText } from '@/lib/coordinates'
import { objectLabels,type ComponentObject } from '@/lib/types'

export function ComponentEditor({row,disabled,onClose,onSave}:{row:ComponentObject;disabled:boolean;onClose:()=>void;onSave:(number:string)=>Promise<boolean>}){
  const [number,setNumber]=useState(row.number)
  return <Dialog open onOpenChange={open=>{if(!open&&!disabled)onClose()}}><DialogContent className="weld-editor-dialog"><DialogHeader><DialogTitle>编辑{objectLabels[row.object_type]} {row.number}</DialogTitle><DialogDescription>{row.xyz_mm ? `${coordinateText(row.xyz_mm)} · ${row.members.length} 个来源元件` : '导入编号，可在图纸上定位。'}</DialogDescription></DialogHeader>
    <form onSubmit={e=>{e.preventDefault();void onSave(number).then(saved=>{if(saved)onClose()})}}><FieldGroup><Field><FieldLabel htmlFor="edit-component-number">{objectLabels[row.object_type]}编号</FieldLabel><Input id="edit-component-number" maxLength={80} value={number} disabled={disabled} onChange={e=>setNumber(e.target.value)}/><FieldDescription>手动编号在重新解析后保留。留空恢复自动编号；是否参与出图由工作台的编号命令控制。</FieldDescription></Field>
      {row.members.length ? <details><summary>来源元件明细</summary><ul className="component-member-list">{row.members.map(member=><li key={member.component_id}><strong>{member.reference||'无来源引用'}</strong>{member.description?<span>{member.description}</span>:null}</li>)}</ul></details> : null}
    </FieldGroup><DialogFooter><Button type="button" variant="outline" disabled={disabled} onClick={onClose}>取消</Button><Button type="submit" disabled={disabled}>保存编号</Button></DialogFooter></form>
  </DialogContent></Dialog>
}
