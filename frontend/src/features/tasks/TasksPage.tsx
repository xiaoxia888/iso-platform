import { useState } from 'react'
import { Plus } from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { NativeSelect, NativeSelectOptGroup, NativeSelectOption } from '@/components/ui/native-select'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { PageControls } from '@/components/common/PageControls'
import { TableMessage } from '@/components/common/TableMessage'
import { usePageQuery } from '@/hooks/use-page-query'
import { api } from '@/lib/api'
import { taskTime, taskTitle } from '@/lib/tasks'
import { busyStatuses, statusLabels, type DrawingTaskSummary, type Project } from '@/lib/types'
import { DeleteTaskDialog } from './DeleteTaskDialog'

type Props = { projects: Project[]; onOpen: (task: DrawingTaskSummary) => void; onCreate: () => void; onChanged: (deletedId?: string) => Promise<void> }

export function TasksPage({ projects, onOpen, onCreate, onChanged }: Props) {
  const [search, setSearch] = useState('')
  const [projectId, setProjectId] = useState('')
  const [scope, setScope] = useState('active')
  const [page, setPage] = useState(1)
  const [limit, setLimit] = useState(10)
  const [generation, setGeneration] = useState(0)
  const [deleting, setDeleting] = useState<DrawingTaskSummary | null>(null)
  const [restoring, setRestoring] = useState('')
  const { data, loading } = usePageQuery(signal => api.taskPage(search,projectId,scope,page,limit,signal), [search,projectId,scope,page,limit,generation])
  const restore = async (task: DrawingTaskSummary) => {
    setRestoring(task.id)
    try { await api.restoreTask(task); await onChanged(); setGeneration(value => value+1); toast.success('出图任务已恢复。') }
    catch (error) { toast.error((error as Error).message) }
    finally { setRestoring('') }
  }
  return <div className="management-page"><div className="page-heading"><h1>出图任务</h1><Button onClick={onCreate}><Plus data-icon="inline-start" />新建任务</Button></div><section className="panel listing-panel" aria-label="出图任务列表"><div className="listing-toolbar"><Input aria-label="搜索出图任务" placeholder="搜索任务名称、创建时间或项目" value={search} onChange={event => { setSearch(event.target.value); setPage(1) }} /><NativeSelect aria-label="任务所属项目" value={projectId} onChange={event => { setProjectId(event.target.value); setPage(1) }}><NativeSelectOptGroup label="所属项目"><NativeSelectOption value="">全部项目</NativeSelectOption>{projects.map(project => <NativeSelectOption key={project.id} value={project.id}>{project.name}</NativeSelectOption>)}</NativeSelectOptGroup></NativeSelect><ToggleGroup type="single" variant="outline" aria-label="任务范围" value={scope} onValueChange={value => { if (value) { setScope(value); setPage(1) } }}><ToggleGroupItem value="active">正常任务</ToggleGroupItem><ToggleGroupItem value="deleted">已删除</ToggleGroupItem></ToggleGroup></div><div className="paged-table" aria-busy={loading}><Table><TableHeader><TableRow><TableHead>出图任务</TableHead><TableHead>所属项目</TableHead><TableHead>管线与结果</TableHead><TableHead>状态</TableHead><TableHead>操作</TableHead></TableRow></TableHeader><TableBody><TableMessage columns={5} loading={loading} empty={!data?.items.length} />{!loading ? data?.items.map(task => <TableRow key={task.id}><TableCell><strong title={new Date(task.created_at).toLocaleString('zh-CN')}>{taskTitle(task)}</strong><small className="cell-description">{task.title ? taskTime(task)+' · ' : ''}{task.mode==='restore' ? 'IDF' : '配套文件'}</small></TableCell><TableCell>{task.project_name}</TableCell><TableCell>{task.summary.pipelines} 条管线 · {task.summary.pages} 页<small className="cell-description">完成 {task.summary.completed} 条{task.summary.failed ? ` · 失败 ${task.summary.failed} 条` : ''}</small>{task.summary.annotation ? <small className="cell-description">异常 {task.summary.annotation.affected_pipelines} 条 · 未定位 {task.summary.annotation.unlocated} 个</small> : null}</TableCell><TableCell><Badge variant={task.deleted_at ? 'outline' : task.status==='failed' ? 'destructive' : task.status==='completed' ? 'success' : 'secondary'}>{task.deleted_at ? '已删除' : task.summary.annotation?.incomplete_pipelines ? '图纸不完整' : statusLabels[task.status] || task.status}</Badge>{task.error ? <small className="cell-description" title={task.error}>{task.error}</small> : null}</TableCell><TableCell><div className="row-actions">{task.deleted_at ? <Button size="sm" variant="link" disabled={restoring===task.id} onClick={() => { void restore(task) }} aria-label={`恢复任务 ${taskTitle(task)}`}>恢复</Button> : <><Button size="sm" variant="outline" onClick={() => onOpen(task)}>打开工作台</Button><Button size="sm" variant="link" disabled={busyStatuses.has(task.status)} onClick={() => setDeleting(task)} aria-label={`删除任务 ${taskTitle(task)}`}>删除</Button></>}</div></TableCell></TableRow>) : null}</TableBody></Table></div><PageControls label="出图任务" total={data?.filtered || 0} page={data?.page || 1} limit={limit} loading={loading} onPage={setPage} onLimit={value => { setLimit(value); setPage(1) }} /></section>{deleting ? <DeleteTaskDialog task={deleting} onClose={() => setDeleting(null)} onDeleted={async id => { await onChanged(id); setGeneration(value => value+1) }} /> : null}</div>
}
