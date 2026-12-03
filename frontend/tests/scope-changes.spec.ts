import {test,expect,type APIRequestContext,type Page} from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import {execFileSync} from 'node:child_process'
import {isolatedProject,runScopeAction} from './helpers'

const pageErrors=new WeakMap<Page,string[]>()
test.beforeEach(({page})=>{const errors:string[]=[];pageErrors.set(page,errors);page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})})
test.afterEach(async({page})=>{await expect(page).toHaveTitle('管道出图工作台');await expect(page.locator('.app-shell')).toBeAttached();await expect(page.locator('vite-error-overlay')).toHaveCount(0);expect(pageErrors.get(page)).toEqual([])})

async function source(request:APIRequestContext,project:string,zone:string,name:string,data?:Buffer){
  const original=await fs.readdir(path.resolve('../examples/100-B-2'))
  const form=new FormData();form.set('project_id',project);form.set('zone_id',zone);form.set('mode','paired')
  if(data){
    const plot=execFileSync(path.resolve('../backend/.venv/Scripts/python.exe'),['-B','-c',"from tests.fixtures import plt;import sys;sys.stdout.buffer.write(plt())"],{cwd:path.resolve('../backend'),windowsHide:true})
    form.append('files',new Blob([data]),name+'.idf');form.append('files',new Blob([plot]),name+'_Sht_1.plt');form.append('files',new Blob(["20 30 =1/1 'WELD'\n"]),name+'_Sht_1.hit')
  }else{
  for(const file of original.filter(n=>/\.(idf|plt|hit|pdf)$/i.test(n))){
    let content=await fs.readFile(path.resolve('../examples/100-B-2',file))
    if(/\.idf$/i.test(file))content=data||Buffer.from(content.toString('latin1').replaceAll('100-B-2',name),'latin1')
    form.append('files',new Blob([content]),file)
  }
  }
  const response=await fetch(test.info().project.use.baseURL+'/api/tasks',{method:'POST',body:form})
  expect(response.status,await response.clone().text()).toBe(201)
  return (await response.json()).pipelines[0]
}

async function seed(page:Page,request:APIRequestContext){
  const project=await isolatedProject(page,request)
  const site=(await(await request.get(`/api/drawing-tree/sites?project_id=${project.id}`)).json()).items[0]
  const zone=(await(await request.get(`/api/drawing-tree/sites/${site.id}/zones`)).json()).items[0]
  return {project,site,zone}
}

test('bulk deletion confirms the selected count and preserves directories and unselected pipelines',async({page,request},info)=>{
  const {project,site,zone}=await seed(page,request)
  const z2=await(await request.post('/api/drawing-tree/zones',{data:{site_id:site.id,name:'UNIT-02'}})).json()
  const a=await source(request,project.id,zone.id,'DELETE-A'),b=await source(request,project.id,z2.id,'DELETE-B'),c=await source(request,project.id,zone.id,'KEEP-C')
  const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
  await page.setViewportSize({width:1366,height:768});await page.goto('/');await expect(page).toHaveTitle('管道出图工作台')
  await page.getByRole('button',{name:`SITE ${site.name}`,exact:true}).click()
  const overview=page.getByLabel('所选范围管线',{exact:true});await expect(overview.locator('tbody tr')).toHaveCount(3)
  await page.getByRole('button',{name:'清除勾选',exact:true}).click()
  await overview.getByLabel('勾选管线 DELETE-A',{exact:true}).check();await overview.getByLabel('勾选管线 DELETE-B',{exact:true}).check()
  await page.getByRole('button',{name:'批量删除',exact:true}).click()
  const dialog=page.getByRole('dialog');await expect(dialog.getByText('本次删除 2 条管线',{exact:true})).toBeVisible()
  await page.screenshot({path:info.outputPath('delete-confirmation.png'),animations:'disabled'})
  await dialog.getByRole('button',{name:'取消',exact:true}).click();expect((await request.get('/api/jobs/'+a.id)).status()).toBe(200)
  await page.getByRole('button',{name:'批量删除',exact:true}).click();await dialog.getByRole('button',{name:'确认删除 2 条管线',exact:true}).click()
  await expect(dialog).toHaveCount(0);await expect(overview.locator('tbody tr')).toHaveCount(1);await expect(overview).toContainText('KEEP-C')
  expect((await request.get('/api/jobs/'+a.id)).status()).toBe(400);expect((await request.get('/api/jobs/'+b.id)).status()).toBe(400);expect((await request.get('/api/jobs/'+c.id)).status()).toBe(200)
  expect((await request.get(`/api/drawing-tree/sites/${site.id}/zones`)).ok()).toBe(true)
  await page.setViewportSize({width:390,height:844});await page.getByRole('button',{name:`SITE ${site.name}`,exact:true}).click();await page.getByRole('button',{name:'批量删除',exact:true}).click();await expect(dialog.getByText('本次删除 1 条管线',{exact:true})).toBeVisible()
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
  await page.screenshot({path:info.outputPath('delete-mobile.png'),fullPage:true,animations:'disabled'});await dialog.getByRole('button',{name:'取消',exact:true}).click()
  expect(errors).toEqual([])
})

