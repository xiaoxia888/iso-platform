import {taskFromResponse} from './helpers'
import {test,expect} from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import {isolatedProject,configureCurrentProject} from './helpers'

const root=path.resolve('../backend/tests/data/project_variants')
async function enable(page:import('@playwright/test').Page){
  await configureCurrentProject(page,'元件编号')
  await expect(page.getByRole('switch')).toHaveCount(0)
  await expect(page.getByLabel('单元号',{exact:true})).toHaveCount(0)
  await page.getByRole('button',{name:'保存配置',exact:true}).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await page.getByRole('button',{name:'出图工作台',exact:true}).click()
}
async function create(page:import('@playwright/test').Page,mode:'ces'|'jindan'){
  await page.getByRole('button',{name:'导入 IDF',exact:true}).first().click()
  if(mode==='ces')await page.getByRole('radio',{name:'IDF + PLT + HIT',exact:true}).click()
  const files=mode==='ces'?['25-CWS-56304-106.idf','25-CWS-56304-106_Sht_1.plt','25-CWS-56304-106_Sht_1.hit'].map(f=>path.join(root,'ces',f)):[path.join(root,'jindan','CWR-12401-350-QHA.idf')]
  await page.locator('#source-files').setInputFiles(files)
  const pending=page.waitForResponse(r=>r.url().endsWith('/api/tasks')&&r.request().method()==='POST')
  await page.getByRole('button',{name:'导入管线',exact:true}).click()
  const response=await pending;expect(response.status()).toBe(201);const task=await taskFromResponse(response)
  await page.getByRole('tab',{name:'元件表',exact:true}).click()
  for(const [kind,label] of [['valve','阀门'],['flange','法兰'],['support','支架']] as const){
    await page.getByRole('combobox',{name:'元件表类型',exact:true}).selectOption(kind)
    const numbered=page.waitForResponse(r=>r.url().endsWith(`/api/tasks/${task.id}/components/numbering`)&&r.request().method()==='POST')
    await page.getByRole('button',{name:`生成${label}编号`,exact:true}).click()
    expect((await numbered).ok()).toBe(true)
    await expect(page.getByRole('button',{name:`取消${label}标注`,exact:true})).toBeEnabled()
  }
  return task
}
async function run(page:import('@playwright/test').Page,request:import('@playwright/test').APIRequestContext,task:{id:string},action:'parse'|'draw'){
  const pending=page.waitForResponse(r=>r.url().endsWith(`/api/tasks/${task.id}/${action}`)&&r.request().method()==='POST')
  await page.getByRole('button',{name:action==='parse'?'解析 IDF':'生成图纸',exact:true}).click()
  expect((await pending).ok()).toBe(true)
  await expect.poll(async()=>(await(await request.get(`/api/tasks/${task.id}`)).json()).status,{timeout:120_000}).not.toMatch(/^(queued|parsing|drawing)$/)
}

