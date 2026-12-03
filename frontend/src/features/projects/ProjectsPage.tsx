import { useState } from 'react'
import { FolderPlus } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { NativeSelect, NativeSelectOptGroup, NativeSelectOption } from '@/components/ui/native-select'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { PageControls } from '@/components/common/PageControls'
import { TableMessage } from '@/components/common/TableMessage'
import { usePageQuery } from '@/hooks/use-page-query'
import { api } from '@/lib/api'
import type { DrawingProfile, DrawingZone, EngineSettings, TreePipeline, Project } from '@/lib/types'
import { ProjectEditor } from './ProjectEditor'
import { DrawingTreePanel } from '@/features/tree/DrawingTreePanel'
import { Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription } from '@/components/ui/dialog'
import { DeletePipelineDialog } from '@/features/tree/DeletePipelineDialog'
import { PdmsDialog } from './PdmsDialog'
import { DeleteProjectDialog } from './DeleteProjectDialog'

type Props = { projects: Project[]; profiles: DrawingProfile[]; settings: EngineSettings | null; selected: string; onSelect: (id: string) => void; onOpenPipeline:(projectId:string,row:TreePipeline)=>void; onSaved: (project: Project) => Promise<void> }

export function ProjectsPage({ projects, profiles, settings, selected, onSelect, onOpenPipeline, onSaved }: Props) {
  const [pdms,setPdms]=useState<Project|null>(null)
  const [structure,setStructure]=useState<Project|null>(null)
  const [zone,setZone]=useState<DrawingZone|null>(null)
  const [treeVersion,setTreeVersion]=useState(0)
  const [deletingPipeline,setDeletingPipeline]=useState<TreePipeline|null>(null)
  const [editing, setEditing] = useState<Project | 'new' | null>(null)
  const [deleting, setDeleting] = useState<Project | null>(null)
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('all')
  const [page, setPage] = useState(1)
  const [limit, setLimit] = useState(10)
  const [generation, setGeneration] = useState(0)
  const signature = projects.map(project => `${project.id}:${project.revision}`).join(',')
  const { data, loading } = usePageQuery(signal => api.projectPage(search, status, page, limit, signal), [search, status, page, limit, generation, signature])
  return <div className="management-page">
    <div className="page-heading"><h1>项目管理</h1><Button onClick={() => setEditing('new')}><FolderPlus data-icon="inline-start" />新建项目</Button></div>
    <section className="panel listing-panel" aria-label="项目列表"><div className="listing-toolbar"><Input aria-label="搜索项目" placeholder="搜索项目名称或说明" value={search} onChange={event => { setSearch(event.target.value); setPage(1) }} /><NativeSelect aria-label="项目状态" value={status} onChange={event => { setStatus(event.target.value); setPage(1) }}><NativeSelectOptGroup label="项目状态"><NativeSelectOption value="all">全部项目</NativeSelectOption><NativeSelectOption value="enabled">启用</NativeSelectOption><NativeSelectOption value="disabled">停用</NativeSelectOption></NativeSelectOptGroup></NativeSelect></div>
      <div className="paged-table" aria-busy={loading}><Table><TableHeader><TableRow><TableHead>项目名称</TableHead><TableHead>出图配置</TableHead><TableHead>目录结构</TableHead><TableHead>管线</TableHead><TableHead>状态</TableHead><TableHead>操作</TableHead></TableRow></TableHeader><TableBody>
        <TableMessage columns={6} loading={loading} empty={!data?.items.length} />
        {!loading ? data?.items.map(project => <TableRow key={project.id}><TableCell className="project-name-cell"><strong>{project.name}</strong>{project.description ? <small className="cell-description" title={project.description}>{project.description}</small> : null}{selected === project.id ? <Badge variant="outline">当前出图项目</Badge> : null}</TableCell><TableCell>{project.profile_name}</TableCell><TableCell>{project.site_count||0} SITE / {project.zone_count||0} ZONE</TableCell><TableCell>{project.job_count || 0} 条管线</TableCell><TableCell><Badge variant={project.enabled ? 'secondary' : 'outline'}>{project.deleted_at ? '已删除' : project.enabled ? '启用' : '停用'}</Badge></TableCell><TableCell><div className="row-actions"><Button size="sm" variant="link" onClick={() => setEditing(project)} aria-label={`配置项目 ${project.name}`}>编辑</Button><Button size="sm" variant="outline" disabled={!project.enabled} onClick={() => onSelect(project.id)}>用于出图</Button><Button variant="link" size="sm" onClick={()=>{setZone(null);setStructure(project)}}>维护目录</Button>{project.pdms_source?<Button variant="link" size="sm" disabled={!project.enabled} onClick={()=>setPdms(project)}>读取 PDMS</Button>:null}<Button size="sm" variant="link" onClick={() => setDeleting(project)} aria-label={`删除项目 ${project.name}`}>删除</Button></div></TableCell></TableRow>) : null}
      </TableBody></Table></div>
      <PageControls label="项目" total={data?.filtered || 0} page={data?.page || 1} limit={limit} loading={loading} onPage={setPage} onLimit={value => { setLimit(value); setPage(1) }} />
    </section>
    {editing ? <ProjectEditor key={editing === 'new' ? 'new' : editing.id} project={editing === 'new' ? undefined : editing} profiles={profiles} settings={settings} onClose={() => setEditing(null)} onSaved={async value => { await onSaved(value); setSearch(''); setPage(1); setGeneration(current => current+1) }} /> : null}
    {structure?<Dialog open onOpenChange={open=>{if(!open){setStructure(null);setGeneration(v=>v+1)}}}><DialogContent className="structure-dialog"><DialogHeader><DialogTitle>{structure.name} · 目录</DialogTitle><DialogDescription>维护 SITE、ZONE 和管线。ZONE 默认作为管线单元号。</DialogDescription></DialogHeader><DrawingTreePanel projectId={structure.id} disabled={!structure.enabled||Boolean(structure.deleted_at)} zone={zone} selected="" version={String(treeVersion)} onZone={setZone} onOpen={row=>{onOpenPipeline(structure.id,row);setStructure(null)}} onRefresh={()=>setTreeVersion(v=>v+1)} onDeletePipeline={setDeletingPipeline} onZoneDeleted={()=>setZone(null)}/></DialogContent></Dialog>:null}
    {pdms?<PdmsDialog project={pdms} onClose={()=>setPdms(null)} onDone={async()=>{await onSaved(pdms);setTreeVersion(v=>v+1);setGeneration(v=>v+1)}}/>:null}
    {deletingPipeline?<DeletePipelineDialog pipeline={deletingPipeline} onClose={()=>setDeletingPipeline(null)} onDeleted={async()=>{setTreeVersion(v=>v+1);setGeneration(v=>v+1)}}/>:null}
    {deleting ? <DeleteProjectDialog project={deleting} onClose={() => setDeleting(null)} onDeleted={async value => { await onSaved(value); setGeneration(current => current+1) }} /> : null}
  </div>
}
