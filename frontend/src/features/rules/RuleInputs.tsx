import { useId } from 'react'
import { Field, FieldDescription, FieldLabel } from '@/components/ui/field'
import { InputGroup, InputGroupAddon, InputGroupInput, InputGroupText } from '@/components/ui/input-group'
import { NativeSelect, NativeSelectOption } from '@/components/ui/native-select'
import type { Rules } from '@/lib/types'

export type RuleFieldsProps = { value: Rules; disabled: boolean; onChange: (rules: Rules) => void }

type Option<T extends string> = { value: T; label: string; description?: string }

export function RuleSelect<T extends string>({ label, value, options, disabled, compact = false, inlineHint = true, onChange }: {
  label: string; value: T; options: readonly Option<T>[]; disabled: boolean; compact?: boolean; inlineHint?: boolean
  onChange: (value: T) => void
}) {
  const id = useId()
  const description = options.find(option => option.value === value)?.description
  const hint = inlineHint ? description : undefined
  return <Field>
    <FieldLabel htmlFor={id} className={compact ? 'sr-only' : undefined}>{label}</FieldLabel>
    <NativeSelect id={id} className="rule-select" size={compact ? 'sm' : 'default'} value={value} disabled={disabled}
      aria-describedby={hint ? `${id}-description` : undefined} aria-description={inlineHint ? undefined : description}
      title={inlineHint ? undefined : description}
      onChange={event => {
        const option = options.find(item => item.value === event.target.value)
        if (option) onChange(option.value)
      }}>
      {options.map(option => <NativeSelectOption key={option.value} value={option.value}>{option.label}</NativeSelectOption>)}
    </NativeSelect>
    {hint ? <FieldDescription id={`${id}-description`}>{hint}</FieldDescription> : null}
  </Field>
}

export function RuleMeasure({ label, value, unit, min = 0, max, step = 'any', disabled, optional = false, onChange }: {
  label: string; value: number | null; unit: string; min?: number; max?: number; step?: number | 'any'
  disabled: boolean; optional?: boolean; onChange: (value: number | null) => void
}) {
  const id = useId()
  return <Field>
    <FieldLabel htmlFor={id}>{label}</FieldLabel>
    <InputGroup>
      <InputGroupInput id={id} type="number" min={min} max={max} step={step} disabled={disabled} required={!optional}
        placeholder={optional ? '留空关闭' : undefined} value={value ?? ''}
        onChange={event => onChange(event.target.value === '' ? null : event.target.valueAsNumber)} />
      <InputGroupAddon align="inline-end"><InputGroupText>{unit}</InputGroupText></InputGroupAddon>
    </InputGroup>
  </Field>
}
