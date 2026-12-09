import { Fragment,useEffect,useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { NativeSelect, NativeSelectOptGroup, NativeSelectOption } from '@/components/ui/native-select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from '@/components/ui/empty'
import { PageControls } from '@/components/common/PageControls'
import { classificationLabels, kindLabels, type Classification, type Job, type Weld } from '@/lib/types'
import { weldCellText } from '@/lib/coordinates'
import type { AnnotationFocus } from '@/lib/types'
import { locationLabels,labelLabels } from '@/features/annotations/states'

function isCrossLine(weld: Weld) {
  return weld.source === 'boundary' || Boolean(weld.other_pipeline)
}

function matchesScope(weld: Weld, scope: string) {
  switch (scope) {
    case 'all': return true
    case 'cross-line': return isCrossLine(weld)
    case 'cross-line-supplement': return weld.cross_line_supplement
    case 'issues': return Boolean(weld.annotation?.code)
    case 'unlocated': return ['unresolved', 'ambiguous'].includes(weld.annotation?.location_status || weld.location_status)
    case 'review': return weld.annotation?.severity === 'warning'
    default: return weld.annotation?.code === scope
  }
}

function WeldCheck({ weld }: { weld: Weld }) {
  const { annotation } = weld
  const location = annotation?.location_status || weld.location_status
  const label = annotation?.label_status || (weld.number ? 'pending' : 'pending_number')
  const variant = annotation?.severity === 'error' ? 'destructive'
    : annotation?.severity === 'warning' ? 'warning' : 'outline'
  return <TableCell className="weld-annotation" title={annotation?.reason}>
    <div>
      <Badge variant={variant}>{locationLabels[location] || location}</Badge>
      <span>{labelLabels[label] || label}</span>
    </div>
    {annotation?.reason ? <small>{annotation.reason}</small> : null}
  </TableCell>
}

export function WeldTable({ job, disabled, onReset, onClassify, onLocate, onEdit,focus }: { job: Job; disabled: boolean; onReset: () => void; onClassify: (weld: Weld, value: Classification) => void; onLocate: (weld: Weld) => void; onEdit: (weld: Weld) => void;focus?:AnnotationFocus|null }) {
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [limit, setLimit] = useState(10)
  const [scope,setScope]=useState('all')
  const query = search.trim().toLowerCase()
  const rows = job.welds.filter(weld => matchesScope(weld, scope) && (!query ||
    `${weld.number} ${weld.kind} ${weld.kind && kindLabels[weld.kind]} ${weld.other_pipeline ?? ''} ${Object.values(weld.cells || {}).join(' ')}`.toLowerCase().includes(query)))
  const currentPage = Math.min(page, Math.max(1, Math.ceil(rows.length/limit)))
  const visibleRows = rows.slice((currentPage-1)*limit, currentPage*limit)
  const originHint = job.import_comparison
    ? `采用导入表的焊口。模型另有 ${job.import_comparison.model_only} 个焊口未列入表中。`
    : job.rules.threaded_weld_mode === 'explicit'
      ? '由 IDF 自动识别，螺纹口按明确的焊口记录计入。'
      : '由 IDF 自动识别，含按端口推断的螺纹口。'
  useEffect(()=>{
    if(!focus||focus.job_id!==job.id||focus.object_type!=='weld')return
    setSearch('');setScope('all')
    const index=job.welds.findIndex(row=>row.weld_id===focus.object_id)
    if(index>=0)setPage(Math.floor(index/limit)+1)
  },[focus?.key,job.id])
  return <div className="weld-table-content">
    <div className="weld-table-toolbar">
      <div className="table-origin"><span title={originHint}>{job.table_import_id ? '使用已有表' : '自动生成'}</span>{job.table_import_id ? <Button size="xs" variant="link" disabled={disabled} onClick={onReset}>恢复自动生成</Button> : null}</div>
      <NativeSelect aria-label="焊口检查范围" size="sm" value={scope} onChange={event => { setScope(event.target.value); setPage(1) }}>
        <NativeSelectOption value="all">全部焊口</NativeSelectOption>
        <NativeSelectOption value="cross-line">仅跨线口</NativeSelectOption>
        <NativeSelectOption value="cross-line-supplement">仅跨线补焊</NativeSelectOption>
        <NativeSelectOption value="issues">仅异常</NativeSelectOption>
        <NativeSelectOption value="unlocated">未定位／有歧义</NativeSelectOption>
        <NativeSelectOption value="review">待复核</NativeSelectOption>
        <NativeSelectOption value="label_failed">已定位但未标注</NativeSelectOption>
      </NativeSelect>
      <Input aria-label="搜索焊口表" placeholder="搜索编号、类型、材质…" value={search} onChange={event => { setSearch(event.target.value); setPage(1) }} />
    </div>
    <div className="weld-table-scroll weld-rows-scroll"><Table><TableHeader><TableRow>{job.weld_columns.map(label => <Fragment key={label}>
      <TableHead className={label === '焊点编号' ? 'weld-number' : undefined}>{label}</TableHead>
      {label === '焊点编号' ? <><TableHead>相邻管线</TableHead><TableHead>标注检查</TableHead></> : null}
    </Fragment>)}<TableHead>操作</TableHead></TableRow></TableHeader>
      <TableBody>{visibleRows.map(weld => <TableRow key={weld.weld_id} data-focused={focus?.object_id===weld.weld_id||undefined} data-cross-line-supplement={weld.cross_line_supplement||undefined} title={[weld.kind && `${kindLabels[weld.kind]}连接（${weld.kind.toUpperCase()}）`, ...weld.review_notes].filter(Boolean).join('；')}>
        {job.weld_columns.map(label => {
          const value = weldCellText(label, weld.cells?.[label])
          if (label === '焊点编号') {
            return <Fragment key={label}>
              <TableCell className="weld-number" title={weld.number || '待编号'}>
                <span>{weld.number || '—'}</span>
                {weld.kind ? <small title={kindLabels[weld.kind]}>{weld.kind.toUpperCase()}</small> : null}
              </TableCell>
              <TableCell className="weld-cross-line" title={weld.other_pipeline}>
                {weld.cross_line_supplement ? <Badge variant="outline">跨线补焊</Badge> : null}
                {weld.other_pipeline ? <span>{weld.other_pipeline}</span> : weld.cross_line_supplement ? null : '—'}
              </TableCell>
              <WeldCheck weld={weld}/>
            </Fragment>
          }
          if (label === '焊点类型') {
            return <TableCell key={label}>
              <NativeSelect size="sm" aria-label={`${weld.number || '待编号焊口'} 预制安装`} value={weld.classification} disabled={disabled} onChange={event => onClassify(weld, event.target.value as Classification)}>
                <NativeSelectOptGroup label="预制／安装">
                  <NativeSelectOption value="unknown">{classificationLabels.unknown}</NativeSelectOption>
                  <NativeSelectOption value="shop">{classificationLabels.shop}</NativeSelectOption>
                  <NativeSelectOption value="field">{classificationLabels.field}</NativeSelectOption>
                </NativeSelectOptGroup>
              </NativeSelect>
            </TableCell>
          }
          return <TableCell key={label} title={String(value)}>{value === '' ? '—' : value}</TableCell>
        })}
        <TableCell><div className="row-actions"><Button variant="link" size="xs" disabled={disabled} onClick={() => onEdit(weld)} aria-label={`编辑焊口 ${weld.number||weld.weld_id}`}>编辑</Button><Button variant="link" size="xs" disabled={disabled || !job.pages.length} onClick={() => onLocate(weld)}>定位</Button></div></TableCell>
      </TableRow>)}</TableBody></Table>{!rows.length ? <Empty><EmptyHeader><EmptyTitle>{job.welds.length ? '没有匹配的焊口' : '没有识别到焊口'}</EmptyTitle><EmptyDescription>可调整筛选，或检查源文件与导入表。</EmptyDescription></EmptyHeader></Empty> : null}
    </div>
    <PageControls label="焊口" total={rows.length} page={currentPage} limit={limit} onPage={setPage} onLimit={value => { setLimit(value); setPage(1) }} />
  </div>
}