test('node table import keeps only imported welds and updates support valve and flange tables',async({page,request},info)=>{
  const {project,site,zone}=await seed(page,request)
  const a=await source(request,project.id,zone.id,'IMPORT-A'),b=await source(request,project.id,zone.id,'KEEP-B')
  await page.goto('/');await page.getByRole('button',{name:`SITE ${site.name}`,exact:true}).click()
  const python=path.resolve('../backend/.venv/Scripts/python.exe')
  const exported=await(await request.post('/api/workspace/export',{data:{scope:{project_id:project.id,kind:'site',node_id:site.id},kind:'welds'}})).body()
  const script="import csv,io,sys;rows=list(csv.DictReader(io.StringIO(sys.stdin.buffer.read().decode('utf-8-sig'))));rows=[r for r in rows if r['\u7ba1\u7ebf\u53f7']=='IMPORT-A'][:3];[(r.update({'\u710a\u70b9\u7f16\u53f7':'EXT-'+str(i),'\u710a\u70b9\u7c7b\u578b':'F'})) for i,r in enumerate(rows,1)];s=io.StringIO(newline='');w=csv.DictWriter(s,rows[0].keys());w.writeheader();w.writerows(rows);sys.stdout.buffer.write(s.getvalue().encode('utf-8-sig'))"
  const edited=execFileSync(python,['-B','-c',script],{input:exported,env:{...process.env,PYTHONIOENCODING:'utf-8'},windowsHide:true})
  await page.getByRole('button',{name:'导入表格',exact:true}).click()
  const dialog=page.getByRole('dialog');await dialog.getByLabel('CSV／TSV 文件',{exact:true}).setInputFiles({name:'welds.csv',mimeType:'text/csv',buffer:edited})
  await dialog.getByRole('button',{name:'预览校验',exact:true}).click();await expect(dialog).toContainText('匹配 1 条管线 · 保留 1 条未包含管线')
  await page.screenshot({path:info.outputPath('table-import-preview.png'),animations:'disabled'})
  await dialog.getByRole('button',{name:'覆盖导入',exact:true}).click();await expect(dialog).toHaveCount(0)
  let job=await(await request.get('/api/jobs/'+a.id)).json();expect(job.welds).toHaveLength(3);expect(job.welds.map((r:any)=>r.number)).toEqual(['EXT-1','EXT-2','EXT-3'])
  expect((await(await request.get('/api/jobs/'+b.id)).json()).welds.length).toBeGreaterThan(3)
  await runScopeAction(page,request,'生成图纸')
  job=await(await request.get('/api/jobs/'+a.id)).json();expect(job.welds).toHaveLength(3);expect(job.result.annotated).toBe(3)
  for(const [kind,label,column] of [['support','支架表','支架编号'],['valve','阀门表','阀门号'],['flange','法兰表','法兰编号']] as const){
    const current=await(await request.get('/api/jobs/'+a.id)).json()
    expect((await request.post(`/api/jobs/${a.id}/components/numbering`,{data:{revision:current.revision,object_type:kind,enabled:true}})).ok()).toBe(true)
    const table=await(await request.post('/api/workspace/export',{data:{scope:{project_id:project.id,kind:'pipelines',job_ids:[a.id]},kind}})).body()
    const edit="import csv,io,sys;rows=list(csv.DictReader(io.StringIO(sys.stdin.buffer.read().decode('utf-8-sig'))));rows=rows[:1];assert rows;s=io.StringIO(newline='');rows[0][sys.argv[1]]='EXT-'+sys.argv[2];w=csv.DictWriter(s,rows[0].keys());w.writeheader();w.writerows(rows);sys.stdout.buffer.write(s.getvalue().encode('utf-8-sig'))"
    const file=execFileSync(python,['-B','-c',edit,column,kind],{input:table,env:{...process.env,PYTHONIOENCODING:'utf-8'},windowsHide:true})
    await page.getByRole('button',{name:'导入表格',exact:true}).click();await dialog.getByLabel('表格类型',{exact:true}).selectOption(kind)
    await dialog.getByLabel('CSV／TSV 文件',{exact:true}).setInputFiles({name:kind+'.csv',mimeType:'text/csv',buffer:file});await dialog.getByRole('button',{name:'预览校验',exact:true}).click();await expect(dialog).toContainText('匹配 1 条管线')
    await dialog.getByRole('button',{name:'覆盖导入',exact:true}).click();await expect(dialog).toHaveCount(0)
    const objects=await(await request.get(`/api/jobs/${a.id}/components?object_type=${kind}`)).json();expect(objects.total).toBe(1);expect(objects.items[0].number).toBe('EXT-'+kind)
  }
  await runScopeAction(page,request,'生成图纸')
  job=await(await request.get('/api/jobs/'+a.id)).json();expect(job.result.component_annotations).toBe(3)
})

