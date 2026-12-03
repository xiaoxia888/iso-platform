import type { PdmsConnectionSummary } from './types'

const names = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' })

export function sortConnections<T extends PdmsConnectionSummary>(connections: readonly T[], defaultId?: string | null) {
  return [...connections].sort((first, second) =>
    Number(second.id === defaultId) - Number(first.id === defaultId) || names.compare(first.name, second.name),
  )
}

export function filterConnections<T extends PdmsConnectionSummary>(connections: readonly T[], search: string) {
  const query = search.trim().toLowerCase()
  if (!query) return connections
  const terms = query.split(/\s+/)
  return connections.filter(row => {
    const text = `${row.name} ${row.project} ${row.mdb} ${row.user}`.toLowerCase()
    return terms.every(term => text.includes(term))
  })
}
