import {test,expect} from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import {isolatedProject,runScopeAction} from './helpers'

test('material numbering fills the two weld-side columns from the selected pipeline',async({page,request})=>{
  const project=await isolatedProject(page,request)
  const site=(await (await request.get(`/api/drawing-tree/sites?project_id=${project.id}`)).json()).items[0]
  const zone=(await (await request.get(`/api/drawing-tree/sites/${site.id}/zones`)).json()).items[0]
  const source=await fs.readFile(path.resolve('../examples/100-B-2/100-B-2.idf'))
  const response=await request.post('/api/tasks',{multipart:{
    project_id:project.id,zone_id:zone.id,mode:'restore',
    files:{name:'100-B-2.idf',mimeType:'application/octet-stream',buffer:source},
  }})
  expect(response.status(),await response.text()).toBe(201)
  const {pipelines:[{id}]}=await response.json()
  await page.goto('/')
  const tree=page.getByLabel('模型结构树',{exact:true})
  await tree.getByRole('button',{name:'100-B-2',exact:true}).click()
  const toolbar=page.getByLabel('所选范围操作',{exact:true})
  await expect(toolbar.getByRole('button',{name:'专项标注',exact:true})).toBeVisible()
  const result=await runScopeAction(page,request,'元件编号')
  expect(result.status).toBe('completed')
  const welds=page.locator('.weld-table-scroll')
  await expect(welds.getByRole('columnheader',{name:'元件编号1',exact:true})).toHaveCount(1)
  await expect(welds.getByRole('columnheader',{name:'元件编号2',exact:true})).toHaveCount(1)
  const job=await (await request.get(`/api/jobs/${id}`)).json()
  const visibleNumber=job.welds.slice(0,10).map((row:{cells:Record<string,string>})=>row.cells['元件编号1'])
    .find((number:string)=>number)
  expect(visibleNumber).toBeTruthy()
  await expect(welds.getByRole('cell',{name:visibleNumber,exact:true}).first()).toBeAttached()
  await page.getByRole('tab',{name:'材料表',exact:true}).click()
  const materials = page.getByLabel('管线材料表',{exact:true})
  await expect(materials.getByRole('columnheader',{name:'材料编码',exact:true})).toBeVisible()
  await expect(materials.getByRole('columnheader',{name:'数量',exact:true})).toBeVisible()
  await materials.getByRole('radio',{name:'实物明细',exact:true}).click()
  await materials.getByRole('textbox',{name:'搜索材料表',exact:true}).fill(visibleNumber)
  await expect(materials.getByRole('cell',{name:visibleNumber,exact:true})).toBeVisible()
  await expect(materials.locator('tbody tr')).toHaveCount(1)
  const file = page.waitForEvent('download')
  await materials.getByRole('link',{name:'导出材料明细',exact:true}).click()
  const downloaded = await file
  expect(downloaded.suggestedFilename()).toBe('材料明细.csv')
  expect(await fs.readFile((await downloaded.path())!, 'utf8')).toContain(visibleNumber)
})

