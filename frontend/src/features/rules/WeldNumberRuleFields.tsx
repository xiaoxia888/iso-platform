import { useId, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Field, FieldGroup, FieldLabel, FieldLegend, FieldSet } from '@/components/ui/field'
import { Input } from '@/components/ui/input'
import type { Rules } from '@/lib/types'
import { RuleSelect, type RuleFieldsProps } from './RuleInputs'

const typeMarks = [
  { value: 'bw', label: '对接口' }, { value: 'sw', label: '承插口' },
  { value: 'scw', label: '螺纹口' }, { value: 'olet', label: '支管口' },
  { value: 'seton', label: '开口焊' }, { value: 'so', label: '平焊法兰焊口' },
  { value: 'boss', label: '接管座' }, { value: 'pad', label: '补强圈' },
] as const
const positions = [
  { value: 'before', label: '编号前' }, { value: 'after', label: '编号后' }, { value: 'hidden', label: '隐藏' },
] as const
const orderOptions = [
  { value: 'default', label: '默认' }, { value: 'main-first', label: '主管优先' },
  { value: 'branch-first', label: '支管优先' }, { value: 'flow', label: '按 IDF 端口方向' },
] as const
const typeOptions = [
  { value: 'configured', label: '按类型标记', description: '显示标记相同的焊口共用流水号，空标记也共用一组。' },
  { value: 'all', label: '按焊接类型', description: '每种焊接类型各自从 1 编号。标记相同时图上可能同号。' },
  { value: 'none', label: '共用流水号', description: '各焊接类型沿用同一个流水号序列。' },
] as const
const splitOptions = [
  { value: 'pipe-end', label: '按管段两端编号', description: '例如 1/C2-1，端部无编号时使用流水号。' },
  { value: 'sequence', label: '沿用流水号' },
] as const
const endOptions = [
  { value: 'platform', label: '配对确认' },
  { value: 'idf-auto', label: '双向引用确认', description: '端口须相互引用且相距小于 0.5 mm。重合端口的端型差异保留为接口说明。' },
  { value: 'deal-end', label: '按管件端口补焊', description: '允许为引用相邻管线的空闲管件端口补焊。' },
] as const
const threadedOptions = [
  { value: 'explicit', label: '仅明确焊口', description: '按 IDF 的焊口记录识别，保留手工编号和已导入的焊口。' },
  { value: 'ports', label: '含端口推断', description: '同时计入根据螺纹端口推断的接口。' },
] as const
const numberingActions = [
  { value: 'regenerate', label: '按规则重编', description: '手工和导入编号按原值保留。' },
  { value: 'supplement', label: '只补未编号焊口' },
] as const

function MarkPanels({ value, disabled, onChange }: RuleFieldsProps) {
  const id = useId()
  return <div className="rule-mark-panels">
    <section className="rule-mark-panel" role="group" aria-labelledby={`${id}-type-title`}>
      <div className="rule-mark-header">
        <h3 id={`${id}-type-title`}>焊接类型标记</h3>
        <RuleSelect label="焊接类型标记位置" options={positions} value={value.type_position} disabled={disabled} compact
          onChange={position => onChange({ ...value, type_position: position })} />
      </div>
      <FieldGroup className="rule-type-mark-grid">
        {typeMarks.map(({ value: key, label }) => <Field key={key}>
          <FieldLabel htmlFor={`${id}-${key}`}>{label}</FieldLabel>
          <Input id={`${id}-${key}`} aria-label={`${label}标记`} placeholder="留空" maxLength={16}
            disabled={disabled || value.type_position === 'hidden'}
            value={value.prefixes[key] ?? ''} onChange={event => onChange({ ...value, prefixes: { ...value.prefixes, [key]: event.target.value } })} />
        </Field>)}
      </FieldGroup>
    </section>
    <section className="rule-mark-panel" role="group" aria-labelledby={`${id}-classification-title`}>
      <div className="rule-mark-header">
        <h3 id={`${id}-classification-title`}>预制／安装标记</h3>
        <RuleSelect label="预制／安装标记位置" options={positions} value={value.classification_position} disabled={disabled} compact
          onChange={position => onChange({ ...value, classification_position: position })} />
      </div>
      <FieldGroup className="rule-classification-mark-grid">
        <Field>
          <FieldLabel htmlFor={`${id}-shop-mark`}>预制口标记</FieldLabel>
          <Input id={`${id}-shop-mark`} maxLength={16} disabled={disabled || value.classification_position === 'hidden'} value={value.shop_suffix}
            onChange={event => onChange({ ...value, shop_suffix: event.target.value })} />
        </Field>
        <Field>
          <FieldLabel htmlFor={`${id}-field-mark`}>安装口标记</FieldLabel>
          <Input id={`${id}-field-mark`} maxLength={16} disabled={disabled || value.classification_position === 'hidden'} value={value.field_suffix}
            onChange={event => onChange({ ...value, field_suffix: event.target.value })} />
        </Field>
      </FieldGroup>
    </section>
  </div>
}

