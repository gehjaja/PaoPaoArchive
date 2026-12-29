import { StrictMode, useCallback, useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Aperture, Archive, BadgeCheck, BookOpen, CircleHelp, Clapperboard, FolderOpen, FolderSync, House, LayoutGrid, ListChecks, Menu, Minimize2, Newspaper, Palette, Settings2, Upload, UsersRound, X } from 'lucide-react'
import { GuidePage } from './guide'
import { Home, Investigators, Modules, Sessions } from './library'
import { ImportPage } from './quickImport'
import { emptyLibrary, readingLink, sessionLink, sessionTitle } from './model'
import type { ImportResult, Library } from './model'
import { ReadingList, ReadingPage } from './reading'
import { LifePage } from './life'
import { InvestigatorPage } from './investigator'
import { ModuleArchive } from './moduleArchive'
import { Screening } from './screening'
import type { RawSearch } from './rawSearch'
import { SessionPage } from './session'
import { SettingsPage } from './settings'
import { Loading, Notice, useResource } from './ui'
import './style.css'
import {Intake, Timeline, Collection, Appearance} from './capsule'
import './capsule.css'
import './quickStart.css'
import './reading.css'

const navigation = [
  ['home', '档案馆首页', House],
  ['sessions', '团次卷宗', BookOpen],
  ['modules', '模组档案', FolderOpen],
  ['investigators', '调查员档案', UsersRound],
  ['lives', '人生档案', BookOpen],
  ['time', '时光回溯', Archive],
  ['screening', '泡泡放映室', Clapperboard],
  ['paper', '团报收藏', Newspaper],
  ['memoir', '跑团回忆录', BookOpen],
  ['import', '导入日志', Upload],
  ['auto', '自动归档', FolderSync],
  ['pending', '待确认事项', ListChecks],
  ['tasks', '后台任务', Archive],
  ['settings', '系统设置', Settings2],
  ['appearance', '外观设置', Palette],
  ['vault', '数据管理', Archive],
  ['guide', '使用教程', CircleHelp],
] as const

const navigationGroups: Record<number, string> = { 1: '档案管理', 5: '回顾与创作', 9: '归档中心', 13: '系统管理' }
const everyday = ['home', 'import', 'sessions', 'investigators', 'screening', 'settings']
const basicNavigation = everyday.map(key => navigation.find(item => item[0] === key)!)

const version = document.querySelector<HTMLMetaElement>('meta[name="archive-version"]')?.content
const candidate = document.querySelector<HTMLMetaElement>('meta[name="archive-candidate"]')?.content

