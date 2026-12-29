import { useEffect, useRef, useState } from 'react'
import {Cover, Highlights} from './capsule'
import { ArrowRight, BookOpen, CircleHelp, Clock3, Film, FolderOpen, HardDrive, ScrollText, Search, Settings2, Upload, UserRound } from 'lucide-react'
import { filterSessions, readingLink, send, sessionLink, sessionTitle, unknown } from './model'
import type { ImportResult, Library } from './model'
import { RawSearchPanel, type RawSearch } from './rawSearch'
import { Empty, Feedback, InvestigatorCard, Notice, PageHeading, SectionTitle, SessionRow, useAction, useResource } from './ui'

type LibraryProps = { library: Library; refresh: () => void }

export function Home({ library, refresh, rawSearch, onRawSearch, simple, openLogs }: LibraryProps & {
  rawSearch: RawSearch | null; onRawSearch: (next: RawSearch | null) => void
  simple: boolean; openLogs: (files: File[]) => void
}) {
  const action = useAction()
  const input = useRef<HTMLInputElement>(null)
  const [dragging, drag] = useState(false)
  const recent = filterSessions(library.sessions, '', 'all', 'all', 'newest').slice(0, 4)
  const groups = new Set(library.sessions.map(session => session.module).filter(module => module && module !== unknown))

  useEffect(()=>{
    if(!simple)return
    // Dropping in a blank part of the start screen should not navigate the
    // WebView to a TXT or require the user to aim at the exact button.
    function over(event:DragEvent) {
      if(!event.dataTransfer?.types.includes('Files'))return
      event.preventDefault()
      drag(true)
    }
    function leave(event:DragEvent) {
      if(!event.relatedTarget)drag(false)
    }
    function drop(event:DragEvent) {
      drag(false)
      if(event.defaultPrevented || !event.dataTransfer?.files.length)return
      event.preventDefault()
      if(!action.busy) openLogs(Array.from(event.dataTransfer.files))
    }
    window.addEventListener('dragover',over)
    window.addEventListener('dragleave',leave)
    window.addEventListener('drop',drop)
    return ()=>{
      window.removeEventListener('dragover',over)
      window.removeEventListener('dragleave',leave)
      window.removeEventListener('drop',drop)
    }
  },[simple,action.busy,openLogs])

  function demo() {
    void action.run(async () => {
      const imported = await send<ImportResult>('/demo', 'POST')
      refresh()
      const [example] = imported.sessions
      location.hash = example ? (simple ? readingLink(example.id) : sessionLink(example.id)) : '#/sessions'
    })
  }

  return <>
    <section className={'hero' + (dragging ? ' receiving' : '')} aria-labelledby="home-title"
      onDragOver={e=>{e.preventDefault();drag(true)}}
      onDragLeave={e=>{if (!(e.relatedTarget instanceof Node) || !e.currentTarget.contains(e.relatedTarget)) drag(false)}}
      onDrop={e=>{e.preventDefault();drag(false);if(!action.busy) openLogs(Array.from(e.dataTransfer.files))}}>
      <div className="hero-copy">
        <div className="hero-category"><span /> 克苏鲁的呼唤 · 第七版</div>
        <h1 id="home-title">{simple?'打开跑团日志':'泡泡档案馆'}</h1>
        <p>{dragging ? '松开鼠标，检查日志' : simple?'把骰娘 TXT 拖到首页，或点下方按钮。':'选择骰娘日志，或把 TXT 拖到这里。'}</p>
        <div className="actions">
          <input ref={input} hidden multiple type="file" aria-label="选择跑团日志" accept=".txt,text/plain"
            onChange={e=>{openLogs(Array.from(e.currentTarget.files||[]));e.currentTarget.value=''}} />
          <button type="button" className="button primary" onClick={()=>input.current?.click()} disabled={action.busy}><Upload /> {simple?'选择日志':'导入日志'}</button>
          {(!simple || !library.sessions.length) && <button className="button hero-secondary" onClick={demo} disabled={action.busy}>
            <BookOpen /> {action.busy ? '正在装入…' : '体验示例'}
          </button>}
        </div>
        {simple && <small className="local-hint"><HardDrive aria-hidden/>单份日志自动存到本机，不调用 AI。</small>}
      </div>
    </section>
    <Feedback action={action} />
    <Highlights library={library} simple={simple} />
    {simple ? <div className="simple-library-foot">
      {library.sessions.length>0 ? <a className="inline-link" href="#/sessions?view=books"><BookOpen/>我的团次（{library.sessions.length}）</a>
        : <span>还没有日志？可以先体验示例。</span>}
      <a className="inline-link" href="#/guide"><CircleHelp /> 使用教程</a>
    </div> : <>
    <RawSearchPanel search={rawSearch} onSearch={onRawSearch} />
    <div className="home-stats">
      <a className="stat-card" href="#/sessions"><span className="stat-icon"><ScrollText /></span><span>团次卷宗<strong>{library.sessions.length}</strong></span></a>
      <a className="stat-card" href="#/modules"><span className="stat-icon"><FolderOpen /></span><span>模组档案<strong>{groups.size}</strong></span></a>
      <a className="stat-card" href="#/investigators"><span className="stat-icon"><UserRound /></span><span>调查员<strong>{library.investigators.length}</strong></span></a>
    </div>
    <div className="home-lower">
      <section className="panel latest">
        <SectionTitle title="近期团次"><a className="inline-link" href="#/sessions">查看全部</a></SectionTitle>
        {recent.length ? recent.map(item => <SessionRow key={item.id} session={item} />)
          : <Empty icon="file" title="还没有团次卷宗" description="归档第一份骰娘日志后，可在这里继续阅读。" />}
      </section>
      <section className="panel quick-start">
        <SectionTitle title="档案助手" />
        <a href="#/guide"><span className="quick-icon"><CircleHelp /></span><span><strong>使用教程</strong><small>从体验示例到导出第一份卷宗</small></span></a>
        <a href="#/settings"><span className="quick-icon"><Settings2 /></span><span><strong>模型设置</strong><small>连接文本分析及图像服务</small></span></a>
        <a href="#/settings?view=storage"><span className="quick-icon"><HardDrive /></span><span><strong>备份与恢复</strong><small>保存原文、卷宗及画像</small></span></a>
      </section>
    </div>
    </>}
  </>
}