function applyMark(number: string, mark: string, position: Rules['type_position']) {
  if (position === 'hidden') return number
  return position === 'before' ? mark + number : number + mark
}

function NumberExamples({ rules }: { rules: Rules }) {
  const [kind, setKind] = useState<(typeof typeMarks)[number]['value']>('sw')
  const serial = '1'.padStart(Math.min(rules.number_width, 8), '0')
  const number = applyMark(serial, rules.prefixes[kind], rules.type_position)
  return <div className="rule-number-preview">
    <span className="text-muted-foreground">编号示例</span>
    <RuleSelect label="示例焊接类型" options={typeMarks} value={kind} disabled={false} compact onChange={setKind} />
    <div className="rule-number-examples" aria-live="polite">
      <span>预制 <Badge variant="outline" aria-label="预制口编号示例">{applyMark(number, rules.shop_suffix, rules.classification_position)}</Badge></span>
      <span>安装 <Badge variant="outline" aria-label="安装口编号示例">{applyMark(number, rules.field_suffix, rules.classification_position)}</Badge></span>
    </div>
  </div>
}

export function WeldNumberRuleFields({ value, disabled, onChange }: RuleFieldsProps) {
  const id = useId()
  return <>
    <FieldGroup className="rule-weld-workflow">
      <FieldSet>
        <FieldLegend>焊口识别</FieldLegend>
        <FieldGroup className="rule-grid rule-grid-recognition">
          <RuleSelect label="跨线补焊策略" options={endOptions} value={value.end_weld_mode} disabled={disabled} inlineHint={false}
            onChange={mode => onChange({ ...value, end_weld_mode: mode })} />
          <RuleSelect label="螺纹口计入焊口表" options={threadedOptions} value={value.threaded_weld_mode ?? 'ports'} disabled={disabled} inlineHint={false}
            onChange={mode => onChange({ ...value, threaded_weld_mode: mode })} />
        </FieldGroup>
      </FieldSet>
      <FieldSet>
        <FieldLegend>焊口编号</FieldLegend>
        <FieldGroup className="rule-grid rule-grid-numbering">
          <RuleSelect label="编号顺序" options={orderOptions} value={value.numbering_order} disabled={disabled}
            onChange={order => onChange({ ...value, numbering_order: order })} />
          <RuleSelect label="流水号分组" options={typeOptions} value={value.weld_type_number_mode} disabled={disabled} inlineHint={false}
            onChange={mode => onChange({ ...value, weld_type_number_mode: mode })} />
          <Field>
            <FieldLabel htmlFor={`${id}-number-width`}>流水号最少位数</FieldLabel>
            <Input id={`${id}-number-width`} type="number" min={1} max={8} required disabled={disabled} value={value.number_width}
              onChange={event => onChange({ ...value, number_width: Number(event.target.value) })} />
          </Field>
        </FieldGroup>
        <details className="rule-advanced rule-options">
          <summary>分段口与补号</summary>
          <FieldGroup className="rule-grid rule-grid-numbering">
            <RuleSelect label="分段焊口编号" options={splitOptions} value={value.pipe_split_number_mode} disabled={disabled} inlineHint={false}
              onChange={mode => onChange({ ...value, pipe_split_number_mode: mode })} />
            <RuleSelect label="编号方式" options={numberingActions} value={value.numbering_action} disabled={disabled} inlineHint={false}
              onChange={action => onChange({ ...value, numbering_action: action })} />
            {value.numbering_action === 'supplement' && value.weld_type_number_mode !== 'none' ? <Field>
              <FieldLabel htmlFor={`${id}-addition-mark`}>增口标记</FieldLabel>
              <Input id={`${id}-addition-mark`} placeholder="留空顺延" maxLength={16} disabled={disabled} value={value.addition_suffix}
                onChange={event => onChange({ ...value, addition_suffix: event.target.value })} />
            </Field> : null}
          </FieldGroup>
        </details>
      </FieldSet>
    </FieldGroup>
    <FieldSet>
      <FieldLegend>编号标记</FieldLegend>
      <MarkPanels value={value} disabled={disabled} onChange={onChange} />
      <NumberExamples rules={value} />
    </FieldSet>
  </>
}
