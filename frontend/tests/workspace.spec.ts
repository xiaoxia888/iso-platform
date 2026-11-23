import {taskFromResponse} from './helpers'
import { test, expect, type Page, type APIRequestContext } from '@playwright/test'
import path from 'node:path'
import { configureCurrentProject, isolatedProject } from './helpers'

test.beforeEach(async ({ page, request }) => { await isolatedProject(page, request) })

async function example(page: Page) {
  const response = page.waitForResponse(response => response.url().includes('/api/tasks/example') && response.request().method() === 'POST')
  await page.getByRole('button', { name: '载入示例', exact: true }).click()
  const task = await taskFromResponse(await response)
  const job = await (await page.request.get(`/api/jobs/${task.pipelines[0].id}`)).json()
  await expect(page.getByRole('heading', { name: '100-B-2', exact: true })).toBeVisible()
  await expect(page.getByLabel('焊口分页', { exact: true })).toContainText('共 16 条焊口')
  await expect(page.getByRole('button', { name: '管理出图配置', exact: true })).toBeEnabled()
  return job
}

async function waitResult(request: APIRequestContext, id: string) {
  await expect.poll(async () => (await (await request.get(`/api/jobs/${id}`)).json()).status, { timeout: 80_000 }).toMatch(/^(completed|review|failed)$/)
  const result = await (await request.get(`/api/jobs/${id}`)).json()
  expect(result.status, result.error).not.toBe('failed')
  return result
}

test('page identity, native example, console health and desktop layout', async ({ page }, testInfo) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('console', message => { if (message.type() === 'error') errors.push(message.text()) })
  await page.goto('/')
  await expect(page).toHaveTitle('管道出图工作台')
  await expect(page.getByRole('heading', { name: '出图工作台', exact: true })).toBeVisible()
  await example(page)
  await expect(page.getByRole('columnheader', { name: '焊点类型', exact: true })).toBeAttached()
  await expect(page.locator('[data-slot="dialog-content"]')).toHaveCount(0)
  await page.screenshot({ path: testInfo.outputPath('workspace-desktop.png'), fullPage: true })
  expect(errors).toEqual([])
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
})

test('render, edit rules and classification, invalidate old output, regenerate PDF', async ({ page, request }) => {
  await page.goto('/')
  const job = await example(page)
  await page.getByRole('button', { name: '生成图纸', exact: true }).click()
  const first = await waitResult(request, job.id)
  expect(first.result.annotated).toBe(16)
  await expect(page.getByRole('link', { name: '下载结果', exact: true })).toBeVisible()
  await configureCurrentProject(page)
  await page.getByLabel('对接口标记', { exact: true }).fill('B')
  await page.getByRole('tab', { name: '管线分段', exact: true }).click()
  await page.getByLabel('CS 分段长度', { exact: true }).fill('2')
  const saved = page.waitForResponse(response => response.url().includes('/api/profiles/') && response.request().method() === 'PUT')
  await page.getByRole('button', { name: '保存配置', exact: true }).click()
  expect((await saved).ok()).toBe(true)
  await page.getByRole('button', { name: '出图工作台', exact: true }).click()
  const applied = page.waitForResponse(response => response.url().endsWith(`/api/jobs/${job.id}/project`) && response.request().method() === 'PUT')
  await page.getByRole('button', { name: '应用最新配置', exact: true }).click()
  const changed = await (await applied).json()
  expect(changed.summary.welds).toBeGreaterThan(16)
  expect(changed.result).toBeNull()
  await expect(page.getByRole('link', { name: '下载结果', exact: true })).toHaveCount(0)
  const classified = page.waitForResponse(response => response.request().method() === 'PATCH' && response.url().includes('/welds/'))
  await page.getByLabel('B1 预制安装', { exact: true }).selectOption('field')
  const classifiedJob = await (await classified).json()
  expect(classifiedJob.welds[0].number).toBe('B1F')
  await page.getByRole('button', { name: '生成图纸', exact: true }).click()
  const rendered = await waitResult(request, job.id)
  expect(rendered.result.annotated).toBeGreaterThanOrEqual(16)
  const downloadEvent = page.waitForEvent('download')
  await page.getByRole('link', { name: '导出焊口表', exact: true }).click()
  expect((await downloadEvent).suggestedFilename()).toBe('welds.csv')
  const csv = await request.get(`/api/jobs/${job.id}/welds.csv`)
  expect(await csv.text()).toContain('B1F')
})

