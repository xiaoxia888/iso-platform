import {test,expect,type APIRequestContext,type Page} from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import {execFileSync} from 'node:child_process'
import {isolatedProject} from './helpers'

async function idle(request:APIRequestContext,id:string){
  await expect.poll(async()=>(await(await request.get(`/api/workspace/operations/${id}`)).json()).status,{timeout:120000}).not.toMatch(/^(queued|running)$/)
  return (await request.get(`/api/workspace/operations/${id}`)).json()
}

async function action(page:Page,request:APIRequestContext,name:string){
  const pending=page.waitForResponse(r=>r.url().endsWith('/api/workspace/operations')&&r.request().method()==='POST')
  await page.getByRole('button',{name,exact:true}).click()
  const response=await pending;expect(response.status(),await response.text()).toBe(202)
  const operation=await response.json();await idle(request,operation.id)
  await page.getByRole('dialog').getByRole('button',{name:'完成',exact:true}).click()
  await expect(page.getByRole('button',{name:'生成图纸',exact:true})).toBeEnabled()
  return (await request.get(`/api/workspace/operations/${operation.id}`)).json()
}

async function seed(page:Page,request:APIRequestContext){
  const project=await isolatedProject(page,request)
  const site=(await(await request.get(`/api/drawing-tree/sites?project_id=${project.id}`)).json()).items[0]
  const z1=(await(await request.get(`/api/drawing-tree/sites/${site.id}/zones`)).json()).items[0]
  const z2=await(await request.post('/api/drawing-tree/zones',{data:{site_id:site.id,name:'UNIT-02'}})).json()
  return {project,site,z1,z2}
}

test('tree scopes run across batches, subset selection stays visible, and exports follow selection',async({page,request},info)=>{
  const {project,site,z1,z2}=await seed(page,request)
  const files=await fs.readdir(path.resolve('../examples/100-B-2'))
  for(const [zone,name] of [[z1,'SCOPE-A'],[z1,'SCOPE-B'],[z2,'SCOPE-C']] as const){
    const form=new FormData();form.set('mode','paired');form.set('project_id',project.id);form.set('zone_id',zone.id)
    for(const file of files.filter(name=>/\.(idf|plt|hit|pdf)$/i.test(name))){
      let data=await fs.readFile(path.resolve('../examples/100-B-2',file));if(/\.idf$/i.test(file))data=Buffer.from(data.toString('latin1').replaceAll('100-B-2',name),'latin1')
      form.append('files',new Blob([data]),file)
    }
    const response=await fetch(test.info().project.use.baseURL+'/api/tasks',{method:'POST',body:form});expect(response.status).toBe(201)
  }
  const errors:string[]=[];page.on('pageerror',error=>errors.push(error.message))
  await page.setViewportSize({width:1366,height:768});await page.goto('/')
  await page.getByRole('button',{name:`SITE ${site.name}`,exact:true}).click()
  const overview=page.getByLabel('所选范围管线',{exact:true})
  await expect(overview.locator('tbody tr')).toHaveCount(3)
  await page.getByRole('button',{name:'清除勾选',exact:true}).click()
  await overview.getByLabel('勾选管线 SCOPE-A',{exact:true}).check()
  await overview.getByLabel('勾选管线 SCOPE-C',{exact:true}).check()
  await expect(overview.locator('tbody tr')).toHaveCount(3)
  await expect(page.getByText('已勾选 2 条管线',{exact:true})).toBeVisible()
  await page.getByRole('button',{name:'专项标注',exact:true}).click()
  const pending=page.waitForResponse(r=>r.url().endsWith('/api/workspace/operations')&&r.request().method()==='POST')
  await page.getByRole('menuitem',{name:'生成／更新支架编号',exact:true}).click()
  const operation=await(await pending).json();expect(operation.progress.total).toBe(2);await idle(request,operation.id)
  await page.getByRole('dialog').getByRole('button',{name:'完成',exact:true}).click()
  await expect(page.getByRole('button',{name:'生成图纸',exact:true})).toBeEnabled()
  await page.getByRole('button',{name:'导出',exact:true}).click()
  const download=page.waitForEvent('download');await page.getByRole('menuitem',{name:'焊口表（CSV）',exact:true}).click()
  const output=await download;const csv=await fs.readFile((await output.path())!,'utf8')
  expect(csv).toContain('SCOPE-A');expect(csv).toContain('SCOPE-C');expect(csv).not.toContain('SCOPE-B')
  await page.getByRole('button',{name:`ZONE ${z1.name}`,exact:true}).click()
  const segmented=await action(page,request,'管线分段');expect(segmented.progress.total).toBe(2)
  await page.getByRole('button',{name:`SITE ${site.name}`,exact:true}).click()
  await action(page,request,'焊口编号')
  const drawn=await action(page,request,'生成图纸');expect(drawn.progress.success).toBe(3)
  await expect(page.getByRole('radio',{name:'正常 3',exact:true})).toBeVisible()
  await page.screenshot({path:info.outputPath('site-scope.png'),animations:'disabled'})
  await page.setViewportSize({width:390,height:844})
  await expect(page.getByRole('button',{name:'生成图纸',exact:true})).toBeVisible()
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
  await page.screenshot({path:info.outputPath('site-scope-mobile.png'),fullPage:true,animations:'disabled'})
  expect(errors).toEqual([])
})

