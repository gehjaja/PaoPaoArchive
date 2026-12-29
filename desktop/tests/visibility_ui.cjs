const { chromium } = require(process.env.ARCHIVE_PLAYWRIGHT || 'playwright')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const [port, merged, reset] = process.argv.slice(2)
const origin = 'http://127.0.0.1:' + Number(port)
const out = process.env.PAO_VERIFY_OUT || 'desktop/.build'
const evidence = { downloads: [], errors: [], confirmations: [] }
const record = () => fs.writeFileSync(path.join(out, 'visibility.json'), JSON.stringify(evidence, null, 2))

;(async () => {
  const browser = await chromium.launch({ channel: 'msedge', headless: true, args: ['--mute-audio'] })
  try {
    const page = await browser.newPage({ viewport: { width: 1320, height: 960 } })
    page.setDefaultTimeout(8000)
    page.on('pageerror', e => evidence.errors.push(e.message))
    let approveWidening = false
    page.on('dialog', async d => {
      evidence.confirmations.push(d.message())
      if (d.message().includes('删除本模组回放校对') || (approveWidening && d.message().includes('确认修改限阅'))) await d.accept()
      else await d.dismiss()
    })
    const button = name => page.getByRole('button', { name, exact: true })
    const submit = async (name, method) => {
      const ready = page.waitForResponse(r => new URL(r.url()).pathname === '/api/screening' && r.request().method() === method)
      await button(name).click()
      assert.equal((await ready).status(), 200)
    }
    async function download(sid, stage) {
      await page.goto(origin + '/#/paper/' + sid)
      const preview = page.frameLocator('iframe[title="团报预览"]')
      await preview.getByText(/公共版/).first().waitFor()
      const before = await preview.locator('body').innerText()
      const received = page.waitForEvent('download')
      await button('导出 HTML').click()
      const file = path.join(out, stage + '.html')
      await (await received).saveAs(file)
      const html = fs.readFileSync(file, 'utf8')
      const markers = text => ['钟响', '天台', '红灯'].filter(k => text.includes(k))
      evidence.downloads.push({ stage, preview: markers(before), html: markers(html) })
      record()
    }
    const screening = sid => page.goto(origin + '/#/sessions/' + sid + '?view=screening')
    await download(merged, '合并前')
    await screening(merged)
    await page.locator('.reel button').nth(1).click()
    await page.locator('.cinema-line-quote').filter({hasText: '天台'}).waitFor()
    await submit('并入前一幕', 'PUT')
    await page.waitForFunction(() => document.querySelectorAll('.reel button').length === 1)
    await page.getByLabel('幕标题', {exact:true}).fill('合并后仅修订标题')
    await submit('保存分幕与校对', 'PUT')
    await download(merged, '合并改标题后')
    await download(reset, '同模组重建前')
    await screening(reset)
    await button('管理').click()
    await submit('删除回放并重新生成', 'DELETE')
    await download(reset, '同模组重建后')
    console.log(JSON.stringify(evidence.downloads))
    for (const item of evidence.downloads) {
      assert.deepEqual(item.preview, ['钟响'], item.stage)
      assert.deepEqual(item.html, item.preview, item.stage)
    }
    // Keep a previously reviewed individual dossier open in a second tab.
    const dossier = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    dossier.on('pageerror', e => evidence.errors.push(e.message))
    dossier.setDefaultTimeout(8000)
    const url = origin + '/#/modules?name=' + encodeURIComponent('雾港') + '&view=dossiers'
    await dossier.goto(url)
    await dossier.locator('.player-dossier-controls select').nth(1).selectOption({label:'乙'})
    await dossier.getByText('玩家视角预览 · 乙').waitFor()
    const personal = dossier.getByRole('button', {name:'下载个人 HTML'})
    async function individual(stage, expected) {
      const file = path.join(out, stage + '.html')
      const received = dossier.waitForEvent('download')
      await personal.click()
      await (await received).saveAs(file)
      const html = fs.readFileSync(file, 'utf8')
      assert.ok(html.includes('钟响') && !html.includes('天台'))
      assert.equal(html.includes('红灯'), expected)
    }
    await individual('乙个人校对前', false)
    await page.goto(url)
    await page.locator('.player-dossier-review-title').click()
    await page.getByLabel('校对范围').selectOption('all')
    const secret = page.locator('.player-dossier-review-row').filter({hasText:'红灯'})
    await secret.getByText(/限阅后可见 · 仅守密人/).waitFor()
    await secret.getByText('核对本句限阅').click()
    await page.locator('.cinema-line-quote').filter({hasText:'红灯'}).waitFor()
    await page.getByText('本句限阅 · 仅守密人').waitFor()
    const range = page.getByLabel('限阅修改范围')
    assert.equal(await range.inputValue(), 'keep')
    await page.locator('.cinema-permission summary').click()
    for (const width of [390, 800, 1320]) {
      await page.setViewportSize({width, height: 900})
      await range.scrollIntoViewIfNeeded()
      await page.waitForTimeout(300)
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)
      assert.ok(overflow <= 1, 'overflow ' + width + ': ' + overflow)
      await page.screenshot({path: path.join(out, '限阅-' + width + '.png')})
    }
    await range.selectOption('line')
    await page.locator('.cinema-permission-people').getByLabel('乙').check()
    const oldCount = evidence.confirmations.length
    await button('保存分幕与校对').click()
    assert.equal(evidence.confirmations.length, oldCount + 1)
    assert.match(evidence.confirmations.at(-1), /扩大 1 句/)
    await individual('乙取消扩大后', false)
    approveWidening = true
    await submit('保存分幕与校对', 'PUT')
    await page.getByText('本句限阅 · 乙').waitFor()
    const files = []
    dossier.on('download', d => files.push(d.suggestedFilename()))
    const conflict = dossier.waitForResponse(r => new URL(r.url()).pathname === '/api/p3/dossiers/export')
    await personal.click()
    assert.equal((await conflict).status(), 409)
    await dossier.getByText('重新预览', {exact:true}).click()
    await dossier.locator('.player-dossier-entry summary').filter({hasText:'红灯'}).waitFor()
    assert.deepEqual(files, [])
    await individual('乙重新预览后', true)
    assert.equal(files.length, 1)
    await page.locator('.cinema-bar select').nth(2).selectOption('public')
    const received = page.waitForEvent('download')
    await button('导出当前预览 HTML').click()
    const publicFile = path.join(out, '单句改动后公共回放.html')
    await (await received).saveAs(publicFile)
    const movie = fs.readFileSync(publicFile, 'utf8')
    assert.ok(movie.includes('钟响') && !movie.includes('天台') && !movie.includes('红灯'))
    evidence.individual = {stale: 409, canceled: '钟响', refreshed: '钟响、红灯', public: '钟响'}
    await dossier.close()
    // Rehearse restoring a file with a broader audience, then undo it at the
    // restore point. The two inputs are actual local ZIPs, not mocked responses.
    await page.goto(origin + '/#/vault')
    const archive = await page.request.get(origin + '/api/backup')
    assert.equal(archive.status(), 200)
    const buffer = await archive.body()
    const editUrl = origin + '/api/screening?module=' + encodeURIComponent('雾港')
    async function changeRule(removeAccess) {
      const info = await (await page.request.get(editUrl)).json()
      const cuts = Object.values(info.edits.cuts)
      if (removeAccess) {
        const id = info.people.find(person => person.name === '乙').id
        cuts.find(cut => cut.audience?.includes(id)).audience = []
      } else info.edits.style = '只在预览后修改这一次'
      assert.equal((await page.request.put(editUrl, {data: info})).status(), 200)
    }
    const dialog = page.getByRole('dialog')
    async function openBackup() {
      await page.locator('input[accept*="zip"]').setInputFiles({name:'雾港原始备份.zip', mimeType:'application/zip', buffer})
      await dialog.getByText('分享范围可能扩大').waitFor()
      await dialog.getByText(/1 句限阅将移除或放宽/).waitFor()
      const table = dialog.getByRole('table', {name:'备份差异'})
      assert.deepEqual(await table.getByRole('row').filter({hasText:'放映室限阅'}).locator('td').allTextContents(), ['0','0','1'])
    }
    await changeRule(true)
    await page.setViewportSize({width:390,height:844})
    await openBackup()
    assert.ok(await dialog.evaluate(d => d.scrollWidth <= d.clientWidth + 1))
    await page.screenshot({path:path.join(out, '恢复确认-390.png'), animations:'disabled'})
    await changeRule(false)
    await button('确认恢复').click()
    await dialog.getByText(/请重新预览后再恢复/).waitFor()
    await button('取消').click()
    await openBackup()
    await button('确认恢复').click()
    await page.getByText(/备份已恢复。可以回到档案馆/).waitFor()
    const has乙 = async () => {
      const info = await (await page.request.get(editUrl)).json()
      return Object.values(info.edits.cuts).some(cut => cut.audience?.includes(info.people.find(p => p.name === '乙').id))
    }
    assert.equal(await has乙(), true)
    await page.setViewportSize({width:1280, height:900})
    await page.locator('.vault-points li').filter({hasText:'恢复前'}).getByRole('button').first().click()
    await dialog.getByRole('table', {name:'备份差异'}).waitFor()
    assert.equal(await dialog.getByText('分享范围可能扩大').count(), 0)
    await button('确认恢复').click()
    await page.getByText('已恢复至所选恢复点。').waitFor()
    assert.equal(await has乙(), false)
    evidence.restore = { staleBlocked: true, fileWideningWarned: true, pointUndo: true }
    await page.goto(origin + '/#/guide')
    await page.getByRole('link', {name:'校对限阅',exact:true}).click()
    const focus = page.locator('#limits')
    assert.ok(await focus.evaluate(el => document.activeElement === el && el.getBoundingClientRect().top < innerHeight))
    assert.match(await focus.innerText(), /只改本句/)
    const label = process.env.PAO_EXPECT_LABEL || fs.readFileSync(path.resolve('desktop/usage.txt'),'utf8').split(/\r?\n/)[0].match(/ RC\d+$/)?.[0].trim() || ''
    assert.equal(await page.locator('meta[name="archive-candidate"]').getAttribute('content'), label)
    await page.locator('.side-footer').getByText(('v1.4.0 '+label).trim()).waitFor()
    evidence.guide = (label+' 侧栏和教程锚点已核对').trim()
    assert.deepEqual(evidence.errors, [])
  } finally {
    record()
    await browser.close()
  }
})().catch(e => {console.error(e); process.exitCode = 1})