test('manual paper click writes the selected weld position and revision', async ({ page, request }) => {
  await page.goto('/')
  const job = await example(page)
  const weld = job.welds[0]
  const sheet = job.pages.find((sheet: { number: number }) => sheet.number === weld.location.page)
  await page.getByRole('row').filter({ has: page.getByLabel('1 预制安装', { exact: true }) }).getByRole('button', { name: '定位', exact: true }).click()
  const image = page.getByRole('img', { name: /第 1 页原图/ })
  await expect(image).toBeVisible()
  await expect.poll(() => image.evaluate((element: HTMLImageElement) => element.complete && element.naturalWidth > 0)).toBe(true)
  const box = (await image.boundingBox())!
  const saved = page.waitForResponse(response => response.request().method() === 'PATCH' && response.url().includes('/welds/'))
  await image.click({ position: { x: weld.location.x_mm/sheet.width_mm*box.width, y: (1-weld.location.y_mm/sheet.height_mm)*box.height } })
  expect((await saved).status()).toBe(200)
  const changed = await (await request.get(`/api/jobs/${job.id}`)).json()
  expect(changed.welds[0].location_status).toBe('manual')
  // Browser input is quantized to CSS pixels; compare with one paper pixel.
  expect(Math.abs(changed.welds[0].location.x_mm-weld.location.x_mm)).toBeLessThan(sheet.width_mm/box.width+.02)
  expect(Math.abs(changed.welds[0].location.y_mm-weld.location.y_mm)).toBeLessThan(sheet.height_mm/box.height+.02)
  expect(changed.revision).toBe(job.revision+1)
})

test('single IDF uses real PDMS and produces paired files, table and PDF', async ({ page, request }, testInfo) => {
  test.skip(process.env.PDMS_ISO_TEST_ENGINE !== '1', 'Enable explicitly on a configured PDMS workstation.')
  await page.goto('/')
  await page.getByRole('button', { name: '导入 IDF', exact: true }).first().click()
  await page.getByRole('radio', { name: 'IDF', exact: true }).click()
  await page.locator('#source-files').setInputFiles(path.resolve('../examples/100-B-2/100-B-2.idf'))
  const created = page.waitForResponse(response => response.url().endsWith('/api/tasks') && response.request().method() === 'POST')
  await page.getByRole('button', { name: '导入管线', exact: true }).click()
  const createdTask = await taskFromResponse(await created)
  const job = await (await page.request.get(`/api/jobs/${createdTask.pipelines[0].id}`)).json()
  const restoring = page.waitForResponse(response => response.url().endsWith(`/api/tasks/${createdTask.id}/draw`) && response.request().method() === 'POST')
  await page.getByRole('button', { name: '生成图纸', exact: true }).click()
  const restoreResponse = await restoring
  expect(restoreResponse.status(), await restoreResponse.text()).toBe(202)
  await expect.poll(async () => (await (await request.get(`/api/jobs/${job.id}`)).json()).status, { timeout: 80_000 }).toMatch(/^(completed|review|failed)$/)
  const restorationState = await (await request.get(`/api/jobs/${job.id}`)).json()
  expect(restorationState.status, restorationState.error).not.toBe('failed')
  await expect(page.getByRole('button', { name: '生成图纸', exact: true })).toBeVisible()
  const restored = await (await request.get(`/api/jobs/${job.id}`)).json()
  expect(restored.generated_inputs.filter((file: {name:string}) => /\.(plt|hit)$/i.test(file.name))).toHaveLength(4)
  expect(restored.generated_inputs.some((file: {name:string}) => file.name.endsWith('.idf'))).toBe(true)
  expect(restored.generated_inputs.some((file: {name:string}) => file.name.endsWith('.dxf'))).toBe(true)
  expect(restored.summary.located).toBe(16)
  const rendered = await waitResult(request, job.id)
  expect(rendered.result.pages).toBe(2)
  expect(rendered.result.annotated).toBe(16)
  expect((await request.get(`/api/jobs/${job.id}/files/drawing.pdf`)).headers()['content-type']).toContain('application/pdf')
  await page.getByRole('tab', { name: '图纸预览', exact: true }).click()
  await expect(page.getByRole('img', { name: /焊口标注图/ })).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('restored-preview.png'), fullPage: true })
})

test('mobile viewport keeps controls reachable without page overflow', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await example(page)
  await expect(page.getByRole('button', { name: '导入 IDF', exact: true })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  await page.screenshot({ path: testInfo.outputPath('workspace-mobile.png'), fullPage: true })
})
