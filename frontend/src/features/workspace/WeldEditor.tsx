import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Field, FieldDescription, FieldGroup, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { NativeSelect, NativeSelectOptGroup, NativeSelectOption } from '@/components/ui/native-select'
import { coordinateText } from '@/lib/coordinates'
import { classificationLabels, kindLabels, type Classification, type Weld } from '@/lib/types'

type Props = { weld: Weld; disabled: boolean; numberingStart: boolean; onClose: () => void; onSave: (values: { number?: string; classification?: Classification; numbering_start?: boolean }) => Promise<boolean> }

export function WeldEditor({ weld, disabled, numberingStart, onClose, onSave }: Props) {
  const [number, setNumber] = useState(weld.number)
  const [classification, setClassification] = useState(weld.classification)
  const [start, setStart] = useState(numberingStart)
  const save = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const values = {
      ...(number !== weld.number ? { number } : {}),
      ...(classification !== weld.classification ? { classification } : {}),
      ...(start !== numberingStart ? { numbering_start: start } : {}),
    }
    if (!Object.keys(values).length || await onSave(values)) onClose()
  }
  return <Dialog open onOpenChange={open => { if (!open && !disabled) onClose() }}><DialogContent className="weld-editor-dialog"><DialogHeader><DialogTitle>编辑焊口 {weld.number}</DialogTitle><DialogDescription>{[weld.kind && kindLabels[weld.kind], coordinateText(weld.xyz_mm)].filter(Boolean).join(' · ') || '导入编号，可在图纸上定位。'}</DialogDescription></DialogHeader><form onSubmit={save}><FieldGroup>
    <Field><FieldLabel htmlFor="edit-weld-number">焊口编号</FieldLabel><Input id="edit-weld-number" maxLength={80} value={number} disabled={disabled} onChange={event => setNumber(event.target.value)} /><FieldDescription>手工编号按输入保留；留空恢复规则编号或原导入编号。</FieldDescription></Field>
    <Field><FieldLabel htmlFor="edit-weld-classification">预制／安装</FieldLabel><NativeSelect id="edit-weld-classification" value={classification} disabled={disabled} onChange={event => setClassification(event.target.value as Classification)}><NativeSelectOptGroup label="预制／安装"><NativeSelectOption value="unknown">{classificationLabels.unknown}</NativeSelectOption><NativeSelectOption value="shop">{classificationLabels.shop}</NativeSelectOption><NativeSelectOption value="field">{classificationLabels.field}</NativeSelectOption></NativeSelectOptGroup></NativeSelect><FieldDescription>自动编号按分类添加预制或安装标记。{weld.prefabrication_rule?` 划分依据 ${weld.prefabrication_rule}${weld.prefabrication_segment?` · 划分组 ${weld.prefabrication_segment}`:''}`:''}</FieldDescription></Field>
    <Field>
      <FieldLabel htmlFor="edit-weld-start">编号起点</FieldLabel>
      <NativeSelect id="edit-weld-start" value={start ? 'start' : 'auto'} disabled={disabled} onChange={event => setStart(event.target.value === 'start')}>
        <NativeSelectOption value="auto">按管线规则</NativeSelectOption>
        <NativeSelectOption value="start">从此焊口开始</NativeSelectOption>
      </NativeSelect>
      <FieldDescription>下次焊口编号时生效，每条管线可指定一个起点。</FieldDescription>
    </Field>
  </FieldGroup><DialogFooter><Button type="button" variant="outline" disabled={disabled} onClick={onClose}>取消</Button><Button type="submit" disabled={disabled}>保存焊口</Button></DialogFooter></form></DialogContent></Dialog>
}
