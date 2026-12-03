import {test,expect} from '@playwright/test'
import fs from 'node:fs/promises'
import path from 'node:path'
import {execFileSync} from 'node:child_process'

function verifyNativeDelivery(delivery: string, job: {name: string; inputs: {name: string}[]; generated_inputs: {name: string}[]; pages: unknown}, cutIdf?: string, cutIds: string[] = []) {
  const script = `
import hashlib
import json
from pathlib import Path
import sys
import zipfile

from app.domain.file_names import pipeline_stem
from app.parsers.idf import parse_idf

stem = pipeline_stem(sys.argv[2])
pages = {page['stem'].casefold(): page['number'] for page in json.loads(sys.argv[3])}
with zipfile.ZipFile(sys.argv[1]) as archive:
    idf = f'{stem}/{stem}.idf'
    expected = {idf, f'{stem}/{stem}.pdf'} | {f'{stem}/{stem}_Sht_{page}.{ext}' for page in pages.values() for ext in ('hit', 'plt')}
    assert set(archive.namelist()) == expected
    revised = set()
    for original in json.loads(sys.argv[4]):
        name = Path(original['name'])
        ext = name.suffix.lower()
        if ext in ('.hit', '.plt', '.idf'):
            delivered = idf if ext == '.idf' else f'{stem}/{stem}_Sht_{pages[name.stem.casefold()]}{ext}'
            payload = archive.read(delivered)
            if hashlib.sha256(payload).hexdigest() != original['sha256']:
                revised.add(delivered)
                if ext == '.hit':
                    assert hashlib.sha256(payload[:original['size']]).hexdigest() == original['sha256'], delivered
    if len(sys.argv) > 5:
        assert archive.read(idf) == Path(sys.argv[5]).read_bytes()
        after = parse_idf(archive.read(idf))
        cuts = json.loads(sys.argv[6])
        assert all('WELD_' + cut in after.locators for cut in cuts)
        assert all(sum(('WELD_' + cut).encode('ascii') in archive.read(name)
                       for name in expected if name.endswith('.hit')) == 1 for cut in cuts)
        assert revised == {idf}, revised
    else:
        assert not revised, revised
`
  const sources = [...job.inputs, ...job.generated_inputs.filter(file => /\.(?:hit|plt)$/i.test(file.name))]
  execFileSync(path.resolve('../backend/.venv/Scripts/python.exe'),
    ['-B', '-c', script, delivery, job.name, JSON.stringify(job.pages), JSON.stringify(sources),
      ...(cutIdf ? [cutIdf, JSON.stringify(cutIds)] : [])],
    {cwd:path.resolve('../backend'), encoding:'utf-8', windowsHide:true})
}

