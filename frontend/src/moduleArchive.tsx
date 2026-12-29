import { BookOpen, FolderLock, Network, UsersRound, Film, Bookmark } from 'lucide-react'
import { Screening } from './screening'
import type { Library } from './model'
import { filterSessions, unknown } from './model'
import { GroupPortraitPanel } from './groupPortrait'
import { MemoirPanel } from './memoir'
import { PlayerDossierPanel } from './playerDossier'
import { WorldPanel } from './world'
import { Empty, PageHeading, SectionTitle, SessionRow } from './ui'

const sections = [
  ['screening', '泡泡放映室', Film],
  ['highlights', '名场面收藏', Bookmark],
  ['world', '世界观与人物关系', Network],
  ['portrait', '团体画像', UsersRound],
  ['memoir', '跑团回忆录', BookOpen],
  ['dossiers', '玩家卷宗', FolderLock],
] as const

export function ModuleArchive({ library, name, section }: { library: Library; name: string; section: string | null }) {
  const sessions = filterSessions(library.sessions, '', 'all', 'all', 'newest').filter(item => item.module === name)
  const active = sections.some(item => item[0] === section) ? section : 'world'
  const link = '#/modules?name=' + encodeURIComponent(name)
  if (name === unknown || !sessions.length) return <div className="panel">
    <Empty icon="folder" title="没有找到这个模组" description="给团次填写模组名称，就能打开对应的世界观档案。"
      action={<a className="button secondary" href="#/modules">返回模组列表</a>} />
  </div>

  return <>
    <PageHeading title={name} details={`${sessions.length} 个团次`} actions={<a className="button secondary" href="#/modules">所有模组</a>} />
    <nav className="panel tabs settings-tabs" aria-label="模组档案视图">
      {sections.map(([id, label, Icon]) => <a key={id} href={link + '&view=' + id} aria-current={active === id ? 'page' : undefined}>
        <Icon aria-hidden /> {label}
      </a>)}
    </nav>
    {active === 'screening' && <Screening key={name} moduleName={name} />}
    {active === 'highlights' && <Screening key={name+'-clips'} moduleName={name} highlights />}
    {active === 'world' && <WorldPanel moduleName={name} />}
    {active === 'portrait' && <GroupPortraitPanel moduleName={name} />}
    {active === 'memoir' && <MemoirPanel moduleName={name} />}
    {active === 'dossiers' && <PlayerDossierPanel key={name} moduleName={name} />}
    <section className="panel" style={{ marginTop: '1.25rem' }}>
      <SectionTitle title="模组团次" />
      <ul className="session-list">{sessions.map(item => <li key={item.id}><SessionRow session={item} /></li>)}</ul>
    </section>
  </>
}
