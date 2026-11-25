import { useEffect, useState } from 'react'
import { Info, Save } from 'lucide-react'
import { toast } from 'sonner'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from '@/components/ui/card'
import { Field, FieldDescription, FieldGroup, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/spinner'
import { api } from '@/lib/api'
import type { EngineSettings as Settings } from '@/lib/types'
import { PdmsProjectField } from '@/features/projects/PdmsProjectField'

export function EngineSettings({ settings, onSaved }: { settings: Settings | null; onSaved: (settings: Settings) => void }) {
  const [value, setValue] = useState({ install: '', project: 'SAM', user: 'SYSTEM', mdb: '/SAMPLE', options: '', timeout_seconds: 180, password: '' })
  const [saving, setSaving] = useState(false)
  useEffect(() => { if (settings) { const { install, project, user, mdb, options, timeout_seconds } = settings; setValue({ install, project, user, mdb, options, timeout_seconds, password: '' }) } }, [settings])
  const save = async (event: React.FormEvent) => {
    event.preventDefault(); setSaving(true)
    try { const next = await api.saveSettings(value); onSaved(next); setValue(current => ({ ...current, password: '' })); toast.success('引擎配置已保存。') }
    catch (error) { toast.error((error as Error).message) }
    finally { setSaving(false) }
  }
  return <div className="settings-page"><div className="page-heading"><h1>引擎设置</h1></div>
    <form onSubmit={save}><Card><CardHeader><CardTitle>PDMS ISODRAFT</CardTitle><CardDescription>IDF 出图自动调用本机 PDMS；配套文件模式可独立运行。</CardDescription></CardHeader><CardContent>
      <FieldGroup>
        <Field><FieldLabel htmlFor="engine-install">PDMS 安装目录</FieldLabel><Input id="engine-install" placeholder="E:/AVEVA/Plant/PDMS12.1.SP4" required value={value.install} onChange={event => setValue({ ...value, install: event.target.value })} /><FieldDescription>请选择包含 pdms.bat 的英文目录。</FieldDescription></Field>
        <div className="settings-two-columns"><PdmsProjectField id="engine-project" value={value.project} installation={value.install && value.install===settings?.install ? value.install : false} onChange={project => setValue(current => ({ ...current, project }))} /><Field><FieldLabel htmlFor="engine-mdb">MDB</FieldLabel><Input id="engine-mdb" required value={value.mdb} onChange={event => setValue({ ...value, mdb: event.target.value })} /></Field></div>
        <div className="settings-two-columns"><Field><FieldLabel htmlFor="engine-user">用户</FieldLabel><Input id="engine-user" required value={value.user} onChange={event => setValue({ ...value, user: event.target.value })} /></Field><Field><FieldLabel htmlFor="engine-password">密码</FieldLabel><Input id="engine-password" type="password" autoComplete="off" placeholder={settings?.password_configured ? '已保存，留空保留' : '输入 PDMS 密码'} value={value.password} onChange={event => setValue({ ...value, password: event.target.value })} /></Field></div>
        <Field><FieldLabel htmlFor="engine-options">ISODRAFT 配置文件</FieldLabel><Input id="engine-options" placeholder="留空使用 PDMS 自带 basic.met" value={value.options} onChange={event => setValue({ ...value, options: event.target.value })} /></Field>
        <Field><FieldLabel htmlFor="engine-timeout">引擎超时（秒）</FieldLabel><Input id="engine-timeout" type="number" min={10} max={1800} required value={value.timeout_seconds} onChange={event => setValue({ ...value, timeout_seconds: Number(event.target.value) })} /></Field>
        <Alert variant="info"><Info /><AlertDescription>{settings?.message || '保存后检查路径和配置文件，登录与许可证在出图调用引擎时验证。'}</AlertDescription></Alert>
      </FieldGroup>
    </CardContent><CardFooter><Button type="submit" disabled={saving}>{saving ? <Spinner data-icon="inline-start" /> : <Save data-icon="inline-start" />}保存引擎配置</Button></CardFooter></Card></form>
  </div>
}