function readLocation() {
  const [path, query = ''] = location.hash.replace(/^#\/?/, '').split('?')
  const [page, segment] = path.split('/')
  let id: string | undefined
  try { id = segment ? decodeURIComponent(segment) : undefined }
  catch { id = undefined }
  return { page: navigation.some(item => item[0] === page) ? page : 'home', id, params: new URLSearchParams(query) }
}

function App() {
  const [route, setRoute] = useState(readLocation)
  const [navigationOpen, setNavigationOpen] = useState(false)
  const [full, setFull] = useState(() => sessionStorage.getItem('full-tools') === 'yes')
  const [dismissed, setDismissed] = useState(() => sessionStorage.getItem('upgrade-seen'))
  const [picked, setPicked] = useState<File[]>([])
  const [opened, setOpened] = useState<ImportResult['sessions'][number]>()
  function openLogs(files: File[]) {
    if (!files.length) return
    setPicked(files)
    location.hash = '#/import'
  }
  function switchTools() {
    sessionStorage.setItem('full-tools', full ? 'no' : 'yes')
    setFull(!full)
    setNavigationOpen(!full && window.matchMedia('(max-width: 720px)').matches)
  }
  const [rawSearch, setRawSearch] = useState<RawSearch | null>(null)
  const { value, error, refresh } = useResource<Library>('/library', undefined, 3000)
  const library = value ?? emptyLibrary
  const changed = useCallback(() => { void refresh().catch(() => {}) }, [refresh])
  useEffect(() => {
    let current=location.hash
    let timer=0
    function onChange() {
      sessionStorage.setItem('scroll-'+current,String(window.scrollY))
      current=location.hash
      const next=readLocation()
      setRoute(next)
      if(next.params.get('view')!=='read') setOpened(undefined)
      if(next.page==='home') changed()
      setNavigationOpen(false)
      window.clearTimeout(timer)
      const top=Number(sessionStorage.getItem('scroll-'+current)||0)
      window.scrollTo({top:0})
      if(top&&!current.includes('ref=')&&next.params.get('view')!=='read'&&next.page!=='import')
        timer=window.setTimeout(()=>window.scrollTo({top}),220)
    }
    addEventListener('hashchange', onChange)
    return () => {window.clearTimeout(timer);removeEventListener('hashchange', onChange)}
  }, [changed])
  useEffect(() => {
    if (!navigationOpen) return
    const first = document.querySelector<HTMLElement>('#archive-navigation a')
    first?.focus()
    const onKey = (event: KeyboardEvent) => { if (event.key === 'Escape') setNavigationOpen(false) }
    addEventListener('keydown', onKey)
    return () => removeEventListener('keydown', onKey)
  }, [navigationOpen])
  useEffect(() => {
    const history = navigation.find(item => item[0] === route.page)?.[1] || '泡泡档案馆'
    document.title = history === '档案馆首页' ? '泡泡档案馆' : history + ' · 泡泡档案馆'
    document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')?.setAttribute('content', getComputedStyle(document.documentElement).backgroundColor)
  }, [route.page])

  let page
  const { id, params } = route
  const simpleHome = route.page==='home' && !full
  const reading = route.page==='sessions' && !!id && params.get('view')==='read'
  const readingList = route.page==='sessions' && !id && params.get('view')==='books'
  const focused = simpleHome || reading || readingList
  const props={page:route.page,id,library,changed}
  switch (route.page) {
    case 'auto': case 'tasks': case 'pending': page=<Intake {...props}/>; break
    case 'lives': case 'memoir': case 'screening': page=<Collection {...props}/>; break
    case 'time': case 'paper': page=<Timeline key={route.page} {...props}/>; break
    case 'appearance': page=<Appearance/>; break
    case 'vault': page=<SettingsPage storage changed={changed}/>; break
    case 'sessions':
      if (readingList) {
        page = <ReadingList library={library} />
        break
      }
      if (id && reading) {
        page = <ReadingPage key={id} id={id} opened={opened} changed={changed} />
        break
      }
      if (id && params.get('view') === 'screening') {
        const session = library.sessions.find(s => String(s.id) === id)
        const frame = params.get('frame') || ''
        const fromDossier = frame && session?.module && session.module !== '未知'
        page = session ? <Screening key={id + frame} moduleName={session.module && session.module !== '未知' ? session.module : '@session:' + id}
          initial={id} initialFrame={frame}
          backHref={fromDossier ? '#/modules?name=' + encodeURIComponent(session.module) + '&view=dossiers' :
                    params.get('from')==='read' ? readingLink(id) : sessionLink(id)}
          backLabel={fromDossier ? '返回玩家卷宗' : params.get('from')==='read'?'返回阅读':'返回团次卷宗'} title={sessionTitle(session) + ' · 泡泡放映室'} />
          : error ? <Notice>{error} <button type="button" className="inline-link" onClick={changed}>重试</button></Notice> : <Loading label="正在读取团次信息…" />
        break
      }
      page = id ? <SessionPage key={id} id={id} raw={params.get('view') === 'raw'} statistics={params.get('view') === 'statistics'}
        players={params.get('view') === 'players'} refId={params.get('ref')} changed={changed} />
        : <Sessions key={params.get('module') || ''} library={library} initialModule={params.get('module') || undefined} />
      break
    case 'modules': {
      const name = params.get('name')
      page = name ? (value ? <ModuleArchive key={name} library={library} name={name} section={params.get('view')} />
        : error ? null : <Loading />) : <Modules library={library} />
      break
    }
    case 'investigators':
      if (id && params.get('view') === 'life') { page = <LifePage key={id} id={id} />; break }
      page = id ? <InvestigatorPage key={id} id={id} library={library} changed={changed} /> : <Investigators library={library} changed={changed} />
      break
    case 'import':
      page = <ImportPage library={library} refresh={changed} initial={picked} consumed={() => setPicked([])}
        openSingle={!full ? item=>{setOpened(item);location.replace(readingLink(item.id))} : undefined} />
      break
    case 'settings':
      page = <SettingsPage storage={params.get('view') === 'storage'} changed={changed} returnSession={params.get('return_session') || undefined} />
      break
    case 'guide':
      page = <GuidePage />
      break
    default:
      page = <Home library={library} refresh={changed} rawSearch={rawSearch} onRawSearch={setRawSearch}
        simple={!full} openLogs={openLogs} />
  }

  const switchButton=<button type="button" className="tool-switch" aria-controls="archive-navigation" aria-expanded={full} onClick={switchTools}>
    {full ? <Minimize2 aria-hidden /> : <LayoutGrid aria-hidden />}
    {full ? '简洁模式' : '全部功能'}
  </button>
  return <div className={'app-shell' + (full ? '' : ' simple-mode') + (focused?' focus-shell':'')}>
    <a className="skip" href="#content" onClick={event => {
      event.preventDefault()
      document.querySelector<HTMLElement>('#content')?.focus()
    }}>跳到主要内容</a>
    {!focused && navigationOpen && <div className="nav-backdrop" aria-hidden="true" onClick={() => setNavigationOpen(false)} />}
    {!focused && <aside className={'sidebar' + (navigationOpen ? ' open' : '')} aria-label="档案馆侧栏">
      <a href="#/" className="brand">
        <span className="brand-icon"><Aperture aria-hidden /></span>
        <span><strong>泡泡档案馆</strong><small>YOG'S ARCHIVE</small></span>
      </a>
      {full && switchButton}
      <nav id="archive-navigation" aria-label="主要导航">
        {(full ? navigation : basicNavigation).map(([key, label, Icon], index) => <a key={key}
          href={key === 'home' ? '#/' : '#/' + key}
          data-group={full ? navigationGroups[index] : undefined}
          aria-current={route.page === key ? 'page' : undefined}>
          <Icon aria-hidden /><span>{label}</span>
        </a>)}
      </nav>
      {!full && switchButton}
      <footer className="side-footer"><Archive aria-hidden /><span>本地档案库</span>{version && <small>v{version}{candidate && ' ' + candidate}</small>}</footer>
    </aside>}
    <div className="workspace">
      {simpleHome && <header className="welcome-bar">
        <span><Aperture aria-hidden/> 泡泡档案馆 <small>{version} {candidate}</small></span>
        <button type="button" className="button quiet" onClick={switchTools}><LayoutGrid aria-hidden/>全部功能</button>
      </header>}
      {!focused && <header className="topbar">
        <button type="button" className="icon-button menu-toggle" aria-label={navigationOpen ? '关闭导航' : '打开导航'} aria-expanded={navigationOpen}
          aria-controls="archive-navigation" onClick={() => setNavigationOpen(!navigationOpen)}><Menu /></button>
        <span className="topbar-title">{navigation.find(item => item[0] === route.page)?.[1]}</span>
        <span className="local-state"><BadgeCheck aria-hidden /> 本地存储</span>
      </header>}
      <main className="workspace-content" id="content" tabIndex={-1}>
        {error && <Notice>{error} <button className="inline-link" onClick={changed}>重新连接</button></Notice>}
        {route.page==='home' && library.upgrade_point && dismissed!==library.upgrade_point && <div className="update-receipt" role="status">
          <BadgeCheck aria-hidden />
          <div><strong>更新完成，已打开原档案</strong>
            <span>{library.sessions.length} 团 · {library.investigators.length} 名调查员 · 已保存升级前的恢复点</span>
          </div>
          <a className="inline-link" href="#/vault">查看恢复点</a>
          <button type="button" className="icon-button" aria-label="收起更新提示" onClick={() => {
            sessionStorage.setItem('upgrade-seen',library.upgrade_point!)
            setDismissed(library.upgrade_point!)
          }}><X /></button>
        </div>}
        {page}
      </main>
    </div>
  </div>
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
