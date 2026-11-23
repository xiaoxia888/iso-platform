import {test,expect} from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import {isolatedProject} from './helpers'

async function projectZone(page:any,request:any){
  const project=await isolatedProject(page,request)
  const site=(await(await request.get(`/api/drawing-tree/sites?project_id=${project.id}`)).json()).items[0]
  const zone=(await(await request.get(`/api/drawing-tree/sites/${site.id}/zones`)).json()).items[0]
  return {project,zone}
}

test('pipeline notices stay in one line while full details remain available on desktop and mobile',async({page,request},info)=>{
  const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
  const {project,zone}=await projectZone(page,request)
  const root=path.resolve('../examples/100-B-2'),form=new FormData()
  Object.entries({project_id:project.id,zone_id:zone.id,mode:'paired'}).forEach(([k,v])=>form.set(k,v))
  for(const name of (await fs.readdir(root)).filter(name=>/\.(idf|plt|hit|pdf)$/i.test(name)))form.append('files',new Blob([await fs.readFile(path.join(root,name))]),name)
  const response=await fetch(test.info().project.use.baseURL+'/api/tasks',{method:'POST',body:form});expect(response.status).toBe(201)
  const id=(await response.json()).pipelines[0].id
  const imported=await(await request.get(`/api/jobs/${id}`)).json()
  expect((await request.post(`/api/jobs/${id}/number-welds`,{data:{revision:imported.revision}})).ok()).toBe(true)
  const job=await(await request.get(`/api/jobs/${id}`)).json()
  // Combine independent alerts to exercise the worst header layout. Geometry
  // and rendered base pages remain real; only the notice state is substituted.
  Object.assign(job.welds[0],{location:null,location_status:'unresolved'})
  job.summary.located=job.welds.filter((r:any)=>r.location).length
  Object.assign(job,{error:'测试操作未完成',table_errors:['测试导入表需要修正'],location_update_required:true,
    warnings:['测试来源与规则说明'],prefabrication_result:{version:'qa',created_at:new Date().toISOString(),settings:{small_bore_mode:'exclude',small_bore_dn:50},shop:2,field:3,unknown:0,manual:0,segments:1,rule_count:1,stale:true,warnings:[]}})
  await page.route(`**/api/jobs/${id}`,route=>route.fulfill({json:job}))
  await page.setViewportSize({width:1366,height:900});await page.goto('/')
  await expect(page).toHaveTitle('管道出图工作台');await expect(page.locator('vite-error-overlay')).toHaveCount(0)
  await page.getByLabel('模型结构树',{exact:true}).getByRole('button',{name:`ZONE ${zone.name}`,exact:true}).click()
  await page.getByLabel('模型结构树',{exact:true}).getByRole('button',{name:job.name,exact:true}).click()
  const panel=page.getByLabel(`${job.name} 任务详情`,{exact:true}),summary=page.getByLabel('管线提示摘要',{exact:true})
  await expect(summary).toContainText('未定位');await expect(summary).toContainText('S/F 待更新')
  await expect(panel.locator('.job-notices')).toHaveCount(0)
  await expect(panel.locator('[data-slot="alert"]')).toHaveCount(0)
  const strip=await summary.boundingBox(),table=await panel.locator('.weld-table-scroll').boundingBox()
  expect(strip!.height).toBeLessThanOrEqual(32);expect(table!.height).toBeGreaterThan(300)
  await page.screenshot({path:info.outputPath('compact-table-desktop.png'),animations:'disabled'})
  await summary.getByRole('button',{name:'提示详情',exact:true}).click()
  const dialog=page.getByRole('dialog',{name:'管线提示',exact:true})
  await expect(dialog).toContainText('焊口连接关系已变化')
  await expect(dialog).toContainText('测试操作未完成');await expect(dialog).toContainText('测试导入表需要修正')
  await dialog.getByRole('button',{name:'关闭',exact:true}).click()
  await panel.getByRole('tab',{name:'图纸预览',exact:true}).click()
  await expect(panel.getByRole('img',{name:new RegExp(job.name+' 第 1 页原图')})).toBeVisible()
  expect((await panel.locator('.drawing-scroll').boundingBox())!.height).toBeGreaterThan(300)
  await page.screenshot({path:info.outputPath('compact-preview-desktop.png'),animations:'disabled'})
  await page.setViewportSize({width:390,height:844})
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
  await summary.getByRole('button',{name:'提示详情',exact:true}).click()
  const bounds=await dialog.boundingBox();expect(bounds!.x).toBeGreaterThanOrEqual(0);expect(bounds!.y).toBeGreaterThanOrEqual(0)
  expect(bounds!.y+bounds!.height).toBeLessThanOrEqual(844)
  await expect(dialog.getByRole('button',{name:'焊口表',exact:true})).toBeInViewport()
  await page.screenshot({path:info.outputPath('compact-notice-mobile.png'),animations:'disabled'})
  await dialog.getByRole('button',{name:'焊口表',exact:true}).click()
  await expect(panel.getByRole('tab',{name:'焊口表',exact:true})).toHaveAttribute('data-state','active')
  expect(errors).toEqual([])
})

