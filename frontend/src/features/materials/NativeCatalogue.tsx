import { useCallback, useState } from 'react'
import { Database, CircleHelp, RefreshCw } from 'lucide-react'
import { toast } from 'sonner'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { NativeSelect, NativeSelectOptGroup, NativeSelectOption } from '@/components/ui/native-select'
import { Spinner } from '@/components/ui/spinner'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { PageControls } from '@/components/common/PageControls'
import { TableMessage } from '@/components/common/TableMessage'
import { useCatalogueSync } from '@/hooks/use-catalogue-sync'
import { usePageQuery } from '@/hooks/use-page-query'
import { api } from '@/lib/api'
import type { Material, NativeMaterial } from '@/lib/types'
import { MaterialEditor } from './MaterialEditor'
import { NativeRecordDialog } from './NativeRecordDialog'

const recognitionLabels: Record<string, string> = { matched: '已识别', needs_rule: '需补充规则', review: '需复核', unclassified: '待设置分组', disabled: '材质已停用', excluded: '已排除' }

export function NativeCatalogue({ materials, onChanged }: { materials: Material[]; onChanged: () => Promise<void> }) {
  const [search, setSearch] = useState('')
  const [scope, setScope] = useState('piping')
  const [state, setState] = useState('all')
  const [page, setPage] = useState(1)
  const [limit, setLimit] = useState(10)
  const [selected, setSelected] = useState<string[]>([])
  const [materialId, setMaterialId] = useState('')
  const [generation, setGeneration] = useState(0)
  const [busy, setBusy] = useState(false)
  const [help, setHelp] = useState(false)
  const [detail, setDetail] = useState<NativeMaterial | null>(null)
  const [creating, setCreating] = useState<NativeMaterial | null>(null)
  const materialVersion = materials.map(row => `${row.id}:${row.revision}`).join(',')
  const { data, loading } = usePageQuery(signal => api.nativeMaterials(search, scope, state, page, limit, signal), [search, scope, state, page, limit, generation, materialVersion])
  const refresh = useCallback(async () => { setSelected([]); setGeneration(value => value+1); await onChanged() }, [onChanged])
  const { sync, syncing, starting, start } = useCatalogueSync(refresh)
  const bind = async (ignored = false) => {
    setBusy(true)
    try { await api.bindNative(selected, ignored ? null : materialId, ignored); await refresh(); toast.success('原生记录已更新。') } catch (error) { toast.error((error as Error).message) } finally { setBusy(false) }
  }
  const changeFilter = (action: () => void) => { action(); setPage(1); setSelected([]) }
  return <div className="management-content native-content">
    <div className="section-heading compact-heading"><div><h2>PDMS 导入记录</h2><p>管道来源 {data?.counts.piping || 0} 条 · 其他来源 {data?.counts.other || 0} 条。{sync.report ? `上次同步 ${sync.report.count} 条材质记录 · ${sync.report.source.catalogue_count || '—'} 个目录` : '维护识别规则，无需逐条处理全部目录。'}</p></div><Button disabled={starting || syncing} onClick={() => { void start() }}>{syncing ? <Spinner data-icon="inline-start" /> : <Database data-icon="inline-start" />}{syncing ? '正在同步目录' : '从 PDMS 同步材质'}</Button></div>
    <div className="native-explanation"><span>“需补充规则”表示未匹配现有术语，仅实际用于任务的直管材质影响分段。</span><Button variant="link" size="sm" onClick={() => setHelp(true)}><CircleHelp data-icon="inline-start" />了解这些记录</Button></div>
    {sync.status === 'failed' || sync.status === 'interrupted' ? <Alert variant="destructive"><AlertDescription>{sync.error}<a href="/api/materials/sync/log" target="_blank" rel="noreferrer">查看脱敏日志</a></AlertDescription></Alert> : null}
    <div className="listing-toolbar"><Input aria-label="搜索PDMS材质" placeholder="搜索牌号、原生名称或描述" value={search} onChange={event => changeFilter(() => setSearch(event.target.value))} /><NativeSelect aria-label="PDMS记录来源" value={scope} onChange={event => changeFilter(() => setScope(event.target.value))}><NativeSelectOptGroup label="来源范围"><NativeSelectOption value="piping">管道来源（PDMSPIPE）</NativeSelectOption><NativeSelectOption value="other">其他目录</NativeSelectOption><NativeSelectOption value="all">全部目录</NativeSelectOption></NativeSelectOptGroup></NativeSelect><NativeSelect aria-label="PDMS识别状态" value={state} onChange={event => changeFilter(() => setState(event.target.value))}><NativeSelectOptGroup label="识别状态"><NativeSelectOption value="all">全部状态</NativeSelectOption><NativeSelectOption value="needs_rule">需完善／复核</NativeSelectOption><NativeSelectOption value="matched">已关联材质</NativeSelectOption><NativeSelectOption value="excluded">已排除</NativeSelectOption></NativeSelectOptGroup></NativeSelect><Button variant="outline" size="icon" aria-label="刷新原生目录" onClick={() => { setSelected([]); setGeneration(value => value+1) }}><RefreshCw /></Button></div>
    {selected.length ? <div className="native-binding-bar"><span>已选 {selected.length} 条</span><NativeSelect aria-label="关联标准材质" value={materialId} className="binding-select" onChange={event => setMaterialId(event.target.value)}><NativeSelectOptGroup label="全局标准材质"><NativeSelectOption value="">选择标准材质</NativeSelectOption>{materials.filter(row => row.enabled).map(row => <NativeSelectOption key={row.id} value={row.id}>{row.name} · {row.group || '未分类'}</NativeSelectOption>)}</NativeSelectOptGroup></NativeSelect><Button size="sm" disabled={busy || loading || !materialId} onClick={() => { void bind() }}>关联选中记录</Button><Button size="sm" variant="outline" disabled={busy || loading} onClick={() => { void bind(true) }}>不参与材质识别</Button><Button size="sm" variant="ghost" onClick={() => setSelected([])}>取消选择</Button></div> : null}
    <div className="paged-table native-record-table" aria-busy={loading}><Table><TableHeader><TableRow><TableHead className="selection-cell"><Checkbox aria-label="选择当前页原生记录" disabled={loading} checked={Boolean(data?.items.length) && data!.items.every(row => selected.includes(row.id))} onCheckedChange={checked => setSelected(checked ? data?.items.map(row => row.id) || [] : [])} /></TableHead><TableHead>原生记录</TableHead><TableHead>材料描述 / 识别说明</TableHead><TableHead>标准材质</TableHead><TableHead>识别状态</TableHead><TableHead>操作</TableHead></TableRow></TableHeader><TableBody><TableMessage columns={6} loading={loading} empty={!data?.items.length} />{!loading ? data?.items.map(row => <TableRow key={row.id}><TableCell><Checkbox aria-label={`选择 ${row.name}`} checked={selected.includes(row.id)} onCheckedChange={checked => setSelected(current => checked ? [...current, row.id] : current.filter(id => id !== row.id))} /></TableCell><TableCell title={`${row.name} · ${row.catalogue}`}><strong>{row.name}</strong><small className="cell-description">{row.catalogue}</small></TableCell><TableCell className="native-description" title={`${row.xtext}\n${row.explanation}`}><span>{row.xtext || '—'}</span><small className="cell-description">{row.explanation}</small></TableCell><TableCell>{row.material_name || '—'}{row.group ? <small className="cell-description">{row.group}</small> : null}</TableCell><TableCell><Badge variant={row.recognition === 'matched' ? 'secondary' : row.recognition === 'excluded' ? 'outline' : 'warning'}>{recognitionLabels[row.recognition]}</Badge></TableCell><TableCell><div className="row-actions"><Button size="sm" variant="link" onClick={() => setDetail(row)} aria-label={`查看记录 ${row.name}`}>详情</Button>{!row.material_id && !row.ignored ? <Button size="sm" variant="link" onClick={() => setCreating(row)} aria-label={`建立材质 ${row.name}`}>建立材质</Button> : null}</div></TableCell></TableRow>) : null}</TableBody></Table></div>
    <PageControls label="PDMS记录" total={data?.filtered || 0} page={data?.page || 1} limit={limit} loading={loading} onPage={value => { setPage(value); setSelected([]) }} onLimit={value => changeFilter(() => setLimit(value))} />
    <Dialog open={help} onOpenChange={setHelp}><DialogContent className="record-help-dialog"><DialogHeader><DialogTitle>为什么有这么多“需补充规则”？</DialogTitle><DialogDescription>原生目录记录与标准材质是两层数据。</DialogDescription></DialogHeader><div className="help-prose"><p>当前导入 {data?.total || 0} 条原生描述，标准材质库有 {materials.length} 条规则。描述未被现有牌号、别名或正则覆盖时，就会提示“需补充规则”，不代表 PDMS 文件解析失败。</p><p>目录里还包含镀层、垫片填料、混合牌号、铜合金和聚合物等说明，无法一律归为 CS 或 SS。其他目录包含桥架、暖通等来源，已默认收起，切换“全部目录”仍可查看。</p><p>维护方式：点击一行“建立材质”，核对牌号并设置 CS／SS；原生描述会自动成为术语，同类描述随后一起识别。已有标准材质时，在详情中关联即可。</p><p>无需把全部目录处理完才能出图。平台只对当前任务实际使用的直管材质执行分段校验。</p></div></DialogContent></Dialog>
    {detail ? <NativeRecordDialog row={detail} materials={materials} onClose={() => setDetail(null)} onChanged={refresh} onCreate={row => { setDetail(null); setCreating(row) }} /> : null}
    {creating ? <MaterialEditor key={creating.id} source={creating.xtext} initial={{ name: creating.xtext.length <= 160 ? creating.xtext.replace(/^ASTM\s+/i, '') : '', aliases: creating.xtext.length <= 300 ? [creating.xtext] : [], description: `PDMS 原生记录 ${creating.name}` }} save={value => api.createNativeMaterial(creating.id, value)} onClose={() => setCreating(null)} onSaved={refresh} /> : null}
  </div>
}
