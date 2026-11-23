import type { DrawingTaskSummary } from './types'

export function taskTime(task: DrawingTaskSummary) {
  return new Date(task.created_at).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
}

export function taskTitle(task: DrawingTaskSummary) {
  return task.title || taskTime(task)
}
