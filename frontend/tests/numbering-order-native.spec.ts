import {taskFromResponse} from './helpers'
import { test, expect } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { execFileSync } from 'node:child_process'
import { configureCurrentProject, isolatedProject } from './helpers'

test('project offers both numbering orders within one desktop screen and persists the choice', async ({page,request},info) => {
  await page.setViewportSize({width:1366,height:768})
  const project=await isolatedProject(page,request)
  await page.goto('/')
  await configureCurrentProject(page)
  const order=page.getByRole('combobox',{name:'编号顺序',exact:true})
  const typeMode=page.getByRole('combobox',{name:'流水号分组',exact:true})
  const splitMode=page.getByRole('combobox',{name:'分段焊口编号',exact:true})
  const advanced=page.getByText('分段口与补号',{exact:true})
  await expect(order).toHaveValue(project.rules.numbering_order)
  await expect(order).toBeInViewport()
  await expect(typeMode).toBeInViewport()
  await typeMode.selectOption({label:'共用流水号'})
  await advanced.click()
  await expect(splitMode).toBeInViewport()
  await splitMode.selectOption({label:'按管段两端编号'})
  await order.selectOption({label:'主管优先'})
  await expect(typeMode).toHaveAttribute('title','各焊接类型沿用同一个流水号序列。')
  await page.screenshot({path:info.outputPath('numbering-order-project.png'),animations:'disabled'})
  await page.getByRole('button',{name:'保存配置',exact:true}).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const catalogue=await (await request.get('/api/projects')).json()
  const saved=catalogue.items.find((item:{id:string})=>item.id===project.id)
  expect(saved.rules.numbering_order).toBe('main-first')
  expect(saved.rules.weld_type_number_mode).toBe('none')
  expect(saved.rules.pipe_split_number_mode).toBe('pipe-end')
  await configureCurrentProject(page)
  await expect(page.getByRole('combobox',{name:'编号顺序',exact:true})).toHaveValue('main-first')
  await expect(typeMode).toHaveValue('none')
  await advanced.click()
  await expect(splitMode).toHaveValue('pipe-end')
  await page.setViewportSize({width:390,height:844})
  expect(await page.getByRole('dialog').evaluate(element=>element.scrollWidth<=element.clientWidth)).toBe(true)
  await page.getByRole('combobox',{name:'编号顺序',exact:true}).scrollIntoViewIfNeeded()
  await expect(page.getByRole('combobox',{name:'编号顺序',exact:true})).toBeInViewport()
  await page.screenshot({path:info.outputPath('numbering-rule-selects-mobile.png'),animations:'disabled'})
})

