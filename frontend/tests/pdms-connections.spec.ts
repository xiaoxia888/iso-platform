import { expect, test } from '@playwright/test'
import type { EngineSettings, PdmsConnection } from '../src/lib/types'

test('the connection manager handles 100 connections and previews deletions', async ({ page }, info) => {
  const connections: PdmsConnection[] = Array.from({ length: 100 }, (_, index) => {
    const number = String(index + 1).padStart(3, '0')
    return { id: (index + 1).toString(16).padStart(32, '0'), name: `工程连接 ${number}`,
      project: 'TST', mdb: '/PIPING', user: `USER${number}`, password_configured: true, verified: index === 0 }
  })
  const [initial] = connections
  const last = connections[99]
  const replacement = connections[98]
  const settings: EngineSettings = {
    install: 'C:/PDMS', options: '', timeout_seconds: 180, available: true, message: '',
    project: initial.project, mdb: initial.mdb, user: initial.user, password_configured: true,
    connections, default_connection_id: initial.id,
  }
  const deletes: Array<{ id: string; expected_default_id: string | null; replacement_id: string | null }> = []
  await page.route('**/api/settings', route => route.fulfill({ json: settings }))
  await page.route('**/api/pdms-projects**', route => route.fulfill({ json: { items: [{ code: 'TST', name: '示例工程' }] } }))
  await page.route('**/api/settings/connections/*/usage', async route => {
    const id = new URL(route.request().url()).pathname.split('/').at(-2)
    await route.fulfill({ json: {
      default_connection_id: settings.default_connection_id,
      projects: id === last.id ? 2 : 0,
      synced_pipelines: id === last.id ? 7 : 0,
      matching_connection_available: false,
      replacements: id === settings.default_connection_id ? settings.connections.filter(row => row.id !== id) : [],
    } })
  })
  await page.route('**/api/settings/connections/*', async route => {
    if (route.request().method() !== 'DELETE') return route.fallback()
    const id = new URL(route.request().url()).pathname.split('/').at(-1)!
    const payload = route.request().postDataJSON()
    deletes.push({ id, ...payload })
    settings.connections = settings.connections.filter(row => row.id !== id)
    settings.default_connection_id = payload.replacement_id ?? settings.default_connection_id
    await route.fulfill({ json: settings })
  })

  await page.setViewportSize({ width: 1366, height: 768 })
  await page.goto('/')
  await page.getByRole('button', { name: '引擎设置', exact: true }).click()
  const directory = page.getByRole('region', { name: '本机 PDMS 连接', exact: true })
  const list = directory.getByRole('list', { name: '本机 PDMS 连接列表' })
  const editor = page.getByRole('region', { name: '编辑连接' })
  const search = directory.getByRole('searchbox', { name: '搜索本机连接' })
  await expect(directory.getByText('100 条连接', { exact: true })).toBeVisible()
  await expect(list.getByRole('listitem')).toHaveCount(8)
  const left = (await directory.boundingBox())!
  const right = (await editor.boundingBox())!
  expect(left.x + left.width).toBeLessThan(right.x)
  const next = directory.getByRole('button', { name: '连接下一页', exact: true })
  await expect(next).toBeInViewport({ ratio: 1 })
  await expect(page.getByRole('button', { name: '保存连接', exact: true })).toBeInViewport({ ratio: 1 })
  await next.click()
  await list.getByRole('button', { name: /^工程连接 009/ }).click()
  await expect(directory.getByText('2 / 13')).toBeVisible()
  await expect(editor.getByLabel('PDMS 工程', { exact: true })).toHaveValue('TST')
  await page.screenshot({ path: info.outputPath('engine-connections.png'), animations: 'disabled' })

  await search.fill('tst user100')
  await expect(list.getByRole('listitem')).toHaveCount(1)
  await list.getByRole('button', { name: /^工程连接 100/ }).click()
  await expect(editor.getByLabel('连接名称')).toHaveValue(last.name)
  const deleteLast = editor.getByRole('button', { name: `删除连接 ${last.name}`, exact: true })
  await deleteLast.click()
  const dialog = page.getByRole('dialog', { name: /删除连接/ })
  await expect(dialog).toContainText('关联 2 个项目、7 条同步管线')
  await dialog.getByRole('button', { name: '取消', exact: true }).click()
  expect(deletes).toHaveLength(0)
  await deleteLast.click()
  await dialog.getByRole('button', { name: '确认删除', exact: true }).click()
  await expect(directory.getByText('99 条连接', { exact: true })).toBeVisible()
  expect(deletes[0]).toEqual({ id: last.id, expected_default_id: initial.id, replacement_id: null })

  await list.getByRole('button', { name: /^工程连接 001/ }).click()
  await editor.getByRole('button', { name: `删除连接 ${initial.name}`, exact: true }).click()
  await expect(dialog.getByLabel('新默认连接', { exact: true })).toBeVisible()
  const confirm = dialog.getByRole('button', { name: '确认删除', exact: true })
  await expect(confirm).toBeDisabled()
  await dialog.getByRole('searchbox', { name: '搜索新默认连接' }).fill('user099')
  await dialog.getByLabel('新默认连接', { exact: true }).selectOption(replacement.id)
  await confirm.click()
  await expect(directory.getByText('98 条连接', { exact: true })).toBeVisible()
  await expect(list.getByRole('button', { name: /^工程连接 099/ })).toContainText('默认')
  expect(deletes[1]).toEqual({ id: initial.id, expected_default_id: initial.id, replacement_id: replacement.id })

  await page.getByRole('button', { name: '项目管理', exact: true }).click()
  await page.getByRole('button', { name: '新建项目', exact: true }).click()
  await page.getByLabel('绑定 PDMS 工程', { exact: true }).click()
  await page.getByRole('searchbox', { name: '搜索同步连接' }).fill('user042')
  await page.getByLabel('同步连接', { exact: true }).selectOption(connections[41].id)
  await expect(page.getByLabel('PDMS 连接信息')).toContainText('USER042')
  await page.getByRole('button', { name: '取消', exact: true }).click()

  await page.setViewportSize({ width: 420, height: 860 })
  await page.getByRole('button', { name: '引擎设置', exact: true }).click()
  await expect(search).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(420)
})
