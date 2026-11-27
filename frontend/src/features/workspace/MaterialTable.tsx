import { useState } from 'react'
import { Download } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { PageControls } from '@/components/common/PageControls'
import { TableMessage } from '@/components/common/TableMessage'
import { usePageQuery } from '@/hooks/use-page-query'
import { api } from '@/lib/api'
import type { Job, MaterialTableView } from '@/lib/types'

export function MaterialTable({ job, disabled }: { job: Job; disabled: boolean }) {
  const [view, setView] = useState<MaterialTableView>('summary')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [limit, setLimit] = useState(10)
  const { data, loading } = usePageQuery(
    signal => api.materialTable(job, view, search, page, limit, signal),
    [job.id, job.revision, view, search, page, limit],
  )
  const current = data?.view === view ? data : null
  const columns = current?.columns ?? []
  const canExport = !disabled && !loading && Boolean(current?.filtered)
  const downloadName = view === 'detail' ? '导出材料明细' : '导出材料表'

  return <section className="weld-table-content" aria-label="管线材料表">
    <div className="component-table-toolbar">
      <ToggleGroup type="single" variant="outline" size="sm" aria-label="材料表视图" value={view} onValueChange={value => {
        if (value === 'summary' || value === 'detail') {
          setView(value)
          setPage(1)
        }
      }}>
        <ToggleGroupItem value="summary">材料汇总</ToggleGroupItem>
        <ToggleGroupItem value="detail">实物明细</ToggleGroupItem>
      </ToggleGroup>
      <Input aria-label="搜索材料表" placeholder={view === 'detail' ? '搜索元件编号、材料编码或描述' : '搜索材料编码或描述'} value={search}
        onChange={event => { setSearch(event.target.value); setPage(1) }} />
      {canExport
        ? <Button variant="outline" size="sm" asChild><a href={api.materialTableFile(job, view, search)} download><Download data-icon="inline-start" />{downloadName}</a></Button>
        : <Button variant="outline" size="sm" disabled><Download data-icon="inline-start" />{downloadName}</Button>}
    </div>
    <div className="weld-table-scroll material-table-scroll" aria-busy={loading}>
      <Table>
        <TableHeader><TableRow>{columns.map(column => <TableHead key={column}>{column}</TableHead>)}</TableRow></TableHeader>
        <TableBody>
          {!loading && current?.total === 0
            ? <TableRow><TableCell className="table-message" colSpan={Math.max(1, columns.length)}>当前管线没有计料项。</TableCell></TableRow>
            : <TableMessage columns={Math.max(1, columns.length)} loading={loading} empty={!current?.items.length} />}
          {!loading && current?.items.map(row => <TableRow key={row.id}>{columns.map(column => {
            const value = row.cells[column]
            return <TableCell key={column} title={String(value ?? '')}
              className={column === '备注（描述）' ? 'max-w-96 truncate' : undefined}>
              {value === '' || value == null ? '—' : value}
            </TableCell>
          })}</TableRow>)}
        </TableBody>
      </Table>
    </div>
    <PageControls label={view === 'detail' ? '材料明细' : '材料'} total={current?.filtered ?? 0} page={current?.page ?? page}
      limit={limit} loading={loading} onPage={setPage} onLimit={value => { setLimit(value); setPage(1) }} />
  </section>
}
