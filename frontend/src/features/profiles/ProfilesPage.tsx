import { useState } from 'react'
import { Plus } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Input } from '@/components/ui/input'
import { NativeSelect,NativeSelectOption } from '@/components/ui/native-select'
import { Table,TableHead,TableHeader,TableBody,TableRow,TableCell } from '@/components/ui/table'
import { TableMessage } from '@/components/common/TableMessage'
import { PageControls } from '@/components/common/PageControls'
import { usePageQuery } from '@/hooks/use-page-query'
import { api } from '@/lib/api'
import { toast } from 'sonner'
import type { DrawingProfile,DrawingTemplate } from '@/lib/types'
import { ProfileEditor } from './ProfileEditor'
import { PdmsTemplateDialog } from './PdmsTemplateDialog'

export function ProfilesPage({selected,templates,onSaved}:{selected:string;templates:DrawingTemplate[];onSaved:(profile:DrawingProfile)=>Promise<void>}){
 const [editing,setEditing]=useState<DrawingProfile|'new'|null>(null),[search,setSearch]=useState(''),[status,setStatus]=useState('all'),[page,setPage]=useState(1),[epoch,setEpoch]=useState(0)
 const [limit,setLimit]=useState(10)
 const [templatesOpen,setTemplatesOpen]=useState(false)
 const {data,loading}=usePageQuery(signal=>api.profilePage(search,status,page,limit,signal),[search,status,page,limit,epoch])
 const changed=async(profile:DrawingProfile)=>{await onSaved(profile);setEpoch(v=>v+1)}
 const remove=async(profile:DrawingProfile)=>{try{await api.deleteProfile(profile);setEpoch(v=>v+1);toast.success('配置已删除。')}catch(error){toast.error((error as Error).message)}}
 const restore=async(profile:DrawingProfile)=>{try{await changed(await api.restoreProfile(profile))}catch(error){toast.error((error as Error).message)}}
 return <div className="management-page"><div className="page-heading"><h1>出图配置</h1><div className="action-row"><Button variant="outline" onClick={()=>setTemplatesOpen(true)}>模板管理</Button><Button onClick={()=>setEditing('new')}><Plus data-icon="inline-start"/>新建配置</Button></div></div><section className="panel listing-panel" aria-label="配置列表"><div className="listing-toolbar"><Input aria-label="搜索配置" value={search} placeholder="搜索配置名称" onChange={e=>{setSearch(e.target.value);setPage(1)}}/><NativeSelect aria-label="配置状态" value={status} onChange={e=>{setStatus(e.target.value);setPage(1)}}><NativeSelectOption value="all">未删除配置</NativeSelectOption><NativeSelectOption value="enabled">启用</NativeSelectOption><NativeSelectOption value="disabled">停用</NativeSelectOption><NativeSelectOption value="deleted">已删除</NativeSelectOption></NativeSelect></div><div className="paged-table"><Table><TableHeader><TableRow><TableHead>配置名称</TableHead><TableHead>出图模板</TableHead><TableHead>分段规则</TableHead><TableHead>绑定项目</TableHead><TableHead>状态</TableHead><TableHead>操作</TableHead></TableRow></TableHeader><TableBody><TableMessage columns={6} loading={loading} empty={!data?.items.length}/>{!loading?data?.items.map(profile=><TableRow key={profile.id}><TableCell><strong>{profile.name}</strong>{selected===profile.id?<Badge variant="outline">当前项目绑定</Badge>:null}</TableCell><TableCell>{templates.find(t=>t.id===profile.drawing_template)?.name}</TableCell><TableCell>CS {profile.rules.cs_length_m} m / SS {profile.rules.ss_length_m} m</TableCell><TableCell>{profile.project_count||0} 个项目</TableCell><TableCell>{profile.deleted_at?'已删除':profile.enabled?'启用':'停用'}</TableCell><TableCell><div className="row-actions">{profile.deleted_at?<Button onClick={()=>{void restore(profile)}}>恢复</Button>:<><Button variant="link" size="sm" aria-label={`编辑配置 ${profile.name}`} onClick={()=>setEditing(profile)}>编辑</Button><Button variant="link" size="sm" onClick={()=>{void remove(profile)}}>删除</Button></>}</div></TableCell></TableRow>):null}</TableBody></Table></div><PageControls label="配置" page={page} total={data?.filtered||0} limit={limit} onPage={setPage} onLimit={value=>{setLimit(value);setPage(1)}}/></section>{editing?<ProfileEditor project={editing==='new'?undefined:editing} onClose={()=>setEditing(null)} onSaved={changed} templates={templates}/>:null}{templatesOpen?<PdmsTemplateDialog onClose={()=>setTemplatesOpen(false)}/>:null}</div>
}