test('project switches, support merging, manual edits, pagination and paired PDF share one object identity',async({page,request},info)=>{
  await page.setViewportSize({width:1366,height:768});await isolatedProject(page,request);await page.goto('/')
  await enable(page);const task=await create(page,'ces'),id=task.pipelines[0].id
  await page.getByRole('tab',{name:'元件表',exact:true}).click()
  await page.getByRole('combobox',{name:'元件表类型',exact:true}).selectOption('support')
  const table=page.getByLabel('支架表',{exact:true});await expect(table.locator('tbody tr')).toHaveCount(5)
  await expect(table).toContainText('2 个同位置元件');await expect(page.getByLabel('支架分页',{exact:true})).toBeInViewport()
  const rows=(await(await request.get(`/api/jobs/${id}/components?object_type=support`)).json()).items
  const grouped=rows.find((r:{members:unknown[]})=>r.members.length===2)
  await page.getByRole('button',{name:`编辑支架 ${grouped.number}`,exact:true}).click()
  await page.getByLabel('支架编号',{exact:true}).fill('SP-MANUAL')
  await page.getByRole('button',{name:'保存编号',exact:true}).click();await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(table).toContainText('SP-MANUAL')
  await table.locator('tbody tr').filter({has:page.getByRole('button',{name:'编辑支架 SP-MANUAL',exact:true})}).getByRole('button',{name:'人工定位',exact:true}).click()
  const image=page.getByRole('img',{name:/25-CWS-56304-106 第 1 页原图/});await expect(image).toBeVisible()
  const box=await image.boundingBox();expect(box).not.toBeNull()
  await image.click({position:{x:grouped.location.x_mm/594.2*box!.width,y:(420.2-grouped.location.y_mm)/420.2*box!.height}})
  await expect.poll(async()=>{const row=(await(await request.get(`/api/jobs/${id}/components/object/${grouped.object_id}`)).json());return row.location_status}).toBe('manual')
  await run(page,request,task,'parse');await run(page,request,task,'draw')
  const job=await(await request.get(`/api/jobs/${id}`)).json()
  expect(job.result?.component_annotations,job.error).toBe(7);expect(job.result.annotated).toBe(21);expect(job.result.incomplete).toBe(false)
  expect((await(await request.get(`/api/jobs/${id}/components/object/${grouped.object_id}`)).json()).number).toBe('SP-MANUAL')
  const csv=await(await request.get(`/api/tasks/${task.id}/components/support.csv`)).text()
  expect(csv).toContain('UNIT-01');expect(csv.match(/SP-MANUAL/g)).toHaveLength(1)
  expect((await(await request.get(`/api/tasks/${task.id}/annotation-issues?object_type=support&code=unlocated`)).json()).filtered).toBe(0)
  await page.getByRole('tab',{name:'元件表',exact:true}).click();await expect(table.locator('tbody tr')).toHaveCount(5)
  await page.screenshot({path:info.outputPath('support-desktop.png')})
  await page.setViewportSize({width:390,height:844});await expect(table).toBeVisible()
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
  await page.screenshot({path:info.outputPath('support-mobile.png')})
  await fs.writeFile(info.outputPath('paired-components.pdf'),await(await request.get(`/api/jobs/${id}/files/drawing.pdf`)).body())
  await fs.writeFile(info.outputPath('paired-job.json'),JSON.stringify(job,null,2))
  // A missing component HIT must use the shared exception list and its repair path.
  await page.setViewportSize({width:1366,height:768})
  const hit=(await fs.readFile(path.join(root,'ces','25-CWS-56304-106_Sht_1.hit'),'utf-8')).split(/\r?\n/).filter(line=>!line.includes('=22988/43665 ')).join('\n')
  const current=await(await request.get(`/api/jobs/${id}`)).json()
  const replaced=await page.evaluate(async data=>{const body=new FormData();body.set('revision',String(data.revision));body.append('files',new Blob([data.hit]),'25-CWS-56304-106_Sht_1.hit');const response=await fetch(`/api/jobs/${data.id}/paired-inputs`,{method:'POST',body});return response.status},{id,revision:current.revision,hit})
  expect(replaced).toBe(200);await page.reload()
  const issue=(await(await request.get(`/api/tasks/${task.id}/annotation-issues?object_type=valve&code=unlocated`)).json()).items[0]
  expect(issue.object_type).toBe('valve')
  await page.getByRole('button',{name:/^异常对象 \d+$/,exact:true}).click()
  await page.getByLabel('异常对象类型',{exact:true}).selectOption('valve')
  await page.getByLabel('标注异常类型',{exact:true}).selectOption('unlocated')
  const issues=page.getByLabel('批量标注异常清单',{exact:true});await expect(issues.locator('tbody tr')).toHaveCount(1)
  await issues.getByRole('button',{name:'查看阀门',exact:true}).click()
  await expect(page.getByRole('combobox',{name:'元件表类型',exact:true})).toHaveValue('valve')
  await expect(page.locator('tr[data-focused=true]')).toContainText(issue.number)
  await page.locator('tr[data-focused=true]').getByRole('button',{name:'人工定位',exact:true}).click()
  await expect(page.getByText(`正在定位阀门 ${issue.number}`,{exact:false})).toBeVisible()
})

test('native PDMS places valves, Chengda gasket joints and supports with complete PDF audit',async({page,request},info)=>{
  test.skip(process.env.PDMS_ISO_TEST_ENGINE!=='1');test.setTimeout(180_000)
  await isolatedProject(page,request);await page.goto('/');await enable(page)
  const task=await create(page,'jindan'),id=task.pipelines[0].id
  await run(page,request,task,'draw')
  const job=await(await request.get(`/api/jobs/${id}`)).json()
  expect(job.result?.component_annotations,job.error).toBe(10)
  expect(job.result.annotated).toBe(26);expect(job.result.incomplete).toBe(false)
  const flanges=(await(await request.get(`/api/jobs/${id}/components?object_type=flange`)).json()).items
  const integrated=flanges.filter((r:{pair_kind:string})=>r.pair_kind==='FLANGED-COMPONENT-JOINT')
  expect(integrated).toHaveLength(2)
  for(const row of flanges)expect(row.location).not.toBeNull()
  const withGasket=flanges.filter((r:{cells:Record<string,unknown>})=>r.cells['垫片数量']===1)
  expect(withGasket).toHaveLength(3)
  for(const row of withGasket)expect(row.cells['螺栓数量']).toBe(16)
  const unpaired=flanges.find((r:{target_reference:string})=>r.target_reference==='24615/15360')
  expect(unpaired.cells['垫片数量']).toBe('');expect(unpaired.review_notes.length).toBeGreaterThan(0)
  await page.getByRole('tab',{name:'元件表',exact:true}).click();await page.getByRole('combobox',{name:'元件表类型',exact:true}).selectOption('flange')
  await expect(page.getByLabel('法兰表',{exact:true}).locator('tbody tr')).toHaveCount(4)
  await page.screenshot({path:info.outputPath('flange-native.png')})
  await fs.writeFile(info.outputPath('native-components.pdf'),await(await request.get(`/api/jobs/${id}/files/drawing.pdf`)).body())
  await fs.writeFile(info.outputPath('native-job.json'),JSON.stringify({job,flanges},null,2))
})
