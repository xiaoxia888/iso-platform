import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Field, FieldGroup, FieldLabel } from '@/components/ui/field'
import { NativeSelect, NativeSelectOptGroup, NativeSelectOption } from '@/components/ui/native-select'
import { api } from '@/lib/api'
import type { Material, NativeMaterial } from '@/lib/types'

type Props = { row: NativeMaterial; materials: Material[]; onClose: () => void; onChanged: () => Promise<void>; onCreate: (row: NativeMaterial) => void }

export function NativeRecordDialog({ row, materials, onClose, onChanged, onCreate }: Props) {
  const [detail, setDetail] = useState(row)
  const [materialId, setMaterialId] = useState(row.material_id || '')
  const [busy, setBusy] = useState(false)
  useEffect(() => { let stopped = false; api.nativeDetail(row.id).then(value => { if (!stopped) setDetail(value) }).catch(error => toast.error(error.message)); return () => { stopped = true } }, [row.id])
  const bind = async () => {
    setBusy(true)
    try { await api.bindNative([row.id], materialId); await onChanged(); toast.success('原生记录已关联。'); onClose() } catch (error) { toast.error((error as Error).message) } finally { setBusy(false) }
  }
  return <Dialog open onOpenChange={open => { if (!open && !busy) onClose() }}><DialogContent className="record-detail-dialog"><DialogHeader><DialogTitle>PDMS 记录详情</DialogTitle><DialogDescription>查看原始说明和识别原因，再关联已有牌号或建立标准材质。</DialogDescription></DialogHeader><div className="record-detail-body"><Alert><AlertDescription>{detail.explanation}</AlertDescription></Alert><dl className="record-facts">{[['原生名称', detail.name], ['来源目录', detail.catalogue], ['原生描述 X', detail.xtext], ['补充描述 Y', detail.ytext], ['补充描述 Z', detail.ztext], ['当前标准材质', detail.material_name || '尚未关联'], ['分段分组', detail.group || '未分类']].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value && value.toUpperCase() !== 'UNSET' ? value : '—'}</dd></div>)}</dl><FieldGroup><Field><FieldLabel htmlFor="native-existing-material">关联已有标准材质</FieldLabel><NativeSelect id="native-existing-material" value={materialId} onChange={event => setMaterialId(event.target.value)}><NativeSelectOptGroup label="全局标准材质"><NativeSelectOption value="">请选择</NativeSelectOption>{materials.filter(row => row.enabled).map(row => <NativeSelectOption key={row.id} value={row.id}>{row.name} · {row.group || '未分类'}</NativeSelectOption>)}</NativeSelectOptGroup></NativeSelect></Field></FieldGroup><p className="muted-note">关联编码共 {detail.code_count} 个，仅表示 PDMS 目录编码，不是图纸焊口数量。{detail.code_examples?.length ? `示例：${detail.code_examples.slice(0, 5).join('、')}` : ''}</p></div><DialogFooter><Button variant="outline" disabled={busy} onClick={() => onCreate(detail)}>建立标准材质</Button><Button disabled={busy || !materialId} onClick={() => { void bind() }}>保存关联</Button></DialogFooter></DialogContent></Dialog>
}
