import { useCallback, useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'
import { api } from '@/lib/api'
import { busyStatuses, type DrawingTask, type DrawingTaskSummary, type Job } from '@/lib/types'

function sorted(tasks: DrawingTaskSummary[]) {
  return [...tasks].sort((a, b) => b.created_at.localeCompare(a.created_at) || b.id.localeCompare(a.id))
}

export function useWorkspace(projectId: string) {
  const [tasks, setTasks] = useState<DrawingTaskSummary[]>([])
  const [selected, setSelected] = useState('')
  const selectedRef = useRef('')
  const preferred = useRef<DrawingTaskSummary | null>(null)
  const cache = useRef(new Map<string, DrawingTask>())
  const [task, setTask] = useState<DrawingTask | null>(null)
  const [activeJobId, setActiveJobId] = useState('')
  const activeRef = useRef('')
  const [job, setJob] = useState<Job | null>(null)
  const [loading, setLoading] = useState(true)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const listGeneration = useRef(0)

  const upsert = useCallback((record: DrawingTaskSummary) => {
    setTasks(current => sorted([record, ...current.filter(value => value.id !== record.id)]))
  }, [])

  const openTask = useCallback((record: DrawingTaskSummary) => {
    preferred.current = record
    selectedRef.current = record.id
    if ('pipelines' in record) cache.current.set(record.id, record as DrawingTask)
    upsert(record)
    setSelected(record.id)
  }, [upsert])

  const choose = useCallback((id: string) => {
    selectedRef.current = id
    setSelected(id)
  }, [])

  const reload = useCallback(async () => {
    const generation = ++listGeneration.current
    const data = await api.taskPage('', projectId)
    if (generation !== listGeneration.current) return
    const pinned = preferred.current
    const next = data.items
    if (pinned && pinned.id === selectedRef.current && (!projectId || pinned.project_id === projectId) && !next.some(value => value.id === pinned.id)) next.push(pinned)
    setTasks(sorted(next))
    if (!selectedRef.current && next[0]) choose(next[0].id)
    setError('')
  }, [projectId, choose])

  useEffect(() => {
    const pinned = preferred.current
    if (projectId && pinned?.project_id !== projectId && cache.current.get(selectedRef.current)?.project_id !== projectId) {
      choose(''); setTask(null); setActiveJobId(''); setJob(null)
    }
    setLoading(true)
    void reload().catch(error => setError(error.message)).finally(() => setLoading(false))
  }, [reload, projectId, choose])

  useEffect(() => {
    if (!selected) { setTask(null); setJob(null); setActiveJobId(''); return }
    const controller = new AbortController()
    const accept = (record: DrawingTask) => {
      if(controller.signal.aborted||selectedRef.current!==record.id)return
      cache.current.set(record.id, record)
      setTask(record)
      setActiveJobId(current => record.pipelines.some(value => value.id === current) ? current : record.pipelines[0]?.id || '')
    }
    const cached = cache.current.get(selected)
    if (cached) accept(cached)
    else { setTask(null); setJob(null); setActiveJobId('') }
    void api.task(selected, controller.signal).then(accept).catch(error => { if (error.name !== 'AbortError') setError(error.message) })
    return () => controller.abort()
  }, [selected])

  useEffect(() => {
    activeRef.current = activeJobId
    if (!activeJobId) { setJob(null); return }
    const controller = new AbortController()
    void api.get(activeJobId, controller.signal).then(value=>{if(!controller.signal.aborted&&activeRef.current===value.id)setJob(value)}).catch(error => { if (error.name !== 'AbortError') setError(error.message) })
    return () => controller.abort()
  }, [activeJobId])

  useEffect(() => {
    if (!task || !busyStatuses.has(task.status)) return
    const controller = new AbortController()
    let fetching = false
    const timer = setInterval(async () => {
      if (fetching) return
      fetching = true
      try {
        const [next, child] = await Promise.all([api.task(task.id, controller.signal), activeJobId ? api.get(activeJobId, controller.signal) : Promise.resolve(null)])
        if (controller.signal.aborted) return
        cache.current.set(next.id, next)
        preferred.current = next
        if(selectedRef.current===next.id)setTask(next)
        upsert(next)
        if (child&&activeRef.current===child.id) setJob(child)
        if (!busyStatuses.has(next.status)) {
          clearInterval(timer)
          if (next.error) toast.error(next.error)
          else toast.success(next.result ? '图纸已生成。' : 'IDF 已解析，人工编号和分类已保留。')
          void reload()
        }
      } catch (error) { if (!controller.signal.aborted) setError((error as Error).message) }
      finally { fetching = false }
    }, 800)
    return () => { controller.abort(); clearInterval(timer) }
  }, [task?.id, task?.status, activeJobId, upsert, reload])

  const background = tasks.some(value => busyStatuses.has(value.status))
  useEffect(() => {
    if (!background) return
    const timer = setInterval(() => { void reload().catch(() => undefined) }, 2000)
    return () => clearInterval(timer)
  }, [background, reload])

  const runTask = async (action: () => Promise<DrawingTask|null>, select = false) => {
    setWorking(true)
    try {
      const next = await action()
      if(!next)return null
      cache.current.set(next.id, next); upsert(next)
      if (select) openTask(next)
      else if (selectedRef.current === next.id) {
        preferred.current = next; setTask(next)
        const active=activeRef.current
        if (active && next.pipelines.some(value => value.id === active)) {
          const child=await api.get(active)
          if(activeRef.current===active&&selectedRef.current===next.id)setJob(child)
        }
      }
      await reload()
      return next
    } catch (error) { toast.error((error as Error).message); return null }
    finally { setWorking(false) }
  }

  const run = async (action: () => Promise<Job>) => {
    setWorking(true)
    try {
      const next = await action()
      if (next.id === activeRef.current) setJob(next)
      const parent = next.task_id || selectedRef.current
      if (parent) {
        const updated = await api.task(parent)
        cache.current.set(parent, updated); upsert(updated)
        if (selectedRef.current === parent) { preferred.current = updated; setTask(updated) }
      }
      return next
    } catch (error) { toast.error((error as Error).message); return null }
    finally { setWorking(false) }
  }

  const refreshTasks = async (deletedId?: string) => {
    if (deletedId === selectedRef.current) {
      preferred.current = null; cache.current.delete(deletedId); choose(''); setTask(null); setJob(null)
    }
    await reload()
  }
  const refreshPipelines = async (taskId:string) => {
    cache.current.delete(taskId)
    if (selectedRef.current === taskId) {
      preferred.current = null
      try {
        const updated = await api.task(taskId)
        cache.current.set(taskId,updated);upsert(updated)
        if(selectedRef.current===taskId){
          preferred.current = updated;setTask(updated)
          if (!updated.pipelines.some(row=>row.id===activeRef.current)) setActiveJobId(updated.pipelines[0]?.id||'')
        }
      } catch { if(selectedRef.current===taskId){choose('');setTask(null);setJob(null);setActiveJobId('')} }
    }
    await reload()
  }
  const refreshCurrent = useCallback(async (signal?: AbortSignal) => {
    const active = activeRef.current
    if (!active) return
    try {
      const next = await api.get(active, signal)
      if (!signal?.aborted && activeRef.current === active) setJob(next)
    } catch {
      if (!signal?.aborted && activeRef.current === active) setJob(null)
    }
  }, [])
  return { tasks, selected, selectTask: (record: DrawingTaskSummary) => openTask(record), selectPipeline:(record:DrawingTask,jobId:string,loaded?:Job)=>{openTask(record);activeRef.current=jobId;setActiveJobId(jobId);if(loaded)setJob(loaded)},task: task?.id === selected ? task : null,
    activeJobId, setActiveJobId, job: job?.id === activeJobId ? job : null,
    clearPipeline:()=>{preferred.current=null;activeRef.current='';cache.current.clear();choose('');setTask(null);setJob(null);setActiveJobId('')},
    refreshCurrent,
    loading, working, error, reload, run, runTask, refreshTasks, refreshPipelines }
}
