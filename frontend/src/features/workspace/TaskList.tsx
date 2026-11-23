import { FileText, Search } from 'lucide-react'
import { useState } from 'react'
import { InputGroup, InputGroupAddon, InputGroupInput } from '@/components/ui/input-group'
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from '@/components/ui/empty'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { taskTime, taskTitle } from '@/lib/tasks'
import { statusLabels, type DrawingTaskSummary } from '@/lib/types'

export function TaskList({ tasks, selected, loading, onSelect, onAll }: { tasks: DrawingTaskSummary[]; selected: string; loading: boolean; onSelect: (task: DrawingTaskSummary) => void; onAll: () => void }) {
  const [query, setQuery] = useState('')
  const filtered = tasks.filter(task => `${taskTitle(task)} ${taskTime(task)}`.toLowerCase().includes(query.toLowerCase()))
  return <aside className="panel task-list" aria-label="出图任务">
    <div className="task-list-heading"><h2>出图任务 <small>{tasks.length}</small></h2><Button variant="link" size="xs" onClick={onAll}>全部</Button></div>
    <InputGroup><InputGroupAddon><Search /></InputGroupAddon><InputGroupInput aria-label="搜索任务名称" placeholder="搜索任务名称" value={query} onChange={event => setQuery(event.target.value)} /></InputGroup>
    <div className="task-items">
      {loading ? <Skeleton className="h-16 w-full" /> : filtered.length ? filtered.map(task => <button type="button" key={task.id} className={cn('task-item', selected === task.id && 'selected')} aria-current={selected === task.id ? 'true' : undefined} onClick={() => onSelect(task)}>
        <FileText aria-hidden="true" /><span><strong title={taskTime(task)}>{taskTitle(task)}</strong><small>{task.summary.pipelines} 条管线 · {task.mode === 'paired' ? '配套文件' : 'IDF'} · {task.summary.pages} 页</small><small className="task-status">{task.summary.annotation?.incomplete_pipelines ? '图纸不完整' : statusLabels[task.status] || task.status}{task.progress && ['queued','parsing','drawing'].includes(task.status) ? ` · ${task.progress.done}/${task.progress.total}` : ''}</small></span>
      </button>) : <Empty><EmptyHeader><EmptyTitle>{query ? '没有匹配任务' : '还没有任务'}</EmptyTitle><EmptyDescription>{query ? '试试其他任务名称或时间。' : '新建任务，或载入配套文件示例。'}</EmptyDescription></EmptyHeader></Empty>}
    </div>
  </aside>
}
