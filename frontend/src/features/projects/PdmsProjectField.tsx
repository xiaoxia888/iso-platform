import { useEffect, useState } from 'react'
import { Field, FieldLabel } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import { NativeSelect, NativeSelectOption } from '@/components/ui/native-select'
import { api } from '@/lib/api'
import type { InstalledPdmsProject } from '@/lib/types'

export function usePdmsProjects(installation: string | false = 'saved') {
  const [catalogue, setCatalogue] = useState<{ installation: string; items: InstalledPdmsProject[] } | null>(null)
  useEffect(() => {
    if (!installation) return
    const controller = new AbortController()
    const loaded = (items: InstalledPdmsProject[]) => {
      if (!controller.signal.aborted) setCatalogue({ installation, items })
    }
    const load = () => { void api.pdmsProjects(controller.signal, installation === 'saved' ? undefined : installation)
      .then(result => loaded(result.items)).catch(() => loaded([])) }
    const timer = window.setTimeout(load, installation === 'saved' ? 0 : 350)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [installation])
  if (!installation) return []
  return catalogue?.installation === installation ? catalogue.items : null
}

const MANUAL = ':manual:'

export function PdmsProjectField({ id, value, onChange, installation }: {
  id: string
  value: string
  onChange: (code: string) => void
  installation?: string | false
}) {
  const projects = usePdmsProjects(installation)
  const [manual, setManual] = useState(false)
  const code = value.toUpperCase()
  const selected = projects?.find(project => project.code === code)
  const custom = manual || Boolean(code && !selected)
  const input = (fieldId: string) => <Field>
    <FieldLabel htmlFor={fieldId}>PDMS 工程代码</FieldLabel>
    <Input id={fieldId} required placeholder="例如 SAM" value={value} onChange={event => onChange(event.target.value.toUpperCase())} />
  </Field>

  if (projects?.length === 0) return input(id)
  if (!projects) return <Field>
    <FieldLabel htmlFor={id}>PDMS 工程</FieldLabel>
    <NativeSelect id={id} disabled><NativeSelectOption>正在读取本机 PDMS 工程…</NativeSelectOption></NativeSelect>
  </Field>

  return <div className="grid min-w-0 gap-3">
    <Field>
      <FieldLabel htmlFor={id}>PDMS 工程</FieldLabel>
      <NativeSelect id={id} required value={custom ? MANUAL : code} title={selected?.code} onChange={event => {
        const next = event.target.value
        setManual(next === MANUAL)
        if (next !== MANUAL) onChange(next)
      }}>
        <NativeSelectOption value="" disabled>请选择本机 PDMS 工程</NativeSelectOption>
        {projects.map(project => <NativeSelectOption key={project.code} value={project.code}>{project.name}</NativeSelectOption>)}
        <NativeSelectOption value={MANUAL}>手动输入工程代码</NativeSelectOption>
      </NativeSelect>
    </Field>
    {custom ? input(`${id}-code`) : null}
  </div>
}
