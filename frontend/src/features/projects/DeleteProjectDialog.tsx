import { useState } from 'react'
import { toast } from 'sonner'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Spinner } from '@/components/ui/spinner'
import { api } from '@/lib/api'
import type { Project } from '@/lib/types'

export function DeleteProjectDialog({ project, onClose, onDeleted }: { project: Project; onClose: () => void; onDeleted: (value: Project) => Promise<void> }) {
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    setBusy(true)
    try { await api.deleteProject(project); await onDeleted(project); toast.success('项目及所属管线、源文件和图纸已永久删除。'); onClose() } catch (error) { toast.error((error as Error).message) } finally { setBusy(false) }
  }
  return <Dialog open onOpenChange={open => { if (!open && !busy) onClose() }}><DialogContent className="delete-project-dialog"><DialogHeader><DialogTitle>删除项目「{project.name}」？</DialogTitle><DialogDescription>永久删除项目及所属 SITE、ZONE、管线和文件，删除后无法恢复。</DialogDescription></DialogHeader><Alert><AlertDescription>将删除 {project.job_count || 0} 条管线及其源文件、图纸、焊口表和元件表。共用的出图配置与全局材质库保留。</AlertDescription></Alert><DialogFooter><Button variant="outline" disabled={busy} onClick={onClose}>取消</Button><Button variant="destructive" disabled={busy} onClick={() => { void submit() }}>{busy ? <Spinner data-icon="inline-start" /> : null}确认删除项目</Button></DialogFooter></DialogContent></Dialog>
}
