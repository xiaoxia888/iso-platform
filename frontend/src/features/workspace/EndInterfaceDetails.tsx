import {Alert,AlertDescription,AlertTitle} from '@/components/ui/alert'
import {Button} from '@/components/ui/button'
import {coordinateText} from '@/lib/coordinates'
import type {EndInterfaceNotice,EndPortEvidence,Weld} from '@/lib/types'

const portTypes:Record<string,string>={BW:'对接端',SW:'承插端',SC:'螺纹端',TH:'螺纹端',PT:'螺纹端',PL:'平口',PE:'平口'}

function portDescription(port:EndPortEvidence) {
  return [portTypes[port.end_type] || port.end_type, port.skey==='NONE'?'':port.skey, `P${port.p_point}`,
    port.reference, `IDF 第 ${port.idf_line} 行`].filter(Boolean).join(' · ')
}

export function EndInterfaceDetails({items,welds,onView}:{items:EndInterfaceNotice[];welds:Weld[];onView:(weld:Weld)=>void}) {
  return items.map((item,index)=>{
    const weld=welds.find(row=>row.location && row.xyz_mm && row.other_pipeline===item.other_pipeline &&
      Math.hypot(...row.xyz_mm.map((value,axis)=>value-item.xyz_mm[axis]))<.15)
    return <Alert key={index} variant={item.resolution?'info':'default'}>
      <AlertTitle>与 {item.other_pipeline} 的接口</AlertTitle>
      <AlertDescription className="flex flex-col items-start gap-2">
        <p>{item.reason}</p>
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
          <dt>接口坐标</dt><dd className="tabular-nums">{coordinateText(item.xyz_mm)} mm</dd>
          {item.local_port?<><dt>本侧端口</dt><dd>{portDescription(item.local_port)}</dd></>:null}
          {item.other_port?<><dt>相邻候选</dt><dd>{portDescription(item.other_port)}</dd></>:null}
          {item.distance_mm!==undefined?<><dt>端口间距</dt><dd>{item.distance_mm.toFixed(2)} mm</dd></>:null}
          {(item.distance_mm ?? 0)>=.005 && item.other_port?<><dt>相邻坐标</dt><dd className="tabular-nums">{coordinateText(item.other_port.xyz_mm)} mm</dd></>:null}
        </dl>
        {item.resolution==='retained-local'?<p>已按本侧管件端口保留焊口，可以继续编号和出图。</p>:null}
        {weld?<Button size="xs" variant="outline" onClick={()=>onView(weld)}>查看图上位置</Button>:null}
      </AlertDescription>
    </Alert>
  })
}