export function Sessions({ library, initialModule }: { library: Library; initialModule?: string }) {
  const key='filters-'+(initialModule||'')
  const saved=JSON.parse(sessionStorage.getItem(key)||'{}')
  const [query, setQuery] = useState<string>(saved.query||'')
  const [group, setGroup] = useState<string>(initialModule || saved.group || 'all')
  const [status, setStatus] = useState<string>(saved.status||'all')
  const [order, setOrder] = useState<string>(saved.order||'newest')
  useEffect(()=>sessionStorage.setItem(key,JSON.stringify({query,group,status,order})),[key,query,group,status,order])
  const groups = [...new Set(library.sessions.map(session => session.module || unknown))].sort((a, b) => a.localeCompare(b, 'zh'))
  const filtered = filterSessions(library.sessions, query, group, status, order)
  return <>
    <PageHeading title="团次卷宗" details="查阅各次跑团的剧情、线索与原始日志。" actions={<a className="button primary" href="#/import"><Upload /> 导入日志</a>} />
    <div className="panel filter-bar">
      <label className="search-input"><Search /><input type="search" placeholder="搜索标题、模组或摘要" value={query}
        onKeyDown={event => { if (event.key === 'Escape' && query) setQuery('') }}
        onChange={event => setQuery(event.currentTarget.value)} /></label>
      <select aria-label="按模组筛选" value={group} onChange={event => setGroup(event.currentTarget.value)}>
        <option value="all">全部模组</option>{groups.map(value => <option key={value}>{value}</option>)}
      </select>
      <select aria-label="按状态筛选" value={status} onChange={event => setStatus(event.currentTarget.value)}>
        <option value="all">全部状态</option><option value="imported">待分析</option><option value="queued">已排队</option><option value="running">分析中</option><option value="failed">需重试</option><option value="complete">已归档</option>
      </select>
      <select aria-label="按日期排序" value={order} onChange={event => setOrder(event.currentTarget.value)}>
        <option value="newest">最新在前</option><option value="oldest">最早在前</option>
      </select>
    </div>
    <p className="results-summary" role="status">
      共 <strong>{library.sessions.length}</strong> 个团次
      {(query || group !== 'all' || status !== 'all') && <>，当前显示 <strong>{filtered.length}</strong> 个</>}
      {(query || group !== 'all' || status !== 'all') && <button type="button" className="inline-link" onClick={() => { setQuery(''); setGroup('all'); setStatus('all') }}>清除筛选</button>}
    </p>
    <section className="panel results" aria-label="卷宗列表">
      {filtered.length ? <ul className="session-list">{filtered.map(item => <li key={item.id}><SessionRow session={item} /></li>)}</ul>
        : <Empty icon="file" title={library.sessions.length ? '没有符合条件的卷宗' : '还没有团次卷宗'} description={library.sessions.length ? '试试其他关键字或筛选条件。' : '可以先导入跑团日志，建立第一条档案。'}
          action={library.sessions.length
            ? <button type="button" className="button secondary sm" onClick={() => { setQuery(''); setGroup('all'); setStatus('all') }}>清除筛选</button>
            : <a className="button primary sm" href="#/import">导入日志</a>} />}
    </section>
  </>
}

