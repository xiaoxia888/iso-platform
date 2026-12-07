import { useEffect, useRef,useState } from 'react'
import { toast } from 'sonner'
import { Download, MousePointer2, X, ZoomIn, ZoomOut } from 'lucide-react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { NativeSelect, NativeSelectOption } from '@/components/ui/native-select'
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from '@/components/ui/empty'
import { api } from '@/lib/api'
import {objectLabels,type Job,type Location,type PlotTarget} from '@/lib/types'

type Props = { job: Job; selectedWeld: PlotTarget | null;viewTarget?:PlotTarget|null; disabled: boolean; onCancel: () => void; onLocate: (weld: PlotTarget, location: Location) => void }

export function DrawingPreview({ job, selectedWeld, viewTarget,disabled, onCancel, onLocate }: Props) {
  const [pageNumber, setPageNumber] = useState(job.pages[0]?.number || 1)
  const hasAnnotated=Boolean(job.result?.total_annotated??job.result?.annotated)
  const [annotated, setAnnotated] = useState(hasAnnotated)
  const [zoom, setZoom] = useState(1)
  const [failedPreview, setFailedPreview] = useState('')
  const [failedImage, setFailedImage] = useState('')
  const scrollRef=useRef<HTMLDivElement>(null),paperRef=useRef<HTMLDivElement>(null)
  const highlighted=selectedWeld||viewTarget
  useEffect(()=>{
    if(!highlighted?.location)return
    const frame=requestAnimationFrame(()=>{
      const scroll=scrollRef.current,paper=paperRef.current,location=highlighted.location
      const sheet=job.pages.find(p=>p.number===location?.page)
      if(!scroll||!paper||!location||!sheet||sheet.number!==pageNumber)return
      const container=scroll.getBoundingClientRect(),bounds=paper.getBoundingClientRect()
      scroll.scrollTo({left:scroll.scrollLeft+bounds.left-container.left+location.x_mm/sheet.width_mm*bounds.width-scroll.clientWidth/2,
        top:scroll.scrollTop+bounds.top-container.top+(sheet.height_mm-location.y_mm)/sheet.height_mm*bounds.height-scroll.clientHeight/2})
    })
    return()=>cancelAnimationFrame(frame)
  },[highlighted?.weld_id,pageNumber,zoom])
  const [components,setComponents]=useState<PlotTarget[]>([])
  useEffect(()=>{
    const controller=new AbortController()
    void api.componentPositions(job,controller.signal).then(data=>setComponents(data.items.map(row=>({...row,weld_id:row.object_id})))).catch(error=>{if(error.name!=='AbortError')toast.error(error.message)})
    return()=>controller.abort()
  },[job.id,job.revision])
  useEffect(()=>{if(viewTarget?.location){setPageNumber(viewTarget.location.page);setAnnotated(hasAnnotated)}},[viewTarget?.weld_id])
  useEffect(() => {
    if (selectedWeld) { setPageNumber(selectedWeld.location?.page || selectedWeld.location_candidates[0]?.page || job.pages[0]?.number || 1); setAnnotated(false) }
  }, [selectedWeld?.weld_id, job.id])
  useEffect(() => { if (!selectedWeld) setAnnotated(hasAnnotated) }, [job.id,hasAnnotated])
  const page = job.pages.find(page => page.number === pageNumber) || job.pages[0]
  if (!page) return <Empty><EmptyHeader><EmptyTitle>尚未生成图纸</EmptyTitle><EmptyDescription>点击“生成图纸”即可出图，所需 PLT／HIT 会自动准备。</EmptyDescription></EmptyHeader></Empty>
  const preview = api.drawingPreview(job, page.number, annotated, zoom >= 1.75)
  const fallback = annotated && job.artifacts.includes(`page-${page.number}.svg`)
    ? api.file(job, `page-${page.number}.svg`) : `/api/jobs/${job.id}/preview/${page.number}?revision=${job.revision}`
  const source = preview === failedPreview ? fallback : preview
  const click = (event: React.MouseEvent<HTMLImageElement>) => {
    if (!selectedWeld || disabled) return
    const bounds = event.currentTarget.getBoundingClientRect()
    onLocate(selectedWeld, { page: page.number, x_mm: +((event.clientX-bounds.left)/bounds.width*page.width_mm).toFixed(2), y_mm: +(page.height_mm-(event.clientY-bounds.top)/bounds.height*page.height_mm).toFixed(2) })
  }
  const points=new Map<string,PlotTarget>([...job.welds,...components,...(highlighted?[highlighted]:[])].map(row=>[row.weld_id,row]))
  return <div className="preview">
    <div className="preview-toolbar"><NativeSelect aria-label="图页" size="sm" value={page.number} onChange={event => setPageNumber(Number(event.target.value))}>{job.pages.map(page => <NativeSelectOption key={page.number} value={page.number}>{`第 ${page.number} 页${page.section ? ` · 连通段 ${page.section}` : ''}`}</NativeSelectOption>)}</NativeSelect>
      <NativeSelect aria-label="预览内容" size="sm" value={annotated ? 'annotated' : 'native'} disabled={Boolean(selectedWeld)} onChange={event => setAnnotated(event.target.value === 'annotated')}><NativeSelectOption value="native">原始图纸</NativeSelectOption><NativeSelectOption value="annotated" disabled={!hasAnnotated}>已标注图纸</NativeSelectOption></NativeSelect>
      <Button variant="ghost" size="icon-sm" aria-label="缩小图纸" disabled={zoom <= 1} onClick={() => setZoom(value => Math.max(1, value-.25))}><ZoomOut /></Button><Button variant="ghost" size="icon-sm" aria-label="放大图纸" disabled={zoom >= 3} onClick={() => setZoom(value => Math.min(3, value+.25))}><ZoomIn /></Button>
      {job.result ? <Button size="sm" variant="outline" asChild><a href={api.file(job, 'drawing.pdf')} download title="下载整条管线 PDF"><Download data-icon="inline-start" />PDF</a></Button> : null}
    </div>
    {selectedWeld ? <Alert variant="info"><MousePointer2 /><AlertDescription>正在定位{selectedWeld.object_type?objectLabels[selectedWeld.object_type]:'焊口'} {selectedWeld.number}，请放大后点击图纸中的实际位置。<Button size="xs" variant="ghost" onClick={onCancel}><X data-icon="inline-start" />取消</Button></AlertDescription></Alert> : null}
    {viewTarget?<Alert variant="info"><AlertDescription>已高亮{viewTarget.object_type?objectLabels[viewTarget.object_type]:'焊口'} {viewTarget.number||'未编号元件'} 的实际位置（第 {viewTarget.location?.page} 页）。此处查看不会修改定位。<Button size="xs" variant="ghost" onClick={onCancel}>清除高亮</Button></AlertDescription></Alert>:null}
    {failedImage === source ? <Alert variant="destructive"><AlertDescription>图页加载失败，请查看运行记录后重试。</AlertDescription></Alert> : null}
    <div className="drawing-scroll" ref={scrollRef}><div className="drawing-paper" ref={paperRef} style={{ width: `${zoom*100}%`, aspectRatio: `${page.width_mm} / ${page.height_mm}` }}>
      <img src={source} alt={`${job.name} 第 ${page.number} 页${annotated ? '焊口标注图' : '原图'}`} draggable={false} onClick={click} data-locating={Boolean(selectedWeld)} onError={() => source === preview ? setFailedPreview(preview) : setFailedImage(source)} />
      <svg className="weld-overlay" viewBox={`0 0 ${page.width_mm} ${page.height_mm}`} aria-label="编号定位覆盖层">{[...points.values()].filter(row=>(row.number||row.weld_id===highlighted?.weld_id)&&row.location?.page===page.number&&(!annotated||row.weld_id===highlighted?.weld_id)).map(row=><g key={row.weld_id} data-object-id={row.weld_id} data-object-type={row.object_type||'weld'} data-highlighted={row.weld_id===highlighted?.weld_id||undefined}>{row.classification==='field'&&!row.object_type?<polygon points={`${row.location!.x_mm},${page.height_mm-row.location!.y_mm-2.6} ${row.location!.x_mm+2.6},${page.height_mm-row.location!.y_mm} ${row.location!.x_mm},${page.height_mm-row.location!.y_mm+2.6} ${row.location!.x_mm-2.6},${page.height_mm-row.location!.y_mm}`}/>:<circle cx={row.location!.x_mm} cy={page.height_mm-row.location!.y_mm} r={row.weld_id===highlighted?.weld_id?4:2}/>}<text x={row.location!.x_mm+3} y={page.height_mm-row.location!.y_mm-2}>{row.number}</text></g>)}</svg>
    </div></div>
  </div>
}
