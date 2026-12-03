import { useEffect, useState } from 'react'
import { Upload } from 'lucide-react'
import { toast } from 'sonner'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Field, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/spinner'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { TableMessage } from '@/components/common/TableMessage'
import { api } from '@/lib/api'
import type { PdmsTemplate } from '@/lib/types'

export function PdmsTemplateDialog({ onClose }: { onClose: () => void }) {
  const [templates, setTemplates] = useState<PdmsTemplate[] | null>(null)
  const [file, setFile] = useState<File | null>(null)
  const [removing, setRemoving] = useState<PdmsTemplate | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    void api.pdmsTemplates(controller.signal).then(({ items }) => {
      if (!controller.signal.aborted) setTemplates(items)
    }).catch(error => {
      if (!controller.signal.aborted) setError((error as Error).message)
    })
    return () => controller.abort()
  }, [])

  const upload = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!file) return
    const form = event.currentTarget
    setError('')
    setBusy(true)
    try {
      const saved = await api.uploadPdmsTemplate(file)
      setTemplates(current => [...(current || []).filter(template => template.id !== saved.id), saved]
        .sort((left, right) => left.name.localeCompare(right.name)))
      setFile(null)
      form.reset()
      toast.success(saved.replaced ? '同名出图模板已覆盖。' : '出图模板已上传。')
    } catch (error) { setError((error as Error).message) }
    finally { setBusy(false) }
  }

  const remove = async (template: PdmsTemplate) => {
    setError('')
    setBusy(true)
    try {
      await api.deletePdmsTemplate(template.id)
      setTemplates(current => current?.filter(item => item.id !== template.id) ?? [])
      setRemoving(null)
      toast.success('出图模板已删除。')
    } catch (error) { setError((error as Error).message) }
    finally { setBusy(false) }
  }

  return <Dialog open onOpenChange={open => { if (!open && !busy) onClose() }}>
    <DialogContent className="w-[min(600px,calc(100vw-32px))] max-h-[calc(100dvh-32px)] overflow-auto">
      <DialogHeader>
        <DialogTitle>PDMS 出图模板管理</DialogTitle>
        <DialogDescription>上传 ISODRAFT 选项文件作为同步默认模板。同名文件会覆盖原模板，已有出图配置继续引用该模板。</DialogDescription>
      </DialogHeader>
      <form onSubmit={upload} className="grid gap-2">
        <Field>
          <FieldLabel htmlFor="pdms-template-file">选项文件（.met 或 .imp）</FieldLabel>
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <Input id="pdms-template-file" type="file" accept=".met,.imp" className="min-w-0 flex-1" disabled={busy} onChange={event => setFile(event.target.files?.[0] || null)} />
            <Button type="submit" disabled={!file || !templates || busy}>
              {busy && file ? <Spinner data-icon="inline-start" /> : <Upload data-icon="inline-start" />}上传模板
            </Button>
          </div>
        </Field>
      </form>
      {error ? <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert> : null}
      <div className="max-h-64 overflow-auto">
        <Table>
          <TableHeader><TableRow><TableHead>文件名</TableHead><TableHead>引用配置</TableHead><TableHead>操作</TableHead></TableRow></TableHeader>
          <TableBody>
            <TableMessage columns={3} loading={!templates && !error} empty={!templates?.length && !error} />
            {templates?.map(template => <TableRow key={template.id}>
              <TableCell className="whitespace-normal break-all">{template.name}</TableCell>
              <TableCell>{template.profile_count} 个</TableCell>
              <TableCell><div className="row-actions">
                <a className="text-sm text-primary hover:underline" href={api.pdmsTemplateFile(template.id)}>下载</a>
                <Button size="sm" variant="link" disabled={busy || template.profile_count > 0} aria-label={`删除模板 ${template.name}`} onClick={() => setRemoving(template)}>删除</Button>
              </div></TableCell>
            </TableRow>)}
          </TableBody>
        </Table>
      </div>
      {removing ? <Alert><AlertDescription>删除模板「{removing.name}」？</AlertDescription></Alert> : null}
      <DialogFooter>
        {removing ? <>
          <Button variant="outline" disabled={busy} onClick={() => setRemoving(null)}>取消删除</Button>
          <Button variant="destructive" disabled={busy} onClick={() => { void remove(removing) }}>确认删除</Button>
        </> : <Button variant="outline" disabled={busy} onClick={onClose}>关闭</Button>}
      </DialogFooter>
    </DialogContent>
  </Dialog>
}
