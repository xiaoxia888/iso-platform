import {taskFromResponse} from './helpers'
import { test, expect } from '@playwright/test'
import { isolatedProject } from './helpers'

test.beforeEach(async ({ page, request }) => { await isolatedProject(page, request) })

test('Chinese E3D IDF restores native weld points and renders a complete PDF', async ({ page, request }, testInfo) => {
  const source = process.env.PDMS_ISO_E3D_IDF
  test.skip(!source || process.env.PDMS_ISO_TEST_ENGINE !== '1', 'Provide an E3D regression IDF and enable the native engine.')
  await page.goto('/')
  await page.getByRole('button', { name: '导入 IDF', exact: true }).first().click()
  await page.getByRole('radio', { name: 'IDF', exact: true }).click()
  await page.locator('#source-files').setInputFiles(source!)
  const created = page.waitForResponse(response => response.url().endsWith('/api/tasks') && response.request().method() === 'POST')
  await page.getByRole('button', { name: '导入管线', exact: true }).click()
  const createdTask = await taskFromResponse(await created)
  const job = await (await page.request.get(`/api/jobs/${createdTask.pipelines[0].id}`)).json()
  await expect(page.getByRole('heading', { name: job.name, exact: true })).toBeVisible()
  const drawing = page.waitForResponse(response => response.url().endsWith(`/api/tasks/${createdTask.id}/draw`) && response.request().method() === 'POST')
  await page.getByRole('button', { name: '生成图纸', exact: true }).click()
  expect((await drawing).status()).toBe(202)
  await expect.poll(async () => (await (await request.get(`/api/jobs/${job.id}`)).json()).status, { timeout: 80_000 }).toMatch(/^(completed|review|failed)$/)
  const restored = await (await request.get(`/api/jobs/${job.id}`)).json()
  expect(restored.status, restored.error).not.toBe('failed')
  expect(restored.summary.located).toBe(restored.summary.welds)
  expect(restored.engine_audit.localized_occurrences).toBeGreaterThan(0)
  expect(restored.generated_inputs.some((file: { name: string }) => file.name.endsWith('.pdf'))).toBe(true)
  const rendered = await (await request.get(`/api/jobs/${job.id}`)).json()
  expect(rendered.status, rendered.error).not.toBe('failed')
  expect(rendered.result.unresolved).toBe(0)
  expect(rendered.result.annotated).toBe(rendered.summary.welds)
  await expect(page.getByRole('link', { name: '下载结果', exact: true })).toBeVisible()
  await page.getByRole('tab', { name: '图纸预览', exact: true }).click()
  await page.getByLabel('预览内容', { exact: true }).selectOption('annotated')
  const preview = page.getByRole('img', { name: /焊口标注图/ })
  await expect(preview).toBeVisible()
  await expect.poll(() => preview.evaluate((element: HTMLImageElement) => element.complete && element.naturalWidth > 0)).toBe(true)
  await page.screenshot({ path: testInfo.outputPath('e3d-preview.png'), fullPage: true })
})
