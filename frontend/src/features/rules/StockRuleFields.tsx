import { FieldDescription, FieldGroup, FieldLegend, FieldSet } from '@/components/ui/field'
import { RuleMeasure, RuleSelect, type RuleFieldsProps } from './RuleInputs'

const stockBasis = [{ value: 'material', label: '按材质 CS／SS' }, { value: 'dn', label: '按公称直径 DN' }] as const
const remainderOptions = [
  { value: 'merge', label: '并入前一段' },
  { value: 'cut', label: '继续按定尺切分' },
] as const

export function StockRuleFields({ value, disabled, onChange }: RuleFieldsProps) {
  const diameter = value.stock_by_dn
  return <FieldSet>
    <FieldLegend>管线分段</FieldLegend>
    <FieldGroup className={`rule-grid ${diameter ? 'rule-grid-diameter' : ''}`}>
      <RuleSelect label="分段定尺依据" options={stockBasis} value={diameter ? 'dn' : 'material'} disabled={disabled}
        onChange={basis => onChange({ ...value, stock_by_dn: basis === 'dn'
          ? { threshold_dn: 50, small_length_m: 6, large_length_m: 12 } : null })} />
      {diameter ? <>
        <RuleMeasure label="公称直径分界" unit="DN" min={1} max={10000} step={1} disabled={disabled}
          value={diameter.threshold_dn} onChange={threshold => onChange({ ...value, stock_by_dn: { ...diameter, threshold_dn: threshold ?? 0 } })} />
        <RuleMeasure label="小径定尺（含分界）" unit="m" min={.01} max={1000} disabled={disabled}
          value={diameter.small_length_m} onChange={length => onChange({ ...value, stock_by_dn: { ...diameter, small_length_m: length ?? 0 } })} />
        <RuleMeasure label="大径定尺" unit="m" min={.01} max={1000} disabled={disabled}
          value={diameter.large_length_m} onChange={length => onChange({ ...value, stock_by_dn: { ...diameter, large_length_m: length ?? 0 } })} />
      </> : <>
        <RuleMeasure label="CS 分段长度" unit="m" min={.01} max={1000} disabled={disabled}
          value={value.cs_length_m} onChange={length => onChange({ ...value, cs_length_m: length ?? 0 })} />
        <RuleMeasure label="SS 分段长度" unit="m" min={.01} max={1000} disabled={disabled}
          value={value.ss_length_m} onChange={length => onChange({ ...value, ss_length_m: length ?? 0 })} />
      </>}
      <RuleMeasure label="最短余量" unit="m" disabled={disabled || value.short_remainder_mode === 'cut'}
        value={value.min_remainder_m} onChange={length => onChange({ ...value, min_remainder_m: length ?? 0 })} />
    </FieldGroup>
    <details className="rule-options">
      <summary>余量处理与避让</summary>
      <FieldGroup className="rule-grid">
        <RuleSelect label="短余量处理" options={remainderOptions} value={value.short_remainder_mode} disabled={disabled}
          onChange={mode => onChange({ ...value, short_remainder_mode: mode })} />
        <RuleMeasure label="支架避让距离" unit="mm" value={value.support_clearance_mm} disabled={disabled}
          onChange={distance => onChange({ ...value, support_clearance_mm: distance ?? 0 })} />
        <RuleMeasure label="开口基础避让距离" unit="mm" value={value.branch_clearance_mm} max={10000} disabled={disabled} optional
          onChange={distance => onChange({ ...value, branch_clearance_mm: distance })} />
        <RuleMeasure label="管端和焊口避让距离" unit="mm" value={value.joint_clearance_mm} max={10000} disabled={disabled}
          onChange={distance => onChange({ ...value, joint_clearance_mm: distance ?? 0 })} />
      </FieldGroup>
      <FieldDescription>开口避让距离 = 基础值 + 支管公称直径</FieldDescription>
    </details>
  </FieldSet>
}
