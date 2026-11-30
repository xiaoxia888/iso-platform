import { useState } from 'react'
import { Download } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { PageControls } from '@/components/common/PageControls'
import { TableMessage } from '@/components/common/TableMessage'
import { usePageQuery } from '@/hooks/use-page-query'
import { api } from '@/lib/api'
import type { Job } from '@/lib/types'

export function CutTable({ job, disabled }: { job: Job; disabled: boolean }) {
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [limit, setLimit] = useState(10)
  const verifiedTable = Boolean(job.pipe_cuts?.verified_table)
  const { data, loading } = usePageQuery(
    signal => api.cutTable(job, search, page, limit, signal),
    [job.id, job.revision, verifiedTable, search, page, limit],
  )
  const columns = data?.columns ?? []
  const canExport = !disabled && !loading && Boolean(data?.filtered)

  return <section className="weld-table-content" aria-label="管线切管表">
    <div className="component-table-toolbar">
      <Input aria-label="搜索切管表" placeholder="搜索件号、长度、DN 或焊口号" value={search}
        onChange={event => { setSearch(event.target.value); setPage(1) }} />
      {canExport
        ? <Button variant="outline" size="sm" asChild><a href={api.cutTableFile(job, search)} download><Download data-icon="inline-start" />导出切管表</a></Button>
        : <Button variant="outline" size="sm" disabled><Download data-icon="inline-start" />导出切管表</Button>}
    </div>
    <div className="weld-table-scroll cut-table-scroll" aria-busy={loading}>
      <Table>
        <TableHeader><TableRow>{columns.map(column => <TableHead key={column}>{column}</TableHead>)}</TableRow></TableHeader>
        <TableBody>
          {!loading && data?.total === 0
            ? <TableRow><TableCell className="table-message" colSpan={columns.length}>当前管线没有可切割的直管。</TableCell></TableRow>
            : <TableMessage columns={Math.max(1, columns.length)} loading={loading} empty={!data?.items.length} />}
          {!loading && data?.items.map(row => <TableRow key={row.id}>{columns.map(column => {
            const value = row.cells[column]
            return <TableCell key={column}>{value === '' || value == null ? '—' : value}</TableCell>
          })}</TableRow>)}
        </TableBody>
      </Table>
    </div>
    <PageControls label="管段" total={data?.filtered ?? 0} page={data?.page ?? page} limit={limit} loading={loading}
      onPage={setPage} onLimit={value => { setLimit(value); setPage(1) }} />
  </section>
}