test('closing import clears files and advanced fields; only the file list scrolls in a compact dialog',async({page,request},info)=>{
  const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
  const {zone}=await projectZone(page,request)
  await page.setViewportSize({width:1366,height:768});await page.goto('/')
  await page.getByLabel('模型结构树',{exact:true}).getByRole('button',{name:`ZONE ${zone.name}`,exact:true}).click()
  const open=async()=>{await page.getByRole('button',{name:'导入 IDF',exact:true}).click();await expect(page.getByRole('dialog',{name:'导入管线',exact:true})).toBeVisible()}
  const dialog=page.getByRole('dialog',{name:'导入管线',exact:true})
  const folder=path.resolve('../backend/tests/data/native_branch_chain')
  for(const close of ['取消','Escape','Close']){
    await open();await expect(dialog).toContainText('0 个 IDF · 0 个文件')
    await expect(dialog.getByLabel('批次名称',{exact:true})).toHaveCount(0)
    await dialog.getByRole('radio',{name:'IDF + PLT + HIT',exact:true}).click()
    await dialog.locator('#source-folder').setInputFiles(folder)
    await expect(dialog.locator('.selected-files li')).toHaveCount(3)
    await dialog.getByRole('button',{name:'更多选项',exact:true}).click()
    await dialog.getByLabel('批次名称',{exact:true}).fill('关闭后应清空')
    const bounds=await dialog.boundingBox();expect(bounds!.y).toBeGreaterThanOrEqual(0);expect(bounds!.y+bounds!.height).toBeLessThanOrEqual(768)
    await expect(dialog.getByRole('button',{name:'导入管线',exact:true})).toBeInViewport()
    if(close==='Escape')await page.keyboard.press('Escape')
    else await dialog.getByRole('button',{name:close,exact:true}).click()
    await expect(dialog).toHaveCount(0)
  }
  await open();await expect(dialog).toContainText('0 个 IDF · 0 个文件')
  await expect(dialog.getByRole('button',{name:'导入管线',exact:true})).toBeDisabled()
  await dialog.getByRole('button',{name:'更多选项',exact:true}).click()
  await expect(dialog.getByLabel('批次名称',{exact:true})).toHaveValue('')
  await dialog.getByRole('button',{name:'收起选项',exact:true}).click()
  await dialog.locator('#source-files').setInputFiles(path.join(folder,'pipe.idf'))
  await dialog.getByRole('button',{name:'清空文件',exact:true}).click()
  await expect(dialog).toContainText('0 个 IDF · 0 个文件')
  await page.setViewportSize({width:390,height:844})
  const bounds=await dialog.boundingBox();expect(bounds!.y).toBeGreaterThanOrEqual(0);expect(bounds!.y+bounds!.height).toBeLessThanOrEqual(844)
  await expect(dialog.getByRole('button',{name:'导入管线',exact:true})).toBeInViewport()
  await page.screenshot({path:info.outputPath('compact-import-mobile.png'),animations:'disabled'})
  await dialog.getByRole('button',{name:'取消',exact:true}).click()
  expect(errors).toEqual([])
})