test('native PDMS tree keeps arbitrary zone names and synchronizes only checked references', async ({ page, request }, info) => {
  const created = await request.post('/api/projects', { data: {
    name: `原生模型树-${Date.now()}`, profile_id: 'default', pdms_source: { project: 'SAM', mdb: '/SAMPLE' },
  } })
  expect(created.status()).toBe(201)
  const project = await created.json()
  const pending = { status: 'pending' }
  const area = { site: '/AREA', site_ref: '=1/10' }
  const items = [
    { ...area, zone: '/W9-XY-01', zone_ref: '=1/20', name: '/P-01', ref: '=1/101', discipline: 'piping', sync: pending },
    { ...area, zone: '/W9-XY-01', zone_ref: '=1/20', name: '/P-02', ref: '=1/102', discipline: 'unknown', sync: pending },
    { ...area, zone: '/Y-30', zone_ref: '=1/21', name: '/TRAY-01', ref: '=1/103', discipline: 'cable_tray', sync: pending },
    { ...area, zone: '/Y-31', zone_ref: '=1/22', name: '/DUCT-01', ref: '=1/104', discipline: 'hvac', sync: pending },
    { site: '/AREA', site_ref: '=2/10', zone: '/W9-XY-01', zone_ref: '=2/20', name: '/P-OTHER', ref: '=2/101', discipline: 'piping', sync: pending },
  ]
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  let submitted: string[] = []
  await page.route(`**/api/projects/${project.id}/pdms/read`, route => route.fulfill({ json: {
    items, source_format: 'idf', inventory_scope: 'site-zone-pipe',
  } }))
  await page.route(`**/api/projects/${project.id}/pdms/pull`, route => {
    submitted = route.request().postDataJSON().refs
    const sync = Object.fromEntries(submitted.map(ref => [ref, { status: 'synced' }]))
    return route.fulfill({ json: { items: submitted.map(id => ({ id })), failed: [], source_format: 'idf', sync } })
  })
  await page.goto('/')
  await page.getByRole('button', { name: '项目管理', exact: true }).click()
  await page.getByLabel('搜索项目', { exact: true }).fill(project.name)
  const projectRow = page.getByRole('row').filter({ has: page.getByText(project.name, { exact: true }) })
  await projectRow.getByRole('button', { name: '读取 PDMS', exact: true }).click()
  const dialog = page.getByRole('dialog')
  const submit = (count: number) => dialog.getByRole('button', { name: `同步选中对象（${count}）`, exact: true })
  const sites = dialog.getByRole('checkbox', { name: '选择 SITE /AREA', exact: true })
  await expect(sites).toHaveCount(2)
  await expect(submit(0)).toBeDisabled()
  await sites.first().check()
  await expect(submit(4)).toBeEnabled()
  await expect(sites.last()).not.toBeChecked()
  await sites.first().uncheck()
  await dialog.getByRole('button', { name: '展开 SITE /AREA', exact: true }).first().click()
  await expect(dialog.getByText('桥架', { exact: true })).toBeVisible()
  await expect(dialog.getByText('暖通', { exact: true })).toBeVisible()
  const zone = dialog.getByRole('checkbox', { name: '选择 ZONE /W9-XY-01', exact: true })
  await zone.check()
  await expect(submit(2)).toBeEnabled()
  await dialog.getByRole('button', { name: '展开 ZONE /W9-XY-01', exact: true }).click()
  await dialog.getByRole('checkbox', { name: '选择 /P-01', exact: true }).uncheck()
  await expect(zone).toHaveAttribute('aria-checked', 'mixed')
  const unknown = dialog.getByRole('row').filter({ has: page.getByText('/P-02', { exact: true }) })
  await expect(unknown.getByText('用途待确认', { exact: true })).toBeVisible()
  await page.screenshot({ path: info.outputPath('pdms-inventory-tree.png') })
  await dialog.getByRole('button', { name: '折叠 ZONE /W9-XY-01', exact: true }).click()
  await expect(submit(1)).toBeEnabled()
  const search = dialog.getByLabel('搜索原生管线', { exact: true })
  await search.fill('TRAY-01')
  await expect(dialog.getByText('1 个已选对象在筛选范围外。', { exact: true })).toBeVisible()
  await dialog.getByRole('checkbox', { name: '选择 SITE /AREA', exact: true }).check()
  await expect(submit(2)).toBeEnabled()
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(submit(2)).toBeInViewport()
  const sending = page.waitForResponse(response => response.url().endsWith(`/projects/${project.id}/pdms/pull`))
  await submit(2).click()
  expect((await sending).ok()).toBe(true)
  expect(submitted.sort()).toEqual(['=1/102', '=1/103'])
  await expect(dialog.getByText('本次成功 2 个，失败 0 个。', { exact: true })).toBeVisible()
  expect(errors).toEqual([])
})

