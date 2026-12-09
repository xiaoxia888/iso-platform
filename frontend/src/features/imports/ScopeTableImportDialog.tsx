import {useState} from 'react'
import {toast} from 'sonner'
import {Button} from '@/components/ui/button'
import {Dialog,DialogContent,DialogHeader,DialogTitle,DialogDescription,DialogFooter} from '@/components/ui/dialog'
import {FieldGroup,Field,FieldLabel,FieldDescription} from '@/components/ui/field'
import {NativeSelect,NativeSelectOption} from '@/components/ui/native-select'
import {Input} from '@/components/ui/input'
import {Alert,AlertTitle,AlertDescription} from '@/components/ui/alert'
import {Spinner} from '@/components/ui/spinner'
import {Table,TableHeader,TableBody,TableRow,TableHead,TableCell} from '@/components/ui/table'
import {PageControls} from '@/components/common/PageControls'
import {api} from '@/lib/api'
import type {TreeScope,ScopeTableKind,ScopeTablePreview} from '@/lib/types'

export function ScopeTableImportDialog({scope,label,onClose,onImported}:{scope:TreeScope;label:string;onClose:()=>void;onImported:()=>Promise<void>}){
  const [kind,setKind]=useState<ScopeTableKind>('welds'),[file,setFile]=useState<File|null>(null),[preview,setPreview]=useState<ScopeTablePreview|null>(null)
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[page,setPage]=useState(1),[limit,setLimit]=useState(10)
  const inspect=async()=>{if(!file)return;setBusy(true);setError('');setPreview(null);setPage(1);try{setPreview(await api.previewScopeTable(scope,kind,file))}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
  const commit=async()=>{if(!preview)return;setBusy(true);setError('');try{const result=await api.importScopeTable(preview.id);await onImported();toast.success(pending ? `已更新 ${result.updated} 条管线，${pending} 个新编号可在图纸上定位。` : `已更新 ${result.updated} 条管线的表格。`);onClose()}catch(e){setError((e as Error).message);setPreview(null)}finally{setBusy(false)}}
  const rows=preview?.rows||[],currentPage=Math.min(page,Math.max(1,Math.ceil(rows.length/limit)))
  const pending = rows.reduce((total,row)=>total+(row.awaiting_location ?? 0),0)
  return <Dialog open onOpenChange={open=>{if(!open&&!busy)onClose()}}><DialogContent className="scope-table-import-dialog"><DialogHeader><DialogTitle>按范围覆盖导入表格</DialogTitle><DialogDescription>导入范围：{label}。同一管线以表内清单、编号和分类为准；表中未出现的管线保留原表。重新解析会保留已导入清单。</DialogDescription></DialogHeader>
    <FieldGroup><Field><FieldLabel htmlFor="scope-table-kind">表格类型</FieldLabel><NativeSelect id="scope-table-kind" value={kind} disabled={busy} onChange={e=>{setKind(e.target.value as ScopeTableKind);setPreview(null);setError('')}}><NativeSelectOption value="welds">焊口表</NativeSelectOption><NativeSelectOption value="support">支架表</NativeSelectOption><NativeSelectOption value="valve">阀门表</NativeSelectOption><NativeSelectOption value="flange">法兰表</NativeSelectOption></NativeSelect></Field>
      <Field><FieldLabel htmlFor="scope-table-file">CSV／TSV 文件</FieldLabel><Input id="scope-table-file" type="file" accept=".csv,.tsv" disabled={busy} onChange={e=>{setFile(e.target.files?.[0]||null);setPreview(null);setError('')}}/><FieldDescription>只需填写管线号和编号。新编号可先导入，再在图纸上定位。</FieldDescription></Field></FieldGroup>
    <Button className="self-start" variant="outline" disabled={busy||!file} onClick={()=>{void inspect()}}>{busy?<Spinner data-icon="inline-start"/>:null}预览校验</Button>
    {error?<Alert variant="destructive"><AlertTitle>导入未完成</AlertTitle><AlertDescription>{error}</AlertDescription></Alert>:null}
    {preview?<><p className="text-muted-foreground">匹配 {rows.length} 条管线 · 待人工定位 {pending} 条 · 保留 {preview.unchanged_pipelines} 条未包含管线 · 范围外 {preview.ignored_rows} 行</p><div className="scope-table"><Table><TableHeader><TableRow>{['管线号','ZONE','原数量','导入后数量'].map(name=><TableHead key={name}>{name}</TableHead>)}</TableRow></TableHeader><TableBody>{rows.slice((currentPage-1)*limit,currentPage*limit).map((row,i)=><TableRow key={i}><TableCell>{row.pipeline}</TableCell><TableCell>{row.zone}</TableCell><TableCell>{row.before}</TableCell><TableCell>{row.after}</TableCell></TableRow>)}</TableBody></Table></div><PageControls label="导入管线" total={rows.length} page={currentPage} limit={limit} onPage={setPage} onLimit={value=>{setLimit(value);setPage(1)}}/>
      {preview.errors.length?<Alert variant="destructive"><AlertTitle>{preview.errors.length} 条问题需要修正，尚未更新任何表格</AlertTitle><AlertDescription className="scope-import-errors">{preview.errors.map((row,i)=><p key={i}>{row.pipeline}：{row.reason}</p>)}</AlertDescription></Alert>:null}</>:null}
    <DialogFooter><Button variant="outline" disabled={busy} onClick={onClose}>取消</Button><Button disabled={busy||!preview||!!preview.errors.length||!rows.length} onClick={()=>{void commit()}}>{busy?<Spinner data-icon="inline-start"/>:null}覆盖导入</Button></DialogFooter>
  </DialogContent></Dialog>
}
