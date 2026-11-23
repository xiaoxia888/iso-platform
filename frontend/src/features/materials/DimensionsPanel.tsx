import { useState } from 'react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Field, FieldDescription, FieldGroup, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { PageControls } from '@/components/common/PageControls'
import { TableMessage } from '@/components/common/TableMessage'
import { usePageQuery } from '@/hooks/use-page-query'
import { api } from '@/lib/api'
import type { Dimension } from '@/lib/types'

export function DimensionsPanel({ onChanged }: { onChanged: () => Promise<void> }) {
  const [draft, setDraft] = useState<Dimension | null>(null)
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [limit, setLimit] = useState(10)
  const [generation, setGeneration] = useState(0)
  const [busy, setBusy] = useState(false)
  const { data, loading } = usePageQuery(signal => api.dimensionPage(search, page, limit, signal), [search, page, limit, generation])
  const save = async (event: React.FormEvent) => {
    event.preventDefault(); if (!draft) return; setBusy(true)
    try { await api.saveDimension(draft); setGeneration(value => value+1); await onChanged(); setDraft(null); toast.success('全局口径规格已保存。') } catch (error) { toast.error((error as Error).message) } finally { setBusy(false) }
  }
  return <div className="management-content"><div className="listing-toolbar"><Input aria-label="搜索口径规格" placeholder="搜索 DN 或英制" value={search} onChange={event => { setSearch(event.target.value); setPage(1) }} /><Button variant="outline" onClick={() => setDraft({ dn: 0, nps: '', od_mm: 0, source: '', revision: 0 })}>新增口径规格</Button></div><p className="muted-note">外径为全局参考值，请按采用标准校核；导入焊口表明确提供的外径优先保留。</p>
    <div className="paged-table" aria-busy={loading}><Table><TableHeader><TableRow><TableHead>DN</TableHead><TableHead>英制</TableHead><TableHead>外径 mm</TableHead><TableHead>来源</TableHead><TableHead>操作</TableHead></TableRow></TableHeader><TableBody><TableMessage columns={5} loading={loading} empty={!data?.items.length} />{!loading ? data?.items.map(row => <TableRow key={row.dn}><TableCell>{row.dn}</TableCell><TableCell>{row.nps}</TableCell><TableCell>{row.od_mm}</TableCell><TableCell>{row.source}</TableCell><TableCell><Button size="sm" variant="link" onClick={() => setDraft(row)} aria-label={`编辑口径 DN${row.dn}`}>编辑</Button></TableCell></TableRow>) : null}</TableBody></Table></div>
    <PageControls label="口径规格" total={data?.filtered || 0} page={data?.page || 1} limit={limit} loading={loading} onPage={setPage} onLimit={value => { setLimit(value); setPage(1) }} />
    <Dialog open={Boolean(draft)} onOpenChange={open => { if (!open && !busy) setDraft(null) }}><DialogContent className="dimension-dialog"><DialogHeader><DialogTitle>{draft?.revision ? `编辑口径 DN${draft.dn}` : '新增口径规格'}</DialogTitle><DialogDescription>维护公称直径、英制和管外径的对应关系。</DialogDescription></DialogHeader>{draft ? <form onSubmit={save}><FieldGroup><Field><FieldLabel htmlFor="dimension-dn">公称直径 DN</FieldLabel><Input id="dimension-dn" type="number" min={1} required disabled={busy || Boolean(draft.revision)} value={draft.dn || ''} onChange={event => setDraft(current => current && ({ ...current, dn: Number(event.target.value) }))} /></Field><Field><FieldLabel htmlFor="dimension-nps">英制</FieldLabel><Input id="dimension-nps" required value={draft.nps} onChange={event => setDraft(current => current && ({ ...current, nps: event.target.value }))} /></Field><Field><FieldLabel htmlFor="dimension-od">焊点外径 mm</FieldLabel><Input id="dimension-od" type="number" step="0.01" min="0.01" required value={draft.od_mm || ''} onChange={event => setDraft(current => current && ({ ...current, od_mm: Number(event.target.value) }))} /></Field><FieldDescription>规格修改后，已有任务需重新校验材质和焊口表再使用新值。</FieldDescription></FieldGroup><DialogFooter><Button type="button" variant="outline" disabled={busy} onClick={() => setDraft(null)}>取消</Button><Button type="submit" disabled={busy}>保存口径规格</Button></DialogFooter></form> : null}</DialogContent></Dialog>
  </div>
}
