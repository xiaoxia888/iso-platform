import { useState } from 'react'
import { Input } from '@/components/ui/input'
import { NativeSelect, NativeSelectOption } from '@/components/ui/native-select'
import { FieldDescription } from '@/components/ui/field'
import { filterConnections, sortConnections } from '@/lib/pdms-connections'
import type { PdmsConnectionSummary } from '@/lib/types'

type Props = {
  id: string
  label: string
  value: string
  connections: readonly PdmsConnectionSummary[]
  defaultId?: string | null
  original?: { value: string; label: string }
  disabled?: boolean
  onChange: (id: string) => void
}

export function PdmsConnectionSelect({ id, label, value, connections, defaultId, original, disabled, onChange }: Props) {
  const [search, setSearch] = useState('')
  const filtered = filterConnections(sortConnections(connections, defaultId), search)
  const selection = connections.find(row => row.id === value)
  const options = selection && !filtered.some(row => row.id === selection.id) ? [selection, ...filtered] : filtered

  return <div className="grid min-w-0 gap-2">
    {connections.length > 10 ? <Input type="search" aria-label={`搜索${label}`} placeholder="搜索连接、工程、MDB 或用户"
      value={search} disabled={disabled} onChange={event => setSearch(event.target.value)}
      onKeyDown={event => { if (event.key === 'Enter' && !event.nativeEvent.isComposing) event.preventDefault() }} /> : null}
    <NativeSelect id={id} required value={value} disabled={disabled} className="w-full" onChange={event => {
      onChange(event.target.value)
      setSearch('')
    }}>
      <NativeSelectOption value="" disabled>请选择本机 PDMS 连接</NativeSelectOption>
      {options.map(row => <NativeSelectOption key={row.id} value={row.id}>
        {row.name}{row.id === defaultId ? '（默认）' : ''}
      </NativeSelectOption>)}
      {original ? <NativeSelectOption value={original.value}>{original.label}</NativeSelectOption> : null}
    </NativeSelect>
    {search.trim() && !filtered.length ? <FieldDescription>没有符合条件的连接</FieldDescription> : null}
  </div>
}
