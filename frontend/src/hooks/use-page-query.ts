import { useEffect, useState, type DependencyList } from 'react'
import { toast } from 'sonner'
import type { PageData } from '@/lib/types'

export function usePageQuery<T extends PageData<unknown>>(query: (signal: AbortSignal) => Promise<T>, dependencies: DependencyList) {
  const [data, setData] = useState<T | null>(null)
  const [loading, setLoading] = useState(true)
  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    const timer = setTimeout(() => {
      query(controller.signal).then(value => { if (!controller.signal.aborted) setData(value) })
        .catch(error => { if (error.name !== 'AbortError') toast.error(error.message) })
        .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    }, 160)
    return () => { clearTimeout(timer); controller.abort() }
  }, dependencies)
  return { data, loading }
}