test('segmentation progress dialog exports error CSV and stays available after completion',async({page,request},info)=>{
  const {project,zone}=await seed(page,request)
  const python=path.resolve('../backend/.venv/Scripts/python.exe')
  const data=execFileSync(python,['-B','-c',"from tests.fixtures import idf;import sys;sys.stdout.buffer.write(idf(length=25000).replace(b'TEST',b'SEG-UNKNOWN').replace(b'CS',b'ZZ'))"],{cwd:path.resolve('../backend'),windowsHide:true})
  await source(request,project.id,zone.id,'SEG-UNKNOWN',data)
  await page.goto('/');await page.getByRole('button',{name:`ZONE ${zone.name}`,exact:true}).click()
  const pipeline = 'LONG-PIPE-' + '1234567890'.repeat(10)
  let checkedOperation: string | undefined
  let showLongPipeline = true
  await page.route('**/api/workspace/operations**',async route => {
    const response = await route.fetch()
    const operation = await response.json()
    if (route.request().method()==='POST' && operation?.action==='segment') checkedOperation = operation.id
    if (showLongPipeline && checkedOperation && operation?.id===checkedOperation) {
      await route.fulfill({response,json:{...operation,status:'running',current_pipeline:pipeline}})
    } else {
      await route.fulfill({response})
    }
  })
  await page.getByRole('button',{name:'管线分段',exact:true}).click()
  const dialog=page.getByRole('dialog');await expect(dialog.getByRole('heading',{name:'管线分段进度',exact:true})).toBeVisible();await expect(dialog.getByRole('progressbar',{name:'范围操作进度',exact:true})).toBeVisible()
  await page.setViewportSize({width:390,height:844})
  await expect(dialog.getByText(`当前管线 ${pipeline}`,{exact:true})).toBeVisible()
  const fits = await dialog.evaluate(element => {
    const bounds = element.getBoundingClientRect()
    return [...element.querySelectorAll('[role=progressbar], [data-slot=dialog-footer], .scope-operation-progress p:last-child')].every(child => {
      const rect = child.getBoundingClientRect()
      return rect.left >= bounds.left - 1 && rect.right <= bounds.right + 1 && child.scrollWidth <= child.clientWidth + 1
    })
  })
  expect(fits).toBe(true)
  showLongPipeline = false
  await page.setViewportSize({width:1487,height:1058})
  await expect(dialog.getByText('成功 0 · 失败 1',{exact:true})).toBeVisible();await expect(dialog.getByRole('button',{name:'完成',exact:true})).toBeVisible()
  const download=page.waitForEvent('download')
  await dialog.getByRole('button',{name:'下载错误清单',exact:true}).click()
  const file=await download
  expect(file.suggestedFilename()).toBe('材质错误清单.csv')
  expect(await fs.readFile((await file.path())!, 'utf8')).toContain('SEG-UNKNOWN,P-ZZ,')
  await page.screenshot({path:info.outputPath('segmentation-progress.png'),animations:'disabled'});await dialog.getByRole('button',{name:'完成',exact:true}).click()
  await page.getByRole('button',{name:'查看进度',exact:true}).click();await expect(dialog.getByText('已处理 1/1 条管线',{exact:true})).toBeVisible()
})
