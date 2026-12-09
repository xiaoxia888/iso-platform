export type WeldKind = 'bw' | 'sw' | 'scw' | 'olet' | 'seton' | 'so' | 'boss' | 'pad' | 'tap'
export type Classification = 'unknown' | 'shop' | 'field'
export type Location = { page: number; x_mm: number; y_mm: number; method?: string }
export type ObjectKind = 'valve'|'flange'|'support'
export type ObjectNumbering = {prefix:string;start:number}
export type ComponentNumbering = Record<ObjectKind,ObjectNumbering>
export type DrawingSite={id:string;name:string;project_id:string;created_at:string}
export type DrawingZone=DrawingSite & {site_id:string}
export type TreePipeline={id:string;task_id:string;name:string;status:string;source_path:string;revision:number}
export type ComponentObject = {object_id:string;object_type:ObjectKind;number:string;number_source:string;sequence:number;kind:string;
  enabled:boolean;xyz_mm:number[]|null;location:Location|null;location_status:string;location_candidates:Location[];review_notes:string[];
  target_reference:string;pair_kind?:string;members:{component_id:string;reference:string;description?:string}[];
  cells:Record<string,string|number>;annotation?:AnnotationObject}
export type PlotTarget = {weld_id:string;number:string;location:Location|null;location_candidates:Location[];object_type?:ObjectKind;classification?:Classification;xyz_mm?:number[]|null}
export type EndPortEvidence = {reference:string;skey:string;idf_line:number;p_point:number;end_type:string;xyz_mm:number[]}
export type EndInterfaceNotice = {other_pipeline:string;reason:string;xyz_mm:number[];local_port?:EndPortEvidence;other_port?:EndPortEvidence;distance_mm?:number;resolution?:'retained-local'}
export const objectLabels:Record<ObjectKind,string>={valve:'阀门',flange:'法兰',support:'支架'}
export type AnnotationSummary = { objects:number; welds:number; issue_objects:number; errors:number; warnings:number; unlocated:number; ambiguous:number; inferred:number; unannotated:number; pending:number; affected_pipelines:number;incomplete_pipelines:number }
export type AnnotationObject = { id:string; job_id:string; task_id:string; pipeline:string; object_type:string; object_label:string; object_id:string; number:string; kind:string; xyz_mm:number[]|null; location:Location|null; location_status:string; label_status:string; code:string; reason:string; severity:string; notes:string[] }
export type AnnotationFocus = { job_id:string; object_id:string; object_type:string; mode:'view'|'locate'; key:number }
export type AnnotationFilters = { search?:string; object_type?:string; code?:string; severity?:string; job_id?:string }
export type AnnotationPage = PageData<AnnotationObject> & { object_types:{value:string;label:string}[]; codes:{value:string;label:string}[] }
export type Weld = {
  weld_id: string; pipeline: string; number: string; sequence: number; kind: WeldKind|''
  source: 'explicit' | 'connection' | 'split' | 'boundary' | 'imported'; classification: Classification
  xyz_mm: number[]|null; location: Location | null; location_status: string
  review_notes: string[]; location_candidates: Location[]
  other_pipeline?: string; cross_line_supplement: boolean
  cells: Record<string, string | number | null>
  number_source?: string
  annotation?: AnnotationObject
  prefabrication_rule?: string; prefabrication_segment?: string
}
export type PrefabricationSettings = { small_bore_mode: 'exclude' | 'all'; small_bore_dn: number }
export type PrefabricationResult = { version: string; created_at: string; settings: PrefabricationSettings; shop: number; field: number; unknown: number; manual: number; segments: number; rule_count: number; stale?: boolean; warnings: string[] }
export type StockByDn = { threshold_dn: number; small_length_m: number; large_length_m: number }
export type Rules = {
  cs_length_m: number; ss_length_m: number; stock_by_dn: StockByDn | null
  short_remainder_mode: 'merge' | 'cut'; min_remainder_m: number
  support_clearance_mm: number; branch_clearance_mm: number | null; joint_clearance_mm: number
  end_weld_mode: 'platform' | 'idf-auto' | 'deal-end'
  threaded_weld_mode: 'explicit' | 'ports'
  prefixes: Record<WeldKind, string>; shop_suffix: string; field_suffix: string
  weld_type_number_mode: 'configured' | 'all' | 'none'; pipe_split_number_mode: 'pipe-end' | 'sequence'
  numbering_order: 'default' | 'main-first' | 'branch-first' | 'flow'
  numbering_action: 'regenerate' | 'supplement'; number_width: number; addition_suffix: string
  type_position: 'before' | 'after' | 'hidden'; classification_position: 'before' | 'after' | 'hidden'
  material_groups: Record<string, 'CS' | 'SS'>
}
export type Job = {
  id: string; name: string; mode: 'paired' | 'restore'; status: string; revision: number
  source_origin?: {kind:'pdms';format?:string;project:string;mdb:string;options_file?:string;bundle?:{pages?:number;files:{name:string;size:number;sha256:string}[]}}
  idf_section_count?:number
  pipe_cuts?:{count:number;native:boolean;pending:boolean;verified_table?:boolean;located?:number;unlocated?:number}
  segmentation?:{status:string;material_version?:number;checked_at?:string;issue_count:number}
  task_id?: string; source_path?: string
  drawing_template: string
  drawing_template_overridden?:boolean
  project_id: string; project_name: string; project_revision: number
  profile_id:string;profile_name:string;profile_revision:number
  material_revision?: number
  annotation_summary?: AnnotationSummary
  prefabrication?: PrefabricationSettings
  component_numbering?:ComponentNumbering
  component_summary?:Record<ObjectKind,number>
  component_selection:Record<ObjectKind,boolean>
  component_numbered:Record<ObjectKind,number>
  unit_no:string
  site_id?:string;zone_id?:string;hierarchy?:{site_name:string;zone_name:string}
  prefabrication_result?: PrefabricationResult | null
  weld_numbering?:{enabled:boolean;numbered:number;pending:number;numbered_at?:string}
  numbering_start_weld_id?: string
  end_weld_report?:{added:number;suppressed:number;reused:number;issues:EndInterfaceNotice[];notes?:EndInterfaceNotice[]}
  paired_input?: { geometry_alignment?:{checked:number;off_geometry:number;suspect:boolean;pages:{page:number;checked:number;off_geometry:number;suspect:boolean}[]}; pages: number[]; reference_count: number; matched_reference_count: number; missing_reference_count: number; missing_page_count: number; missing_page_numbers: number[]; may_be_incomplete: boolean; welds: number; located: number; unlocated: number; inferred: number; unlocated_numbers: string[] }
  location_update_required?: boolean
  material_issues?: { code: string; description: string; reason: string; matches: string[] }[]
  table_errors?: string[]
  table_import_id?: string | null
  import_comparison?: WeldImportComparison | null
  weld_columns: string[]
  drawing_templates: { id: string; name: string; description: string; version: number }[]
  created_at: string; updated_at: string; rules: Rules; welds: Weld[]
  pages: { number: number; stem: string; width_mm: number; height_mm: number; hit_count: number; section?:number }[]
  inputs: { name: string; size: number; sha256: string }[]
  generated_inputs?: { name: string; size: number; sha256: string }[]
  artifacts: string[]; warnings: string[]; error: string
  engine_attempted?: boolean
  events: { time: string; message: string }[]
  summary: { components: number; welds: number; pages: number; located: number; unclassified: number }
  result: { pages: number; annotated: number; unresolved: number; issues: number;incomplete?:boolean;component_annotations?:number;component_unresolved?:number;total_annotated?:number } | null
  materials: Record<string, { code: string; description: string }>
}
export type DrawingTemplate = { id: string; name: string; description: string; version: number }
export type PipelineSummary = Pick<Job, 'id' | 'name' | 'status' | 'revision' | 'summary' | 'error' | 'updated_at'> & { source_path?: string; annotation_summary?:AnnotationSummary }
export type DrawingTaskSummary = {
  id: string; title: string; created_at: string; updated_at: string; revision: number
  project_id: string; project_name: string; mode: 'paired' | 'restore'; status: string; deleted_at?: string | null; error: string
  summary: { pipelines: number; completed: number; failed: number; busy: number; welds: number; pages: number; annotation?:AnnotationSummary }
  progress?: { done: number; total: number } | null
  result: { pages: number; annotated: number; pipelines: number; total: number; failed: number } | null
  artifacts: string[]
}
export type ImportSummary = { id: string; total: number; imported: number; failed: number; ignored: number }
export type ImportReport = ImportSummary & { project_id:string; task_id:string|null; unmatched:{path:string;reason:string}[]; rows:{path:string;pipeline:string;status:'imported'|'failed';reason:string;job_id?:string}[] }
export type TaskImportResult = { task: DrawingTask|null; report:ImportReport }
export type SourceFile = { name:string;source_path:string;size:number;sha256:string;page:number|null;matching:string }
export type TreeScope = {project_id:string;kind:'project'|'site'|'zone'|'pipelines';node_id?:string;job_ids?:string[]}
export type ScopeNode = {kind:'project'|'site'|'zone'|'pipelines';id:string;name:string}
export type PipelineHealth = {state:'ok'|'review'|'error'|'pending';label:string;reason:string;issues:number;material_issues:number;status:string;updated_at:string}
export type TreeHealth = {pipelines:Record<string,PipelineHealth>;sites:Record<string,{total:number;issues:number}>;zones:Record<string,{total:number;issues:number}>;since:string;import_report:ImportSummary|null}
export type ScopePipeline = TreePipeline & {hierarchy?:{site_name:string;zone_name:string};health:PipelineHealth;error:string;segmentation?:{status:string;material_version?:number;issue_count?:number}}
export type ScopePage = PageData<ScopePipeline> & {job_ids:string[];summary:{total:number;ok:number;review:number;error:number;pending:number}}
export type ScopeOperation = {id:string;project_id:string;scope:TreeScope;action:'parse'|'draw'|'fabrication'|'classify'|'segment'|'number'|'weld-number'|'material-number'|'locate-welds';object_type:string;status:string;can_stop?:boolean;updated_at:string;current_pipeline:string;phase?:string;phase_progress?:{step:number;steps:number;done:number;total:number;offset?:number;pipelines?:number};material_version?:number;error:string;progress:{done:number;total:number;success:number;failed:number};location_summary?:{found:number;remaining:number;skipped:number};artifacts:string[]}
export function scopeOperationActive(status?:string) {
  return status==='queued'||status==='running'||status==='stopping'
}
export type ScopeDeletionPreview={scope:TreeScope;count:number;versions:Record<string,number>;sample:{name:string;zone:string}[]}
export type ScopeTableKind='welds'|'support'|'valve'|'flange'
export type ScopeTablePreview={id:string;kind:ScopeTableKind;filename:string;count:number;rows:{pipeline:string;zone:string;before:number;after:number;awaiting_location?:number}[];errors:{pipeline:string;reason:string}[];ignored_rows:number;unchanged_pipelines:number}
export type ImportProgress = {id?:string;status:string;phase:string;done:number;total:number;success:number;failed:number;current:string;percent?:number;error?:string}
export type MaterialError = {pipeline:string;code:string;description:string;reason:string;matches:string;count:number}
export type DrawingTask = DrawingTaskSummary & { pipelines: PipelineSummary[]; import_report?:ImportSummary|null }
export type PdmsTemplate = { id: string; name: string; size: number; profile_count: number }
export type DrawingProfileDraft = { name: string; description: string; drawing_template: string; pdms_template_id?: string | null; rules: Rules; prefabrication?: PrefabricationSettings; component_numbering?:ComponentNumbering; enabled: boolean; revision?: number }
export type DrawingProfile = DrawingProfileDraft & {id:string;revision:number;created_at:string;updated_at:string;deleted_at?:string;project_count?:number}
export type PdmsIdentity = { project: string; mdb: string; user: string }
export type PdmsSource = PdmsIdentity & { connection_id?: string; options?: string | null; option_name?: string | null }
export type ProjectDraft = {name:string;description:string;profile_id:string;pdms_source?:PdmsSource|null;enabled:boolean;revision?:number}
export type Project = ProjectDraft & {id:string;revision:number;created_at:string;updated_at:string;deleted_at?:string;profile_name:string;profile_revision:number;profile_enabled:boolean;drawing_template?:string;rules?:Rules;prefabrication?:PrefabricationSettings;job_count?:number;task_count?:number;site_count?:number;zone_count?:number}
export type InstalledPdmsProject = {code:string;name:string}
export type PdmsSync = {status:'pending'|'syncing'|'synced'|'failed'|'incomplete';phase?:'queued'|'exporting'|'importing'|'locating'|'';batch_id?:string|null;error?:string;attempted_at?:string;finished_at?:string;last_synced_at?:string;available?:boolean;pages?:number;log_available?:boolean}
export type PdmsDiscipline = 'piping' | 'cable_tray' | 'hvac' | 'electrical' | 'mixed' | 'unknown'
export type PdmsPipeline = { name:string;ref:string;site:string;zone:string;site_ref?:string;zone_ref?:string;zone_discipline?:PdmsDiscipline;discipline?:PdmsDiscipline;sync?:PdmsSync }
export type PdmsPull = {items:PipelineSummary[];failed:(PdmsPipeline & {error:string})[];source_format:'idf';sync:Record<string,PdmsSync>}
export type MaterialDraft = { name: string; group: 'CS' | 'SS' | null; aliases: string[]; patterns: string[]; codes: string[]; description: string; enabled: boolean; revision?: number }
export type Material = MaterialDraft & { id: string; revision: number }
export type MaterialMatch = { status: string; name: string; group: 'CS' | 'SS' | null; source: string; matches: string[] }
export type PageData<T> = { items: T[]; total: number; filtered: number; page: number; limit: number; pages: number }
export type MaterialTableView = 'summary' | 'detail'
export type ReportTablePage = PageData<{id: string; cells: Record<string, string | number>}> & {
  columns: string[]
}
export type MaterialTablePage = ReportTablePage & { view: MaterialTableView }
export type NativeMaterial = { id: string; name: string; catalogue: string; xtext: string; ytext: string; ztext: string; material_id: string | null; material_name: string; group: string | null; ignored: boolean; review_required?: boolean; code_count: number; recognition: string; explanation: string; scope?: string; code_examples?: string[] }
export type NativePage = PageData<NativeMaterial> & { unmapped: number; scoped_pending: number; scope: string; counts: { all: number; piping: number; other: number }; version: number }
export type CatalogueSync = { status: string; error?: string; report?: { count: number; added: number; updated: number; source: { catalogue_count: number; mdb?: string }; version: number } }
export type Dimension = { dn: number; nps: string; od_mm: number; source: string; revision: number }
type WeldImportComparison = { count: number; matched: number; inserted: number; model_only: number; awaiting_location?: number; errors: string[] }
export type ImportPreview = { id: string; count: number; pipelines: Record<string, number>; warnings: string[]; columns: string[]; rows: Record<string, string | number>[]; job_revision?: number; comparison?: WeldImportComparison }
export type EngineRuntime = { install: string; options: string; timeout_seconds: number }
export type PdmsConnectionSummary = PdmsIdentity & { id: string; name: string }
export type PdmsConnection = PdmsConnectionSummary & { password_configured: boolean; verified: boolean }
export type PdmsConnectionDraft = PdmsIdentity & { id?: string; name: string; password: string }
export type PdmsConnectionUsage = {
  default_connection_id: string | null
  projects: number
  synced_pipelines: number
  matching_connection_available: boolean
  replacements: PdmsConnectionSummary[]
}
export type EngineSettings = EngineRuntime & PdmsIdentity & {
  password_configured: boolean; available: boolean; message: string
  connections: PdmsConnection[]; default_connection_id: string | null
}
export const busyStatuses = new Set(['queued', 'parsing', 'drawing', 'restoring', 'rendering','classifying','segmenting','numbering'])
export const kindLabels: Record<WeldKind, string> = { bw: '对接', sw: '承插', scw: '螺纹', olet: '支管台根部', seton: '开口焊', so: '平焊法兰', boss: '接管座根部', pad: '补强圈', tap: '其他管壁接口' }
export const classificationLabels: Record<Classification, string> = { unknown: '未分类', shop: 'S（预制）', field: 'F（安装）' }
export const statusLabels: Record<string, string> = {
  needs_engine: '已解析', ready: '已解析', parsed: '已解析', partial: '部分完成', parsing: '解析中', drawing: '出图中', queued: '排队中', restoring: '出图中', rendering: '出图中',
  completed: '已完成', review: '需复核', failed: '运行失败', interrupted: '已中断',
  classifying: '划分中',
  segmenting:'分段中',numbering:'编号中',
}
