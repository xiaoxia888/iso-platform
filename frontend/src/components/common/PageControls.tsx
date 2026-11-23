import { ChevronLeft, ChevronRight } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { NativeSelect, NativeSelectOptGroup, NativeSelectOption } from '@/components/ui/native-select'

type Props = { total: number; page: number; limit: number; loading?: boolean; onPage: (value: number) => void; onLimit: (value: number) => void; label?: string }

export function PageControls({ total, page, limit, loading, onPage, onLimit, label = '记录' }: Props) {
  const pages = Math.max(1, Math.ceil(total/limit))
  return <div className="page-controls" aria-label={`${label}分页`}>
    <span aria-live="polite">{loading ? '正在查询…' : `共 ${total} 条${label} · ${total ? (page-1)*limit+1 : 0}–${Math.min(page*limit, total)} 条`}</span>
    <div className="page-control-actions"><NativeSelect size="sm" aria-label={`${label}每页条数`} value={limit} disabled={loading} onChange={event => onLimit(Number(event.target.value))}><NativeSelectOptGroup label="每页显示">{[10, 20, 50].map(value => <NativeSelectOption key={value} value={value}>{value} 条／页</NativeSelectOption>)}</NativeSelectOptGroup></NativeSelect>
      <Button size="sm" variant="outline" disabled={loading || page <= 1} aria-label={`${label}上一页`} onClick={() => onPage(page-1)}><ChevronLeft data-icon="inline-start" />上一页</Button><span className="page-number">{page} / {pages}</span><Button size="sm" variant="outline" disabled={loading || page >= pages} aria-label={`${label}下一页`} onClick={() => onPage(page+1)}>下一页<ChevronRight data-icon="inline-end" /></Button>
    </div>
  </div>
}
