import { useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import type { CatalogueSync } from '@/lib/types'

export function useCatalogueSync(onCompleted: () => Promise<void>) {
  const [sync, setSync] = useState<CatalogueSync>({ status: 'loading' })
  const [starting, setStarting] = useState(false)
  const observed = useRef(false)
  const syncing = ['queued', 'running'].includes(sync.status)
  useEffect(() => {
    let stopped = false
    let timer: ReturnType<typeof setTimeout> | undefined
    const poll = async () => {
      try {
        const value = await api.catalogueStatus()
        if (stopped) return
        setSync(value)
        if (['queued', 'running'].includes(value.status)) { observed.current = true; timer = setTimeout(() => { void poll() }, 1000) }
        else if (value.status === 'completed' && observed.current) { observed.current = false; await onCompleted() }
      } catch (error) { if (!stopped) toast.error((error as Error).message) }
    }
    void poll()
    return () => { stopped = true; clearTimeout(timer) }
  }, [syncing, onCompleted])
  const start = async () => {
    setStarting(true)
    try { observed.current = true; setSync(await api.syncCatalogue()); toast.success('已加入本机引擎队列。') } catch (error) { observed.current = false; toast.error((error as Error).message) } finally { setStarting(false) }
  }
  return { sync, syncing, starting, start }
}
