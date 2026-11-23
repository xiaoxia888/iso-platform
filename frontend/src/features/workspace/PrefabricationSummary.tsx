import { Alert,AlertDescription } from '@/components/ui/alert'
import type { Job,Project } from '@/lib/types'

export function prefabricationNotice(job:Job,project?:Project){
  const result=job.prefabrication_result
  if(!result)return null
  const policy=project?.prefabrication
  const changed=policy && (policy.small_bore_mode!==result.settings.small_bore_mode || policy.small_bore_dn!==result.settings.small_bore_dn)
  return result.stale?'焊口连接关系已变化，建议重新划分 S/F 口。':changed?'项目预制划分设置已更新，重新划分后生效。':null
}

export function PrefabricationSummary({job,project}:{job:Job;project?:Project}) {
  const result=job.prefabrication_result
  if(!result)return null
  const notice=prefabricationNotice(job,project)
  return <div className="prefabrication-summary" aria-label="预制划分结果">
    <p>S 预制口 {result.shop} · F 安装口 {result.field}{result.manual?` · 保留人工分类 ${result.manual}`:''}</p>
    {notice?<Alert variant="info"><AlertDescription>{notice}</AlertDescription></Alert>:null}
  </div>
}
