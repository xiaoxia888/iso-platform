import {taskFromResponse} from './helpers'
import { test, expect, type APIRequestContext, type Page } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { isolatedProject } from './helpers'

async function waitTask(request: APIRequestContext, id: string) {
  await expect.poll(async () => (await (await request.get(`/api/tasks/${id}`)).json()).status, { timeout:90_000 }).not.toMatch(/^(queued|parsing|drawing)$/)
  return (await request.get(`/api/tasks/${id}`)).json()
}

async function runTask(page:Page,request:APIRequestContext,id:string,action:'parse'|'draw'){
  const response=page.waitForResponse(r=>r.url().endsWith(`/api/tasks/${id}/${action}`)&&r.request().method()==='POST')
  await page.getByRole('button',{name:action==='parse'?'解析 IDF':'生成图纸',exact:true}).click()
  expect((await response).ok()).toBe(true)
  return waitTask(request,id)
}

async function renamedIdf(name: string) {
  return Buffer.from((await fs.readFile(path.resolve('../examples/100-B-2/100-B-2.idf'))).toString('latin1').replaceAll('100-B-2',name),'latin1')
}

test('folder with 100 IDFs creates one selected task; another new task wins selection and edits survive reparse', async ({ page, request }, info) => {
  test.setTimeout(180_000)
  await isolatedProject(page,request)
  const folder = info.outputPath('idf-folder')
  for (let index=0;index<100;index++) {
    const directory=path.join(folder,`LINE-${String(index).padStart(3,'0')}`)
    await fs.mkdir(directory,{recursive:true});await fs.writeFile(path.join(directory,'same.idf'),await renamedIdf(`BATCH-${String(index).padStart(3,'0')}`))
  }
  await fs.writeFile(path.join(folder,'README.txt'),'Ignored folder content')
  await page.goto('/')
  await page.getByRole('button',{name:'导入 IDF',exact:true}).first().click()
  await page.getByRole('button',{name:'更多选项',exact:true}).click()
  await page.getByLabel('批次名称',{exact:true}).fill('一百条管线')
  await page.locator('#source-folder').setInputFiles(folder)
  await expect(page.locator('.import-file-summary')).toContainText('100 个 IDF · 100 个文件')
  const creating=page.waitForResponse(response=>response.url().endsWith('/api/tasks') && response.request().method()==='POST',{timeout:60_000})
  await page.getByRole('button',{name:'导入管线',exact:true}).click()
  const first=await taskFromResponse(await creating)
  expect(first.summary.pipelines).toBe(100)
  await expect(page.locator('.task-identity h2')).toContainText('一百条管线')
  await expect(page.locator('#active-pipeline option')).toHaveCount(100)
  await expect(page.getByRole('button',{name:'解析 IDF',exact:true})).toBeEnabled()
  await expect(page.getByRole('button',{name:'生成图纸',exact:true})).toBeEnabled()
  await expect(page.getByRole('button',{name:'还原 PLT／HIT',exact:true})).toHaveCount(0)
  await page.screenshot({path:info.outputPath('100-idfs-one-task.png'),animations:'disabled'})
  await page.getByRole('tab',{name:'图纸预览',exact:true}).click()
  await expect(page.getByText('尚未生成图纸',{exact:true})).toBeVisible()
  await expect(page.getByText('点击“生成图纸”即可出图，所需 PLT／HIT 会自动准备。',{exact:true})).toBeVisible()
  await page.getByRole('tab',{name:'焊口表',exact:true}).click()

  await page.getByRole('button',{name:'导入 IDF',exact:true}).first().click()
  await page.getByRole('button',{name:'更多选项',exact:true}).click()
  await page.getByLabel('批次名称',{exact:true}).fill('第二个批次')
  await page.locator('#source-files').setInputFiles([{name:'SECOND-A.idf',mimeType:'application/octet-stream',buffer:await renamedIdf('SECOND-A')},{name:'SECOND-B.idf',mimeType:'application/octet-stream',buffer:await renamedIdf('SECOND-B')}])
  const secondCreate=page.waitForResponse(response=>response.url().endsWith('/api/tasks') && response.request().method()==='POST')
  await page.getByRole('button',{name:'导入管线',exact:true}).click()
  const second=await taskFromResponse(await secondCreate)
  await expect(page.locator('.task-identity h2')).toContainText('第二个批次')
  await expect(page.locator('.tree-pipeline[aria-current=true]')).toContainText('SECOND-A')
  await expect(page.locator('#active-pipeline')).toHaveValue(second.pipelines[0].id)
  await page.locator('#active-pipeline').selectOption(second.pipelines[1].id)
  const job=await (await request.get(`/api/jobs/${second.pipelines[1].id}`)).json()
  await page.getByRole('button',{name:`编辑焊口 ${job.welds[0].number}`,exact:true}).click()
  await page.getByLabel('焊口编号',{exact:true}).fill('MANUAL-99')
  await page.getByLabel('预制／安装',{exact:true}).selectOption('shop')
  await page.getByRole('button',{name:'保存焊口',exact:true}).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await page.getByRole('radio',{name:'当前管线',exact:true}).click()
  await runTask(page,request,second.id,'parse')
  await expect(page.locator('#active-pipeline')).toHaveValue(second.pipelines[1].id)
  const parsed=await (await request.get(`/api/jobs/${job.id}`)).json()
  expect(parsed.welds[0].number).toBe('MANUAL-99');expect(parsed.welds[0].classification).toBe('shop')
  await expect(page.getByRole('button',{name:'解析 IDF',exact:true})).toBeEnabled()
  await page.screenshot({path:info.outputPath('editable-reparsed-task.png'),animations:'disabled'})
})

