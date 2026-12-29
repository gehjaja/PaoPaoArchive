const {chromium}=require(process.env.ARCHIVE_PLAYWRIGHT)
const fs=require('node:fs')
const path=require('node:path')
const assert=require('node:assert/strict')
const [port,dir,stage]=process.argv.slice(2)
const out=process.env.PAO_VERIFY_OUT
const screens=path.join(out,'截图')
const base='http://127.0.0.1:'+port
const stateFile=path.join(dir,'mark.json')
const evidence={widths:{},errors:[],network:[],opens:0,manual:0,analysis:0}
fs.mkdirSync(screens,{recursive:true})
;(async()=>{
  const browser=await chromium.launch({channel:'msedge',headless:true})
  const page=await browser.newPage({viewport:{width:1280,height:830}})
  page.setDefaultTimeout(9000)
  page.on('pageerror',e=>evidence.errors.push(e.message))
  page.on('request',r=>{
    if(!r.url().startsWith(base+'/')&&!r.url().startsWith('data:')) evidence.network.push(r.url())
    if(r.url()===base+'/api/import/open')evidence.opens++
    if(r.url()===base+'/api/import')evidence.manual++
    if(r.url().endsWith('/analyze'))evidence.analysis++
  })
  const button=name=>page.getByRole('button',{name,exact:true})
  const link=name=>page.getByRole('link',{name,exact:true})
  const api=async()=>await (await page.request.get(base+'/api/library')).json()
  const reading=()=>page.locator('.reading-lines article').first().waitFor()
  const home=async()=>{
    await link('返回首页').click()
    await button('选择日志').waitFor()
  }
  const pick=async(name,content)=>{
    const picker=page.waitForEvent('filechooser')
    await button('选择日志').click()
    await (await picker).setFiles({name,mimeType:'text/plain',buffer:Buffer.from(content)})
  }
  const capture=async(name,width=1280)=>{
    await page.setViewportSize({width,height:width===800?580:830})
    await page.evaluate(()=>document.fonts.ready)
    const diff=await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)
    assert(diff<=1,name+' overflow '+diff)
    evidence.widths[name+'-'+width]=diff
    await page.screenshot({path:path.join(screens,name+'-'+width+'.png'),animations:'disabled',fullPage:true})
  }
  const waitSaved=async(id,at)=>{
    await page.waitForFunction(async({id,at})=>{
      const last=(await (await fetch('/api/library')).json()).reading
      return last?.session_id===id&&last?.position===at
    },{id,at})
  }
  const contents=['夏（饰演沈知秋）：我扮演沈知秋。','守密人：夜雨落在窗上。木桌上的旧铜牌，刻着「北栈 7」。',
    '沈知秋：我把铜牌放进口袋，沿着海堤往前走。','守密人：远处钟楼响了三声。','雨停了。']
  const first=Array.from({length:136},(_,i)=>i<contents.length?contents[i]:i%2?'守密人：远处传来第 '+i+' 声钟响。':'沈知秋：记下第 '+i+' 声。').join('\n')
  try{
    await page.goto(base+'/#/')
    await button('选择日志').waitFor()
    assert.equal(await page.locator('.sidebar').count(),0)
    if(stage==='first'){
      await button('体验示例').waitFor()
      await capture('全新首页')
      await pick('潮声钟楼.txt',first)
      await reading()
      assert.equal(await page.locator('dialog[open]').count(),0)
      assert.equal(await page.locator('.reading-lines article').count(),60)
      assert.equal(await button('AI 整理').count(),0)
      await page.getByText('有 1 条未识别发言人，已保留原文').waitFor()
      await page.getByText('雨停了。',{exact:true}).waitFor()
      evidence.unsignedPreserved=true
      assert.match(await page.locator('.reading-lines article').nth(1).innerText(),/主持人/)
      const initial=(await api()).sessions[0]
      assert.equal(initial.messages_count,136)
      for(const width of [320,390,800,1280])await capture('直接阅读',width)
      await button('下一页').click()
      await page.locator('[data-message="61"]').waitFor()
      await waitSaved(initial.id,61)
      await page.locator('.reading-lines').evaluate(el=>{el.scrollTop=720})
      await page.waitForFunction(()=>Number(document.querySelector('.reader-position progress')?.value)>62)
      const at=Number(await page.locator('.reader-position progress').getAttribute('value'))
      await waitSaved(initial.id,at)
      await home()
      await link('继续阅读').waitFor()
      const transfer=await page.evaluateHandle(content=>{
        const files=new DataTransfer()
        files.items.add(new File([content],'另一份.txt',{type:'text/plain'}))
        return files
      },first)
      await page.locator('.simple-library-foot').dispatchEvent('dragover',{dataTransfer:transfer})
      await page.getByText('松开鼠标，检查日志').waitFor()
      await page.locator('.simple-library-foot').dispatchEvent('drop',{dataTransfer:transfer})
      await transfer.dispose()
      await reading()
      await page.getByText(/这份日志已保存/).waitFor()
      assert.equal((await api()).sessions.length,1)
      await home()
      await pick('潮声钟楼.txt',first+'\n守密人：天终于亮了。')
      await reading()
      assert.equal(await page.locator('.reading-lines article').count(),1)
      await page.getByText(/已跳过 136 条/).waitFor()
      await capture('只看新内容',390)
      await home()
      await pick('潮声钟楼.txt','守密人：另一团的故事。')
      await button('按此范围打开').waitFor()
      assert.equal(await button('按此范围打开').isDisabled(),true)
      assert.equal((await api()).sessions.length,2)
      await page.getByRole('radio',{name:/整份新建/}).check()
      await button('按此范围打开').click()
      await reading()
      assert.equal((await api()).sessions.length,3)
      await home()
      await pick('备忘录.txt','这是一份个人备忘录。')
      await button('仍然保存在本机并打开').waitFor()
      assert.equal((await api()).sessions.length,3)
      await page.goto(base+'/#/')
      await page.getByRole('link',{name:/我的团次/}).click()
      await page.locator('.book-entry').filter({hasText:'136 条'}).click()
      await reading()
      await waitSaved(initial.id,at)
      assert.equal(evidence.opens,5)
      assert.equal(evidence.manual,1)
      fs.writeFileSync(stateFile,JSON.stringify({id:initial.id,at}))
      evidence.savedAt=at
    }else{
      const {id,at}=JSON.parse(fs.readFileSync(stateFile))
      await page.locator('.continue-body').getByText(new RegExp('第 '+at+' 条')).waitFor()
      for(const width of [390,800,1280]){
        await capture('一键首页',width)
        if(width===390){
          await button('全部功能').click()
          await page.locator('.sidebar.open').waitFor()
          assert.equal(await page.locator('.sidebar.open nav a').count(),17)
          await button('简洁模式').click()
          await button('选择日志').waitFor()
          await page.locator('.continue-body').getByText(new RegExp('第 '+at+' 条')).waitFor()
        }
      }
      await link('继续阅读').click()
      await reading()
      assert.equal(Number(await page.locator('.reader-position progress').getAttribute('value')),at)
      const y=await page.locator('[data-message="'+at+'"]').evaluate(row=>row.getBoundingClientRect().top-row.parentNode.getBoundingClientRect().top)
      assert(y>=-3&&y<30,'anchor at '+y)
      evidence.reopenedAt=at
      await button('下一页').click()
      await page.locator('[data-message="121"]').waitFor()
      await button('从头看').click()
      await waitSaved(id,1)
      await link('播放本团').click()
      await link('返回阅读').click()
      await reading()
      await home()
      const configure=async model=>assert((await page.request.put(base+'/api/settings',{data:{
        text_model:model,text_url:'http://127.0.0.1:9822/v1',image_enabled:false}})).ok())
      await configure('本机模拟甲')
      await pick('星星.txt',fs.readFileSync(path.join(dir,'ai.txt')))
      await reading()
      assert.equal(evidence.analysis,0)
      await button('AI 整理').click()
      await button('取消').click()
      assert.equal(evidence.analysis,0)
      await button('AI 整理').click()
      await configure('本机模拟乙')
      await button('同意发送并整理').click()
      await button('重新核对').click()
      await page.getByText(/本机模拟乙/).waitFor()
      await capture('阅读时确认AI',390)
      await button('同意发送并整理').click()
      await link('看摘要').waitFor()
      assert.equal(evidence.analysis,2)
      await link('看摘要').click()
      await page.getByRole('heading',{name:/无星车站.*候车厅/}).waitFor()
    }
    assert.deepEqual(evidence.network,[])
    assert.deepEqual(evidence.errors,[])
    fs.writeFileSync(path.join(out,'阅读-'+stage+'.json'),JSON.stringify(evidence,null,2))
    console.log('PASS '+stage+' '+JSON.stringify(evidence))
  }catch(error){
    console.error((await page.locator('main').innerText()).slice(0,300),evidence.errors)
    await page.screenshot({path:path.join(screens,'阅读诊断.png')})
    throw error
  }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