test('main-first physical cuts survive manual edits, native drawing and paired replay', async ({page,request},info) => {
  test.setTimeout(180_000)
  const source=process.env.PDMS_ISO_E3D_IDF
  test.skip(!source || process.env.PDMS_ISO_TEST_ENGINE!=='1')
  const project=await isolatedProject(page,request)
  const configured=await request.put(`/api/profiles/${project.profile_id}`,{data:{name:project.name,revision:project.profile_revision,
    rules:{...project.rules,numbering_order:'main-first',cs_length_m:.5,weld_type_number_mode:'none'},drawing_template:'standard-a2',
    id:undefined,created_at:undefined,updated_at:undefined}})
  expect(configured.ok(),await configured.text()).toBe(true)
  await page.goto('/')
  await page.getByRole('button',{name:'导入 IDF',exact:true}).first().click()
  await page.locator('#source-files').setInputFiles(source!)
  const created=page.waitForResponse(response=>response.url().endsWith('/api/tasks') && response.request().method()==='POST')
  await page.getByRole('button',{name:'导入管线',exact:true}).click()
  const task=await taskFromResponse(await created),id=task.pipelines[0].id
  let job=await (await request.get(`/api/jobs/${id}`)).json()
  const root=job.welds.find((row:{kind:string})=>row.kind==='olet')
  const cut=job.welds.find((row:{source:string})=>row.source==='split')
  expect(cut).toBeTruthy()
  for(const [row,number] of [[root,'USER-ROOT-88'],[cut,'USER-CUT-99']]) {
    const changed=await request.patch(`/api/jobs/${id}/welds/${row.weld_id}`,{data:{revision:job.revision,number,classification:'field'}})
    expect(changed.ok()).toBe(true);job=await changed.json()
  }
  await page.reload()
  await page.getByRole('button',{name:'解析 IDF',exact:true}).click()
  await expect.poll(async()=>(await (await request.get(`/api/tasks/${task.id}`)).json()).status).not.toMatch(/^(queued|parsing|drawing)$/)
  await page.getByRole('button',{name:'生成图纸',exact:true}).click()
  await expect.poll(async()=>(await (await request.get(`/api/tasks/${task.id}`)).json()).status,{timeout:90_000}).not.toMatch(/^(queued|parsing|drawing)$/)
  job=await (await request.get(`/api/jobs/${id}`)).json()
  expect(job.status,job.error).not.toBe('failed')
  expect(job.result.unresolved).toBe(0)
  expect(job.result.pipe_cuts).toEqual({count:3,native:true})
  await expect(page.getByLabel('任务文件',{exact:true})).toContainText('IDF 1')
  for(const [row,number] of [[root,'USER-ROOT-88'],[cut,'USER-CUT-99']]) {
    const current=job.welds.find((item:{weld_id:string})=>item.weld_id===row.weld_id)
    expect(current.number).toBe(number);expect(current.classification).toBe('field')
  }
  const zip=info.outputPath('delivery.zip'),pdf=info.outputPath('drawing.pdf'),layout=info.outputPath('layout.json')
  for(const [file,dest] of [['delivery.zip',zip],['drawing.pdf',pdf],['layout.json',layout],['drawing.idf',info.outputPath('drawing.idf')]]) {
    const response=await request.get(`/api/jobs/${id}/files/${file}`);expect(response.ok()).toBe(true)
    await fs.writeFile(dest,await response.body())
  }
  const check="import sys,json,zipfile,pymupdf; from app.parsers.idf import parse_idf; z=zipfile.ZipFile(sys.argv[1]); original=parse_idf(z.read('inputs/source.idf')); modified=parse_idf(z.read('drawing.idf')); report=json.loads(z.read('pipe-cuts.json')); d=pymupdf.open(sys.argv[2]); layout=json.load(open(sys.argv[3],encoding='utf-8')); labels=[''.join(chr(c[0]) for c in s['chars']).strip() for p,m in zip(d,layout) for s in p.get_texttrace()[m['base_text_spans']:]]; print(json.dumps({'before':sum(c.kind=='weld' for c in original.components),'after':sum(c.kind=='weld' for c in modified.components),'report':report,'files':z.namelist(),'labels':labels})); z.extractall(sys.argv[4])"
  const extracted=info.outputPath('unpacked')
  const summary=JSON.parse(execFileSync(path.resolve('../backend/.venv/Scripts/python.exe'),['-B','-c',check,zip,pdf,layout,extracted],{cwd:path.resolve('../backend'),encoding:'utf-8',windowsHide:true}))
  expect(summary.after-summary.before).toBe(3)
  expect(summary.report.native_files_contain_cuts).toBe(true)
  expect(summary.files.filter((name:string)=>name.startsWith('native/') && name.endsWith('.idf'))).toEqual(['native/drawing.idf'])
  expect(summary.files.filter((name:string)=>name.endsWith('.dxf')).length).toBeGreaterThan(0)
  expect(summary.labels.sort()).toEqual(job.welds.map((row:{number:string})=>row.number).sort())
  const nativeNames=(await fs.readdir(path.join(extracted,'inputs'))).filter(name=>/\.(plt|hit|pdf)$/i.test(name))
  const replayResult=await page.evaluate(async ({url,entries})=>{
    const form=new FormData();form.append('mode','paired');form.append('project_id',entries.project)
    for(const file of entries.files)form.append('files',new Blob([new Uint8Array(file.data)]),file.name)
    const response=await fetch(url,{method:'POST',body:form});return {status:response.status,job:await response.json()}
  },{url:'/api/jobs',entries:{project:project.id,files:await Promise.all(['drawing.idf',...nativeNames].map(async name=>({name,data:Array.from(await fs.readFile(path.join(extracted,name==='drawing.idf'?name:path.join('inputs',name))))})))}})
  expect(replayResult.status,JSON.stringify(replayResult.job)).toBe(201)
  expect(replayResult.job.summary.welds).toBe(job.summary.welds)
  expect(replayResult.job.summary.located).toBe(job.summary.welds)
  await fs.writeFile(info.outputPath('native-cut-verification.json'),JSON.stringify({job,summary,replay:replayResult.job},null,2))
  await page.screenshot({path:info.outputPath('native-cut-workspace.png'),animations:'disabled'})
})