test('the cut table refreshes after stock segmentation and exports the displayed pieces', async ({page, request}) => {
  const project = await isolatedProject(page, request)
  const {items: [site]} = await (await request.get(`/api/drawing-tree/sites?project_id=${project.id}`)).json()
  const {items: [zone]} = await (await request.get(`/api/drawing-tree/sites/${site.id}/zones`)).json()
  const header = Array.from({length: 10}, (_, row) => Array.from({length: 14}, (_, column) => {
    const index = row * 14 + column
    return String(index === 40 ? 100 : index === 41 ? 3 : 0).padStart(8)
  }).join(''))
  const fields = ',      ,       0 ,    ,      0     2'
  const source = Buffer.from([...header, '   -6 CUT-TEST', '  300 0 0 0 0 0 0 64 0' + fields,
    '  100 0 0 0 2500000 0 0 64 1' + fields, '  -20 P-CS', '  -21 PIPE CS BW',
    '  999 0 0 0 0 0 0 64 0' + fields, ''].join('\n'), 'ascii')
  const response = await request.post('/api/tasks', {multipart: {
    project_id: project.id, zone_id: zone.id, mode: 'restore',
    files: {name: 'CUT-TEST.idf', mimeType: 'application/octet-stream', buffer: source},
  }})
  expect(response.status(), await response.text()).toBe(201)

  await page.goto('/')
  await page.getByLabel('模型结构树', {exact: true}).getByRole('button', {name: 'CUT-TEST', exact: true}).click()
  await page.getByRole('tab', {name: '切管表', exact: true}).click()
  const cuts = page.getByLabel('管线切管表', {exact: true})
  await expect(cuts.getByRole('columnheader')).toHaveText(['件号', '切割长度(mm)', 'DN(mm)', '备注'])
  await expect(cuts.getByRole('cell', {name: '25000', exact: true})).toBeVisible()

  const operation = await runScopeAction(page, request, '管线分段')
  expect(operation.progress.success).toBe(1)
  await expect(cuts.getByRole('cell', {name: '12000', exact: true})).toHaveCount(2)
  await expect(cuts.getByRole('cell', {name: '1000', exact: true})).toBeVisible()
  await expect(cuts.getByRole('cell', {name: /分段焊口/})).toHaveCount(3)
  await cuts.getByRole('textbox', {name: '搜索切管表', exact: true}).fill('12000')
  await expect(cuts.getByRole('cell', {name: '1000', exact: true})).toHaveCount(0)

  const filteredDownload = page.waitForEvent('download')
  await cuts.getByRole('link', {name: '导出切管表', exact: true}).click()
  const filteredFile = await filteredDownload
  expect(filteredFile.suggestedFilename()).toBe('切管表.csv')
  const filteredTable = await fs.readFile((await filteredFile.path())!, 'utf8')
  expect(filteredTable.match(/,12000,/g)).toHaveLength(2)
  expect(filteredTable).not.toContain(',1000,')

  const csv = page.waitForEvent('download')
  await page.getByRole('button', {name: '导出', exact: true}).click()
  await page.getByRole('menuitem', {name: '切管表', exact: true}).click()
  const file = await csv
  expect(file.suggestedFilename()).toBe('切管表.csv')
  const saved = await file.path()
  expect(saved).toBeTruthy()
  const table = await fs.readFile(saved!, 'utf8')
  expect(table.match(/,12000,/g)).toHaveLength(2)
  expect(table).toContain(',1000,')
})