test('native synchronization reports whole-pipe failure and preserves the original diagnostics',async({page,request},info)=>{
  test.skip(process.env.PDMS_ISO_NATIVE_TEST!=='1','Native PDMS is opt-in for this local integration test')
  test.setTimeout(180_000)
  const created=await request.post('/api/projects',{data:{name:`同步状态验证-${Date.now()}`,profile_id:'default',pdms_source:{project:'SAM',mdb:'/SAMPLE',user:'SYSTEM'}}})
  expect(created.status()).toBe(201);const project=await created.json()
  const errors:string[]=[];page.on('pageerror',error=>errors.push(error.message))
  const polls:string[]=[];page.on('request',value=>{if(value.url().endsWith(`/projects/${project.id}/pdms/status`))polls.push(value.url())})
  await page.setViewportSize({width:1366,height:768});await page.goto('/')
  await expect(page).toHaveTitle(/PDMS|管道/)
  await page.getByRole('button',{name:'项目管理',exact:true}).click()
  await page.getByLabel('搜索项目',{exact:true}).fill(project.name)
  const projectRow=page.getByRole('row').filter({has:page.getByText(project.name,{exact:true})})
  const open=async()=>{
    const reading=page.waitForResponse(r=>r.url().endsWith(`/projects/${project.id}/pdms/read`),{timeout:90_000})
    await projectRow.getByRole('button',{name:'读取 PDMS',exact:true}).click();expect((await reading).ok()).toBe(true)
  }
  await open()
  const dialog=page.getByRole('dialog')
  for(const name of ['/100-B-1','/100-C-15']){
    await page.getByLabel('搜索原生管线',{exact:true}).fill(name)
    await page.getByRole('checkbox',{name:`选择 ${name}`,exact:true}).check()
  }
  await page.getByLabel('搜索原生管线',{exact:true}).fill('')
  const pulling=page.waitForResponse(r=>r.url().endsWith(`/projects/${project.id}/pdms/pull`),{timeout:120_000})
  await page.getByRole('button',{name:'同步选中对象（2）',exact:true}).click()
  await expect(dialog.getByRole('table')).toBeVisible()
  await expect(dialog.getByText('正在同步，可展开节点查看进度。',{exact:true})).toBeVisible()
  const response=await pulling;expect(response.ok()).toBe(true)
  const value=await response.json();expect(value.items).toHaveLength(1);expect(value.failed).toHaveLength(1)
  expect(value.failed[0].name).toBe('/100-C-15')
  await expect(page.locator('[data-sonner-toast][data-type="warning"]')).toContainText('已同步 1 个对象，1 个失败')
  const success=dialog.getByRole('row').filter({has:page.getByText('/100-B-1',{exact:true})})
  await page.getByLabel('搜索原生管线',{exact:true}).fill('/100-B-1')
  await expect(success.getByText('已同步',{exact:true})).toBeVisible()
  await page.getByLabel('搜索原生管线',{exact:true}).fill('')
  await page.getByRole('combobox',{name:'筛选同步状态',exact:true}).selectOption('failed')
  const failed=dialog.getByRole('row').filter({has:page.getByText('/100-C-15',{exact:true})})
  await expect(failed).toContainText('同步失败')
  await expect(failed).toContainText('(33:195) BRANCH /100-C-12-B4 is not in the network')
  await expect(failed.getByRole('checkbox')).toBeChecked()
  await expect(page.getByRole('button',{name:'关闭',exact:true})).toBeInViewport()
  await page.screenshot({path:info.outputPath('sync-whole-pipe-failure.png')})
  const downloading=page.waitForEvent('download');await failed.getByRole('link',{name:'下载引擎日志',exact:true}).click()
  const download=await downloading;expect(download.suggestedFilename()).toBe('pdms-engine.log')
  const log=await fs.readFile((await download.path())!,'utf-8');expect(log).toContain('BRANCH /100-C-12-B4 is not in the network')
  expect(log).toContain('(33:160) PIPE /100-C-15 will not be detailed')
  expect(log).not.toContain('DETAIL BRANCH')
  expect(log).toContain('[REDACTED]')
  const overview=await request.post('/api/workspace/pipelines',{data:{scope:{project_id:project.id,kind:'project'}}})
  expect((await overview.json()).items.map((item:{name:string})=>item.name)).toEqual(['100-B-1'])
  await page.getByRole('button',{name:'关闭',exact:true}).click();await open()
  await page.getByLabel('搜索原生管线',{exact:true}).fill('/100-B-1')
  await expect(success.getByText('已同步',{exact:true})).toBeVisible()
  await page.getByLabel('搜索原生管线',{exact:true}).fill('')
  await page.getByRole('combobox',{name:'筛选同步状态',exact:true}).selectOption('failed')
  await expect(failed).toContainText('/100-C-12-B5')
  await page.setViewportSize({width:768,height:900})
  await expect.poll(() => dialog.evaluate(element => {
    const bounds = element.getBoundingClientRect()
    return bounds.left > 0 && bounds.right < window.innerWidth
  })).toBe(true)
  await expect(page.getByRole('button',{name:'同步选中对象（0）',exact:true})).toBeInViewport()
  await page.screenshot({path:info.outputPath('sync-failure-narrow.png')})
  await failed.getByRole('checkbox').check()
  const retrying=page.waitForResponse(r=>r.url().endsWith(`/projects/${project.id}/pdms/pull`),{timeout:120_000})
  await page.getByRole('button',{name:'同步选中对象（1）',exact:true}).click()
  expect((await retrying).ok()).toBe(true)
  await expect(page.locator('[data-sonner-toast][data-type="error"]')).toContainText('同步失败 1 个对象')
  await expect(failed).toContainText('33:195');expect(polls.length).toBeGreaterThan(0);expect(errors).toEqual([])
  await page.getByRole('button',{name:'关闭',exact:true}).click()
})

