import { useState } from 'react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Spinner } from '@/components/ui/spinner'
import { api } from '@/lib/api'
import type { TreePipeline } from '@/lib/types'

export function DeletePipelineDialog({ pipeline, onClose, onDeleted }: {
  pipeline: TreePipeline
  onClose: () => void
  onDeleted: (pipeline: TreePipeline) => Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    setBusy(true)
    try {
      // The structure tree deliberately does not refetch on every weld edit.
      const current = await api.get(pipeline.id)
      await api.deletePipeline({ ...pipeline, revision: current.revision })
      await onDeleted(pipeline)
      toast.success('管线及其文件已删除。')
      onClose()
    } catch (error) { toast.error((error as Error).message) }
    finally { setBusy(false) }
  }
  return <Dialog open onOpenChange={open => { if (!open && !busy) onClose() }}>
    <DialogContent><DialogHeader>
      <DialogTitle>删除管线「{pipeline.name}」？</DialogTitle>
      <DialogDescription>将删除该管线的源文件、表格和当前图纸结果，删除后无法恢复。</DialogDescription>
    </DialogHeader><DialogFooter>
      <Button variant="outline" disabled={busy} onClick={onClose}>取消</Button>
      <Button variant="destructive" disabled={busy} onClick={() => { void submit() }}>{busy ? <Spinner data-icon="inline-start" /> : null}确认删除管线</Button>
    </DialogFooter></DialogContent>
  </Dialog>
}
