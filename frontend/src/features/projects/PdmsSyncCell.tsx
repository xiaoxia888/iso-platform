import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/spinner'
import { api } from '@/lib/api'
import type { PdmsSync } from '@/lib/types'

export const syncLabels = {pending:'未同步',syncing:'同步中',synced:'已同步',partial:'部分出图',failed:'同步失败',incomplete:'需重新同步'} as const
const phases = {queued:'等待处理',exporting:'整线出图',branches:'逐支路出图',importing:'解析并保存管线',locating:'校核焊口位置','':''}

export function PdmsSyncCell({sync,projectId,pipeRef}:{sync?:PdmsSync;projectId:string;pipeRef:string}) {
  const status=sync?.status||'pending'
  const time=sync?.last_synced_at
  return <div className="pdms-sync-cell">
    <Badge variant={status==='synced'?'success':status==='failed'?'destructive':status==='incomplete'||status==='partial'?'warning':'secondary'}>
      {status==='syncing'?<Spinner data-icon="inline-start"/>:null}{syncLabels[status]}
    </Badge>
    {status==='syncing'?<small className="cell-description">{phases[sync?.phase||'']}</small>:null}
    {sync?.branch_count?<small className="cell-description">已出图 {sync.branches}/{sync.branch_count} 条支路 · {sync.pages} 页</small>:null}
    {(status==='failed'||status==='partial')&&sync?.error?<small className="pdms-sync-detail" data-error={status==='failed'}>{sync.error}{status==='failed'&&sync.available?'（可查看上次同步数据）':''}</small>:null}
    {status==='incomplete'?<small className="cell-description">已有数据缺少完整原生文件</small>:null}
    {time?<small className="cell-description">上次保存：{new Date(time).toLocaleString('zh-CN',{hour12:false})}{sync?.available&&!sync.branch_count?` · ${sync.pages} 页`:''}</small>:null}
    {sync?.log_available?<Button asChild variant="link" size="xs"><a href={api.pdmsLog(projectId,pipeRef)} download>下载引擎日志</a></Button>:null}
  </div>
}
