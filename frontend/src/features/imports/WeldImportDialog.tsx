import { useState } from 'react'
import { toast } from 'sonner'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Field, FieldDescription, FieldGroup, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/spinner'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { api } from '@/lib/api'
import type { ImportPreview, Job } from '@/lib/types'

type Props = { open: boolean; onOpenChange: (value: boolean) => void; job: Job; onImported: (job: Job) => void }

export function WeldImportDialog({ open, onOpenChange, job, onImported }: Props) {
  const [file, setFile] = useState<File | null>(null)
  const [preview, setPreview] = useState<ImportPreview | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const close = () => { onOpenChange(false); setPreview(null); setFile(null); setError('') }
  const inspect = async () => {
    if (!file) return
    setBusy(true); setError(''); setPreview(null)
    try { setPreview(await api.previewWelds(job.project_id, file, job.id)) } catch (error) { setError((error as Error).message) } finally { setBusy(false) }
  }
  const commit = async () => {
    if (!preview) return
    setBusy(true); setError('')
    try {
      const result = await api.importWelds(job.project_id, preview, job.id) as Job
      onImported(result)
      const pending = result.import_comparison?.awaiting_location || 0
      toast.success(pending ? `已导入焊口表，${pending} 个新编号可在图纸上定位。` : '已导入焊口表。')
      close()
    } catch (error) { setError((error as Error).message) } finally { setBusy(false) }
  }
  return <Dialog open={open} onOpenChange={value => { if (!busy) { onOpenChange(value); if (!value) { setPreview(null); setFile(null); setError('') } } }}>
    <DialogContent className="weld-import-dialog"><DialogHeader><DialogTitle>导入已有焊口表</DialogTitle><DialogDescription>可选：复用已有编号、预制／安装分类及补充信息，仅作用于当前任务。没有现成焊口表时，平台会从 IDF 自动生成。</DialogDescription></DialogHeader>
      <FieldGroup><Field><FieldLabel htmlFor="weld-csv">CSV／TSV 文件</FieldLabel><Input id="weld-csv" type="file" accept=".csv,.tsv" disabled={busy} onChange={event => { setFile(event.target.files?.[0] || null); setPreview(null); setError('') }} /><FieldDescription>只需填写管线号和焊口号。新编号可先导入，再在图纸上定位。</FieldDescription></Field></FieldGroup>
      <div className="action-row"><Button variant="outline" disabled={busy || !file} onClick={() => { void inspect() }}>{busy ? <Spinner data-icon="inline-start" /> : null}预览校验</Button><Button variant="link" asChild><a href="/api/weld-table/template" download>下载焊口表模板</a></Button></div>
      {error ? <Alert variant="destructive"><AlertTitle>导入未完成</AlertTitle><AlertDescription>{error}</AlertDescription></Alert> : null}
      {preview ? <>
        <Alert><AlertTitle>文件共 {preview.count} 个连接点 · {Object.keys(preview.pipelines).length} 条管线</AlertTitle><AlertDescription>{preview.comparison ? `当前管线 ${preview.comparison.count} 条，模型匹配 ${preview.comparison.matched} 条，管内切点 ${preview.comparison.inserted} 条，待人工定位 ${preview.comparison.awaiting_location ?? 0} 条。模型另有 ${preview.comparison.model_only} 个连接点未列入本次导入。` : '仅选取当前任务管线的数据。'}{preview.warnings.map(message => <p key={message}>{message}</p>)}</AlertDescription></Alert>
        {preview.comparison?.errors.length ? <Alert variant="destructive"><AlertTitle>需要修正后再导入</AlertTitle><AlertDescription><ul>{preview.comparison.errors.map(message => <li key={message}>{message}</li>)}</ul></AlertDescription></Alert> : null}
        <div className="import-preview-table"><Table><TableHeader><TableRow>{['管线号', '焊点编号', '公称直径', '材质1', '材质2', '焊接类型', '焊点位置'].map(label => <TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader><TableBody>{preview.rows.map((row, index) => <TableRow key={index}>{['管线号', '焊点编号', '公称直径', '材质1', '材质2', '焊接类型', '焊点位置'].map(label => <TableCell key={label}>{row[label] || '—'}</TableCell>)}</TableRow>)}</TableBody></Table></div>
      </> : null}
      <DialogFooter><Button variant="outline" disabled={busy} onClick={close}>取消</Button><Button disabled={busy || !preview || Boolean(preview.comparison?.errors.length)} onClick={() => { void commit() }}>确认导入</Button></DialogFooter>
    </DialogContent>
  </Dialog>
}
