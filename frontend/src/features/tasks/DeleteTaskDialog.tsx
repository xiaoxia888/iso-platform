import { useState } from 'react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { api } from '@/lib/api'
import { taskTitle } from '@/lib/tasks'
import type { DrawingTaskSummary } from '@/lib/types'

export function DeleteTaskDialog({ task, onClose, onDeleted }: { task: DrawingTaskSummary; onClose: () => void; onDeleted: (id: string) => Promise<void> }) {
  const [busy, setBusy] = useState(false)
  const remove = async () => {
    setBusy(true)
    try { await api.deleteTask(task); await onDeleted(task.id); toast.success('出图任务已删除，可在已删除列表恢复。'); onClose() }
    catch (error) { toast.error((error as Error).message) }
    finally { setBusy(false) }
  }
  return <Dialog open onOpenChange={open => { if (!open && !busy) onClose() }}><DialogContent className="delete-project-dialog"><DialogHeader><DialogTitle>删除出图任务</DialogTitle><DialogDescription>删除“{taskTitle(task)}”（{task.summary.pipelines} 条管线）后从正常列表移除，原始文件和历史图纸保留。</DialogDescription></DialogHeader><DialogFooter><Button variant="outline" disabled={busy} onClick={onClose}>取消</Button><Button variant="destructive" disabled={busy} onClick={() => { void remove() }}>确认删除任务</Button></DialogFooter></DialogContent></Dialog>
}
