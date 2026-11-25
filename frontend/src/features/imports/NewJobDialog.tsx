import { useRef, useState } from 'react'
import { FileText, UploadCloud, X } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Field, FieldDescription, FieldGroup, FieldLabel } from '@/components/ui/field'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { Spinner } from '@/components/ui/spinner'
import { NativeSelect, NativeSelectOptGroup, NativeSelectOption } from '@/components/ui/native-select'
import { Input } from '@/components/ui/input'
import type { Project,DrawingZone,ImportProgress } from '@/lib/types'
import {Progress} from '@/components/ui/progress'
import {isSystemFile,sourcePath} from '@/lib/source-files'

type Props = { open: boolean; onOpenChange: (open: boolean) => void; busy: boolean; projects: Project[]; projectId: string;zone?:DrawingZone|null;progress?:ImportProgress|null; onProject: (id: string) => void; onCreate: (mode: string, files: File[], projectId: string, title: string, ignored:number) => Promise<boolean> }

export function NewJobDialog(props:Props){
  return props.open?<ImportDialogForm {...props}/>:null
}

function ImportDialogForm({ open, onOpenChange, busy, projects, projectId,zone,progress,onProject, onCreate }: Props) {
  const [mode, setMode] = useState('restore')
  const [title, setTitle] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [ignored,setIgnored]=useState<string[]>([])
  const [more,setMore]=useState(false)
  const input = useRef<HTMLInputElement>(null)
  const folder = useRef<HTMLInputElement>(null)
  const fileKey = sourcePath
  const accept = (values: File[], directory = false) => {
    if(busy)return
    const allowed = mode === 'paired' ? /\.(idf|plt|hit|pdf)$/i : /\.idf$/i
    const real=values.filter(file=>!isSystemFile(fileKey(file)))
    setIgnored(current=>[...new Set([...current,...values.filter(file=>isSystemFile(fileKey(file))).map(fileKey)])])
    if (!directory && real.some(file => !allowed.test(file.name))) {
      toast.error(mode === 'paired' ? '请选择 IDF、PLT、HIT，可附原始 PDF 底图；PCF 将在后续完善。' : '请选择一个或多个 IDF 文件。')
      return
    }
    const selected = real.filter(file => allowed.test(file.name))
    if (!selected.length) { toast.error('没有找到可用的 IDF 或配套文件。'); return }
    setFiles(current => [...new Map([...current, ...selected].map(file => [fileKey(file).toLowerCase(), file])).values()])
  }
  const create = async () => {
    if (await onCreate(mode, files, projectId, title,ignored.length)) { setFiles([]); setTitle('');setIgnored([]); onOpenChange(false) }
  }
  return <Dialog open={open} onOpenChange={value => { if (!busy) onOpenChange(value) }}>
    <DialogContent className="import-dialog">
      <DialogHeader><DialogTitle>导入管线</DialogTitle><DialogDescription>同一 ZONE 内同名管线覆盖更新，保留可匹配的人工修改。</DialogDescription></DialogHeader>
      <div className="import-dialog-body">
      <FieldGroup>
        {zone?<div className="import-destination" aria-label="导入位置"><span>{projects.find(project=>project.id===projectId)?.name}</span><span>ZONE {zone.name} · 默认单元号 {zone.name}</span></div>:<Field><FieldLabel htmlFor="import-project">所属项目</FieldLabel><NativeSelect id="import-project" className="w-full" value={projectId} disabled={busy} onChange={event => onProject(event.target.value)}><NativeSelectOptGroup label="启用的项目">{projects.filter(project => project.enabled).map(project => <NativeSelectOption key={project.id} value={project.id}>{project.name}</NativeSelectOption>)}</NativeSelectOptGroup></NativeSelect><FieldDescription>请先在结构树中选择导入的 ZONE。</FieldDescription></Field>}
        <Field><FieldLabel>输入方式</FieldLabel>
          <ToggleGroup disabled={busy} type="single" value={mode} onValueChange={value => { if (value) { setMode(value); setFiles([]);setIgnored([]) } }} variant="outline" className="mode-choices" aria-label="输入方式">
            <ToggleGroupItem value="restore">IDF</ToggleGroupItem><ToggleGroupItem value="paired">IDF + PLT + HIT</ToggleGroupItem>
          </ToggleGroup>
          <FieldDescription>{mode === 'paired' ? '配齐每页 PLT／HIT，沿用原图框；不完整的管线列入失败清单。' : '生成图纸时自动调用 PDMS。'}</FieldDescription>
        </Field>
        <Field><FieldLabel htmlFor="source-files">源文件</FieldLabel>
          <div className="upload-area" onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); accept(Array.from(event.dataTransfer.files)) }}>
            <UploadCloud aria-hidden="true" />
            <p>多选文件或选择文件夹</p>
            <div className="action-row"><Button variant="outline" onClick={() => input.current?.click()} disabled={busy}>选择文件</Button><Button variant="outline" onClick={() => folder.current?.click()} disabled={busy}>选择文件夹</Button></div>
            <input ref={input} id="source-files" aria-label="源文件" type="file" disabled={busy} multiple accept={mode === 'paired' ? '.idf,.plt,.hit,.pdf' : '.idf'} className="sr-only" onChange={event => { accept(Array.from(event.target.files || [])); event.target.value = '' }} />
            <input ref={node => { folder.current = node; node?.setAttribute('webkitdirectory', '') }} id="source-folder" aria-label="源文件夹" type="file" disabled={busy} multiple className="sr-only" onChange={event => { accept(Array.from(event.target.files || []), true); event.target.value = '' }} />
          </div>
        </Field>
      </FieldGroup>
      <div className="import-file-summary"><span>{files.filter(file=>/\.idf$/i.test(file.name)).length} 个 IDF · {files.length} 个文件{ignored.length?` · 忽略系统文件 ${ignored.length} 个`:''}</span>{files.length?<Button size="xs" variant="link" disabled={busy} onClick={()=>{setFiles([]);setIgnored([])}}>清空文件</Button>:null}</div>
      {files.length > 0 ? <ul className="selected-files">{files.map(file => <li key={fileKey(file)}><FileText aria-hidden="true" /><span className="truncate" title={fileKey(file)}>{fileKey(file)}</span><small>{(file.size / 1024).toFixed(1)} KB</small><Button size="icon-xs" variant="ghost" disabled={busy} aria-label={`移除 ${fileKey(file)}`} onClick={() => setFiles(current => current.filter(value => value !== file))}><X /></Button></li>)}</ul> : null}
      <Button size="xs" variant="link" className="import-more" aria-expanded={more} aria-controls="import-more-options" disabled={busy} onClick={()=>setMore(value=>!value)}>{more?'收起选项':'更多选项'}</Button>
      {more?<Field id="import-more-options"><FieldLabel htmlFor="task-title">批次名称</FieldLabel><Input id="task-title" value={title} maxLength={100} disabled={busy} placeholder="可选" onChange={event=>setTitle(event.target.value)}/></Field>:null}
      {busy?<div className="import-progress" aria-live="polite"><Progress aria-label="导入进度" value={progress?.phase==='uploading'?progress.percent:progress?.total?Math.floor(progress.done/progress.total*100):undefined}/><span>{progress?.phase==='uploading'?`上传文件 ${progress.percent??0}%`:progress?.phase==='checking'?`校验 IDF ${progress.done}/${progress.total}`:progress?.phase==='locating'?`校核焊口位置 ${progress.done}/${progress.total}`:progress?.phase==='importing'?`导入管线 ${progress.done}/${progress.total} · 成功 ${progress.success} · 失败 ${progress.failed}`:'正在准备和接收文件…'}</span>{progress?.current?<small className="truncate" title={progress.current}>{progress.current}</small>:null}</div>:null}
      </div>
      <DialogFooter><Button variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>取消</Button><Button onClick={create} disabled={busy || !files.length || !projectId||!zone}>{busy ? <Spinner data-icon="inline-start" /> : null}导入管线</Button></DialogFooter>
    </DialogContent>
  </Dialog>
}
