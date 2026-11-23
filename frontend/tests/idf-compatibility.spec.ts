import {taskFromResponse} from './helpers'
import { test, expect } from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import { isolatedProject } from './helpers'

const fixtures = path.resolve('../backend/tests/data/project_variants')

test('ces paired drawings locate all welds, preserve manual fields and publish all labels', async ({ page, request }, info) => {
  await isolatedProject(page, request)
  await page.goto('/')
  await page.getByRole('button', { name: '导入 IDF', exact: true }).first().click()
  await page.getByRole('radio', { name: 'IDF + PLT + HIT', exact: true }).click()
  const inputs = ['25-CWS-56304-106.idf', '25-CWS-56304-106_Sht_1.plt', '25-CWS-56304-106_Sht_1.hit']
  await page.locator('#source-files').setInputFiles(inputs.map(name => path.join(fixtures, 'ces', name)))
  const creating = page.waitForResponse(r => r.url().endsWith('/api/tasks') && r.request().method() === 'POST')
  await page.getByRole('button', { name: '导入管线', exact: true }).click()
  const response = await creating
  expect(response.status()).toBe(201)
  const task = await taskFromResponse(response), id = task.pipelines[0].id
  let job = await (await request.get(`/api/jobs/${id}`)).json()
  expect(job.summary.located).toBe(21)
  expect(job.welds.filter((w: { kind: string }) => w.kind === 'sw')).toHaveLength(19)
  const weld = job.welds.find((w: { kind: string }) => w.kind === 'sw')
  expect((await request.patch(`/api/jobs/${id}/welds/${weld.weld_id}`, { data: { revision: job.revision, number: 'KEEP-88', classification: 'field' } })).ok()).toBe(true)
  await page.reload()
  const parsing = page.waitForResponse(r => r.url().endsWith(`/api/tasks/${task.id}/parse`) && r.request().method() === 'POST')
  await page.getByRole('button', { name: '解析 IDF', exact: true }).click()
  expect((await parsing).ok()).toBe(true)
  await expect.poll(async () => (await (await request.get(`/api/tasks/${task.id}`)).json()).status).not.toMatch(/^(queued|parsing|drawing)$/)
  await page.getByRole('tab', { name: '图纸预览', exact: true }).click()
  await expect(page.getByRole('img', { name: /25-CWS-56304-106 第 1 页原图/ })).toBeVisible()
  const drawing = page.waitForResponse(r => r.url().endsWith(`/api/tasks/${task.id}/draw`) && r.request().method() === 'POST')
  await page.getByRole('button', { name: '生成图纸', exact: true }).click()
  expect((await drawing).ok()).toBe(true)
  await expect.poll(async () => (await (await request.get(`/api/tasks/${task.id}`)).json()).status, { timeout: 60_000 }).not.toMatch(/^(queued|parsing|drawing)$/)
  job = await (await request.get(`/api/jobs/${id}`)).json()
  expect(job.result?.annotated, job.error).toBe(21)
  expect(job.result.incomplete).toBe(false)
  const saved = job.welds.find((w: { weld_id: string }) => w.weld_id === weld.weld_id)
  expect([saved.number, saved.classification]).toEqual(['KEEP-88', 'field'])
  expect((await (await request.get(`/api/tasks/${task.id}/annotation-issues?code=unlocated`)).json()).filtered).toBe(0)
  await expect(page.getByRole('button', { name: '生成图纸', exact: true })).toBeEnabled()
  await fs.writeFile(info.outputPath('paired-verification.json'), JSON.stringify(job, null, 2))
  await fs.writeFile(info.outputPath('paired.pdf'), await (await request.get(`/api/jobs/${id}/files/drawing.pdf`)).body())
  await page.screenshot({ path: info.outputPath('paired.png'), animations: 'disabled' })
})

for (const [folder, name] of [['ces', '25-CWS-56304-106.idf'], ['jindan', 'CWR-12401-350-QHA.idf']]) {
  test(`native PDMS restores ${folder} transfer and annotates its parsed welds`, async ({ page, request }, info) => {
    test.skip(process.env.PDMS_ISO_TEST_ENGINE !== '1', 'Requires configured local PDMS')
    test.setTimeout(180_000)
    await isolatedProject(page, request)
    await page.goto('/')
    await page.getByRole('button', { name: '导入 IDF', exact: true }).first().click()
    await page.locator('#source-files').setInputFiles(path.join(fixtures, folder, name))
    const creating = page.waitForResponse(r => r.url().endsWith('/api/tasks') && r.request().method() === 'POST')
    await page.getByRole('button', { name: '导入管线', exact: true }).click()
    const response = await creating
    expect(response.status()).toBe(201)
    const task = await taskFromResponse(response), id = task.pipelines[0].id
    const drawing = page.waitForResponse(r => r.url().endsWith(`/api/tasks/${task.id}/draw`) && r.request().method() === 'POST')
    await page.getByRole('button', { name: '生成图纸', exact: true }).click()
    expect((await drawing).ok()).toBe(true)
    await expect.poll(async () => (await (await request.get(`/api/tasks/${task.id}`)).json()).status, { timeout: 120_000 }).not.toMatch(/^(queued|parsing|drawing)$/)
    const job = await (await request.get(`/api/jobs/${id}`)).json()
    expect(job.result?.annotated, job.error).toBe(job.welds.length)
    expect(job.welds.length).toBeGreaterThan(0)
    expect(job.result.incomplete).toBe(false)
    await page.getByRole('tab', { name: '图纸预览', exact: true }).click()
    await expect(page.getByRole('img', { name: new RegExp(`${name.replace('.idf', '')} 第 1 页焊口标注图`) })).toBeVisible()
    await fs.writeFile(info.outputPath('native-verification.json'), JSON.stringify(job, null, 2))
    await fs.writeFile(info.outputPath('native.pdf'), await (await request.get(`/api/jobs/${id}/files/drawing.pdf`)).body())
    await page.screenshot({ path: info.outputPath('native.png'), animations: 'disabled' })
  })
}
