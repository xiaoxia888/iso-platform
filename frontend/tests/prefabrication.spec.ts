import {taskFromResponse} from './helpers'
import {test,expect,type Page,type APIRequestContext} from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import {execFileSync} from 'node:child_process'
import {isolatedProject,configureCurrentProject} from './helpers'

async function run(page:Page,request:APIRequestContext,taskId:string,action:'classify'|'parse'|'draw') {
  const label={classify:'划分 S/F 口',parse:'解析 IDF',draw:'生成图纸'}[action]
  const response=page.waitForResponse(r=>r.url().endsWith(`/api/tasks/${taskId}/${action}`)&&r.request().method()==='POST')
  await page.getByRole('button',{name:label,exact:true}).click()
  expect((await response).ok()).toBe(true)
  await expect.poll(async()=>(await(await request.get(`/api/tasks/${taskId}`)).json()).status,{timeout:60_000}).not.toMatch(/^(queued|parsing|drawing|classifying)$/)
}

test('project prefabrication settings persist with inclusive DN threshold on desktop and mobile',async({page,request},info)=>{
  await isolatedProject(page,request)
  await page.setViewportSize({width:1366,height:768})
  await page.goto('/')
  await configureCurrentProject(page,'预制管段划分')
  await expect(page.getByLabel('小管径预制规则',{exact:true})).toHaveValue('exclude')
  await expect(page.getByLabel('不预制管径上限 DN',{exact:true})).toHaveValue('50')
  await expect(page.getByText('DN ≤ 50 不预制（含本数）。',{exact:true})).toBeVisible()
  await page.getByLabel('不预制管径上限 DN',{exact:true}).fill('80')
  await page.getByRole('button',{name:'保存配置',exact:true}).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await page.getByRole('row').filter({has:page.getByText('当前项目绑定',{exact:true})}).getByRole('button',{name:/^编辑配置 /}).click()
  await page.getByRole('tab',{name:'预制管段划分',exact:true}).click()
  await expect(page.getByLabel('不预制管径上限 DN',{exact:true})).toHaveValue('80')
  await page.screenshot({path:info.outputPath('prefabrication-project.png')})
  await page.setViewportSize({width:390,height:844})
  await expect(page.getByRole('button',{name:'保存配置',exact:true})).toBeInViewport()
  await page.getByLabel('小管径预制规则',{exact:true}).selectOption('all')
  await expect(page.getByLabel('不预制管径上限 DN',{exact:true})).toHaveCount(0)
  await expect(page.getByText('所有管径参与预制判断；设备口、调节口等仍由算法划分为安装口。',{exact:true})).toBeVisible()
  await page.screenshot({path:info.outputPath('prefabrication-mobile.png')})
})

