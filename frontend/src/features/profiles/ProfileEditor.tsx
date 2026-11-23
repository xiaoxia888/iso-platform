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
import { RuleFields, defaultRules } from '@/features/rules/RuleFields'
import { StockRuleFields } from '@/features/rules/StockRuleFields'
import { PrefabricationFields,defaultPrefabrication } from '../projects/PrefabricationFields'
import { ComponentNumberingFields,defaultComponentNumbering } from '../projects/ComponentNumberingFields'
import { api } from '@/lib/api'
import type { DrawingTemplate, DrawingProfile, DrawingProfileDraft } from '@/lib/types'

type Props = { project?: DrawingProfile; templates: DrawingTemplate[]; onClose: () => void; onSaved: (project: DrawingProfile) => Promise<void> }

export function ProfileEditor({ project, templates, onClose, onSaved }: Props) {
  const [draft, setDraft] = useState<DrawingProfileDraft>(() => project ? { name: project.name, description: project.description, drawing_template: project.drawing_template, rules: structuredClone(project.rules), prefabrication:structuredClone(project.prefabrication || defaultPrefabrication), enabled: project.enabled, revision: project.revision } : { name: '', description: '', drawing_template: 'standard-a2', rules: structuredClone(defaultRules),prefabrication:structuredClone(defaultPrefabrication), enabled: true })
  const [tab, setTab] = useState('basic')
  const [busy, setBusy] = useState(false)
  const ruleProps = {
    value: draft.rules,
    disabled: busy,
    onChange: (rules: DrawingProfileDraft['rules']) => setDraft(current => ({ ...current, rules })),
  }
  const submit = async (event: React.FormEvent) => {
    event.preventDefault()
    if (!draft.name.trim()) { setTab('basic'); toast.error('请先填写配置名称。'); return }
    setBusy(true)
    try { const result = await api.saveProfile({...draft,component_numbering:draft.component_numbering||project?.component_numbering||defaultComponentNumbering}, project?.id); await onSaved(result); toast.success('出图配置已保存。'); onClose() } catch (error) { toast.error((error as Error).message) } finally { setBusy(false) }
  }
  return <Dialog open onOpenChange={open => { if (!open && !busy) onClose() }}><DialogContent className="configuration-dialog"><DialogHeader><DialogTitle>{project ? `出图配置 · ${project.name}` : '新建配置'}</DialogTitle><DialogDescription>绑定此配置的项目共用这些规则。</DialogDescription></DialogHeader>
    <form onSubmit={submit} className="configuration-form"><Tabs value={tab} onValueChange={setTab} className="configuration-tabs"><TabsList variant="line"><TabsTrigger value="basic">基本信息</TabsTrigger><TabsTrigger value="template">出图模板</TabsTrigger><TabsTrigger value="rules">焊口规则</TabsTrigger><TabsTrigger value="stock">管线分段</TabsTrigger><TabsTrigger value="components">元件编号</TabsTrigger><TabsTrigger value="prefabrication">预制管段划分</TabsTrigger></TabsList>
      <TabsContent value="basic" className="configuration-body"><FieldGroup><Field><FieldLabel htmlFor="project-name">配置名称</FieldLabel><Input id="project-name" required maxLength={100} value={draft.name} disabled={busy} onChange={event => setDraft(current => ({ ...current, name: event.target.value }))} /></Field><Field><FieldLabel htmlFor="project-description">配置说明</FieldLabel><Textarea id="project-description" rows={4} value={draft.description} disabled={busy} onChange={event => setDraft(current => ({ ...current, description: event.target.value }))} /></Field><Field orientation="horizontal"><FieldLabel htmlFor="project-enabled">配置启用</FieldLabel><Switch id="project-enabled" checked={draft.enabled} disabled={busy} onCheckedChange={enabled => setDraft(current => ({ ...current, enabled }))} /></Field><FieldDescription>材质术语和 CS／SS 分类在全局材质库维护，所有配置共用。</FieldDescription></FieldGroup></TabsContent>
      <TabsContent value="template" className="configuration-body"><FieldGroup><Field><FieldLabel>默认出图模板</FieldLabel><ToggleGroup type="single" variant="outline" value={draft.drawing_template} disabled={busy} onValueChange={value => { if (value) setDraft(current => ({ ...current, drawing_template: value })) }} className="template-choices" aria-label="出图模板">{templates.map(template => <ToggleGroupItem key={template.id} value={template.id}>{template.name}</ToggleGroupItem>)}</ToggleGroup><FieldDescription>{templates.find(template => template.id === draft.drawing_template)?.description}</FieldDescription></Field></FieldGroup><Alert><AlertDescription>IDF 出图使用此模板；更换后重新解析并生成图纸。配套文件使用已有 PLT／HIT 的版式。</AlertDescription></Alert><div className="template-preview" aria-hidden="true"><div className="template-preview-materials">材料栏</div><div className="template-preview-drawing">{draft.drawing_template === 'source' ? '沿用来源图幅与布局' : draft.drawing_template === 'standard-a2' ? 'A2 · 594 × 420 mm' : 'A3 · 420 × 297 mm'}<div>管线图与焊口标注</div></div></div></TabsContent>
      <TabsContent value="rules" className="configuration-body"><RuleFields {...ruleProps} /></TabsContent>
      <TabsContent value="stock" className="configuration-body"><FieldGroup className="rule-sections"><StockRuleFields {...ruleProps} /></FieldGroup></TabsContent>
      <TabsContent value="prefabrication" className="configuration-body"><PrefabricationFields value={draft.prefabrication || defaultPrefabrication} disabled={busy} onChange={prefabrication=>setDraft(current=>({...current,prefabrication}))}/></TabsContent>
      <TabsContent value="components" className="configuration-body"><ComponentNumberingFields value={draft.component_numbering||project?.component_numbering||defaultComponentNumbering} disabled={busy} onChange={component_numbering=>setDraft(current=>({...current,component_numbering}))}/></TabsContent>
    </Tabs><DialogFooter><Button type="button" variant="outline" disabled={busy} onClick={onClose}>取消</Button><Button type="submit" disabled={busy}>{busy ? <Spinner data-icon="inline-start" /> : null}保存配置</Button></DialogFooter></form>
  </DialogContent></Dialog>
}