test('node selection covers all pages, explicit subsets replace it, and pipe navigation is atomic',async({page,request},info)=>{
  test.setTimeout(120000)
  const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
  const project=await isolatedProject(page,request)
  const site=(await(await request.get(`/api/drawing-tree/sites?project_id=${project.id}`)).json()).items[0]
  const zone=(await(await request.get(`/api/drawing-tree/sites/${site.id}/zones`)).json()).items[0]
  const source=await fs.readFile(path.resolve('../examples/100-B-2/100-B-2.idf'))
  const form=new FormData();Object.entries({project_id:project.id,zone_id:zone.id,mode:'restore'}).forEach(([k,v])=>form.set(k,v))
  for(let i=1;i<=22;i++){
    const name=`SELECT-${String(i).padStart(2,'0')}`
    form.append('files',new Blob([Buffer.from(source.toString('latin1').replaceAll('100-B-2',name),'latin1')]),name+'.idf')
  }
  const response=await fetch(test.info().project.use.baseURL+'/api/tasks',{method:'POST',body:form});expect(response.status).toBe(201)
  const jobs=(await response.json()).pipelines
  await page.setViewportSize({width:1366,height:768});await page.goto('/')
  const toolbar=page.getByLabel('所选范围操作',{exact:true}),overview=page.getByLabel('所选范围管线',{exact:true}),tree=page.getByLabel('模型结构树',{exact:true})
  await expect(toolbar).toContainText('请选择节点或勾选管线')
  for(const name of ['焊口编号','元件编号','专项标注','生成图纸','划分 S/F 口','管线分段','导出','批量删除'])await expect(toolbar.getByRole('button',{name,exact:true})).toBeDisabled()
  await expect(page.getByRole('button',{name:'解析 IDF',exact:true})).toHaveCount(0)
  await tree.getByRole('button',{name:`ZONE ${zone.name}`,exact:true}).click()
  await expect(toolbar).toContainText('22 条管线');await expect(overview.locator('tbody tr')).toHaveCount(20)
  await expect(overview.getByLabel('选择本页管线',{exact:true})).toBeChecked()
  await page.getByRole('button',{name:'范围管线下一页',exact:true}).click()
  await expect(overview.locator('tbody tr')).toHaveCount(2)
  await expect(overview.getByLabel('勾选管线 SELECT-22',{exact:true})).toBeChecked()
  await tree.getByRole('button',{name:`折叠 ZONE ${zone.name}`,exact:true}).click()
  await expect(tree.locator('.tree-pipeline')).toHaveCount(0);await expect(toolbar).toContainText('22 条管线')
  await tree.getByRole('button',{name:`展开 ZONE ${zone.name}`,exact:true}).click()
  await expect(tree.locator('.tree-pipeline')).toHaveCount(20)
  await page.getByRole('button',{name:'清除勾选',exact:true}).click()
  await expect(toolbar.getByRole('button',{name:'生成图纸',exact:true})).toBeDisabled()
  await overview.getByLabel('勾选管线 SELECT-21',{exact:true}).check()
  await overview.getByLabel('勾选管线 SELECT-22',{exact:true}).check()
  await expect(toolbar).toContainText('已勾选 2 条管线')
  const pending=page.waitForResponse(r=>r.url().endsWith('/api/workspace/operations')&&r.request().method()==='POST')
  await toolbar.getByRole('button',{name:'专项标注',exact:true}).click();await page.getByRole('menuitem',{name:'生成／更新支架编号',exact:true}).click()
  const op=await(await pending).json()
  expect(new Set(op.scope.job_ids)).toEqual(new Set(jobs.filter((j:any)=>['SELECT-21','SELECT-22'].includes(j.name)).map((j:any)=>j.id)))
  await expect.poll(async()=>(await(await request.get(`/api/workspace/operations/${op.id}`)).json()).status).toBe('completed')
  await page.getByRole('dialog').getByRole('button',{name:'完成',exact:true}).click()
  await tree.getByRole('button',{name:'SELECT-01',exact:true}).click()
  await expect(page.getByLabel('SELECT-01 任务详情',{exact:true})).toBeVisible()
  await expect(toolbar).toContainText('管线 SELECT-01');await expect(toolbar).toContainText('1 条管线')
  await page.evaluate(()=>{
    (window as any).overviewFlashes=0
    new MutationObserver(records=>{for(const r of records)for(const n of r.addedNodes)if(n instanceof Element&&(n.matches('.scope-overview')||n.querySelector('.scope-overview')))(window as any).overviewFlashes++}).observe(document.querySelector('.scope-workspace')!,{childList:true,subtree:true})
  })
  const second=jobs.find((j:any)=>j.name==='SELECT-02')
  await page.route(`**/api/jobs/${second.id}`,async route=>{await new Promise(resolve=>setTimeout(resolve,300));await route.continue()})
  await tree.getByRole('button',{name:'SELECT-02',exact:true}).click()
  await expect(page.getByLabel('SELECT-02 任务详情',{exact:true})).toBeVisible()
  expect(await page.evaluate(()=>(window as any).overviewFlashes)).toBe(0)
  await toolbar.getByRole('button',{name:'范围列表',exact:true}).click()
  await page.getByRole('button',{name:'范围管线上一页',exact:true}).click()
  await expect(overview.getByLabel('勾选管线 SELECT-02',{exact:true})).toBeChecked()
  await expect(overview.getByLabel('勾选管线 SELECT-01',{exact:true})).not.toBeChecked()
  await page.screenshot({path:info.outputPath('selection-scope.png'),animations:'disabled'})
  // A slower request for an earlier click must not replace the most recent pipe.
  await tree.getByRole('button',{name:'SELECT-02',exact:true}).click()
  await tree.getByRole('button',{name:'SELECT-03',exact:true}).click()
  await expect(page.getByLabel('SELECT-03 任务详情',{exact:true})).toBeVisible()
  await page.waitForTimeout(500)
  await expect(toolbar).toContainText('管线 SELECT-03');await expect(page.getByLabel('SELECT-03 任务详情',{exact:true})).toBeVisible()
  // Completion refreshes may arrive after the user has navigated to another pipe.
  const third=jobs.find((j:any)=>j.name==='SELECT-03')
  await page.route(`**/api/jobs/${third.id}`,async route=>{await new Promise(resolve=>setTimeout(resolve,1200));await route.continue()})
  const refresh=page.waitForRequest(r=>r.url().endsWith(`/api/jobs/${third.id}`)&&r.method()==='GET')
  await toolbar.getByRole('button',{name:'专项标注',exact:true}).click();await page.getByRole('menuitem',{name:'生成／更新支架编号',exact:true}).click()
  await refresh
  await page.getByRole('dialog').getByRole('button',{name:'完成',exact:true}).click()
  await tree.getByRole('button',{name:'SELECT-01',exact:true}).click()
  await expect(page.getByLabel('SELECT-01 任务详情',{exact:true})).toBeVisible()
  await page.waitForTimeout(1500)
  await expect(page.getByLabel('SELECT-01 任务详情',{exact:true})).toBeVisible()
  await page.setViewportSize({width:390,height:844})
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
  await page.screenshot({path:info.outputPath('selection-mobile.png'),fullPage:true,animations:'disabled'})
  expect(errors).toEqual([])
})

