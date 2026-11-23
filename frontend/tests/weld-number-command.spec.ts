import {test,expect,type APIRequestContext} from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import {isolatedProject,runScopeAction} from './helpers'

async function upload(request:APIRequestContext,project:string,zone:string,name='100-B-2'){
  const form=new FormData();Object.entries({project_id:project,zone_id:zone,mode:'paired'}).forEach(([k,v])=>form.set(k,v))
  const directory=path.resolve('../examples/100-B-2')
  for(const file of (await fs.readdir(directory)).filter(f=>/\.(idf|plt|hit|pdf)$/i.test(f))){
    let content=await fs.readFile(path.join(directory,file))
    if(/\.(idf|hit)$/i.test(file))content=Buffer.from(content.toString('latin1').replaceAll('100-B-2',name),'latin1')
    form.append('files',new Blob([content]),file.replaceAll('100-B-2',name))
  }
  const response=await fetch(test.info().project.use.baseURL+'/api/tasks',{method:'POST',body:form})
  expect(response.status,await response.clone().text()).toBe(201)
  return (await response.json()).pipelines[0]
}

test('import stays unnumbered, explicit command assigns numbers, and F welds render as diamonds without losing manual edits',async({page,request},info)=>{
  test.setTimeout(120000)
  const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
  const project=await isolatedProject(page,request)
  const site=(await(await request.get(`/api/drawing-tree/sites?project_id=${project.id}`)).json()).items[0]
  const zone=(await(await request.get(`/api/drawing-tree/sites/${site.id}/zones`)).json()).items[0]
  const pipe=await upload(request,project.id,zone.id)
  let job=await(await request.get(`/api/jobs/${pipe.id}`)).json()
  expect(job.welds.length).toBeGreaterThan(0);expect(job.welds.every((r:any)=>!r.number)).toBe(true)
  const inputHashes=job.inputs.map((r:any)=>[r.name,r.sha256])
  await page.setViewportSize({width:1366,height:900});await page.goto('/')
  await expect(page).toHaveTitle('管道出图工作台');await expect(page.locator('vite-error-overlay')).toHaveCount(0)
  await expect(page.getByRole('button',{name:'焊口编号',exact:true})).toBeDisabled()
  const tree=page.getByLabel('模型结构树',{exact:true})
  await tree.getByRole('button',{name:`ZONE ${zone.name}`,exact:true}).click()
  await tree.getByRole('button',{name:pipe.name,exact:true}).click()
  await expect(page.getByLabel('管线提示摘要',{exact:true})).toContainText('待编号')
  await runScopeAction(page,request,'生成图纸')
  job=await(await request.get(`/api/jobs/${pipe.id}`)).json()
  expect(job.result.annotated).toBe(0);expect(job.welds.every((r:any)=>!r.number)).toBe(true)
  await runScopeAction(page,request,'焊口编号')
  job=await(await request.get(`/api/jobs/${pipe.id}`)).json()
  expect(job.welds.every((r:any)=>r.number)).toBe(true);expect(job.weld_numbering.pending).toBe(0)
  const first=job.welds[0]
  await page.getByRole('button',{name:`编辑焊口 ${first.number}`,exact:true}).click()
  await page.getByLabel('焊口编号',{exact:true}).fill('HAND-88')
  await page.getByLabel('预制／安装',{exact:true}).selectOption('field')
  await page.getByRole('button',{name:'保存焊口',exact:true}).click();await expect(page.getByRole('dialog')).toHaveCount(0)
  await runScopeAction(page,request,'焊口编号');await runScopeAction(page,request,'生成图纸')
  job=await(await request.get(`/api/jobs/${pipe.id}`)).json()
  expect(job.welds.find((r:any)=>r.weld_id===first.weld_id)).toMatchObject({number:'HAND-88',classification:'field',number_source:'manual'})
  expect(job.inputs.map((r:any)=>[r.name,r.sha256])).toEqual(inputHashes)
  const layout=await(await request.get(`/api/jobs/${pipe.id}/files/layout.json`)).json()
  expect(layout.flatMap((p:any)=>p.placements).find((r:any)=>r.weld_id===first.weld_id).shape).toBe('diamond')
  const svg=await(await request.get(`/api/jobs/${pipe.id}/files/page-${first.location.page}.svg`)).text()
  expect(svg).toContain('data-label-shape="diamond"')
  await fs.writeFile(info.outputPath('field-diamond.pdf'),await(await request.get(`/api/jobs/${pipe.id}/files/drawing.pdf`)).body())
  await page.getByRole('tab',{name:'图纸预览',exact:true}).click()
  const img=page.getByRole('img',{name:new RegExp(pipe.name+' 第 1 页焊口标注图')})
  await expect(img).toBeVisible();await expect.poll(()=>img.evaluate(e=>(e as HTMLImageElement).complete&&(e as HTMLImageElement).naturalWidth>0)).toBe(true)
  await page.screenshot({path:info.outputPath('explicit-numbering-desktop.png'),animations:'disabled'})
  await page.setViewportSize({width:390,height:844})
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
  await page.screenshot({path:info.outputPath('explicit-numbering-mobile.png'),fullPage:true,animations:'disabled'})
  expect(errors).toEqual([])
})

test('weld numbering follows ZONE, checkbox subset, SITE, and individual pipeline selections',async({page,request})=>{
  test.setTimeout(120000)
  const project=await isolatedProject(page,request)
  const site=(await(await request.get(`/api/drawing-tree/sites?project_id=${project.id}`)).json()).items[0]
  const zone=(await(await request.get(`/api/drawing-tree/sites/${site.id}/zones`)).json()).items[0]
  const otherZone=await(await request.post('/api/drawing-tree/zones',{data:{site_id:site.id,name:'UNIT-OTHER'}})).json()
  const a=await upload(request,project.id,zone.id,'CMD-A'),b=await upload(request,project.id,zone.id,'CMD-B'),c=await upload(request,project.id,otherZone.id,'CMD-C')
  const get=(id:string)=>request.get(`/api/jobs/${id}`).then(r=>r.json())
  await page.goto('/');const tree=page.getByLabel('模型结构树',{exact:true})
  await tree.getByRole('button',{name:`ZONE ${zone.name}`,exact:true}).click()
  let operation=await runScopeAction(page,request,'焊口编号');expect(operation.progress.total).toBe(2)
  expect((await get(a.id)).welds.every((r:any)=>r.number)).toBe(true)
  expect((await get(b.id)).welds.every((r:any)=>r.number)).toBe(true)
  expect((await get(c.id)).welds.every((r:any)=>!r.number)).toBe(true)
  const before=await get(b.id)
  await page.getByRole('button',{name:'清除勾选',exact:true}).click()
  await page.getByLabel('所选范围管线',{exact:true}).getByLabel('勾选管线 CMD-A',{exact:true}).check()
  operation=await runScopeAction(page,request,'焊口编号');expect(operation.progress.total).toBe(1)
  expect((await get(b.id)).revision).toBe(before.revision)
  await tree.getByRole('button',{name:`SITE ${site.name}`,exact:true}).click()
  operation=await runScopeAction(page,request,'焊口编号');expect(operation.progress.total).toBe(3)
  expect((await get(c.id)).welds.every((r:any)=>r.number)).toBe(true)
  await tree.getByRole('button',{name:'CMD-A',exact:true}).click()
  operation=await runScopeAction(page,request,'焊口编号');expect(operation.progress.total).toBe(1)
  expect(operation.scope.job_ids).toEqual([a.id])
})
