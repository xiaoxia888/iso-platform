import { useCallback, useEffect, useRef, useState } from 'react'
import { Download, Plus, Upload } from 'lucide-react'
import { toast } from 'sonner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { PageControls } from '@/components/common/PageControls'
import { TableMessage } from '@/components/common/TableMessage'
import { usePageQuery } from '@/hooks/use-page-query'
import { api } from '@/lib/api'
import type { Material } from '@/lib/types'
import { DimensionsPanel } from './DimensionsPanel'
import { MaterialEditor } from './MaterialEditor'
import { NativeCatalogue } from './NativeCatalogue'

export function MaterialsPage() {
  const [materials, setMaterials] = useState<Material[]>([])
  const [version, setVersion] = useState(0)
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(1)
  const [limit, setLimit] = useState(10)
  const [editing, setEditing] = useState<Material | 'new' | null>(null)
  const [busy, setBusy] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const reload = useCallback(async () => { const data = await api.materials(); setMaterials(data.items); setVersion(data.version) }, [])
  useEffect(() => { void reload().catch(error => toast.error(error.message)) }, [reload])
  const { data, loading } = usePageQuery(signal => api.materialPage(search, page, limit, signal), [search, page, limit, version])
  const importFile = async (file: File) => {
    setBusy(true)
    try { await api.importMaterialLibrary(file); await reload(); toast.success('材质库已导入，已有人工规则保留。') } catch (error) { toast.error((error as Error).message) } finally { setBusy(false) }
  }
  return <div className="management-page">
    <div className="page-heading"><h1>全局材质库</h1><div className="action-row"><Button variant="outline" asChild><a href="/api/materials/export" download><Download data-icon="inline-start" />导出材质库</a></Button><Button variant="outline" disabled={busy} onClick={() => input.current?.click()}><Upload data-icon="inline-start" />导入材质库</Button><Button onClick={() => setEditing('new')}><Plus data-icon="inline-start" />新增材质</Button><input ref={input} type="file" accept=".json" className="sr-only" aria-label="材质库迁移文件" onChange={event => { const file = event.target.files?.[0]; if (file) void importFile(file); event.target.value = '' }} /></div></div>
    <section className="panel library-panel paged-library"><Tabs defaultValue="materials" className="library-tabs"><TabsList variant="line"><TabsTrigger value="materials">标准材质</TabsTrigger><TabsTrigger value="native">PDMS 目录</TabsTrigger><TabsTrigger value="dimensions">口径规格</TabsTrigger></TabsList>
      <TabsContent value="materials" className="library-tab-content"><div className="management-content"><div className="listing-toolbar"><Input aria-label="搜索标准材质" placeholder="搜索牌号、术语或说明" value={search} onChange={event => { setSearch(event.target.value); setPage(1) }} /><span className="muted-note">{materials.length} 条标准材质</span></div><div className="paged-table" aria-busy={loading}><Table><TableHeader><TableRow><TableHead>标准牌号</TableHead><TableHead>分段分组</TableHead><TableHead>术语与别名</TableHead><TableHead>高级正则</TableHead><TableHead>状态</TableHead><TableHead>操作</TableHead></TableRow></TableHeader><TableBody><TableMessage columns={6} loading={loading} empty={!data?.items.length} />{!loading ? data?.items.map(material => <TableRow key={material.id}><TableCell><strong>{material.name}</strong><small className="cell-description" title={material.description}>{material.description}</small></TableCell><TableCell><Badge variant={material.group ? 'secondary' : 'warning'}>{material.group || '未分类'}</Badge></TableCell><TableCell title={material.aliases.join('、')}>{material.aliases.join('、') || '按标准名称匹配'}</TableCell><TableCell>{material.patterns.length} 条</TableCell><TableCell>{material.enabled ? '启用' : '停用'}</TableCell><TableCell><Button size="sm" variant="link" onClick={() => setEditing(material)} aria-label={`编辑材质 ${material.name}`}>编辑</Button></TableCell></TableRow>) : null}</TableBody></Table></div><PageControls label="标准材质" total={data?.filtered || 0} page={data?.page || 1} limit={limit} loading={loading} onPage={setPage} onLimit={value => { setLimit(value); setPage(1) }} /></div></TabsContent>
      <TabsContent value="native" className="library-tab-content"><NativeCatalogue materials={materials} onChanged={reload} /></TabsContent>
      <TabsContent value="dimensions" className="library-tab-content"><DimensionsPanel onChanged={reload} /></TabsContent>
    </Tabs></section>
    {editing ? <MaterialEditor key={editing === 'new' ? 'new' : editing.id} material={editing === 'new' ? undefined : editing} onClose={() => setEditing(null)} onSaved={reload} /> : null}
  </div>
}