test('native SAM sync stores the IDF and plots using the synchronized configuration',async({page,request},info)=>{
  test.skip(process.env.PDMS_ISO_NATIVE_TEST!=='1','Native PDMS is opt-in for this local integration test')
  test.setTimeout(180_000)
  const settings = await (await request.get('/api/settings')).json()
  const saved = settings.connections.find((row: { project: string; mdb: string; user: string }) =>
    row.project === 'SAM' && row.mdb === '/SAMPLE' && row.user === 'SYSTEM')
  expect(saved?.password_configured).toBe(true)
  const profile=await(await request.post('/api/profiles',{data:{name:`原生布局验证-${Date.now()}`,drawing_template:'standard-a3',rules:{cs_length_m:1000,ss_length_m:1000}}})).json()
  const response=await request.post('/api/projects',{data:{name:`原生工程验证-${Date.now()}`,profile_id:profile.id}})
  expect(response.status()).toBe(201)
  const project=await response.json()
  await page.setViewportSize({width:1366,height:768})
  await page.goto('/')
  await page.getByRole('button',{name:'引擎设置',exact:true}).click()
  await page.getByRole('button',{name:new RegExp(`^${saved.name}`)}).click()
  const tested = page.waitForResponse(r => r.url().endsWith('/api/settings/connections/test'))
  await page.getByRole('button',{name:'测试连接',exact:true}).click()
  const testResult = await tested
  expect(testResult.ok(), await testResult.text()).toBe(true)
  await expect(page.getByRole('status',{name:'PDMS 登录测试结果'})).toHaveText('ISODRAFT 登录通过')
  await expect(page.getByRole('button',{name:'保存连接',exact:true})).toBeEnabled()
  await page.screenshot({path:info.outputPath('local-connections.png')})

  const alternate = `其他连接-${Date.now()}`
  await page.getByRole('button',{name:'新建连接',exact:true}).click()
  await page.getByLabel('连接名称',{exact:true}).fill(alternate)
  await page.getByLabel('用户',{exact:true}).fill('TEST-ACCOUNT')
  await page.getByLabel('密码',{exact:true}).fill('local-test-value')
  await page.getByRole('button',{name:'保存连接',exact:true}).click()
  const changeDefault = page.waitForResponse(r => r.url().endsWith('/default') && r.request().method()==='PUT')
  await page.getByRole('button',{name:`设为默认连接 ${alternate}`,exact:true}).click()
  expect((await changeDefault).ok()).toBe(true)

  await page.getByRole('button',{name:'项目管理',exact:true}).click()
  await page.getByLabel('搜索项目',{exact:true}).fill(project.name)
  const row=page.getByRole('row').filter({has:page.getByText(project.name,{exact:true})})
  await row.getByRole('button',{name:`配置项目 ${project.name}`,exact:true}).click()
  await page.getByLabel('绑定 PDMS 工程',{exact:true}).click()
  const projectSelect = page.getByLabel('同步连接',{exact:true})
  await expect(projectSelect.locator('option:checked')).toContainText(alternate)
  await projectSelect.selectOption(saved.id)
  await expect(page.getByLabel('PDMS 连接信息',{exact:true})).toContainText('Sample（SAM） · /SAMPLE · SYSTEM')
  await expect(page.getByLabel('PDMS 工程出图模板',{exact:true})).toBeAttached()
  await expect(page.getByText('正在读取工程模板…',{exact:true})).toBeHidden()
  await expect(page.getByRole('button',{name:'保存项目',exact:true})).toBeInViewport()
  await page.screenshot({path:info.outputPath('source-binding.png')})
  await page.getByRole('button',{name:'保存项目',exact:true}).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  const reading=page.waitForResponse(r=>r.url().endsWith(`/projects/${project.id}/pdms/read`),{timeout:90_000})
  await row.getByRole('button',{name:'读取 PDMS',exact:true}).click()
  const inventory=await reading;expect(inventory.ok()).toBe(true)
  const model=await inventory.json()
  expect(model.items.length).toBeGreaterThan(0)
  const pipe=model.items.find((value:{name:string})=>value.name==='/100-B-1')
  expect(pipe).toBeTruthy()
  await page.getByLabel('搜索原生管线',{exact:true}).fill('100-B-1')
  await page.getByRole('checkbox',{name:'选择 /100-B-1',exact:true}).check()
  const pulling=page.waitForResponse(r=>r.url().endsWith(`/projects/${project.id}/pdms/pull`),{timeout:120_000})
  await page.screenshot({path:info.outputPath('source-selection.png')})
  await page.getByRole('button',{name:'同步选中对象（1）',exact:true}).click()
  const pulled=await pulling;expect(pulled.ok()).toBe(true)
  const result=await pulled.json();expect(result.failed).toEqual([]);expect(result.items).toHaveLength(1);expect(result.source_format).toBe('idf')
  await expect(page.getByRole('dialog').getByRole('table').getByText('已同步',{exact:true})).toBeVisible()
  await page.getByRole('button',{name:'关闭',exact:true}).click()
  let job=await(await request.get(`/api/jobs/${result.items[0].id}`)).json()
  expect(job.mode).toBe('restore');expect(job.drawing_template).toBe('source')
  expect(job.pages).toHaveLength(0)
  expect(job.inputs.map((file:{name:string})=>file.name)).toEqual(['drawing.idf'])
  const original=job.inputs
  const edited=await request.patch(`/api/jobs/${job.id}/welds/${job.welds[0].weld_id}`,{data:{revision:job.revision,number:'NATIVE-KEEP',classification:'shop'}})
  expect(edited.ok()).toBe(true)
  const task=await(await request.get(`/api/tasks/${job.task_id}`)).json()
  expect((await request.post(`/api/tasks/${task.id}/draw`,{data:{revision:task.revision}})).ok()).toBe(true)
  await expect.poll(async()=>(await(await request.get(`/api/jobs/${job.id}`)).json()).status,{timeout:120_000}).not.toMatch(/^(queued|parsing|restoring|rendering)$/)
  job=await(await request.get(`/api/jobs/${job.id}`)).json()
  expect(job.result?.pages,job.error).toBeGreaterThan(0)
  expect(job.result?.annotated,job.error).toBeGreaterThan(0)
  const numbered = job.welds.filter((weld: {number?: string}) => Boolean(weld.number)).length
  expect(job.result?.annotated+job.result?.unresolved).toBe(numbered)
  expect(job.result?.incomplete).toBe(job.result?.unresolved>0)
  expect(job.inputs).toEqual(original)
  expect(job.engine_attempted).toBe(true)
  expect(job.welds[0].number).toBe('NATIVE-KEEP')
  const snapshot=await(await request.get(`/api/jobs/${job.id}/files/snapshot.json`)).json()
  expect(snapshot.layout_source).toBe('pdms-rendered');expect(snapshot.drawing_template.id).toBe('source')
  const delivery=info.outputPath('native-delivery.zip')
  await fs.writeFile(delivery,await(await request.get(`/api/jobs/${job.id}/files/delivery.zip`)).body())
  verifyNativeDelivery(delivery,job)
  expect(job.summary.welds).toBeGreaterThan(0)
  expect(job.hierarchy.site_name).toBe(pipe.site.replace(/^\//,''))
  expect(job.hierarchy.zone_name).toBe(pipe.zone.replace(/^\//,''))
  expect(job.source_origin.ref).toBe(pipe.ref)
  await row.getByRole('button',{name:'维护目录',exact:true}).click()
  await page.getByRole('button',{name:`SITE ${job.hierarchy.site_name}`,exact:true}).click()
  await page.getByRole('button',{name:`ZONE ${job.hierarchy.zone_name}`,exact:true}).click()
  await expect(page.getByRole('button',{name:job.name,exact:true})).toBeVisible()
  await page.screenshot({path:info.outputPath('source-imported.png')})
  await page.getByRole('button',{name:job.name,exact:true}).click()
  await expect(page.locator('.job-context')).toContainText('保留来源布局')
  await expect(page.locator('.job-context')).not.toContainText('通用 A3')
  await page.getByRole('tab',{name:'图纸预览',exact:true}).click()
  await expect(page.getByRole('combobox',{name:'预览内容',exact:true})).toBeVisible()
  await page.getByRole('combobox',{name:'预览内容',exact:true}).selectOption('native')
  await expect(page.getByRole('img',{name:/100-B-1 第 1 页原图/})).toBeVisible()
  await page.screenshot({path:info.outputPath('native-underlay.png')})
  await fs.writeFile(info.outputPath('native-result.json'),JSON.stringify({inventory:model.items.length,pipe,summary:job.summary,source:job.source_origin,result:job.result,jobId:job.id},null,2))
})

test('an older drawing-bundle backend is rejected before synchronization',async({page,request})=>{
  const created=await request.post('/api/projects',{data:{name:`旧同步保护-${Date.now()}`,profile_id:'default',pdms_source:{project:'SAM',mdb:'/SAMPLE',user:'SYSTEM'}}})
  expect(created.status()).toBe(201);const project=await created.json()
  await page.route(`**/api/projects/${project.id}/pdms/read`,route=>route.fulfill({json:{source_format:'idf+plt+hit',items:[{name:'/TEST',ref:'=1/2',site:'/S',zone:'/Z'}]}}))
  const pulls:string[]=[];page.on('request',request=>{if(request.url().endsWith(`/projects/${project.id}/pdms/pull`))pulls.push(request.url())})
  await page.goto('/');await page.getByRole('button',{name:'项目管理',exact:true}).click()
  await page.getByLabel('搜索项目',{exact:true}).fill(project.name)
  await page.getByRole('row').filter({has:page.getByText(project.name,{exact:true})}).getByRole('button',{name:'读取 PDMS',exact:true}).click()
  await expect(page.getByRole('alert')).toContainText('旧版 PDMS 同步')
  await expect(page.getByRole('button',{name:'同步选中对象（0）',exact:true})).toBeDisabled()
  expect(pulls).toEqual([])
})

test('native 100-C-12 stock cuts render from the working IDF and preserve manual numbering',async({page,request},info)=>{
  test.skip(process.env.PDMS_ISO_NATIVE_TEST!=='1','Native PDMS is opt-in for this local integration test')
  test.setTimeout(180_000)
  const profile=await(await request.post('/api/profiles',{data:{name:`本地切管-${Date.now()}`,drawing_template:'standard-a3',rules:{stock_by_dn:{threshold_dn:50,small_length_m:6,large_length_m:6}}}})).json()
  const project=await(await request.post('/api/projects',{data:{name:`C12工作模型-${Date.now()}`,profile_id:profile.id,pdms_source:{project:'SAM',mdb:'/SAMPLE',user:'SYSTEM'}}})).json()
  const source=await(await request.post(`/api/projects/${project.id}/pdms/read`,{timeout:90_000})).json()
  const pipe=source.items.find((row:{name:string})=>row.name==='/100-C-12');expect(pipe).toBeTruthy()
  const result=await(await request.post(`/api/projects/${project.id}/pdms/pull`,{data:{refs:[pipe.ref]},timeout:120_000})).json()
  expect(result.failed).toEqual([]);expect(result.items).toHaveLength(1)
  const pipelineId = result.items[0].id
  const operation = await request.post('/api/workspace/operations', {data: {
    scope: {project_id: project.id, kind: 'pipelines', job_ids: [pipelineId]}, action: 'segment',
  }})
  expect(operation.status()).toBe(202)
  const operationId = (await operation.json()).id
  await expect.poll(async () => {
    const state = await (await request.get(`/api/workspace/operations/${operationId}`)).json()
    return state.progress.success
  }).toBe(1)
  let job=await(await request.get(`/api/jobs/${pipelineId}`)).json()
  expect(job.material_issues).toEqual([]);expect(job.pipe_cuts.count).toBe(2);expect(job.pipe_cuts.pending).toBe(true)
  const original=job.inputs
  const cutting=await request.get(`/api/jobs/${job.id}/working-idf`);expect(cutting.ok()).toBe(true)
  const workingIdf=info.outputPath('c12-working.idf')
  await fs.writeFile(workingIdf,await cutting.body())
  const cut=job.welds.find((row:{source:string})=>row.source==='split')
  job=await(await request.patch(`/api/jobs/${job.id}/welds/${cut.weld_id}`,{data:{revision:job.revision,number:'C12-CUT',classification:'shop'}})).json()
  const normal=job.welds.find((row:{source:string})=>row.source!=='split')
  job=await(await request.patch(`/api/jobs/${job.id}/welds/${normal.weld_id}`,{data:{revision:job.revision,number:'C12-MANUAL',classification:'field'}})).json()
  const task=await(await request.get(`/api/tasks/${job.task_id}`)).json()
  expect((await request.post(`/api/tasks/${task.id}/draw`,{data:{revision:task.revision}})).ok()).toBe(true)
  await expect.poll(async()=>(await(await request.get(`/api/jobs/${job.id}`)).json()).status,{timeout:120_000}).not.toMatch(/^(queued|parsing|restoring|rendering)$/)
  job=await(await request.get(`/api/jobs/${job.id}`)).json()
  expect(job.result,job.error).toBeTruthy();expect(job.result.pipe_cuts,job.warnings.join('\n')).toMatchObject({count:2,native:true})
  expect(job.engine_attempted).toBe(true);expect(job.pipe_cuts.pending).toBe(false);expect(job.inputs).toEqual(original)
  expect(job.welds.find((row:{weld_id:string})=>row.weld_id===cut.weld_id).number).toBe('C12-CUT')
  expect(job.welds.find((row:{weld_id:string})=>row.weld_id===normal.weld_id).number).toBe('C12-MANUAL')
  const cuts=job.welds.filter((row:{source:string})=>row.source==='split')
  for(const row of cuts)expect(row.location).toBeTruthy()
  const snapshot=await(await request.get(`/api/jobs/${job.id}/files/snapshot.json`)).json()
  expect(snapshot.layout_source).toBe('pdms-rendered');expect(snapshot.drawing_template.id).toBe('source')
  const delivery=info.outputPath('c12-delivery.zip');await fs.writeFile(delivery,await(await request.get(`/api/jobs/${job.id}/files/delivery.zip`)).body())
  verifyNativeDelivery(delivery,job,workingIdf,cuts.map((row:{weld_id:string})=>row.weld_id))
  await page.setViewportSize({width:1366,height:768});await page.goto('/')
  await page.getByRole('button',{name:'项目管理',exact:true}).click();await page.getByLabel('搜索项目',{exact:true}).fill(project.name)
  await page.getByRole('row').filter({has:page.getByText(project.name,{exact:true})}).getByRole('button',{name:'维护目录',exact:true}).click()
  await page.getByRole('button',{name:'SITE STABILIZER',exact:true}).click();await page.getByRole('button',{name:'ZONE PIPES',exact:true}).click()
  await page.getByRole('button',{name:'100-C-12',exact:true}).click()
  await expect(page.locator('.job-context')).toContainText('保留来源布局');await expect(page.locator('.job-context')).toContainText('2 个切管口 · 已写入交付文件')
  await expect(page.getByRole('link',{name:'下载切管 IDF',exact:true})).toBeVisible()
  await expect(page.getByText('材质尚未通过分段校验',{exact:true})).toHaveCount(0)
  await page.getByRole('tab',{name:'图纸预览',exact:true}).click()
  const preview = page.getByRole('img',{name:/100-C-12 第 1 页焊口标注图/})
  await expect(preview).toBeVisible()
  await expect.poll(() => preview.evaluate((image: HTMLImageElement) => image.naturalWidth)).toBeGreaterThan(0)
  await expect(page.getByRole('button',{name:'100-C-12',exact:true})).toBeVisible()
  await page.screenshot({path:info.outputPath('c12-plt-underlay.png')})
  await fs.writeFile(info.outputPath('c12-proof.json'),JSON.stringify({result:job.result,cut_ids:cuts.map((row:{weld_id:string})=>row.weld_id)},null,2))
})
