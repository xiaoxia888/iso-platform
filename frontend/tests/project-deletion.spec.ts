import {taskFromResponse} from './helpers'
import { test, expect } from '@playwright/test'
import { isolatedProject } from './helpers'

test('project deletion permanently removes pipelines and files without recovery',async({page,request})=>{
  const project=await isolatedProject(page,request)
  await page.goto('/')
  const created=page.waitForResponse(response=>response.url().includes('/api/tasks/example')&&response.request().method()==='POST')
  await page.getByRole('button',{name:'载入示例',exact:true}).click()
  const task=await taskFromResponse(await created)
  const job=task.pipelines[0]
  const beforeProfiles=await(await request.get('/api/profiles')).json()
  await page.getByRole('button',{name:'项目管理',exact:true}).click()
  const deletion=page.getByRole('button',{name:`删除项目 ${project.name}`,exact:true})
  await deletion.click()
  await expect(page.getByText('永久删除项目及所属 SITE、ZONE、管线和文件，删除后无法恢复。')).toBeVisible()
  await page.getByRole('button',{name:'取消',exact:true}).click()
  await expect(deletion).toBeVisible()
  await deletion.click()
  await page.getByRole('button',{name:'确认删除项目',exact:true}).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(deletion).toHaveCount(0)
  expect((await request.get(`/api/jobs/${job.id}`)).ok()).toBe(false)
  expect((await request.get(`/api/tasks/${task.id}`)).ok()).toBe(false)
  expect((await request.post(`/api/projects/${project.id}/restore`,{data:{revision:1}})).ok()).toBe(false)
  expect(await(await request.get('/api/profiles')).json()).toEqual(beforeProfiles)
  const options=await page.getByLabel('项目状态',{exact:true}).locator('option').allTextContents()
  expect(options).not.toContain('已删除')
  await page.getByRole('button',{name:'出图工作台',exact:true}).click()
  await expect(page.getByLabel('当前项目',{exact:true})).not.toHaveValue(project.id)
})
