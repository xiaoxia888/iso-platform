import { TableCell, TableRow } from '@/components/ui/table'
import { Spinner } from '@/components/ui/spinner'

export function TableMessage({ columns, loading, empty }: { columns: number; loading: boolean; empty: boolean }) {
  if (!loading && !empty) return null
  return <TableRow><TableCell colSpan={columns} className="table-message">{loading ? <span><Spinner />正在查询…</span> : '没有符合条件的记录，请调整查询条件。'}</TableCell></TableRow>
}