export function Modules({ library }: { library: Library }) {
  const modules = new Map<string, Library['sessions']>()
  for (const session of filterSessions(library.sessions, '', 'all', 'all', 'newest')) {
    const group = session.module || unknown
    modules.set(group, [...(modules.get(group) || []), session])
  }
  return <>
    <PageHeading title="模组档案" details={`${modules.size} 个模组 · ${library.sessions.length} 个团次`} />
    {modules.size ? <div className="modules-grid">
      {[...modules].map(([module, entries]) => {
        const latest = entries[0]
        const names = new Set<string>()
        for (const item of entries) for (const person of item.investigators || []) names.add(person.name)
        return <section className="panel module-card" key={module}>
          <div className="module-cover-frame">
            <span className="module-cover-fallback" aria-hidden="true">{module.slice(0, 1)}</span>
            <Cover module={module} editable />
            <span className="module-cover-count">{entries.length} 个团次</span>
          </div>
          <div className="module-card-head">
            <h2>{module}</h2>
            <p className="module-card-meta">
              {latest?.date && <span><Clock3 aria-hidden /> 最近 {latest.date}</span>}
              {names.size > 0 && <span>出场 {names.size} 位调查员</span>}
            </p>
          </div>
          <div className="module-card-links">
            {module !== unknown && <a className="button secondary module-open" href={'#/modules?name=' + encodeURIComponent(module)}>打开模组档案<ArrowRight aria-hidden /></a>}
            {module !== unknown && <a className="button quiet" href={'#/paper/' + latest.id}>最新团报</a>}
          </div>
          <ul className="session-list module-sessions">
            {entries.slice(0, 4).map(item => <li key={item.id}><SessionRow key={item.id} session={item} /></li>)}
          </ul>
          {entries.length > 4 && <a className="inline-link" href={'#/sessions?module=' + encodeURIComponent(module)}>查看全部 {entries.length} 个团次</a>}
        </section>
      })}
    </div> : <div className="panel"><Empty icon="folder" title="还没有模组档案" description="团次分析会识别模组名称，也可以手动填写。" /></div>}
  </>
}

type AliasIndex = {
  people:Record<string,{name:string;aliases:string[];rounds:{sid:string;players:string[];ref:number|null}[]}>
  matches:{source:string;target:string;reasons:string[];separate:boolean}[]
}

