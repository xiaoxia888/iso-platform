import { type Page, type APIRequestContext, expect } from '@playwright/test'

export async function taskFromResponse(response:{json:()=>Promise<any>}){
  const result=await response.json()
  return result.task??result
}

export async function runScopeAction(page:Page,request:APIRequestContext,name:string){
  const pending=page.waitForResponse(r=>r.url().endsWith('/api/workspace/operations')&&r.request().method()==='POST')
  await page.getByRole('button',{name,exact:true}).click()
  const response=await pending;expect(response.status(),await response.text()).toBe(202)
  const operation=await response.json()
  await expect.poll(async()=>(await(await request.get(`/api/workspace/operations/${operation.id}`)).json()).status,{timeout:120000}).not.toMatch(/^(queued|running)$/)
  await page.getByRole('dialog').getByRole('button',{name:'完成',exact:true}).click()
  await expect(page.getByRole('button',{name:'生成图纸',exact:true})).toBeEnabled()
  return (await request.get(`/api/workspace/operations/${operation.id}`)).json()
}

export async function isolatedProject(page: Page, request: APIRequestContext) {
  const catalogue = await (await request.get('/api/profiles')).json()
  const defaults = catalogue.items.find((profile: { id: string }) => profile.id === 'default') || catalogue.items[0]
  const response = await request.post('/api/projects', { data: { name: `验证项目-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`, description: '自动验证隔离配置', drawing_template: 'source', rules: {...defaults.rules,cs_length_m:12,ss_length_m:6,min_remainder_m:.2}, enabled: true } })
  expect(response.status()).toBe(201)
  const project = await response.json()
  const siteResponse=await request.post('/api/drawing-tree/sites',{data:{project_id:project.id,name:'测试 SITE'}})
  expect(siteResponse.status()).toBe(201)
  const site=await siteResponse.json()
  const zoneResponse=await request.post('/api/drawing-tree/zones',{data:{site_id:site.id,name:'UNIT-01'}})
  expect(zoneResponse.status()).toBe(201)
  const zone=await zoneResponse.json()
  await page.addInitScript(id => localStorage.setItem('pdms-iso-project-v1', id), project.id)
  await page.addInitScript(value=>localStorage.setItem(`pdms-iso-zone-v1:${value.projectId}`,value.zoneId),{projectId:project.id,zoneId:zone.id})
  return project
}

export async function configureCurrentProject(page: Page, tab = '焊口规则') {
  await page.getByRole('button', { name: '出图配置', exact: true }).click()
  await page.getByRole('row').filter({ has: page.getByText('当前项目绑定', { exact: true }) }).getByRole('button', { name: /^编辑配置 / }).click()
  await page.getByRole('tab', { name: tab, exact: true }).click()
}
