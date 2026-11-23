import { Field, FieldDescription, FieldGroup, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { NativeSelect, NativeSelectOption } from '@/components/ui/native-select'
import type { PrefabricationSettings } from '@/lib/types'

export const defaultPrefabrication: PrefabricationSettings = { small_bore_mode: 'exclude', small_bore_dn: 50 }

export function PrefabricationFields({value,disabled,onChange}:{value:PrefabricationSettings;disabled:boolean;onChange:(value:PrefabricationSettings)=>void}) {
  return <FieldGroup>
    <Field><FieldLabel htmlFor="prefab-small-bore-mode">小管径预制规则</FieldLabel>
      <NativeSelect id="prefab-small-bore-mode" value={value.small_bore_mode} disabled={disabled} onChange={event=>onChange({...value,small_bore_mode:event.target.value as PrefabricationSettings['small_bore_mode']})}>
        <NativeSelectOption value="exclude">指定 DN 及以下不预制</NativeSelectOption><NativeSelectOption value="all">全部预制</NativeSelectOption>
      </NativeSelect>
      <FieldDescription>{value.small_bore_mode==='all'?'所有管径参与预制判断；设备口、调节口等仍由算法划分为安装口。':'包含指定管径本身；支管台根部保留算法的专用判断规则。'}</FieldDescription>
    </Field>
    {value.small_bore_mode==='exclude'?<Field><FieldLabel htmlFor="prefab-small-bore-dn">不预制管径上限 DN</FieldLabel><Input id="prefab-small-bore-dn" type="number" min="0.1" max="10000" step="any" required disabled={disabled} value={value.small_bore_dn} onChange={event=>onChange({...value,small_bore_dn:Number(event.target.value)})}/><FieldDescription>DN ≤ {value.small_bore_dn || '指定值'} 不预制（含本数）。</FieldDescription></Field>:null}
    <FieldDescription>保存后在出图工作台点击“划分 S/F 口”。划分使用本项目的最新设置，保留人工编号及已确认的分类。</FieldDescription>
  </FieldGroup>
}
