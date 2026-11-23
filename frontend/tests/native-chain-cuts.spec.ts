import {test,expect} from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import {execFileSync} from 'node:child_process'
import {isolatedProject,configureCurrentProject,runScopeAction} from './helpers'

test('changing stock length to one metre creates and draws every cut on an original paired run',async({page,request},info)=>{
  test.setTimeout(120000)
  const errors:string[]=[];page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
  const project=await isolatedProject(page,request)
  const catalogue=await(await request.get('/api/materials')).json()
  const material=catalogue.items.find((r:any)=>r.name==='304L')
  expect((await request.put(`/api/materials/${material.id}`,{data:{...Object.fromEntries(Object.entries(material).filter(([k])=>['name','group','description','aliases','patterns','codes','enabled','revision'].includes(k))),aliases:[...new Set([...material.aliases,'S30403'])]}})).ok()).toBe(true)
  const site=(await(await request.get(`/api/drawing-tree/sites?project_id=${project.id}`)).json()).items[0]
  const zone=(await(await request.get(`/api/drawing-tree/sites/${site.id}/zones`)).json()).items[0]
  const root=path.resolve('../backend/tests/data/native_branch_chain'),form=new FormData()
  Object.entries({mode:'paired',project_id:project.id,zone_id:zone.id}).forEach(([k,v])=>form.set(k,v))
  for(const name of ['pipe.idf','pipe_Sht_1.plt','pipe_Sht_1.hit'])form.append('files',new Blob([await fs.readFile(path.join(root,name))]),name)
  const response=await fetch(test.info().project.use.baseURL+'/api/tasks',{method:'POST',body:form});expect(response.status,await response.clone().text()).toBe(201)
  const key=(await response.json()).pipelines[0].id
  await page.setViewportSize({width:1366,height:900});await page.goto('/')
  await expect(page).toHaveTitle('管道出图工作台');await expect(page.locator('vite-error-overlay')).toHaveCount(0)
  await page.getByRole('button',{name:`ZONE ${zone.name}`,exact:true}).click()
  await page.getByLabel('模型结构树',{exact:true}).getByRole('button',{name:'50-PW-88101-202-20',exact:true}).click()
  await expect(page.getByLabel('50-PW-88101-202-20 任务详情',{exact:true})).toBeVisible()
  await configureCurrentProject(page, '管线分段')
  await page.getByLabel('CS 分段长度',{exact:true}).fill('1');await page.getByLabel('SS 分段长度',{exact:true}).fill('1')
  await page.getByRole('button',{name:'保存配置',exact:true}).click();await expect(page.getByRole('dialog')).toHaveCount(0)
  await page.getByRole('button',{name:'出图工作台',exact:true}).click()
  const operation=await runScopeAction(page,request,'管线分段');expect(operation.progress.success).toBe(1)
  await expect(page.getByLabel('切管口定位',{exact:true})).toContainText('已定位 25 / 未定位 0')
  await runScopeAction(page,request,'焊口编号')
  const drawing=await runScopeAction(page,request,'生成图纸');expect(drawing.progress.success).toBe(1)
  const job=await(await request.get(`/api/jobs/${key}`)).json()
  expect(job.welds.filter((r:any)=>r.source==='split')).toHaveLength(25)
  expect(job.welds.filter((r:any)=>r.source==='split').every((r:any)=>r.location_status==='located')).toBe(true)
  expect(job.annotation_summary.inferred).toBe(0)
  await expect(page.locator('.weld-table-scroll')).not.toContainText('推算待复核')
  expect(job.result.annotated).toBe(43);expect(job.summary.located).toBe(43)
  const pdf=info.outputPath('one-metre-native-run.pdf');await fs.writeFile(pdf,await(await request.get(`/api/jobs/${key}/files/drawing.pdf`)).body())
  const text=execFileSync(path.resolve('../backend/.venv/Scripts/python.exe'),['-B','-c',"import pymupdf,sys,json;d=pymupdf.open(sys.argv[1]);print(json.dumps([line.strip() for p in d for line in p.get_text().splitlines() if line.strip()]))",pdf],{encoding:'utf8',windowsHide:true})
  expect(JSON.parse(text).sort()).toEqual(job.welds.map((r:any)=>r.number).sort())
  await page.getByRole('tab',{name:'图纸预览',exact:true}).click()
  await expect(page.getByRole('combobox',{name:'预览内容',exact:true})).toHaveValue('annotated')
  await page.screenshot({path:info.outputPath('one-metre-native-run.png'),animations:'disabled'})
  await page.setViewportSize({width:390,height:844})
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
  await expect(page.getByLabel('切管口定位',{exact:true})).toContainText('25 / 未定位 0')
  await page.screenshot({path:info.outputPath('one-metre-mobile.png'),fullPage:true,animations:'disabled'})
  expect(errors).toEqual([])
})
