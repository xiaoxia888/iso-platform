import {taskFromResponse} from './helpers'
import { test,expect } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { execFileSync } from 'node:child_process'
import { configureCurrentProject,isolatedProject } from './helpers'

test('twelve order and numbering combinations match real native PDFs and keep manual classifications',async ({page,request},info)=>{
  test.setTimeout(240_000)
  const source=process.env.PDMS_ISO_E3D_IDF
  test.skip(!source || process.env.PDMS_ISO_TEST_ENGINE!=='1')
  await page.setViewportSize({width:1366,height:768})
  await isolatedProject(page,request)
  await page.goto('/')
  await page.getByRole('button',{name:'导入 IDF',exact:true}).first().click()
  await page.locator('#source-files').setInputFiles(source!)
  const created=page.waitForResponse(response=>response.url().endsWith('/api/tasks') && response.request().method()==='POST')
  await page.getByRole('button',{name:'导入管线',exact:true}).click()
  const task=await taskFromResponse(await created);const jobId=task.pipelines[0].id
  const initial=await (await request.get(`/api/jobs/${jobId}`)).json()
  const classified=await request.patch(`/api/jobs/${jobId}/welds/${initial.welds[0].weld_id}`,{data:{revision:initial.revision,classification:'field'}})
  expect(classified.ok()).toBe(true)
  await page.reload()
  let nativeRun=''
  const outputs: {order:string;mode:string;split:string;labels:string[]}[]=[]
  for (const [order,orderLabel] of [['default','默认'],['main-first','主管优先']]) {
  for (const [mode,modeLabel] of [['configured','按类型标记'],['all','按焊接类型'],['none','共用流水号']]) {
    for (const [split,splitLabel] of [['pipe-end','按管段两端编号'],['sequence','沿用流水号']]) {
      await configureCurrentProject(page, '管线分段')
      await page.getByLabel('CS 分段长度',{exact:true}).fill('0.5')
      await page.getByRole('tab', { name: '焊口规则', exact: true }).click()
      await page.getByRole('combobox',{name:'编号顺序',exact:true}).selectOption({label:orderLabel})
      await page.getByText('分段口与补号', { exact: true }).click()
      await expect(page.getByRole('combobox',{name:'分段焊口编号',exact:true})).toBeInViewport()
      await page.getByLabel('对接口标记',{exact:true}).fill('')
      await page.getByLabel('承插口标记',{exact:true}).fill('C')
      await page.getByLabel('螺纹口标记',{exact:true}).fill('G')
      await page.getByLabel('支管口标记',{exact:true}).fill('')
      await page.getByLabel('开口焊标记',{exact:true}).fill('')
      await page.getByRole('combobox',{name:'流水号分组',exact:true}).selectOption({label:modeLabel})
      await page.getByRole('combobox',{name:'分段焊口编号',exact:true}).selectOption({label:splitLabel})
      await page.getByRole('tab',{name:'出图模板',exact:true}).click()
      await page.getByRole('radio',{name:'通用 A2 横向',exact:true}).click()
      await page.getByRole('button',{name:'保存配置',exact:true}).click()
      await expect(page.getByRole('dialog')).toHaveCount(0)
      await page.getByRole('button',{name:'出图工作台',exact:true}).click()
      const parsing=page.waitForResponse(response=>response.url().endsWith(`/api/tasks/${task.id}/parse`) && response.request().method()==='POST')
      await page.getByRole('button',{name:'解析 IDF',exact:true}).click()
      expect((await parsing).ok()).toBe(true)
      await expect.poll(async()=>(await (await request.get(`/api/tasks/${task.id}`)).json()).status).not.toMatch(/^(queued|parsing|drawing)$/)
      const parsed=await (await request.get(`/api/jobs/${jobId}`)).json()
      expect(parsed.status,parsed.error).not.toBe('failed')
      expect(parsed.rules.numbering_order).toBe(order)
      expect(parsed.rules.weld_type_number_mode).toBe(mode);expect(parsed.rules.pipe_split_number_mode).toBe(split)
      const cuts=parsed.welds.filter((row:{source:string})=>row.source==='split')
      expect(cuts.length).toBeGreaterThan(1)
      for (const cut of cuts) {
        if (split==='pipe-end' && cut.endpoint_weld_ids?.length) expect(cut.raw_number).toMatch(/^[^/]+(?:\/[^/]+)?-\d+(?:-\d+)?$/)
        else if (split==='pipe-end') expect(String(cut.raw_number)).toMatch(/^\d+$/)
        else expect(typeof cut.raw_number).toBe('number')
      }
      const drawing=page.waitForResponse(response=>response.url().endsWith(`/api/tasks/${task.id}/draw`) && response.request().method()==='POST')
      await page.getByRole('button',{name:'生成图纸',exact:true}).click()
      expect((await drawing).ok()).toBe(true)
      await expect.poll(async()=>(await (await request.get(`/api/tasks/${task.id}`)).json()).status,{timeout:80_000}).not.toMatch(/^(queued|parsing|drawing)$/)
      const job=await (await request.get(`/api/jobs/${jobId}`)).json()
      expect(job.status,job.error).not.toBe('failed');expect(job.result.unresolved).toBe(0)
      expect(job.welds[0].classification).toBe('field')
      if (!nativeRun) nativeRun=job.engine_run_dir
      else expect(job.engine_run_dir).toBe(nativeRun)
      const filename=info.outputPath(`${order}-${mode}-${split}.pdf`),layout=info.outputPath(`${order}-${mode}-${split}-layout.json`)
      await fs.writeFile(filename,await (await request.get(`/api/jobs/${jobId}/files/drawing.pdf`)).body())
      await fs.writeFile(layout,await (await request.get(`/api/jobs/${jobId}/files/layout.json`)).body())
      await fs.writeFile(info.outputPath(`${order}-${mode}-${split}.json`),JSON.stringify(job))
      const python="import sys,json,pymupdf; a=json.load(open(sys.argv[2],encoding='utf-8')); d=pymupdf.open(sys.argv[1]); print(json.dumps([''.join(chr(c[0]) for c in s['chars']).strip() for p,m in zip(d,a) for s in p.get_texttrace()[m['base_text_spans']:]]))"
      const actual=JSON.parse(execFileSync(path.resolve('../backend/.venv/Scripts/python.exe'),['-B','-c',python,filename,layout],{encoding:'utf-8',windowsHide:true}))
      const labels=job.welds.map((row:{number:string})=>row.number)
      expect(actual.sort()).toEqual([...labels].sort())
      outputs.push({order,mode,split,labels})
      await expect(page.getByRole('button',{name:'解析 IDF',exact:true})).toBeEnabled()
    }
  }
  }
  expect(outputs).toHaveLength(12)
  for (const order of ['default','main-first']) expect(new Set(outputs.filter(row=>row.order===order).map(row=>JSON.stringify(row.labels))).size).toBe(6)
  await fs.writeFile(info.outputPath('twelve-rule-combinations.json'),JSON.stringify(outputs,null,2))
  await page.screenshot({path:info.outputPath('rules-workspace.png'),animations:'disabled'})
})
