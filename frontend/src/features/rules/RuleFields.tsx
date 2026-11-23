import { FieldGroup } from '@/components/ui/field'
import type { Rules } from '@/lib/types'
import type { RuleFieldsProps } from './RuleInputs'
import { WeldNumberRuleFields } from './WeldNumberRuleFields'

export const defaultRules: Rules = {
  cs_length_m: 12, ss_length_m: 6, stock_by_dn: null, min_remainder_m: .2, short_remainder_mode: 'merge',
  support_clearance_mm: 250, branch_clearance_mm: 150, joint_clearance_mm: 150,
  prefixes: { bw: '', sw: '', scw: '', olet: '', seton: '', so: 'C', boss: 'D', pad: 'C', tap: '' },
  shop_suffix: 'S', field_suffix: 'F', classification_position: 'after', type_position: 'before',
  weld_type_number_mode: 'configured', pipe_split_number_mode: 'sequence', numbering_order: 'default',
  end_weld_mode: 'platform', threaded_weld_mode: 'explicit',
  numbering_action: 'regenerate', number_width: 1, addition_suffix: '', material_groups: {},
}

export function RuleFields(props: RuleFieldsProps) {
  return <FieldGroup className="rule-sections">
    <WeldNumberRuleFields {...props} />
  </FieldGroup>
}
