import { useCallback, useEffect, useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, BookOpen, ChevronLeft, ChevronRight, Film, Sparkles } from 'lucide-react'
import { isRunning, pathFor, readingLink, request, send, sessionLink, sessionTitle } from './model'
import type { ImportResult, Library, Session } from './model'
import type { ImportReview } from './importReview'
import { Dialog, Feedback, Loading, Notice, useAction, useResource } from './ui'

type Props = { id: string; opened?: ImportResult['sessions'][number]; changed: () => void }
type ReadData = { session: Session; position: number; target: ImportReview['target'] }
const pageSize = 60

export function ReadingList({library}:{library:Library}) {
  const [query,search]=useState('')
  const match=query.trim().toLocaleLowerCase()
  const sessions=library.sessions.filter(s=>
    [s.title,s.module,s.filename,s.date].some(text=>text?.toLocaleLowerCase().includes(match)))
  return <section className="book-list">
    <a className="inline-link" href="#/"><ArrowLeft/>返回首页</a>
    <h1>我的团次</h1>
    {library.sessions.length>4 && <input type="search" aria-label="查找团次" placeholder="搜团名、文件名或日期"
      value={query} onChange={e=>search(e.currentTarget.value)}/>}
    {sessions.map(s=><a key={s.id} className="book-entry" href={readingLink(s.id)}>
      <BookOpen aria-hidden/>
      <div><strong>{sessionTitle(s)}</strong><small>{[s.module&&s.module!=='未知'?s.module:'',s.date,
        s.messages_count+' 条发言',library.reading?.session_id===s.id?'上次读到第 '+library.reading.position+' 条':''].filter(Boolean).join(' · ')}</small></div>
      <ChevronRight aria-hidden/>
    </a>)}
    {!sessions.length && <p className="muted">{match?'没有匹配的团次，换个关键词试试。':'还没有团次，回首页选择一份 TXT 即可。'}</p>}
  </section>
}

export function ReadingPage({id,opened,changed}:Props) {
  const endpoint='/sessions/'+pathFor(id)
  const {value,error,refresh}=useResource<ReadData>(endpoint+'/reading')
  if(!value) return <div className="reader-loading"><a className="inline-link" href="#/"><ArrowLeft/>返回首页</a>
    {error ? <Notice>{error} <button className="inline-link" onClick={()=>void refresh().catch(()=>{})}>重试</button></Notice>
      : <Loading label="正在读取日志…"/>}</div>
  return <Reader {...{id,opened,changed,endpoint,refresh}} data={value} error={error}/>
}

