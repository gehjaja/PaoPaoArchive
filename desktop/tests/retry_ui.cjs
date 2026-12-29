const {chromium}=require(process.env.ARCHIVE_PLAYWRIGHT)
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const [port,release]=process.argv.slice(2)
const url='http://127.0.0.1:'+Number(port)+'/#/tasks'
const out=process.env.PAO_VERIFY_OUT
const shots=path.join(out,'截图')
fs.mkdirSync(shots,{recursive:true})
const info={errors:[],dialogs:[],actions:[],widths:{}}
;(async()=>{
  const browser=await chromium.launch({channel:'msedge',headless:true,args:['--mute-audio']})
  const context=await browser.newContext({viewport:{width:1320,height:860}})
  const page=await context.newPage(),old=await context.newPage()
  let accept=false
  for(const win of [page,old]){
    win.setDefaultTimeout(9600)
    win.on('pageerror',e=>info.errors.push(e.message))
    win.on('dialog',async d=>{
      info.dialogs.push({accepted:accept,text:d.message()})
      await (accept?d.accept():d.dismiss())
    })
    win.on('request',req=>{
      if(req.method()==='POST'){
        const p=new URL(req.url()).pathname
        info.actions.push([p.split('/')[2],req.postDataJSON().action])
      }
    })
  }
  const card=name=>page.locator('form.panel').filter({hasText:name+'.txt'})
  const btn=(win,text)=>win.getByRole('button',{name:text,exact:true})
  const shot=async(name,part)=>part.screenshot({path:path.join(shots,name+'.png'),animations:'disabled'})
  try{
    await page.goto(url)
    const previous=card('旧记录'),current=card('重试'),dupe=card('重复')
    await previous.getByText('报告待更新',{exact:true}).waitFor()
    assert.equal(await previous.getByText('授权模型分析',{exact:true}).count(),0)
    assert(!(await previous.innerText()).includes('98765'))
    await dupe.getByText('已跳过',{exact:true}).waitFor()
    assert.equal(await dupe.locator('button').count(),0)
    await shot('旧记录提示',previous)
    await btn(previous,'更新变化报告').click()
    await previous.getByText('完成',{exact:true}).waitFor()
    await previous.getByText(/旧记录缺少本次用量/).waitFor()
    assert.equal(info.dialogs.length,0)
    assert.deepEqual(info.actions,[['intake','重试']])
    // Leave the second window on a previously returned list. Its next POST
    // still goes to the server, just as it would after a delayed UI refresh.
    const cached=await context.request.get('http://127.0.0.1:'+port+'/api/intake')
    await old.route('**/api/intake',route=>route.fulfill({response:cached}))
    await old.goto(url)
    await btn(old,'从断点继续').waitFor()
    await btn(page,'从断点继续').click()
    assert.equal(info.dialogs.length,1)
    assert.equal(info.actions.length,1)
    accept=true
    await btn(page,'从断点继续').click()
    await current.locator('em').filter({hasText:'分析中'}).waitFor()
    assert(!(await current.innerText()).includes('模拟断线'))
    assert(!(await current.innerText()).includes('undefined%'))
    await page.getByText(/部分用量尚未返回/).first().waitFor()
    await shot('正在断点续传',page)
    fs.writeFileSync(release,'continue')
    await current.getByText('完成',{exact:true}).waitFor()
    await current.getByText(/本次调用 2 次，其中 2 次返回用量/).waitFor()
    assert.match(await current.locator('.task-usage').innerText(),/总令牌数\s*72/)
    assert(!/模拟断线|98765|total_tokens/.test(await page.locator('main').innerText()))
    await shot('自动续写用量',current)
    const rejected=old.waitForResponse(r=>r.url().includes('/api/jobs/')&&r.request().method()==='POST')
    await btn(old,'从断点继续').click()
    info.stale=(await rejected).status()
    assert.equal(info.stale,409)
    await old.getByText(/没有重复提交/).first().waitFor()
    assert.deepEqual(info.actions,[['intake','重试'],['jobs','分析'],['jobs','分析']])
    await page.reload()
    await current.getByText(/本次调用 2 次/).waitFor()
    await previous.getByText(/旧记录缺少本次用量/).waitFor()
    for(const width of [1320,800,390]){
      await page.setViewportSize({width,height:860})
      const extra=await page.evaluate(()=>document.documentElement.scrollWidth-window.innerWidth)
      assert(extra<=0,'horizontal overflow '+width+' '+extra)
      info.widths[width]=extra
      if(width===390)await shot('自动续写用量-390',current)
    }
    assert.deepEqual(info.errors,[])
    fs.writeFileSync(path.join(out,'断点界面.json'),JSON.stringify({...info,usage:72,refresh:true,duplicateSkipped:true},null,2))
  }catch(e){
    await page.screenshot({path:path.join(shots,'断点调试.png')}).catch(()=>{})
    console.error(info,await page.locator('main').innerText().then(t=>t.slice(0,380)).catch(()=>''))
    throw e
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