test('material segmentation exports one workbook then reruns with latest materials',async({page,request},info)=>{
  const {project,site,z1}=await seed(page,request)
  const python=path.resolve('../backend/.venv/Scripts/python.exe')
  const token='QA'+Date.now().toString(36).toUpperCase()
  const data=execFileSync(python,['-B','-c',"from tests.fixtures import idf,text;import sys;v=sys.argv[1];s=idf(length=25000).decode('ascii').replace('TEST','MAT-UNKNOWN').replace(text(-20,'P-CS'),text(-20,'P-'+v)).replace(text(-21,'PIPE CS BW'),text(-21,'PIPE '+v+' BW'));sys.stdout.buffer.write(s.encode('ascii'))",token],{cwd:path.resolve('../backend')})
  const plot=execFileSync(python,['-B','-c',"from tests.fixtures import plt;import sys;sys.stdout.buffer.write(plt())"],{cwd:path.resolve('../backend')})
  const form=new FormData();Object.entries({mode:'paired',project_id:project.id,zone_id:z1.id}).forEach(([k,v])=>form.set(k,v))
  form.append('files',new Blob([data]),'MAT-UNKNOWN.idf');form.append('files',new Blob([plot]),'MAT-UNKNOWN_Sht_1.plt');form.append('files',new Blob(["20 30 =1/1 'WELD'\n"]),'MAT-UNKNOWN_Sht_1.hit')
  const imported=await(await fetch(test.info().project.use.baseURL+'/api/tasks',{method:'POST',body:form})).json()
  const jobId=imported.pipelines[0].id
  await page.goto('/');await page.getByRole('button',{name:`ZONE ${z1.name}`,exact:true}).click()
  const draw=await action(page,request,'生成图纸');expect(draw.progress.success).toBe(1)
  const segmented=await action(page,request,'管线分段');expect(segmented.progress.failed).toBe(1)
  await page.getByRole('button',{name:'材质错误清单',exact:true}).click()
  const dialog=page.getByRole('dialog');await expect(dialog.getByText('P-'+token,{exact:true})).toBeVisible()
  const downloading=page.waitForEvent('download');await dialog.getByRole('button',{name:'导出错误清单.xlsx',exact:true}).click()
  const book=await downloading;expect(book.suggestedFilename()).toBe('材质错误清单.xlsx')
  const saved=info.outputPath('material-errors.xlsx');await book.saveAs(saved)
  const sheetCount=execFileSync(python,['-B','-c',"import zipfile,sys;from xml.etree import ElementTree as E;z=zipfile.ZipFile(sys.argv[1]);print(len(E.fromstring(z.read('xl/workbook.xml')).findall('.//{*}sheet')))",saved],{encoding:'utf8'})
  expect(sheetCount.trim()).toBe('1')
  await page.screenshot({path:info.outputPath('material-error-list.png'),animations:'disabled'})
  await dialog.getByRole('button',{name:'维护材质库',exact:true}).click()
  const material=await request.post('/api/materials',{data:{name:token,group:'CS',aliases:[token],patterns:[],codes:[],description:'测试后维护的材质',enabled:true}})
  expect(material.status()).toBe(201)
  await page.getByRole('button',{name:'出图工作台',exact:true}).click()
  const retry=await action(page,request,'管线分段');expect(retry.progress.success).toBe(1)
  const job=await(await request.get(`/api/jobs/${jobId}`)).json();expect(job.pipe_cuts.count).toBe(2);expect(job.segmentation.issue_count).toBe(0)
})

test('one hundred IDFs show real import progress',async({page,request},info)=>{
  test.setTimeout(180000)
  const {site,z1}=await seed(page,request)
  const original=await fs.readFile(path.resolve('../examples/100-B-2/100-B-2.idf'))
  await page.goto('/');await page.getByRole('button',{name:`ZONE ${z1.name}`,exact:true}).click()
  await page.getByRole('button',{name:'导入 IDF',exact:true}).click()
  await page.getByLabel('源文件',{exact:true}).setInputFiles(Array.from({length:100},(_,i)=>({name:`IMPORT-${i}.idf`,mimeType:'application/octet-stream',buffer:Buffer.from(original.toString('latin1').replaceAll('100-B-2',`IMPORT-${i}`),'latin1')})))
  const response=page.waitForResponse(r=>r.url().endsWith('/api/tasks')&&r.request().method()==='POST',{timeout:120000})
  await page.getByRole('button',{name:'导入管线',exact:true}).click()
  await expect(page.getByRole('progressbar',{name:'导入进度',exact:true})).toBeVisible()
  await expect(page.locator('.import-progress')).toContainText(/(校验 IDF|导入管线) \d+\/100/)
  await page.screenshot({path:info.outputPath('import-progress.png'),animations:'disabled'})
  const result=await(await response).json();expect(result.report.imported).toBe(100)
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await page.getByRole('button',{name:`SITE ${site.name}`,exact:true}).click()
  await expect(page.getByLabel('范围管线分页',{exact:true})).toContainText('共 100 条')
})
