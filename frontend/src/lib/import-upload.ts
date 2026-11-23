import type {ImportProgress,TaskImportResult} from './types'

export async function uploadWithProgress(body:FormData,progressId:string,onProgress?:(value:ImportProgress)=>void):Promise<TaskImportResult>{
  const controller=new AbortController()
  let polling=false
  const poll=async()=>{
    if(polling)return
    polling=true
    try{const response=await fetch('/api/task-imports/progress/'+progressId,{signal:controller.signal});if(response.ok){const value=await response.json();if(value.phase!=='uploading')onProgress?.(value)}}catch{}finally{polling=false}
  }
  const timer=setInterval(()=>{void poll()},700)
  try{
    return await new Promise<TaskImportResult>((resolve,reject)=>{
      const request=new XMLHttpRequest()
      request.open('POST','/api/tasks')
      request.responseType='json'
      request.upload.onprogress=event=>onProgress?.({phase:'uploading',status:'running',done:event.loaded,total:event.total,success:0,failed:0,current:'',percent:event.lengthComputable?Math.floor(event.loaded/event.total*100):0})
      request.upload.onload=()=>onProgress?.({phase:'receiving',status:'running',done:0,total:0,success:0,failed:0,current:''})
      request.onload=()=>{
        if(request.status>=200&&request.status<300)resolve(request.response)
        else reject(new Error(typeof request.response?.detail==='string'?request.response.detail:'导入未完成，请检查服务后重试。'))
      }
      request.onerror=()=>reject(new Error('导入连接中断，请检查服务后查看管线是否已导入。'))
      request.send(body)
    })
  }finally{clearInterval(timer);controller.abort()}
}
