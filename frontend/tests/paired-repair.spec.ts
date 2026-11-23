import {taskFromResponse,runScopeAction} from './helpers'
import {test,expect} from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import {execFileSync} from 'node:child_process'
import {isolatedProject} from './helpers'

const fixture=path.resolve('../backend/tests/data/pdms_export')
const files=(pages:number[])=>[path.join(fixture,'40-B-10.idf'),...pages.flatMap(n=>['plt','hit'].map(ext=>path.join(fixture,`40-B-10_Sht_${n}.${ext}`)))]

test('supplementing native plot pages preserves edits and ignores project drawing template',async({page,request},info)=>{
  await page.setViewportSize({width:1366,height:768})
  const project=await isolatedProject(page,request)
  const configured=await request.put(`/api/profiles/${project.profile_id}`,{data:{name:project.name,description:project.description,
    enabled:true,revision:project.revision,drawing_template:'standard-a3',
    rules:{...project.rules,cs_length_m:1000,ss_length_m:1000,prefixes:{...project.rules.prefixes,sw:'C'}}}})
  expect(configured.ok(),await configured.text()).toBe(true)
  await page.goto('/')
  await page.getByRole('button',{name:'导入 IDF',exact:true}).first().click()
  await page.getByRole('radio',{name:'IDF + PLT + HIT',exact:true}).click()
  await expect(page.getByText('配齐每页 PLT／HIT，沿用原图框；不完整的管线列入失败清单。',{exact:true})).toBeVisible()
  await page.locator('#source-files').setInputFiles(files([1]))
  const creating=page.waitForResponse(r=>r.url().endsWith('/api/tasks') && r.request().method()==='POST')
  await page.getByRole('button',{name:'导入管线',exact:true}).click()
  const task=await taskFromResponse(await creating),id=task.pipelines[0].id
  let job=await(await request.get(`/api/jobs/${id}`)).json()
  await expect(page.getByText('配套图页可能不完整',{exact:true})).toBeVisible()
  await expect(page.locator('.job-context')).toContainText('沿用上传图纸')
  await expect(page.locator('.job-context')).not.toContainText('通用 A3')
  const first=job.welds[0].weld_id
  expect((await request.patch(`/api/jobs/${id}/welds/${first}`,{data:{revision:job.revision,number:'PAIR-88',classification:'field'}})).ok()).toBe(true)
  await page.reload()
  const updating=page.waitForResponse(r=>r.url().endsWith(`/api/jobs/${id}/paired-inputs`) && r.request().method()==='POST')
  await page.locator('#paired-page-files').setInputFiles(files([2,3]).slice(1))
  expect((await updating).ok()).toBe(true)
  await expect(page.getByText('配套图页可能不完整',{exact:true})).toHaveCount(0)
  job=await(await request.get(`/api/jobs/${id}`)).json()
  expect(job.summary.located).toBe(26);expect(job.pages).toHaveLength(3)
  expect(job.welds.find((r:{weld_id:string})=>r.weld_id===first).number).toBe('PAIR-88')
  await page.getByRole('tab',{name:'图纸预览',exact:true}).click()
  await runScopeAction(page,request,'生成图纸')
  job=await(await request.get(`/api/jobs/${id}`)).json()
  expect(job.result.annotated,job.error).toBe(26)
  await expect(page.getByRole('combobox',{name:'预览内容',exact:true})).toHaveValue('annotated')
  const snapshot=await(await request.get(`/api/jobs/${id}/files/snapshot.json`)).json()
  expect(snapshot.layout_source).toBe('uploaded-plt');expect(snapshot.drawing_template).toBeNull()
  const pdf=info.outputPath('paired-native.pdf')
  await fs.writeFile(pdf,await(await request.get(`/api/jobs/${id}/files/drawing.pdf`)).body())
  const python="import sys,json,pymupdf;d=pymupdf.open(sys.argv[1]);print(json.dumps({'pages':len(d),'width':d[0].rect.width,'labels':[s['text'].strip() for p in d for b in p.get_text('dict')['blocks'] if 'lines' in b for l in b['lines'] for s in l['spans']]}))"
  const actual=JSON.parse(execFileSync(path.resolve('../backend/.venv/Scripts/python.exe'),['-B','-c',python,pdf],{encoding:'utf-8',windowsHide:true}))
  expect(actual.pages).toBe(3);expect(actual.width).toBeCloseTo(594.2*72/25.4,1)
  expect(actual.labels.sort()).toEqual(job.welds.map((r:{number:string})=>r.number).sort())
  await fs.writeFile(info.outputPath('paired-verification.json'),JSON.stringify({job,snapshot,actual},null,2))
  await page.screenshot({path:info.outputPath('paired-native.png'),animations:'disabled'})
  await page.getByRole('tab',{name:'焊口表',exact:true}).click()
  await page.getByRole('row').filter({has:page.getByRole('button',{name:'编辑焊口 PAIR-88',exact:true})}).getByRole('button',{name:'定位',exact:true}).click()
  await expect(page.getByRole('combobox',{name:'预览内容',exact:true})).toHaveValue('native')
})

test('a job with no HIT positions keeps its preview and publishes no empty annotation PDF',async({page,request},info)=>{
  const project=await isolatedProject(page,request)
  await page.goto('/')
  const uploaded=await page.evaluate(async data=>{
    const body=new FormData();body.set('mode','paired');body.set('project_id',data.project)
    for(const file of data.files)body.append('files',new Blob([new Uint8Array(file.data)]),file.name)
    const response=await fetch('/api/jobs',{method:'POST',body})
    return {status:response.status,job:await response.json()}
  },{project:project.id,files:[
    {name:'40-B-10.idf',data:Array.from(await fs.readFile(files([1])[0]))},
    {name:'40-B-10_Sht_1.plt',data:Array.from(await fs.readFile(files([1])[1]))},
    {name:'40-B-10_Sht_1.hit',data:[]}]})
  expect(uploaded.status).toBe(201)
  const job=uploaded.job
  await page.reload()
  await runScopeAction(page,request,'生成图纸')
  await expect.poll(async()=>(await(await request.get(`/api/jobs/${job.id}`)).json()).status).toBe('failed')
  await page.getByLabel('管线提示摘要',{exact:true}).getByRole('button',{name:'提示详情',exact:true}).click()
  await expect(page.getByRole('dialog',{name:'管线提示',exact:true})).toContainText('全部未定位，未发布只有底图')
  await page.getByRole('dialog',{name:'管线提示',exact:true}).getByRole('button',{name:'关闭',exact:true}).click()
  await page.getByRole('tab',{name:'图纸预览',exact:true}).click()
  await expect(page.getByRole('img',{name:/40-B-10 第 1 页原图/})).toBeVisible()
  const saved=await(await request.get(`/api/jobs/${job.id}`)).json()
  expect(saved.result).toBeNull();expect(saved.artifacts).toEqual([])
  await page.screenshot({path:info.outputPath('paired-missing-hits.png'),animations:'disabled'})
})