test('all-unlocated paired welds retain the original preview and offer no drawing download',async({page,request},info)=>{
  const project=await isolatedProject(page,request)
  const site=(await(await request.get(`/api/drawing-tree/sites?project_id=${project.id}`)).json()).items[0]
  const zone=(await(await request.get(`/api/drawing-tree/sites/${site.id}/zones`)).json()).items[0]
  const root=path.resolve('../examples/100-B-2'),form=new FormData()
  Object.entries({mode:'paired',project_id:project.id,zone_id:zone.id}).forEach(([k,v])=>form.set(k,v))
  for(const name of (await fs.readdir(root)).filter(name=>/\.(idf|plt|hit|pdf)$/i.test(name)))form.append('files',new Blob([/\.hit$/i.test(name)?Buffer.alloc(0):await fs.readFile(path.join(root,name))]),name)
  const response=await fetch(test.info().project.use.baseURL+'/api/tasks',{method:'POST',body:form});expect(response.status).toBe(201)
  const jobId=(await response.json()).pipelines[0].id
  await page.goto('/');await page.getByRole('button',{name:`ZONE ${zone.name}`,exact:true}).click()
  await page.getByLabel('模型结构树',{exact:true}).getByRole('button',{name:'100-B-2',exact:true}).click()
  await expect(page.getByLabel('100-B-2 任务详情',{exact:true})).toBeVisible()
  await runScopeAction(page,request,'焊口编号')
  const pending=page.waitForResponse(r=>r.url().endsWith('/api/workspace/operations')&&r.request().method()==='POST')
  await page.getByRole('button',{name:'生成图纸',exact:true}).click()
  const operation=await(await pending).json()
  await expect.poll(async()=>(await(await request.get(`/api/workspace/operations/${operation.id}`)).json()).progress.failed).toBe(1)
  await page.getByRole('dialog').getByRole('button',{name:'完成',exact:true}).click()
  await expect(page.getByText('下载本次图纸',{exact:true})).toHaveCount(0)
  await page.getByLabel('管线提示摘要',{exact:true}).getByRole('button',{name:'提示详情',exact:true}).click()
  await expect(page.getByRole('dialog',{name:'管线提示',exact:true})).toContainText('全部未定位')
  await page.getByRole('dialog',{name:'管线提示',exact:true}).getByRole('button',{name:'关闭',exact:true}).click()
  await page.getByRole('tab',{name:'图纸预览',exact:true}).click()
  await expect(page.getByRole('img',{name:/100-B-2 第 1 页原图/})).toBeVisible()
  const job=await(await request.get(`/api/jobs/${jobId}`)).json()
  expect(job.result).toBeNull();expect(job.artifacts).toEqual([])
  await page.screenshot({path:info.outputPath('unlocated-original.png'),animations:'disabled'})
})
