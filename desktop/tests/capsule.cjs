const {chromium}=require(process.env.ARCHIVE_PLAYWRIGHT||'playwright')
const assert=require('node:assert/strict')
;(async()=>{
 const browser=await chromium.launch({channel:'msedge',headless:true})
 try{
 const page=await browser.newPage({viewport:{width:1240,height:840}})
 const errors=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.on('response',r=>{if(r.status()>=400)errors.push(r.status()+' '+r.url())})
 page.setDefaultTimeout(5000)
 const base='http://127.0.0.1:'+Number(process.argv[2])+'/'
 await page.goto(base)
 await page.locator('.hero').waitFor()
 const nav=page.locator('.sidebar nav a')
 assert.equal(await nav.count(),0)
 await page.getByRole('button',{name:'选择日志',exact:true}).waitFor()
 await page.getByRole('button',{name:'全部功能',exact:true}).click()
 assert.equal(await nav.count(),17)
 for(let i=0;i<17;i++){
  await nav.nth(i).click()
  await page.waitForTimeout(240)
  assert((await page.locator('main').innerText()).trim().length>1,'entry '+i)
  if(i===0){
    assert((await page.locator('main').innerText()).includes('沈知秋'))
    for(const text of ['继续阅读','最新团报','待确认','后台任务','团次卷宗','模组档案','调查员'])await page.locator('main').getByText(text).first().waitFor()
  }
  if(i===1){
    const search=page.getByPlaceholder('搜索标题、模组或摘要')
    await search.fill('十三声')
    await nav.nth(2).click()
    await nav.nth(1).click()
    assert.equal(await search.inputValue(),'十三声')
    await search.fill('')
  }
  if(i===4){
    await page.locator('.caps-wall a').first().click()
    await page.locator('.life-tabs').waitFor()
    assert.equal(await page.locator('.life-tabs button').count(),10)
    await page.locator('.life-tabs button').nth(5).click()
    await nav.nth(4).click()
    await page.locator('.caps-wall a').first().click()
    await page.locator('.life-tabs').waitFor()
    assert.equal(await page.locator('.life-tabs button').nth(5).getAttribute('aria-current'),'page')
    await page.locator('.life-stamp').waitFor()
    await page.locator('.life-print').waitFor()
    assert.match(await page.locator('.life-print small').innerText(),/№\s*\w{6}/)
  }
  if(i===5){
    await page.locator('.caps-row').first().waitFor()
    await page.locator('select').last().selectOption({index:1})
    await page.getByText('导出对比表').waitFor()
    await page.locator('.caps-row.different').first().waitFor()
    const exportReady=page.waitForEvent('download')
    await page.getByText('导出对比表').click()
    assert((await exportReady).suggestedFilename().endsWith('.csv'))
    await page.getByText('故事时间').click()
    await page.getByText('跑团日期').click()
    await page.getByText('从头回放至此团').click()
    await page.locator('.caps-film').waitFor()
    await page.getByText('上一团',{exact:true}).click()
    await page.locator('.caps-row').first().waitFor()
    assert(!(await page.locator('main').innerText()).includes('空白的名字'))
    await page.getByText('返回现在').click()
    await page.getByText('第 2 / 2 团',{exact:true}).waitFor()
    assert(await page.getByText('下一团',{exact:true}).isDisabled())
  }
  if(i===7){
    const f=page.frameLocator('iframe')
    await f.locator('h1').waitFor()
    await page.getByLabel('知情范围').selectOption('keeper')
    await f.getByText(/守密人完整版/).waitFor()
    for(const field of ['报社名称','落款','水印'])await page.getByLabel(field).fill('验收'+field)
    await page.getByText('更新预览',{exact:true}).click()
    for(const field of ['报社名称','落款','水印'])await f.getByText('验收'+field).first().waitFor()
    for(let j=0;j<6;j++){
      await page.getByLabel('团报模板').selectOption({index:j})
      await page.getByText('更新预览',{exact:true}).click()
      await f.locator('h1').waitFor()
    }
    const section=page.locator('.caps-paper details').first()
    await section.locator('summary').click()
    await section.locator('textarea').fill('钟楼特别号')
    await section.getByText('锁定',{exact:true}).click()
    assert(await section.locator('textarea').isDisabled())
    await page.getByText('更新预览',{exact:true}).click()
    await f.getByText(/钟楼特别号/).waitFor()
    const mobileToggle=page.getByRole('button',{name:'手机预览',exact:true})
    // Return from the editor to the preview toolbar before clicking.
    await page.evaluate(()=>window.scrollTo({top:0,behavior:'instant'}))
    await page.waitForFunction(()=>window.scrollY===0)
    await mobileToggle.hover()
    await mobileToggle.click()
    // Measure the settled frame after the preview switches modes and animates.
    await page.getByText('桌面预览').waitFor()
    await page.locator('iframe').evaluate(async frame => {
      await Promise.all(frame.getAnimations({subtree:false}).map(animation=>animation.finished))
      console.log('mobile preview width',frame.getBoundingClientRect().width)
    })
    assert((await page.locator('iframe').boundingBox()).width<=390)
    await page.getByText('桌面预览').click()
    await section.getByText('解锁',{exact:true}).click()
    await section.getByText('重新提取').click()
    await page.getByText('更新预览',{exact:true}).click()
    await f.locator('h1').waitFor()
    await page.getByText('保存版本',{exact:true}).click()
    await page.getByText('已保存独立版本。').waitFor()
    await page.evaluate(()=>window.scrollTo(0,0))
    await page.waitForTimeout(450)
    await page.screenshot({path:'desktop/.build/paper140.png'})
    await page.getByLabel('知情范围').selectOption('public')
    await f.getByText(/公共版/).waitFor()
  }
  if(i===10){
    await page.getByText('＋ 添加目录').click()
    await page.getByText('＋ 添加目录').click()
    assert.equal(await page.getByLabel('日志目录').count(),2)
    assert(!(await page.getByText('启用托盘监控').locator('input').isChecked()))
  }
  if(i===14){
    for(let j=0;j<5;j++)await page.locator('[aria-pressed]').nth(j).click()
    await page.locator('input[type=range]').first().fill('19')
    await page.locator('input[type=range]').last().fill('105')
    await page.getByText('页面动效').click()
    for(const name of ['操作提示音','环境音乐']){
      const input=page.getByLabel(name)
      await input.check()
      assert(await input.isChecked())
      await input.uncheck()
    }
    await page.getByLabel('背景图片').setInputFiles({name:'test.png',mimeType:'image/png',buffer:await page.screenshot()})
    await page.waitForTimeout(400)
    await page.reload()
    await page.getByText('恢复默认外观').waitFor()
    assert.equal(await page.locator('html').getAttribute('data-motion'),'false')
    assert((await page.locator('html').getAttribute('style')).includes('data:image/png'))
    for(const name of ['操作提示音','环境音乐'])assert(!(await page.getByLabel(name).isChecked()))
    assert.equal(await page.locator('input[type=range]').first().inputValue(),'19')
    assert.equal(await page.locator('input[type=range]').last().inputValue(),'105')
    await page.getByText('恢复默认外观').click()
  }
 }
 await page.setViewportSize({width:800,height:580})
 for(const k of ['time','paper','auto','lives','appearance','vault']){
  await page.goto(base+'#/'+k)
  await page.waitForTimeout(350)
  const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)
  console.log(k,'overflow',overflow)
  assert(overflow<=1)
 }
 assert.deepEqual(errors,[])
 console.log('All 17 navigation links, 6 templates, 5 themes and narrow layouts passed')
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