function Reader({id,opened,changed,endpoint,data,error,refresh}:Props & {
  endpoint:string; data:ReadData; error:string; refresh:()=>Promise<ReadData>
}) {
  const {session,target}=data
  const messages=session.messages||[]
  const count=messages.length
  const unsigned=session.parse_quality?.unmatched||0
  const onlyUnsigned=unsigned>0 && unsigned<count && session.warnings?.length===1
  const [position,setPosition]=useState(data.position)
  const [page,setPage]=useState(Math.floor((data.position-1)/pageSize))
  const [lost,setLost]=useState(false)
  const [confirm,showConfirm]=useState(false)
  const action=useAction()
  const viewport=useRef<HTMLDivElement>(null)
  const current=useRef(position)
  const timer=useRef(0)
  const requested=useRef(0)
  const saving=useRef(Promise.resolve())
  const alive=useRef(true)
  const running=isRunning(session.status)
  const start=page*pageSize
  const hasNext=start+pageSize<count
  const visible=messages.slice(start,start+pageSize)

  // Keep writes ordered when the reader is paging quickly. Store only the
  // message number, never the text, and flush on back, hide and WebView exit.
  const save=useCallback(()=>{
    window.clearTimeout(timer.current)
    const at=current.current
    if(!count || requested.current===at) return
    requested.current=at
    saving.current=saving.current.then(async()=>{
      try {
        await request(endpoint+'/reading',{method:'PUT',keepalive:true,
          headers:{'Content-Type':'application/json'},body:JSON.stringify({position:at})})
        if (alive.current) setLost(false)
      } catch {
        if(requested.current===at) requested.current=0
        if(alive.current) setLost(true)
      }
    })
  },[endpoint,count])

  useEffect(()=>{
    alive.current=true
    save()
    const hide=()=>{if(document.hidden)save()}
    document.addEventListener('visibilitychange',hide)
    window.addEventListener('pagehide',save)
    return ()=>{
      alive.current=false
      document.removeEventListener('visibilitychange',hide)
      window.removeEventListener('pagehide',save)
      save()
    }
  },[save])

  useEffect(()=>{
    if(!running) return
    const poll=window.setInterval(()=>{if(!document.hidden)void refresh().catch(()=>{})},3000)
    return ()=>window.clearInterval(poll)
  },[running,refresh])

  useEffect(()=>{
    const panel=viewport.current
    if(!panel || !count)return
    const rows=Array.from(panel.querySelectorAll<HTMLElement>('[data-message]'))
    const anchor=rows[current.current-1-start]
    panel.scrollTop=anchor && current.current>start+1 ? anchor.offsetTop-12 : 0
    let last=panel.scrollTop
    let frame=0
    const measure=()=>{
      if(last===panel.scrollTop) return
      last=panel.scrollTop
      const top=panel.getBoundingClientRect().top+18
      const index=rows.findIndex(row=>row.getBoundingClientRect().bottom>top)
      const end=panel.scrollTop+panel.clientHeight>=panel.scrollHeight-2
      const next=end ? start+rows.length : start+Math.max(0,index)+1
      if(next===current.current) return
      current.current=next
      setPosition(next)
      window.clearTimeout(timer.current)
      timer.current=window.setTimeout(save,240)
    }
    const scroll=()=>{
      cancelAnimationFrame(frame)
      frame=requestAnimationFrame(measure)
    }
    panel.addEventListener('scroll',scroll,{passive:true})
    return ()=>{panel.removeEventListener('scroll',scroll);cancelAnimationFrame(frame)}
  },[start,count,save])

  function go(to:number) {
    current.current=to*pageSize+1
    setPosition(current.current)
    setPage(to)
    if(viewport.current) viewport.current.scrollTop=0
    save()
  }

  function analyze(){
    if(!target || running || !confirm)return
    void action.run(async()=>{
      await send(endpoint+'/analyze','POST',{consent:true,analysis_target:target.token,retry_only:session.status==='failed'})
      showConfirm(false)
      changed()
      await refresh()
    })
  }

  const receipt=opened && String(opened.id)===id ?
    opened.duplicate ? '这份日志已保存，直接打开原档案' :
    opened.continuation ? '已跳过 '+opened.continuation.skipped_messages+' 条旧记录' : '已保存到本机' : ''
  const full=sessionLink(id)
  return <section className="reader" aria-label="日志阅读">
    <header className="reader-bar">
      <a className="inline-link" href="#/" onClick={save}><ArrowLeft/>返回首页</a>
      <nav aria-label="阅读工具">
        <a href={full+'?view=screening&from=read'} onClick={save}><Film/>播放本团</a>
        <a href={full} onClick={save}><BookOpen/>完整卷宗</a>
      </nav>
    </header>
    <div className="reader-title">
      <div><h1 title={sessionTitle(session)}>{sessionTitle(session)}</h1>
        <p role="status">{receipt || '保存在本机'} · {count} 条发言</p></div>
      {running ? <span role="status">AI 整理中 · {session.progress||0}%</span> :
        target && (session.status==='imported'||session.status==='failed') ?
          <button className="button secondary sm" onClick={()=>{action.clear();showConfirm(true)}}><Sparkles/>
            {session.status==='failed'?'继续整理':'AI 整理'}</button> :
        session.status==='complete' && <a className="inline-link" href={full} onClick={save}>看摘要 <ArrowRight/></a>}
    </div>
    {error && <Notice>{error} <button className="inline-link" onClick={()=>void refresh().catch(()=>{})}>重新读取</button></Notice>}
    {lost && <Notice>阅读位置未保存。<button className="inline-link" onClick={save}>重试</button></Notice>}
    <div className="reading-lines" tabIndex={0} ref={viewport} aria-label="跑团原文">
      {!!session.warnings?.length && (!onlyUnsigned || page===0) && <details className="reader-warning">
        <summary>{onlyUnsigned ? '有 '+unsigned+' 条未识别发言人，已保留原文' : '部分内容需要核对'}</summary>
        {session.warnings.map((msg,i)=><p key={i}>{msg}</p>)}</details>}
      {!count && <p className="muted">没有识别到发言。可以在完整卷宗中下载原文件。</p>}
      {visible.map(message=><article key={message.id} data-message={message.id} data-role={message.role}>
        <div className="reader-speaker">
          <span>{message.speaker||'原文'}</span>
          {message.role==='keeper' && <small>主持人</small>}
          <time>{message.time}</time>
        </div>
        <p>{message.text}</p>
      </article>)}
    </div>
    <footer className="reader-foot">
      <div>{page>0 && <button className="inline-link" onClick={()=>go(page-1)}><ChevronLeft/>上一页</button>}</div>
      {count>0 && <div className="reader-position">
        <progress value={position} max={count} aria-label="阅读进度"/>
        <span>第 {position} 条 / 共 {count} 条</span>
      </div>}
      <div>{hasNext?<button className="inline-link" onClick={()=>go(page+1)}>下一页<ChevronRight/></button>:
        position>1 && <button className="inline-link" onClick={()=>go(0)}>从头看</button>}</div>
    </footer>
    {confirm && target && <Dialog title="用 AI 整理这团日志？" close={()=>showConfirm(false)} dismissible={!action.busy}>
      <p className="reader-model">{target.source==='dsh'?'DSH NEXT':'自定义 API'} · {target.channel} · {target.model}</p>
      <p>这团日志的原文会发送到以上模型，整理剧情、线索和调查员。按渠道额度计费，已开启的传记续写可能额外收费。</p>
      {target.portraits && <Notice tone="info">自动画像已开启。外貌资料和参考图会发送给图像服务，可能产生生图费用。</Notice>}
      {session.status==='failed' && <p>将尝试继续上次的分析。已提交的请求可能已经计费。</p>}
      <Feedback action={action}/>
      <div className="actions dialog-actions">
        <button className="button quiet" disabled={action.busy} onClick={()=>showConfirm(false)}>取消</button>
        {action.error ? <button className="button secondary" disabled={action.busy}
          onClick={()=>void action.run(async()=>{await refresh()})}>重新核对</button> :
          <button className="button primary" disabled={action.busy} onClick={analyze}>同意发送并整理</button>}
      </div>
    </Dialog>}
  </section>
}
