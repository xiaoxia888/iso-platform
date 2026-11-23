import { useState } from 'react'
import { toast } from 'sonner'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Field, FieldDescription, FieldGroup, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/spinner'
import { Switch } from '@/components/ui/switch'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { api } from '@/lib/api'
import type { Material, MaterialDraft, MaterialMatch } from '@/lib/types'

const lines = (value: string) => value.split(/\r?\n/).map(value => value.trim()).filter(Boolean)
type Props = { material?: Material; initial?: Partial<MaterialDraft>; source?: string; save?: (value: MaterialDraft) => Promise<Material>; onClose: () => void; onSaved: () => Promise<void> }

export function MaterialEditor({ material, initial, source, save, onClose, onSaved }: Props) {
  const [draft, setDraft] = useState<MaterialDraft>(() => material ? { name: material.name, group: material.group, description: material.description, aliases: material.aliases, patterns: material.patterns, codes: material.codes, enabled: material.enabled, revision: material.revision } : { name: '', group: null, aliases: [], patterns: [], codes: [], description: '', enabled: true, ...initial })
  const [aliases, setAliases] = useState(draft.aliases.join('\n'))
  const [patterns, setPatterns] = useState(draft.patterns.join('\n'))
  const [codes, setCodes] = useState(draft.codes.join('\n'))
  const [example, setExample] = useState(source || '')
  const [match, setMatch] = useState<MaterialMatch | null>(null)
  const [tab, setTab] = useState('basic')
  const [busy, setBusy] = useState(false)
  const payload = (): MaterialDraft => ({ ...draft, aliases: lines(aliases), patterns: lines(patterns), codes: lines(codes) })
  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!draft.name.trim()) { setTab('basic'); toast.error('请填写标准材质名称。'); return }
    setBusy(true)
    try { await (save ? save(payload()) : api.saveMaterial(payload(), material?.id)); await onSaved(); toast.success('全局材质已保存，同类描述将按术语自动识别。'); onClose() } catch (error) { toast.error((error as Error).message) } finally { setBusy(false) }
  }
  const test = async () => {
    setBusy(true); setMatch(null)
    try { setMatch(await api.testMaterial(example, payload(), material?.id)) } catch (error) { toast.error((error as Error).message) } finally { setBusy(false) }
  }
  return <Dialog open onOpenChange={open => { if (!open && !busy) onClose() }}><DialogContent className="configuration-dialog"><DialogHeader><DialogTitle>{material ? '编辑材质' : source ? '根据 PDMS 记录建立材质' : '新增材质'}</DialogTitle><DialogDescription>同一牌号只维护一次，术语与 CS／SS 分类对所有项目生效。</DialogDescription></DialogHeader>
    <form onSubmit={submit} className="configuration-form"><Tabs value={tab} onValueChange={setTab} className="configuration-tabs"><TabsList variant="line"><TabsTrigger value="basic">基本信息</TabsTrigger><TabsTrigger value="rules">匹配规则</TabsTrigger><TabsTrigger value="test">匹配测试</TabsTrigger></TabsList>
      <TabsContent value="basic" className="configuration-body">{source ? <Alert><AlertDescription>原生描述：{source}。已填入匹配术语，核对标准牌号并选择分段分组即可保存。</AlertDescription></Alert> : null}<FieldGroup><Field><FieldLabel htmlFor="material-name">标准材质名称</FieldLabel><Input id="material-name" required value={draft.name} maxLength={160} disabled={busy} onChange={event => setDraft(current => ({ ...current, name: event.target.value }))} placeholder="例如 A105" /></Field><Field><FieldLabel>分段分组</FieldLabel><ToggleGroup type="single" variant="outline" value={draft.group || 'unknown'} disabled={busy} onValueChange={value => { if (value) setDraft(current => ({ ...current, group: value === 'unknown' ? null : value as 'CS' | 'SS' })) }} aria-label="材质分段分组"><ToggleGroupItem value="CS">CS</ToggleGroupItem><ToggleGroupItem value="SS">SS</ToggleGroupItem><ToggleGroupItem value="unknown">未分类</ToggleGroupItem></ToggleGroup><FieldDescription>未分类材质用于直管时会阻止自动分段；其他金属和非金属材料请核对后维护。</FieldDescription></Field><Field><FieldLabel htmlFor="material-description">材质说明</FieldLabel><Textarea id="material-description" rows={2} value={draft.description} disabled={busy} onChange={event => setDraft(current => ({ ...current, description: event.target.value }))} /></Field><Field orientation="horizontal"><FieldLabel htmlFor="material-enabled">启用识别</FieldLabel><Switch id="material-enabled" checked={draft.enabled} disabled={busy} onCheckedChange={enabled => setDraft(current => ({ ...current, enabled }))} /></Field></FieldGroup></TabsContent>
      <TabsContent value="rules" className="configuration-body"><FieldGroup><Field><FieldLabel htmlFor="material-aliases">术语与别名</FieldLabel><Textarea id="material-aliases" rows={3} value={aliases} disabled={busy} onChange={event => setAliases(event.target.value)} placeholder={'A105\nA 105\nASTM A105'} /><FieldDescription>每行一条，自动兼容大小写及字母、数字间空格。保存后匹配全部同类原生描述。</FieldDescription></Field><Field><FieldLabel htmlFor="material-patterns">高级正则</FieldLabel><Textarea id="material-patterns" rows={2} value={patterns} disabled={busy} onChange={event => setPatterns(event.target.value)} spellCheck={false} /><FieldDescription>可选，每行一条；多种牌号同时命中时提示冲突。</FieldDescription></Field><Field><FieldLabel htmlFor="material-codes">明确关联的材料编码</FieldLabel><Textarea id="material-codes" rows={2} value={codes} disabled={busy} onChange={event => setCodes(event.target.value)} spellCheck={false} /><FieldDescription>可选，每行一个编码，全平台生效，优先于术语匹配。</FieldDescription></Field></FieldGroup></TabsContent>
      <TabsContent value="test" className="configuration-body"><FieldGroup><Field><FieldLabel htmlFor="material-test">描述匹配测试</FieldLabel><Textarea id="material-test" rows={5} value={example} onChange={event => setExample(event.target.value)} placeholder="粘贴实际描述，测试当前未保存的规则" /><Button type="button" variant="outline" disabled={busy || !example || !draft.name} onClick={() => { void test() }}>测试匹配</Button></Field></FieldGroup>{match ? <Alert><AlertDescription>{match.status === 'matched' ? `命中：${match.name}（${match.group}）` : match.status === 'unclassified' ? `命中 ${match.name}，但尚未分类` : match.status === 'ambiguous' ? `存在冲突：${match.matches.join('、')}` : '未匹配到材质'}</AlertDescription></Alert> : null}</TabsContent>
    </Tabs><DialogFooter><Button type="button" variant="outline" disabled={busy} onClick={onClose}>取消</Button><Button type="submit" disabled={busy}>{busy ? <Spinner data-icon="inline-start" /> : null}保存材质</Button></DialogFooter></form>
  </DialogContent></Dialog>
}
