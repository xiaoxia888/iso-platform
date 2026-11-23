import { Field,FieldLabel,FieldDescription,FieldGroup } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { objectLabels,type ComponentNumbering,type ObjectKind } from '@/lib/types'

export const defaultComponentNumbering:ComponentNumbering={valve:{prefix:'V',start:1},flange:{prefix:'FL',start:1},support:{prefix:'SP',start:1}}
export function ComponentNumberingFields({value,disabled,onChange}:{value:ComponentNumbering;disabled:boolean;onChange:(value:ComponentNumbering)=>void}){
  const update=(kind:ObjectKind,changes:Partial<ComponentNumbering[ObjectKind]>)=>onChange({...value,[kind]:{...value[kind],...changes}})
  return <FieldGroup>{(['valve','flange','support'] as const).map(kind=><div key={kind} className="component-settings-inputs"><Field><FieldLabel htmlFor={`prefix-${kind}`}>{objectLabels[kind]}前缀</FieldLabel><Input id={`prefix-${kind}`} maxLength={16} disabled={disabled} value={value[kind].prefix} onChange={e=>update(kind,{prefix:e.target.value})}/></Field><Field><FieldLabel htmlFor={`start-${kind}`}>{objectLabels[kind]}起始号</FieldLabel><Input id={`start-${kind}`} type="number" required min={1} max={999999} disabled={disabled} value={value[kind].start} onChange={e=>update(kind,{start:Number(e.target.value)})}/></Field></div>)}
    <FieldDescription>这里只维护编号规则。工作台默认只标焊口，需要时单独运行阀门、法兰或支架编号。单元号取 IDF 所属 ZONE；法兰按连接组编号，同位置支架只编一次。</FieldDescription></FieldGroup>
}