test('paired folder draws all pipelines and allows reparse; pipeline deletion updates the current batch', async ({ page,request },info) => {
  await isolatedProject(page,request)
  const title=`配套批次-${Date.now()}`
  const folder=info.outputPath('paired-folder')
  const example=path.resolve('../examples/100-B-2')
  const exampleFiles=await fs.readdir(example)
  for (let index=0;index<3;index++) {
    const directory=path.join(folder,`P-${index}`);await fs.mkdir(directory,{recursive:true})
    for (const name of exampleFiles) {
      if (!/\.(idf|plt|hit|pdf)$/i.test(name)) continue
      await fs.writeFile(path.join(directory,name),name.endsWith('.idf') ? await renamedIdf(`PAIRED-${index}`) : await fs.readFile(path.join(example,name)))
    }
  }
  await page.goto('/')
  await page.getByRole('button',{name:'导入 IDF',exact:true}).first().click()
  await page.getByRole('button',{name:'更多选项',exact:true}).click()
  await page.getByLabel('批次名称',{exact:true}).fill(title)
  await page.getByRole('radio',{name:'IDF + PLT + HIT',exact:true}).click()
  await page.locator('#source-folder').setInputFiles(folder)
  const created=page.waitForResponse(response=>response.url().endsWith('/api/tasks') && response.request().method()==='POST')
  await page.getByRole('button',{name:'导入管线',exact:true}).click()
  const task=await taskFromResponse(await created);expect(task.summary.pipelines).toBe(3)
  const drawn=await runTask(page,request,task.id,'draw')
  expect(drawn.result.pipelines).toBe(3);expect(drawn.result.pages).toBe(6);expect(drawn.result.annotated).toBe(48)
  const pdf=await (await request.get(`/api/tasks/${task.id}/files/drawing.pdf`)).body()
  expect(pdf.subarray(0,4).toString()).toBe('%PDF')
  await expect(page.getByRole('link',{name:'下载结果',exact:true})).toBeVisible()
  await runTask(page,request,task.id,'parse')
  await expect(page.getByRole('button',{name:'生成图纸',exact:true})).toBeEnabled()
  await runTask(page,request,task.id,'draw')
  const removed=task.pipelines[0]
  await page.getByRole('button',{name:`删除管线 ${removed.name}`,exact:true}).click()
  await page.getByRole('button',{name:'确认删除管线',exact:true}).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.getByRole('button',{name:`删除管线 ${removed.name}`,exact:true})).toHaveCount(0)
  expect((await(await request.get(`/api/tasks/${task.id}`)).json()).summary.pipelines).toBe(2)
  expect((await request.get(`/api/jobs/${removed.id}`)).status()).toBe(400)
  await page.screenshot({path:info.outputPath('pipeline-deleted.png')})
})
