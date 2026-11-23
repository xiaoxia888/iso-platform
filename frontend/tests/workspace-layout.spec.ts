import {taskFromResponse} from './helpers'
import { test, expect } from '@playwright/test'
import { isolatedProject } from './helpers'

test.beforeEach(async ({ page, request }) => { await isolatedProject(page, request) })

test('laptop viewport keeps the workspace and management controls visible while data regions scroll', async ({ page, request }, info) => {
  await page.setViewportSize({ width: 1366, height: 768 })
  await page.goto('/')
  await page.getByRole('button', { name: '载入示例', exact: true }).click()
  await expect(page.getByLabel('所选范围操作', { exact: true })).toContainText('管线 100-B-2')
  const footer = page.getByLabel('焊口分页', { exact: true })
  await expect(footer).toBeInViewport({ ratio: 1 })
  await expect(page.getByRole('button', { name: '生成图纸', exact: true })).toBeInViewport({ ratio: 1 })
  const tenth = page.locator('.weld-table-scroll tbody tr').nth(9)
  await expect(tenth.locator('td').nth(2)).toBeInViewport({ ratio: 1 })
  await page.screenshot({path:info.outputPath('compact-workspace.png'),animations:'disabled'})
  await page.getByLabel('焊口每页条数', { exact: true }).selectOption('50')
  const table = page.locator('.weld-table-scroll > [data-slot="table-container"]')
  expect(await table.evaluate(element => element.scrollHeight > element.clientHeight)).toBe(true)
  await table.evaluate(element => { element.scrollTop = element.scrollHeight })
  await expect(page.locator('.weld-table-scroll tbody tr').last()).toBeInViewport()
  await expect(footer).toBeInViewport({ ratio: 1 })
  expect(await page.evaluate(() => document.documentElement.scrollHeight <= innerHeight)).toBe(true)

  await page.getByRole('button', { name: '项目管理', exact: true }).click()
  await expect(page.getByLabel('项目分页', { exact: true })).toBeInViewport({ ratio: 1 })
  await expect(page.getByRole('columnheader', { name: '导入焊口表', exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: '全局材质库', exact: true }).click()
  for (const tab of ['标准材质', 'PDMS 目录', '口径规格']) {
    await page.getByRole('tab', { name: tab, exact: true }).click()
    await expect(page.locator('.page-controls')).toBeInViewport({ ratio: 1 })
    expect(await page.evaluate(() => document.documentElement.scrollHeight <= innerHeight)).toBe(true)
  }
  await page.getByRole('button', { name: '引擎设置', exact: true }).click()
  await expect(page.getByRole('button', { name: '保存引擎配置', exact: true })).toBeInViewport({ ratio: 1 })
  expect((await request.get('/api/health')).ok()).toBe(true)
})

test('all public coordinates use two decimals and connection types remain visible beside numbers', async ({ page, request }) => {
  await page.goto('/')
  const created = page.waitForResponse(response => response.url().includes('/api/tasks/example') && response.request().method() === 'POST')
  await page.getByRole('button', { name: '载入示例', exact: true }).click()
  const createdTask = await taskFromResponse(await created)
  const job = await (await page.request.get(`/api/jobs/${createdTask.pipelines[0].id}`)).json()
  const pattern = /^-?\d+\.\d{2},-?\d+\.\d{2},-?\d+\.\d{2}$/
  const csv = await (await request.get(`/api/jobs/${job.id}/welds.csv`)).text()
  for (const weld of job.welds) {
    for (const column of ['元件1坐标', '元件2坐标', '焊点位置']) {
      const value = weld.cells[column]
      if (value) { expect(value).toMatch(pattern); expect(csv).toContain(`"${value}"`) }
    }
  }
  await expect(page.locator('.weld-number').first().locator('small')).toHaveText(job.welds[0].kind.toUpperCase())
  await page.getByRole('button', { name: '导入已有表', exact: true }).click()
  await expect(page.getByRole('heading', { name: '导入已有焊口表', exact: true })).toBeVisible()
  await expect(page.getByText(/没有现成焊口表时，平台会从 IDF 自动生成/)).toBeVisible()
  await page.getByRole('button', { name: '取消', exact: true }).click()
  const after = await (await request.get(`/api/jobs/${job.id}`)).json()
  expect(after.table_import_id).toBeNull()
  expect(after.revision).toBe(job.revision)
})