export function Investigators({ library,changed }: { library: Library; changed:()=>void }) {
  const index=useResource<AliasIndex>('/library/aliases?rev='+library.sessions.length+'-'+encodeURIComponent(library.sessions.reduce((v,s)=>s.modified&&s.modified>v?s.modified:v,''))+'-'+library.investigators.length)
  const [ignored,showIgnored]=useState(false)
  const action=useAction()
  const people=index.value?.people||{}
  const matches=index.value?.matches||[]
  const pending=matches.filter(m=>!m.separate)
  const act=(source:string,target:string,mode:'merge'|'ignore'|'undo')=>{
    if(mode==='merge'&&!confirm('将「'+people[source].name+'」并入「'+people[target].name+'」？历次经历和别名将合在一起，保留后者的主档案。合并后不能直接拆分。'))return
    void action.run(async()=>{
      const route=mode==='merge'?'merge':mode==='ignore'?'separate':'separate?separate=false'
      await send('/investigators/'+source+'/'+route,'POST',{target_id:target})
      changed()
      await index.refresh()
    },mode==='merge'?'已合并并记住别名。':mode==='ignore'?'已标为不同角色。':'已恢复匹配建议。')
  }
  const [query, setQuery] = useState(sessionStorage.getItem('person-query')||'')
  useEffect(()=>sessionStorage.setItem('person-query',query),[query])
  const normalized = query.trim().toLowerCase()
  const hosts = useResource<{sid:string;speaker:string;total:number;ref:number}[]>('/library/hosts')
  const filtered = library.investigators.filter(person => !normalized || [person.name, person.player, person.occupation,...(people[person.id]?.aliases||[])]
    .some(value => value?.toLowerCase().includes(normalized)))
    .sort((a, b) => a.name.localeCompare(b.name, 'zh'))
  return <>
    <PageHeading title="调查员档案" details="追踪角色设定、历次经历和画像。统计中的角色需要有可确认的角色资料才会建立档案。" />
    <div className="panel filter-bar"><label className="search-input"><Search />
      <input type="search" placeholder="搜索角色、别名、玩家或职业" value={query}
        onKeyDown={event => { if (event.key === 'Escape' && query) setQuery('') }}
        onChange={event => setQuery(event.currentTarget.value)} />
    </label></div>
    <p className="results-summary" role="status">
      共 <strong>{library.investigators.length}</strong> 位调查员
      {normalized && <>，当前显示 <strong>{filtered.length}</strong> 位 <button type="button" className="inline-link" onClick={() => setQuery('')}>清除筛选</button></>}
    </p>
    {index.error&&<Notice>{index.error} <button type="button" className="inline-link" onClick={()=>void index.refresh().catch(()=>{})}>重试</button></Notice>}
    <Feedback action={action}/>
    {!!matches.length&&<details className="panel host-index alias-review" open={pending.length>0}>
      <summary>别名匹配 · {pending.length} 组待确认</summary>
      <p className="muted">根据团次、玩家和称呼推荐。请先核对原文，再选择保留的姓名。仅凭相似度不会自动合并。</p>
      {matches.some(m=>m.separate)&&<label><input type="checkbox" checked={ignored} onChange={e=>showIgnored(e.target.checked)}/> 显示已标为不同角色的记录</label>}
      {matches.filter(m=>!m.separate||ignored).map(m=><section key={m.source+m.target}>
        <h3>{people[m.source].name}　/　{people[m.target].name}</h3>
        <small>{m.reasons.join(' · ')}</small>
        {[m.source,m.target].map(id=><div key={id}>{people[id].rounds.map(r=>{
          const s=library.sessions.find(s=>s.id===r.sid)
          return s&&<a key={r.sid} href={sessionLink(r.sid,true,r.ref??undefined)}>
            <strong>{people[id].name}</strong><span>{sessionTitle(s)} · 玩家 {r.players.join('、')||'未知'}</span>
            <small>原文 {r.ref?'#'+r.ref:''} ↗</small></a>
        })}</div>)}
        <div className="actions">
          {m.separate?<button disabled={action.busy} className="button secondary" onClick={()=>act(m.source,m.target,'undo')}>恢复建议</button>:<>
            <button disabled={action.busy} className="button primary" onClick={()=>act(m.source,m.target,'merge')}>保留「{people[m.target].name}」</button>
            <button disabled={action.busy} className="button secondary" onClick={()=>act(m.target,m.source,'merge')}>保留「{people[m.source].name}」</button>
            <button disabled={action.busy} className="button secondary" onClick={()=>act(m.source,m.target,'ignore')}>不同角色</button>
          </>}
        </div>
      </section>)}
    </details>}
    {!!hosts.value?.length && <details className="panel host-index">
      <summary>主持人记录 · {new Set(hosts.value.map(h=>h.sid)).size} 团</summary>
      <p className="muted">按团次列出守密人。点击查看该团首次主持发言。</p>
      {hosts.value.map(h=>{
        const s=library.sessions.find(v=>v.id===h.sid)
        return s && <a key={h.sid+':'+h.speaker} href={sessionLink(h.sid,true,h.ref)}>
          <strong>{h.speaker}</strong><span>{sessionTitle(s)}</span><small>{h.total} 条 ↗</small>
        </a>
      })}
    </details>}
    {filtered.length ? <div className="portraits-grid">{filtered.map(person => <InvestigatorCard person={person} key={person.id} />)}</div>
      : <section className="panel"><Empty icon="person" title={query ? '没有找到调查员' : '还没有调查员档案'} description={query ? '试试其他关键字或别名。' : '分析团次后，调查员会出现在这里。'}
        action={query ? <button type="button" className="button secondary sm" onClick={() => setQuery('')}>清除搜索</button>
          : <a className="button primary sm" href="#/import">导入日志</a>} /></section>}
  </>
}
