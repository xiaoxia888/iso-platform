import {taskFromResponse} from './helpers'
import { test, expect } from '@playwright/test'
import fs from 'node:fs/promises'
import { configureCurrentProject, isolatedProject, runScopeAction } from './helpers'

test.beforeEach(async ({ page, request }) => { await isolatedProject(page, request) })

test('fixed A2 and A3 templates reflow a real E3D IDF and keep its weld classifications', async ({ page, request }, testInfo) => {
  test.setTimeout(180_000)
  const source = process.env.PDMS_ISO_E3D_IDF
  test.skip(!source || process.env.PDMS_ISO_TEST_ENGINE !== '1', 'Provide the local E3D IDF and enable native engine tests.')
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('console', message => { if (message.type() === 'error') errors.push(message.text()) })
  await page.goto('/')
  await page.getByRole('button', { name: '导入 IDF', exact: true }).first().click()
  await page.getByRole('radio', { name: 'IDF', exact: true }).click()
  await page.locator('#source-files').setInputFiles(source!)
  const created = page.waitForResponse(response => response.url().endsWith('/api/tasks') && response.request().method() === 'POST')
  await page.getByRole('button', { name: '导入管线', exact: true }).click()
  const createdTask = await taskFromResponse(await created)
  let job = await (await page.request.get(`/api/jobs/${createdTask.pipelines[0].id}`)).json()
  await expect(page.getByRole('button', { name: '管理出图配置', exact: true })).toBeEnabled()
  const classified = await request.patch(`/api/jobs/${job.id}/welds/${job.welds[0].weld_id}`, { data: { revision: job.revision, classification: 'field' } })
  expect(classified.status()).toBe(200)
  await runScopeAction(page, request, '焊口编号')
  for (const [template, width, height] of [['standard-a2', 594, 420], ['standard-a3', 420, 297]] as const) {
    await configureCurrentProject(page, '出图模板')
    await page.getByRole('radio', { name: template === 'standard-a2' ? '通用 A2 横向' : '通用 A3 横向', exact: true }).click()
    const saved = page.waitForResponse(response => response.url().includes('/api/profiles/') && response.request().method() === 'PUT')
    await page.getByRole('button', { name: '保存配置', exact: true }).click()
    expect((await saved).ok()).toBe(true)
    await page.getByRole('button', { name: '出图工作台', exact: true }).click()
    await expect(page.getByLabel('当前项目配置')).toContainText(template === 'standard-a2' ? '通用 A2 横向' : '通用 A3 横向')
    await expect(page.getByRole('button', { name: '应用最新配置', exact: true })).toHaveCount(0)
    await runScopeAction(page, request, '生成图纸')
    job = await (await request.get(`/api/jobs/${job.id}`)).json()
    expect(job.status, job.error).not.toBe('failed')
    expect(job.drawing_template).toBe(template)
    expect(job.welds[0].classification).toBe('field')
    expect(job.summary.located).toBe(23)
    expect(job.engine_audit.effective_options[17]).toBe(0)
    for (const sheet of job.pages) {
      expect(Math.abs(sheet.width_mm - width)).toBeLessThan(1)
      expect(Math.abs(sheet.height_mm - height)).toBeLessThan(1)
    }
    job = await (await request.get(`/api/jobs/${job.id}`)).json()
    expect(job.status, job.error).not.toBe('failed')
    expect(job.result.annotated).toBe(23)
    expect(job.result.unresolved).toBe(0)
    const snapshot = await (await request.get(`/api/jobs/${job.id}/files/snapshot.json`)).json()
    expect(snapshot.drawing_template.id).toBe(template)
    const pdf = await request.get(`/api/jobs/${job.id}/files/drawing.pdf`)
    expect(pdf.ok()).toBe(true)
    await fs.writeFile(testInfo.outputPath(`${template}.pdf`), await pdf.body())
    await fs.writeFile(testInfo.outputPath(`${template}.json`), JSON.stringify(job))
    await page.getByRole('tab', { name: '图纸预览', exact: true }).click()
    await page.getByLabel('预览内容', { exact: true }).selectOption('annotated')
    const preview = page.getByRole('img', { name: /焊口标注图/ })
    await expect.poll(() => preview.evaluate((element: HTMLImageElement) => element.complete && element.naturalWidth > 0)).toBe(true)
    await page.screenshot({ path: testInfo.outputPath(`${template}-workspace.png`), fullPage: true })
    await expect(page.locator('.job-context')).toContainText(template === 'standard-a2' ? '通用 A2 横向' : '通用 A3 横向')
  }
  await expect(page.locator('.job-context')).toContainText('通用 A3 横向')
  expect(errors).toEqual([])
})
