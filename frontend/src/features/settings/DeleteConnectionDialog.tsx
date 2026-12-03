import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Field, FieldDescription, FieldLabel } from '@/components/ui/field'
import { Spinner } from '@/components/ui/spinner'
import { api } from '@/lib/api'
import type { EngineSettings, PdmsConnection, PdmsConnectionUsage } from '@/lib/types'
import { PdmsConnectionSelect } from './PdmsConnectionSelect'

type Props = {
  connection: PdmsConnection
  onClose: () => void
  onDeleted: (settings: EngineSettings) => void
}

export function DeleteConnectionDialog({ connection, onClose, onDeleted }: Props) {
  const [usage, setUsage] = useState<PdmsConnectionUsage | null>(null)
  const [replacement, setReplacement] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const replacementConnection = usage?.replacements.find(row => row.id === replacement)

  useEffect(() => {
    const controller = new AbortController()
    void api.connectionUsage(connection.id, controller.signal)
      .then(result => { if (!controller.signal.aborted) setUsage(result) })
      .catch(error => { if (!controller.signal.aborted) setError((error as Error).message) })
    return () => controller.abort()
  }, [connection.id, attempt])

  async function remove() {
    if (!usage) return
    setBusy(true)
    try {
      const settings = await api.deleteConnection(connection.id, usage.default_connection_id, replacement || null)
      onDeleted(settings)
      toast.success('PDMS 连接已删除。')
    } catch (error) {
      setError((error as Error).message)
      setUsage(null)
    } finally {
      setBusy(false)
    }
  }

  return <Dialog open onOpenChange={open => { if (!open && !busy) onClose() }}>
    <DialogContent className="sm:max-w-md" showCloseButton={!busy}>
      <DialogHeader>
        <DialogTitle className="break-all pr-6">删除连接「{connection.name}」？</DialogTitle>
        <DialogDescription>将移除这条本机连接及其保存的密码。</DialogDescription>
      </DialogHeader>
      {!usage && !error ? <p className="flex items-center gap-2" role="status"><Spinner />正在核对关联…</p> : null}
      {error ? <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert> : null}
      {usage && (usage.projects > 0 || usage.synced_pipelines > 0) ? <Alert>
        <AlertDescription>
          关联 {usage.projects} 个项目、{usage.synced_pipelines} 条同步管线。
          {usage.matching_connection_available ? '后续读取和重出图会按原工程、MDB 和用户查找本机连接。' :
            '继续同步这些项目或重出这些管线时，需要保存对应的 PDMS 连接。'}
        </AlertDescription>
      </Alert> : null}
      {usage?.replacements.length ? <Field>
        <FieldLabel htmlFor="replacement-pdms-connection">新默认连接</FieldLabel>
        <PdmsConnectionSelect id="replacement-pdms-connection" label="新默认连接" value={replacement}
          connections={usage.replacements} disabled={busy} onChange={setReplacement} />
        {replacementConnection ? <FieldDescription>
          {replacementConnection.project} · {replacementConnection.mdb} · {replacementConnection.user}
        </FieldDescription> : null}
        <FieldDescription>未绑定项目的 IDF 出图将使用这条连接。</FieldDescription>
      </Field> : null}
      {usage?.default_connection_id === connection.id && !usage.replacements.length ?
        <p className="text-muted-foreground">删除后，使用 PDMS 出图前需要重新保存一套连接。</p> : null}
      <DialogFooter>
        <Button variant="outline" disabled={busy} onClick={onClose}>取消</Button>
        {error ? <Button variant="outline" onClick={() => { setError(''); setReplacement(''); setAttempt(value => value + 1) }}>重新核对</Button> : null}
        <Button variant="destructive" disabled={busy || !usage || Boolean(usage.replacements.length && !replacement)}
          onClick={() => { void remove() }}>
          {busy ? <Spinner data-icon="inline-start" /> : null}确认删除
        </Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
}