test('classify button persists manual edits, updates S/F in CSV and PDF, and survives reparse',async({page,request},info)=>{
  const errors:string[]=[];page.on('pageerror',error=>errors.push(error.message))
  const project=await isolatedProject(page,request)
  const response=await request.put(`/api/profiles/${project.profile_id}`,{data:{name:project.name,enabled:true,
    revision:project.revision,drawing_template:'source',rules:{...project.rules,cs_length_m:1000,ss_length_m:1000},
    prefabrication:{small_bore_mode:'all',small_bore_dn:50}}})
  expect(response.ok()).toBe(true)
  await page.goto('/')
  const created=page.waitForResponse(r=>r.url().endsWith('/api/tasks')&&r.request().method()==='POST')
  await page.getByRole('button',{name:'导入 IDF',exact:true}).first().click()
  await page.getByRole('radio',{name:'IDF + PLT + HIT',exact:true}).click()
  const fixture=path.resolve('../backend/tests/data/pdms_export')
  await page.locator('#source-files').setInputFiles([path.join(fixture,'40-B-10.idf'),...[1,2,3].flatMap(n=>['plt','hit'].map(ext=>path.join(fixture,`40-B-10_Sht_${n}.${ext}`)))])
  await page.getByRole('button',{name:'导入管线',exact:true}).click()
  const task=await taskFromResponse(await created),id=task.pipelines[0].id
  await run(page,request,task.id,'classify')
  let job=await(await request.get(`/api/jobs/${id}`)).json()
  expect(job.prefabrication_result.shop).toBeGreaterThan(0);expect(job.prefabrication_result.field).toBeGreaterThan(0)
  await expect(page.getByLabel('预制划分结果',{exact:true})).toContainText('S 预制口')
  const first=job.welds[0]
  await page.getByRole('button',{name:`编辑焊口 ${first.number}`,exact:true}).click()
  await page.getByLabel('焊口编号',{exact:true}).fill('SF-MANUAL-88')
  await page.getByLabel('预制／安装',{exact:true}).selectOption('field')
  await page.getByRole('button',{name:'保存焊口',exact:true}).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await run(page,request,task.id,'classify')
  job=await(await request.get(`/api/jobs/${id}`)).json()
  expect(job.welds.find((w:{weld_id:string})=>w.weld_id===first.weld_id).number).toBe('SF-MANUAL-88')
  const expected=job.welds.map((w:{weld_id:string;classification:string;number:string})=>({id:w.weld_id,type:w.classification,number:w.number}))
  await run(page,request,task.id,'parse')
  job=await(await request.get(`/api/jobs/${id}`)).json()
  expect(job.welds.map((w:{weld_id:string;classification:string;number:string})=>({id:w.weld_id,type:w.classification,number:w.number}))).toEqual(expected)
  await run(page,request,task.id,'draw')
  job=await(await request.get(`/api/jobs/${id}`)).json()
  expect(job.result.annotated,job.error).toBe(26)
  for(const weld of job.welds)if(weld.number_source!=='manual')expect(weld.number).toMatch(weld.classification==='shop'?/S$/:/F$/)
  const csv=await(await request.get(`/api/jobs/${id}/welds.csv`)).text()
  expect(csv).toContain('SF-MANUAL-88')
  const pdf=info.outputPath('prefabrication.pdf');await fs.writeFile(pdf,await(await request.get(`/api/jobs/${id}/files/drawing.pdf`)).body())
  const script="import json,sys,pymupdf;d=pymupdf.open(sys.argv[1]);print(json.dumps([s['text'].strip() for p in d for b in p.get_text('dict')['blocks'] if 'lines' in b for l in b['lines'] for s in l['spans']]))"
  const labels=JSON.parse(execFileSync(path.resolve('../backend/.venv/Scripts/python.exe'),['-B','-c',script,pdf],{encoding:'utf-8',windowsHide:true}))
  expect(labels.sort()).toEqual(job.welds.map((w:{number:string})=>w.number).sort())
  const snapshot=await(await request.get(`/api/jobs/${id}/files/snapshot.json`)).json()
  expect(snapshot.prefabrication.version).toBe('prefab-260818-v1')
  await page.getByRole('tab',{name:'图纸预览',exact:true}).click()
  await page.screenshot({path:info.outputPath('prefabrication-drawing.png')})
  await fs.writeFile(info.outputPath('verification.json'),JSON.stringify({job,snapshot,labels},null,2))
  expect(errors).toEqual([])
})

test('IDF classification survives real PDMS restoration with physical stock cuts',async({page,request},info)=>{
  test.setTimeout(180_000)
  const source=process.env.PDMS_ISO_E3D_IDF
  test.skip(!source || process.env.PDMS_ISO_TEST_ENGINE!=='1')
  const project=await isolatedProject(page,request)
  const configured=await request.put(`/api/profiles/${project.profile_id}`,{data:{name:project.name,revision:project.revision,
    rules:{...project.rules,cs_length_m:.5,ss_length_m:.5,shop_suffix:'S',field_suffix:'F',pipe_split_number_mode:'sequence'},
    prefabrication:{small_bore_mode:'all',small_bore_dn:50},drawing_template:'standard-a2',enabled:true}})
  expect(configured.ok(),await configured.text()).toBe(true)
  await page.goto('/')
  await page.getByRole('button',{name:'导入 IDF',exact:true}).first().click()
  await page.locator('#source-files').setInputFiles(source!)
  const created=page.waitForResponse(r=>r.url().endsWith('/api/tasks')&&r.request().method()==='POST')
  await page.getByRole('button',{name:'导入管线',exact:true}).click()
  const task=await taskFromResponse(await created),id=task.pipelines[0].id
  await run(page,request,task.id,'classify')
  let job=await(await request.get(`/api/jobs/${id}`)).json()
  expect(job.status,job.error).not.toBe('failed')
  expect(job.generated_inputs || []).toHaveLength(0)
  const classifications=new Map(job.welds.map((w:{weld_id:string;classification:string})=>[w.weld_id,w.classification]))
  expect(job.welds.some((w:{source:string})=>w.source==='split')).toBe(true)
  await run(page,request,task.id,'draw')
  job=await(await request.get(`/api/jobs/${id}`)).json()
  expect(job.status,job.error).not.toBe('failed')
  expect(job.result.unresolved).toBe(0);expect(job.result.pipe_cuts.native).toBe(true)
  for(const row of job.welds){expect(row.classification).toBe(classifications.get(row.weld_id));expect(row.number).toMatch(row.classification==='shop'?/S$/:/F$/)}
  await fs.writeFile(info.outputPath('native-prefabrication.json'),JSON.stringify(job,null,2))
  await fs.writeFile(info.outputPath('native-prefabrication.pdf'),await(await request.get(`/api/jobs/${id}/files/drawing.pdf`)).body())
})
