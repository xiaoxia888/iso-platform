import type { CatalogueSync, Classification, Dimension, DrawingTemplate, EngineRuntime, EngineSettings, ImportPreview, Job, Location, Material, MaterialDraft, MaterialMatch, NativeMaterial, NativePage, PageData, PdmsConnectionDraft, PdmsConnectionUsage, Project, ProjectDraft, Rules } from './types'
import type { DrawingTask, DrawingTaskSummary,DrawingSite,DrawingZone,TreePipeline,ObjectKind,PlotTarget } from './types'
import type { AnnotationFilters,AnnotationPage,PdmsTemplate,PipelineSummary } from './types'
import type {TreeScope,ScopePage,TreeHealth,ScopeOperation,ImportProgress,MaterialError,MaterialTableView,MaterialTablePage,ReportTablePage} from './types'
import {uploadWithProgress} from './import-upload'
import type {ScopeDeletionPreview,ScopeTableKind,ScopeTablePreview} from './types'

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api${path}`, { credentials: 'same-origin', ...init })
  if (!response.ok) {
    if (response.status === 404 && path.startsWith('/pdms-templates')) throw new Error('当前服务尚未加载模板管理，请重启本地服务后再试。')
    if (response.status === 404 && (path.includes('/annotation-issues') || path.includes('/pipelines?'))) throw new Error('后端尚未加载标注异常查询功能，请关闭旧服务窗口后重新运行 start.cmd，再刷新页面。')
    if (response.status === 404 && path.endsWith('/classify')) throw new Error('后端尚未加载预制划分功能，请先关闭旧服务窗口，再重新运行 start.cmd，并使用启动窗口显示的地址。')
    const body = await response.json().catch(() => ({ detail: '请求未完成，请检查后端服务。' }))
    const detail = Array.isArray(body.detail) ? body.detail.map((item: { msg: string }) => item.msg).join('；') : body.detail
    throw new Error(detail || `请求失败 (${response.status})`)
  }
  return response.json() as Promise<T>
}
const json = (method: string, value: unknown): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value) })

async function requireCapability(key:'project_deletion'|'batch_import'|'tree_scope'|'import_progress'|'batch_delete'|'table_import'|'weld_numbering',value:string){
  const message='当前后端版本较旧，请关闭旧服务窗口、重新运行 start.cmd 后再操作。'
  const capabilities=await request<Record<string,string>>('/capabilities').catch(()=>{throw new Error(message)})
  if(capabilities[key]!==value)throw new Error(message)
}

export const api = {
  previewScopeDeletion:async(scope:TreeScope)=>{await requireCapability('batch_delete','v1');return request<ScopeDeletionPreview>('/workspace/pipelines/delete-preview',json('POST',{scope}))},
  deleteScope:(preview:ScopeDeletionPreview)=>request<{deleted:number;job_ids:string[]}>('/workspace/pipelines/delete',json('POST',{scope:preview.scope,versions:preview.versions})),
  previewScopeTable:async(scope:TreeScope,kind:ScopeTableKind,file:File)=>{
    await requireCapability('table_import','replace-v1')
    const body=new FormData();body.set('scope',JSON.stringify(scope));body.set('kind',kind);body.set('file',file)
    return request<ScopeTablePreview>('/workspace/tables/preview',{method:'POST',body})
  },
  importScopeTable:(id:string)=>request<{updated:number;job_ids:string[]}>('/workspace/tables/import',json('POST',{import_id:id})),
  scopePage:(scope:TreeScope,search='',state='',page=1,limit=20,signal?:AbortSignal)=>request<ScopePage>('/workspace/pipelines',{...json('POST',{scope,search,state,page,limit}),signal}),
  treeHealth:(projectId:string,since='',signal?:AbortSignal)=>request<TreeHealth>(`/workspace/health?${new URLSearchParams({project_id:projectId,since})}`,{signal}),
  scopeAction:async(scope:TreeScope,action:ScopeOperation['action'],object_type='',enabled=true)=>{
    if (action === 'weld-number') await requireCapability('weld_numbering','internal-first-v2')
    else await requireCapability('tree_scope','v1')
    return request<ScopeOperation>('/workspace/operations',json('POST',{scope,action,object_type,enabled}))
  },
  scopeOperation:(id:string,signal?:AbortSignal)=>request<ScopeOperation>(`/workspace/operations/${id}`,{signal}),
  stopScopeOperation:(id:string)=>request<ScopeOperation>(`/workspace/operations/${id}/stop`,{method:'POST',signal:AbortSignal.timeout(8000)}),
  currentScopeOperation:(projectId:string,signal?:AbortSignal)=>request<ScopeOperation|null>(`/workspace/operations/current?${new URLSearchParams({project_id:projectId})}`,{signal}),
  scopeOperationFile:(id:string,name:string)=>`/api/workspace/operations/${id}/files/${name}`,
  scopeMaterialErrors:(scope:TreeScope,search='',page=1,limit=10,signal?:AbortSignal)=>request<PageData<MaterialError>&{material_version:number}>('/workspace/material-errors',{...json('POST',{scope,search,page,limit}),signal}),
  scopeExport:async(scope:TreeScope,kind:string,operation_id?:string)=>{
    const response=await fetch('/api/workspace/export',{credentials:'same-origin',...json('POST',{scope,kind,operation_id})})
    if(!response.ok){const data=await response.json().catch(()=>({detail:'导出未完成。'}));throw new Error(data.detail||'导出未完成。')}
    const names: Record<string, string> = {
      welds: '焊口表.csv', materials: '材料表.csv', support: '支架表.csv', valve: '阀门表.csv', flange: '法兰表.csv',
      cuts: '切管表.csv',
      'material-errors': '材质错误清单.csv', drawings: '所选图纸.zip', 'fabrication-details': '预制管段图.zip',
    }
    const url=URL.createObjectURL(await response.blob()),anchor=document.createElement('a')
    anchor.href=url;anchor.download=names[kind] || '表格.csv';document.body.appendChild(anchor);anchor.click();anchor.remove();setTimeout(()=>URL.revokeObjectURL(url),30000)
    return Number(response.headers.get('X-Fabrication-Failed')) || 0
  },
  readPdms:async(id:string)=>{
    const data=await request<{items:import('./types').PdmsPipeline[];source_format?:string;inventory_scope?:string}>(`/projects/${id}/pdms/read`,{method:'POST'})
    if(data.source_format!=='idf')throw new Error('当前服务仍使用旧版 PDMS 同步，请关闭旧服务窗口并重新运行 start.cmd，再读取 PDMS。')
    if(data.items.some(row=>!row.sync))throw new Error('当前服务尚未加载同步状态功能，请关闭旧服务窗口并重新运行 start.cmd，再读取 PDMS。')
    if(data.inventory_scope!=='site-zone-pipe')throw new Error('当前服务尚未加载 PDMS 模型树，请关闭旧服务窗口并重新运行 start.cmd。')
    return data
  },
  pullPdms:(id:string,refs:string[])=>request<import('./types').PdmsPull>(`/projects/${id}/pdms/pull`,json('POST',{refs})),
  pdmsStatus:(id:string)=>request<{items:Record<string,import('./types').PdmsSync>}>(`/projects/${id}/pdms/status`),
  pdmsLog:(id:string,ref:string)=>`/api/projects/${id}/pdms/log?ref=${encodeURIComponent(ref)}`,
  workingIdf:(id:string)=>`/api/jobs/${id}/working-idf`,
  materialTable:(job:Job,view:MaterialTableView,search:string,page:number,limit:number,signal?:AbortSignal)=>
    request<MaterialTablePage>(`/jobs/${job.id}/material-table?${new URLSearchParams({view,search,page:String(page),limit:String(limit)})}`,{signal}),
  materialTableFile:(job:Job,view:MaterialTableView,search:string)=>
    `/api/jobs/${job.id}/material-table.csv?${new URLSearchParams({view,search})}`,
  cutTable:(job:Job,search:string,page:number,limit:number,signal?:AbortSignal)=>
    request<ReportTablePage>(`/jobs/${job.id}/cut-table?${new URLSearchParams({search,page:String(page),limit:String(limit)})}`,{signal}),
  cutTableFile:(job:Job,search:string)=>
    `/api/jobs/${job.id}/cut-table.csv?${new URLSearchParams({search})}`,
  pdmsProjects:(signal?:AbortSignal,install?:string)=>request<{items:import('./types').InstalledPdmsProject[]}>('/pdms-projects',{
    ...(install ? json('POST',{install}) : {}),signal,
  }),
  pdmsProjectTemplates: (project: string, signal?: AbortSignal) => request<{ items: { name: string }[] }>(`/pdms-templates/project?${new URLSearchParams({ project })}`, { signal }),
  pdmsTemplates: (signal?: AbortSignal) => request<{ items: PdmsTemplate[] }>('/pdms-templates', { signal }),
  uploadPdmsTemplate: (file: File) => {
    const form = new FormData()
    form.set('file', file)
    return request<PdmsTemplate & { replaced: boolean }>('/pdms-templates', { method: 'POST', body: form })
  },
  pdmsTemplateFile: (id: string) => `/api/pdms-templates/${id}/file`,
  deletePdmsTemplate: (id: string) => request<{ deleted: boolean }>(`/pdms-templates/${id}`, { method: 'DELETE' }),
  deletePipeline:(row:import('./types').TreePipeline)=>request<{deleted:boolean}>(`/jobs/${row.id}`,json('DELETE',{revision:row.revision})),
  profiles:()=>request<{items:import('./types').DrawingProfile[];templates:DrawingTemplate[]}>('/profiles'),
  profilePage:(search:string,status:string,page:number,limit:number,signal?:AbortSignal)=>request<PageData<import('./types').DrawingProfile>>(`/profiles?${new URLSearchParams({search,status,page:String(page),limit:String(limit)})}`,{signal}),
  saveProfile:(value:import('./types').DrawingProfileDraft,id?:string)=>request<import('./types').DrawingProfile>(`/profiles${id?'/'+id:''}`,json(id?'PUT':'POST',value)),
  deleteProfile:(profile:import('./types').DrawingProfile)=>request<import('./types').DrawingProfile>(`/profiles/${profile.id}`,json('DELETE',{revision:profile.revision})),
  restoreProfile:(profile:import('./types').DrawingProfile)=>request<import('./types').DrawingProfile>(`/profiles/${profile.id}/restore`,json('POST',{revision:profile.revision})),
  treeSites:(projectId:string,page=1,signal?:AbortSignal)=>request<PageData<DrawingSite>>(`/drawing-tree/sites?${new URLSearchParams({project_id:projectId,page:String(page),limit:'100'})}`,{signal}),
  treeZones:(siteId:string,page=1,signal?:AbortSignal)=>request<PageData<DrawingZone>>(`/drawing-tree/sites/${siteId}/zones?page=${page}&limit=100`,{signal}),
  treeZone:(zoneId:string,signal?:AbortSignal)=>request<DrawingZone>(`/drawing-tree/zones/${zoneId}`,{signal}),
  treePipelines:(zoneId:string,search='',page=1,signal?:AbortSignal,limit=20)=>request<PageData<TreePipeline>>(`/drawing-tree/zones/${zoneId}/pipelines?${new URLSearchParams({search,page:String(page),limit:String(limit)})}`,{signal}),
  treePipelinePage:(zoneId:string,selectedId:string,signal?:AbortSignal)=>request<PageData<TreePipeline>>(`/drawing-tree/zones/${zoneId}/pipelines?${new URLSearchParams({selected_id:selectedId,limit:'20'})}`,{signal}),
  createSite:(projectId:string,name:string)=>request<DrawingSite>('/drawing-tree/sites',json('POST',{project_id:projectId,name})),
  createZone:(siteId:string,name:string)=>request<DrawingZone>('/drawing-tree/zones',json('POST', {site_id:siteId,name})),
  deleteTreeNode:(kind:'site'|'zone',id:string)=>request<{deleted:boolean}>(`/drawing-tree/${kind}s/${id}`,{method:'DELETE'}),
  componentPositions:(job:Job,signal?:AbortSignal)=>request<{items:(Omit<PlotTarget,'weld_id'>&{object_id:string})[]}>(`/jobs/${job.id}/components/positions`,{signal}),
  componentPage:(job:Job,type:import('./types').ObjectKind,search:string,page:number,limit:number,signal?:AbortSignal)=>request<PageData<import('./types').ComponentObject>&{columns:string[]}>(`/jobs/${job.id}/components?${new URLSearchParams({object_type:type,search,page:String(page),limit:String(limit)})}`,{signal}),
  componentObject:(job:Job,id:string)=>request<import('./types').ComponentObject>(`/jobs/${job.id}/components/object/${id}`),
  renumberComponents:(job:Job,type:ObjectKind,enabled=true)=>request<Job>(`/jobs/${job.id}/components/numbering`,json('POST',{revision:job.revision,object_type:type,enabled})),
  taskComponentNumbering:(task:DrawingTaskSummary,type:ObjectKind,enabled:boolean,jobIds?:string[])=>request<DrawingTask>(`/tasks/${task.id}/components/numbering`,json('POST',{revision:task.revision,object_type:type,enabled,job_ids:jobIds})),
  editComponent:(job:Job,id:string,values:{number?:string;location?:Location|null})=>request<Job>(`/jobs/${job.id}/components/${id}`,json('PATCH',{revision:job.revision,...values})),
  componentCsv:(job:Job,type:import('./types').ObjectKind,task=false,search='')=>`/api/${task?'tasks/'+job.task_id:'jobs/'+job.id}/components/${type}.csv?${new URLSearchParams({search})}`,
  annotationPage:(taskId:string,filters:AnnotationFilters,page=1,limit=10,signal?:AbortSignal)=>request<AnnotationPage>(`/tasks/${taskId}/annotation-issues?${new URLSearchParams({...filters,page:String(page),limit:String(limit)})}`,{signal}),
  annotationCsv:(taskId:string,filters:AnnotationFilters)=>`/api/tasks/${taskId}/annotation-issues.csv?${new URLSearchParams(filters)}`,
  pipelines:(taskId:string,search='',issuesOnly=false,page=1,limit=10,signal?:AbortSignal)=>request<PageData<PipelineSummary>>(`/tasks/${taskId}/pipelines?${new URLSearchParams({search,issues_only:String(issuesOnly),page:String(page),limit:String(limit)})}`,{signal}),
  taskPage: (search = '', projectId = '', status = 'active', page = 1, limit = 50, signal?: AbortSignal) => request<PageData<DrawingTaskSummary>>(`/tasks?${new URLSearchParams({ search, project_id: projectId, status, page: String(page), limit: String(limit) })}`, { signal }),
  task: (id: string, signal?: AbortSignal) => request<DrawingTask>(`/tasks/${id}`, { signal }),
  taskExample: (projectId?: string,zoneId?:string) => request<DrawingTask>(`/tasks/example?${new URLSearchParams({...(projectId?{project_id:projectId}:{}),...(zoneId?{zone_id:zoneId}:{})})}`, { method: 'POST' }),
  createTask: (mode: string, files: File[], projectId: string, title: string,zoneId?:string) => {
    const body = new FormData(); body.set('mode', mode); body.set('project_id', projectId); body.set('title', title)
    if(zoneId)body.set('zone_id',zoneId)
    files.forEach(file => body.append('files', file, file.webkitRelativePath || file.name))
    return request<DrawingTask>('/tasks', { method: 'POST', body })
  },
  importTask:async(mode:string,files:File[],projectId:string,title:string,zoneId:string,ignored=0,onProgress?:(value:ImportProgress)=>void)=>{
    await requireCapability('import_progress','v1')
    const progress=await request<{id:string}>('/task-imports/progress',json('POST',{project_id:projectId}))
    const body=new FormData()
    Object.entries({mode,project_id:projectId,title,zone_id:zoneId,allow_partial:'true',ignored_count:String(ignored)}).forEach(([key,value])=>body.set(key,value))
    files.forEach(file=>body.append('files',file,file.webkitRelativePath||file.name))
    body.set('progress_id',progress.id)
    return uploadWithProgress(body,progress.id,onProgress)
  },
  importReport:(id:string)=>request<import('./types').ImportReport>(`/task-imports/${id}`),
  importFailures:(id:string)=>`/api/task-imports/${id}/failures.csv`,
  sourceFiles:(id:string,signal?:AbortSignal)=>request<{pipeline:string;items:import('./types').SourceFile[]}>(`/jobs/${id}/source-files`,{signal}),
  sourceFile:(id:string,name:string)=>`/api/jobs/${id}/source-files/${encodeURIComponent(name)}`,
  sourceBundle:(id:string)=>`/api/jobs/${id}/source-bundle`,
  taskAction: (task: DrawingTaskSummary, action: 'parse' | 'draw' | 'classify', jobIds?: string[]) => request<DrawingTask>(`/tasks/${task.id}/${action}`, json('POST', { revision: task.revision, job_ids: jobIds })),
  deleteTask: (task: DrawingTaskSummary) => request<DrawingTaskSummary>(`/tasks/${task.id}`, json('DELETE', { revision: task.revision })),
  restoreTask: (task: DrawingTaskSummary) => request<DrawingTaskSummary>(`/tasks/${task.id}/restore`, json('POST', { revision: task.revision })),
  taskFile: (task: DrawingTaskSummary, name: string) => `/api/tasks/${task.id}/files/${encodeURIComponent(name)}?revision=${task.revision}&updated=${encodeURIComponent(task.updated_at)}`,
  list: () => request<Job[]>('/jobs'),
  get: (id: string, signal?: AbortSignal) => request<Job>(`/jobs/${id}`, { signal }),
  settings: () => request<EngineSettings>('/settings'),
  saveConnection: (value: EngineRuntime & PdmsConnectionDraft) => request<EngineSettings>('/settings/connections', json('PUT', value)),
  testConnection: (value: EngineRuntime & PdmsConnectionDraft) => request<EngineSettings>('/settings/connections/test', json('POST', value)),
  setDefaultConnection: (id: string) => request<EngineSettings>(`/settings/connections/${id}/default`, { method: 'PUT' }),
  connectionUsage: (id: string, signal?: AbortSignal) => request<PdmsConnectionUsage>(`/settings/connections/${id}/usage`, { signal }),
  deleteConnection: (id: string, expected_default_id: string | null, replacement_id: string | null) =>
    request<EngineSettings>(`/settings/connections/${id}`, json('DELETE', { expected_default_id, replacement_id })),
  example: (projectId?: string) => request<Job>(`/jobs/example${projectId ? '?project_id='+encodeURIComponent(projectId) : ''}`, { method: 'POST' }),
  upload: (mode: string, files: File[], projectId?: string) => {
    const body = new FormData()
    body.set('mode', mode)
    if (projectId) body.set('project_id', projectId)
    files.forEach(file => body.append('files', file))
    return request<Job>('/jobs', { method: 'POST', body })
  },
  rules: (job: Job, rules: Rules) => request<Job>(`/jobs/${job.id}/rules`, json('PUT', { revision: job.revision, rules })),
  pairedFiles: (job: Job, files: File[]) => {
    const body=new FormData();body.set('revision',String(job.revision))
    files.forEach(file=>body.append('files',file,file.name))
    return request<Job>(`/jobs/${job.id}/paired-inputs`,{method:'POST',body})
  },
  template: (job: Job, templateId: string) => request<Job>(`/jobs/${job.id}/template`, json('PUT', { revision: job.revision, template_id: templateId })),
  projects: () => request<{ items: Project[]; templates: DrawingTemplate[] }>('/projects'),
  projectPage: (search: string, status: string, page: number, limit: number, signal?: AbortSignal) => request<PageData<Project>>(`/projects?${new URLSearchParams({ search, status, page: String(page), limit: String(limit) })}`, { signal }),
  saveProject: (value: ProjectDraft, id?: string) => request<Project>(`/projects${id ? '/'+id : ''}`, json(id ? 'PUT' : 'POST', value)),
  deleteProject: async(project: Project) => {
    await requireCapability('project_deletion','permanent')
    return request<{id:string;deleted:boolean}>(`/projects/${project.id}`, json('DELETE', { revision: project.revision }))
  },
  applyProject: (job: Job, projectId: string) => request<Job>(`/jobs/${job.id}/project`, json('PUT', { revision: job.revision, project_id: projectId })),
  checkMaterials: (job: Job) => request<Job>(`/jobs/${job.id}/material-check`, json('POST', { revision: job.revision })),
  materials: () => request<{ items: Material[]; version: number }>('/materials'),
  materialPage: (search: string, page: number, limit: number, signal?: AbortSignal) => request<PageData<Material> & { version: number }>(`/materials?${new URLSearchParams({ search, page: String(page), limit: String(limit) })}`, { signal }),
  saveMaterial: (value: MaterialDraft, id?: string) => request<Material>(`/materials${id ? '/'+id : ''}`, json(id ? 'PUT' : 'POST', value)),
  testMaterial: (description: string, draft?: MaterialDraft, draftId?: string) => request<MaterialMatch>('/materials/test', json('POST', { description, draft, draft_id: draftId })),
  nativeMaterials: (search: string, scope: string, state: string, page: number, limit: number, signal?: AbortSignal) => request<NativePage>(`/materials/native?${new URLSearchParams({ search, scope, state, page: String(page), limit: String(limit) })}`, { signal }),
  nativeDetail: (id: string) => request<NativeMaterial>(`/materials/native/${id}`),
  createNativeMaterial: (id: string, value: MaterialDraft) => request<Material>(`/materials/native/${id}/material`, json('POST', value)),
  bindNative: (ids: string[], materialId: string | null, ignored = false) => request<{ updated: number; version: number }>('/materials/native/bind', json('PUT', { ids, material_id: materialId, ignored })),
  catalogueStatus: () => request<CatalogueSync>('/materials/sync'),
  syncCatalogue: () => request<CatalogueSync>('/materials/sync', { method: 'POST' }),
  importMaterialLibrary: (file: File) => { const body = new FormData(); body.set('file', file); return request<{ version: number }>('/materials/import', { method: 'POST', body }) },
  dimensions: () => request<Dimension[]>('/materials/dimensions'),
  dimensionPage: (search: string, page: number, limit: number, signal?: AbortSignal) => request<PageData<Dimension>>(`/materials/dimensions?${new URLSearchParams({ search, page: String(page), limit: String(limit) })}`, { signal }),
  saveDimension: (value: Dimension) => request<Dimension>(`/materials/dimensions/${value.dn}`, json('PUT', { nps: value.nps, od_mm: value.od_mm, revision: value.revision })),
  previewWelds: (projectId: string, file: File, jobId?: string) => {
    const body = new FormData(); body.set('file', file); if (jobId) body.set('job_id', jobId)
    return request<ImportPreview>(`/projects/${projectId}/weld-table/preview`, { method: 'POST', body })
  },
  importWelds: (projectId: string, preview: ImportPreview, jobId?: string) => request<Job | { count: number }>(`/projects/${projectId}/weld-table/import`, json('POST', { import_id: preview.id, job_id: jobId, revision: preview.job_revision })),
  resetWelds: (job: Job) => request<Job>(`/jobs/${job.id}/weld-table/reset`, json('POST', { revision: job.revision })),
  recheckInterfaces: (job: Job) => request<Job>(`/jobs/${job.id}/recheck-interfaces`, json('POST', { revision: job.revision })),
  weld: (job: Job, weldId: string, value: { number?: string; classification?: Classification; location?: Location | null; numbering_start?: boolean }) =>
    request<Job>(`/jobs/${job.id}/welds/${weldId}`, json('PATCH', { revision: job.revision, ...value })),
  submit: (job: Job, action: 'restore' | 'render' | 'parse' | 'draw' | 'classify') => request<Job>(`/jobs/${job.id}/${action}`, json('POST', { revision: job.revision })),
  file: (job: Job, filename: string) => `/api/jobs/${job.id}/files/${encodeURIComponent(filename)}?revision=${job.revision}&updated=${encodeURIComponent(job.updated_at)}`,
  drawingPreview: (job: Job, page: number, annotated: boolean, detail: boolean) =>
    `/api/jobs/${job.id}/preview/${page}/image?${new URLSearchParams({annotated:String(annotated),detail:String(detail),revision:String(job.revision),updated:job.updated_at})}`,
}
