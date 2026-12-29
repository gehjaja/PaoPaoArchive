import { PreviewDownload, ShareReview } from './shareReview'
import { useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { Pencil } from 'lucide-react'
import { send, sessionLink } from './model'
import { Dialog, Empty, Feedback, Loading, Notice, SectionTitle, useAction, useResource } from './ui'
import './playerDossier.css'

const base = '/p3/dossiers'
const kinds = {
  event: '事件', clue: '线索', open: '待查', resolved: '结案', quote: '引文', caption: '图片说明',
}
type Kind = keyof typeof kinds
type Source = { session_id: string; round: number; ref: number; line: number; text: string }
type Person = { id: string; name: string; player: string; first_round: number }
type FragmentReference = { session: string; item: string }
type LeadCandidate = { reference: FragmentReference; source: Source; investigators: string[]; suggested: boolean }
type Round = {
  id: string; title: string; round: number; date: string; unscoped: number
  coverage: { visible: number; pending: number; unscoped: number }
}
type Index = { sessions: Round[]; investigators: Person[] }
type Dossier = {
  preview: string
  last_round: number
  sections: { id: string; label: string; entries: { text: string; source: Source; prior_source?: Source }[] }[]
}
type ReviewItem = {
  id: string; kind: Kind; topic: string; investigators: string[]; excerpt: string; source: Source
  guard: string; frame: string; visible_to: string[]; limit: string[] | null
  auto_link?: boolean
  resolves?: FragmentReference
  status: 'pending' | 'reviewed' | 'auto' | 'unscoped'
}
type ReviewPage = { items: ReviewItem[]; investigators: Person[]; total: number; page_size: number }

function personLabel(person: Person, people: Person[]) {
  return people.some(candidate => candidate.id !== person.id && candidate.name === person.name)
    ? person.name + ' · ' + (person.player || person.id.slice(0, 6))
    : person.name
}

function names(ids: string[], people: Person[]) {
  return people.filter(p => ids.includes(p.id)).map(p => personLabel(p, people)).join('、') || '仅守密人'
}

function DossierPreview({ query, person, downloads }: { query: string; person: string; downloads: ReactNode }) {
  const { value, error, refresh } = useResource<Dossier>(base + '/preview' + query)
  if (error) return <Notice>{error} <button type="button" className="inline-link" onClick={() => void refresh().catch(() => {})}>重试</button></Notice>
  if (!value) return <Loading label="正在生成玩家视角预览…" />
  return <section className="player-dossier" aria-label={`${person}的玩家卷宗预览`}>
    <div className="player-dossier-preview-head">
      <h3>玩家视角预览 · {person}</h3>
      <div className="actions">
        <PreviewDownload key={value.preview} label="下载个人 HTML"
          url={'/api' + base + '/export' + query + '&preview=' + value.preview}
          refresh={() => void refresh().catch(() => {})} />
        {downloads}
      </div>
    </div>
    <div className="player-dossier-sections">
    {value.sections.map(section => <section className="panel" key={section.id}>
      <div className="player-dossier-card-head">
        <h3>{section.label}{section.id === 'events' && section.entries.length > 0 && ` · 第 ${value.last_round} 团`}</h3>
        <span className="player-dossier-pill"><strong>{section.entries.length}</strong> 条</span>
      </div>
      {section.entries.length === 0 && <p className="muted">暂无记录。</p>}
      {section.entries.map(({ text, source, prior_source: priorSource }, index) => <article key={index} className="player-dossier-entry">
        <details>
          <summary>{text}</summary>
          <p className="muted">得知于第 {source.round} 团 · 原文 #{source.ref}</p>
          <blockquote>{source.text}</blockquote>
          <a className="inline-link" href={sessionLink(source.session_id, true, source.ref)}>在档案馆核对原文</a>
          {priorSource && <details>
            <summary>原待查事项 · 第 {priorSource.round} 团 · 原文 #{priorSource.ref}</summary>
            <blockquote>{priorSource.text}</blockquote>
            <a className="inline-link" href={sessionLink(priorSource.session_id, true, priorSource.ref)}>核对待查事项原文</a>
          </details>}
        </details>
      </article>)}
    </section>)}
    </div>
  </section>
}

function referenceKey(reference?: FragmentReference) {
  return reference ? `${reference.session}:${reference.item}` : ''
}

function LeadPicker({ endpoint, people, audience, selected, select }: {
  endpoint: string; people: Person[]; audience: string[]
  selected?: FragmentReference; select: (reference?: FragmentReference) => void
}) {
  const { value, error, refresh } = useResource<{ candidates: LeadCandidate[] }>(endpoint)
  if (error) return <Notice>{error} <button type="button" className="inline-link" onClick={() => void refresh().catch(() => {})}>重试</button></Notice>
  if (!value) return <Loading />
  const candidates = value.candidates.filter(candidate => candidate.investigators.some(id => audience.includes(id)))
  const chosen = candidates.find(candidate => referenceKey(candidate.reference) === referenceKey(selected))
  return <div className="player-dossier-lead-picker">
    <label>原待查事项
      <select value={referenceKey(selected)} onChange={event =>
        select(candidates.find(candidate => referenceKey(candidate.reference) === event.target.value)?.reference)}>
        <option value="">不指定原事项</option>
        {selected && !chosen && <option value={referenceKey(selected)}>已选事项当前不可用</option>}
        {candidates.map(({ reference, source, suggested }) => <option key={referenceKey(reference)} value={referenceKey(reference)}>
          {suggested ? '可能匹配 · ' : ''}第 {source.round} 团 · 原文 #{source.ref} · {source.text.length > 72 ? source.text.slice(0, 72) + '…' : source.text}
        </option>)}
      </select>
    </label>
    {audience.length === 0 && <p className="muted">添加知情调查员后可选择原待查事项。</p>}
    {audience.length > 0 && candidates.length === 0 && <p className="muted">所选调查员此前没有待查事项。</p>}
    {chosen && <>
      <blockquote>{chosen.source.text}</blockquote>
      <p className="muted">将结案的调查员 · {people.filter(person => audience.includes(person.id) && chosen.investigators.includes(person.id))
        .map(person => personLabel(person, people)).join('、')}</p>
    </>}
  </div>
}

function EditReview({ item, people, endpoint, close, saved }: {
  item: ReviewItem; people: Person[]; endpoint: string; close: () => void; saved: () => void
}) {
  const action = useAction()
  const [kind, setKind] = useState(item.kind)
  const [audience, setAudience] = useState(item.investigators)
  const visible = audience.filter(id => item.limit === null || item.limit.includes(id))
  const [autoLink, setAutoLink] = useState(item.auto_link !== false)
  const [resolves, setResolves] = useState(item.resolves)
  const candidateQuery = new URLSearchParams({ session: item.source.session_id, item: item.id })
  const candidateEndpoint = endpoint.replace(base + '/review', base + '/review/candidates') + '&' + candidateQuery
  async function save(changes: object) {
    const result = await action.run(async () => {
      await send(endpoint, 'PUT', { session: item.source.session_id, item: item.id, guard: item.guard, ...changes })
      return true
    })
    if (result) saved()
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    void save({ investigators: audience, kind, excerpt: form.get('excerpt'), topic: form.get('topic') || '',
      auto_link: autoLink, resolves: kind === 'resolved' ? resolves : undefined })
  }
  return <Dialog title="校对知情范围" close={close} dismissible={!action.busy}>
    <form className="player-dossier-review-form" onSubmit={submit}>
      <blockquote>{item.source.text}</blockquote>
      <a className="inline-link" href={sessionLink(item.source.session_id, true, item.source.ref)}>
        第 {item.source.round} 团 · 打开原文 #{item.source.ref}
      </a>
      <fieldset className="player-dossier-audience">
        <legend>
          <span>知情调查员</span>
          {people.length > 1 && <>
            <button type="button" className="inline-link" onClick={() => setAudience(people.map(p => p.id))}>全选</button>
            <button type="button" className="inline-link" onClick={() => setAudience([])}>清空</button>
          </>}
        </legend>
        <div className="player-dossier-audience-list">
          {people.map(person => <label key={person.id}>
            <input type="checkbox" checked={audience.includes(person.id)}
              onChange={event => setAudience(event.target.checked ? [...audience, person.id] : audience.filter(id => id !== person.id))} />
            {personLabel(person, people)}
          </label>)}
        </div>
        <p className="muted">不勾选角色时，请点击下方「仅守密人可见」保存。</p>
        {item.limit !== null && <p className="player-dossier-limit">
          放映室限阅 · {names(item.limit, people)}<br />
          按当前选择，保存后可见 · {names(visible, people)}
        </p>}
      </fieldset>
      <label>归入
        <select value={kind} onChange={event => setKind(event.target.value as Kind)}>
          {Object.entries(kinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      {kind === 'resolved' && <LeadPicker endpoint={candidateEndpoint} people={people} audience={visible} selected={resolves} select={setResolves} />}
      {(kind === 'open' || kind === 'resolved' && !resolves) && <label>事项代号（待查与结案填写同一个代号）
        <input name="topic" defaultValue={item.topic} maxLength={180} />
      </label>}
      {(kind === 'open' || kind === 'clue') && <label className="player-dossier-autolink">
        <input type="checkbox" checked={autoLink} onChange={event => setAutoLink(event.target.checked)} />
        允许自动关联无代号的跨团事项
      </label>}
      <label>玩家可见的连续原文摘录
        <textarea name="excerpt" rows={4} defaultValue={item.excerpt} maxLength={12000} required={audience.length > 0} />
      </label>
      <Feedback action={action} />
      {action.error.includes('重新载入') && <button type="button" className="button secondary" onClick={saved}>放弃本次修改并重新载入</button>}
      <div className="actions dialog-actions">
        <button type="button" className="button quiet" onClick={close} disabled={action.busy}>取消</button>
        {item.status === 'reviewed' && <button type="button" className="button secondary" disabled={action.busy}
          onClick={() => void save({ reset: true })}>恢复自动判定</button>}
        <button type="button" className="button secondary" disabled={action.busy}
          onClick={() => void save({ investigators: [], kind, topic: item.topic, auto_link: autoLink })}>仅守密人可见</button>
        <button className="button primary" disabled={action.busy || audience.length === 0}>{action.busy ? '保存中…' : '保存校对'}</button>
      </div>
    </form>
  </Dialog>
}

function ReviewList({ endpoint, session, through, scope, page, setPage, changed }: {
  endpoint: string; session: string; through: string; scope: string; page: number
  setPage: (page: number) => void; changed: () => void
}) {
  const query = new URLSearchParams({ session, through, scope, page: String(page) })
  const { value, error, refresh } = useResource<ReviewPage>(endpoint + '&' + query)
  const [editing, setEditing] = useState<ReviewItem | null>(null)
  if (error) return <Notice>{error} <button type="button" className="inline-link" onClick={() => void refresh().catch(() => {})}>重试</button></Notice>
  if (!value) return <Loading compact label="正在读取校对列表…" />
  const lastPage = Math.max(1, Math.ceil(value.total / value.page_size))
  return <>
    <p className="results-summary" role="status">共 <strong>{value.total}</strong> 条</p>
    {value.items.length === 0 && <Empty compact icon="file" title="本页没有待显示的片段" description="可切换其他校对范围或团次查看。" />}
    {value.items.map(item => <article className="player-dossier-review-row" key={item.source.session_id + item.id}>
      <div>
        <p>{item.source.text}</p>
        <div className="player-dossier-review-meta">
          <span className={'player-dossier-badge ' + item.status}>{
            item.status === 'pending' ? '待校对' : item.status === 'unscoped' ? '知情范围未确认' : item.status === 'reviewed' ? '已校对' : '自动判定'
          }</span>
          <span>第 {item.source.round} 团 · 原文 #{item.source.ref} · {kinds[item.kind]}</span>
          <span>{item.investigators.length
            ? '卷宗知情 · ' + names(item.investigators, value.investigators)
            : item.status === 'unscoped' ? '守密人旁白' : '仅守密人可见'}</span>
        </div>
        {item.limit !== null && <p className="player-dossier-limit">
          放映室限阅后可见 · {names(item.visible_to, value.investigators)}{' '}
          <a className="inline-link" href={sessionLink(item.source.session_id) + '?view=screening&frame=' + item.frame}>核对本句限阅</a>
        </p>}
      </div>
      <button type="button" className="button secondary sm" onClick={() => setEditing(item)}><Pencil /> 校对</button>
    </article>)}
    {(lastPage > 1 || page > 1) && <div className="actions player-dossier-pages">
      <button className="button secondary" onClick={() => setPage(page - 1)} disabled={page <= 1}>上一页</button>
      <span>第 {page} / {lastPage} 页</span>
      <button className="button secondary" onClick={() => setPage(page + 1)} disabled={page >= lastPage}>下一页</button>
    </div>}
    {editing && <EditReview item={editing} people={value.investigators.filter(person => person.first_round <= editing.source.round)} endpoint={endpoint}
      close={() => setEditing(null)} saved={() => {
        setEditing(null)
        changed()
        void refresh().then(result => {
          if (page > 1 && result.items.length === 0) setPage(page - 1)
        }).catch(() => {})
      }} />}
  </>
}

export function PlayerDossierPanel({ moduleName, initialThrough, sourceRevision, sourceBusy }: {
  moduleName: string; initialThrough?: string; sourceRevision?: string; sourceBusy?: boolean
}) {
  const moduleQuery = '?' + new URLSearchParams({ module: moduleName })
  const { value, error, refresh } = useResource<Index>(base + moduleQuery)
  const [loadedRevision, setLoadedRevision] = useState(sourceRevision)
  const [through, setThrough] = useState(initialThrough ?? '')
  const [investigator, setInvestigator] = useState('')
  const [reviewSession, setReviewSession] = useState('')
  const [scope, setScope] = useState('pending')
  const [page, setPage] = useState(1)
  const [revision, setRevision] = useState(0)
  useEffect(() => {
    if (sourceBusy || loadedRevision === sourceRevision) return
    let active = true
    void refresh().catch(() => {}).then(() => {
      if (active) setLoadedRevision(sourceRevision)
    })
    return () => { active = false }
  }, [sourceBusy, sourceRevision, loadedRevision, refresh])
  if (sourceBusy) return <Notice tone="info">本团正在整理，完成后可预览和下载玩家卷宗。</Notice>
  if (loadedRevision !== sourceRevision) return <Loading />
  if (error) return <Notice>{error} <button className="inline-link" onClick={() => void refresh().catch(() => {})}>重试</button></Notice>
  if (!value) return <Loading />
  const cutoff = through ? value.sessions.find(session => session.id === through) : value.sessions.at(-1)
  if (!cutoff) return <Notice tone="info">{through ? '当前团次已不在这个模组中，请返回团次卷宗核对模组名称。' : '归入日志后可生成玩家卷宗。'}</Notice>
  const people = value.investigators.filter(person => person.first_round <= cutoff.round)
  const person = people.find(candidate => candidate.id === investigator) ?? people[0]
  const selection = moduleQuery + '&' + new URLSearchParams({ through: cutoff.id })
  const forPerson = person ? selection + '&' + new URLSearchParams({ investigator: person.id }) : ''
  const selectedReview = value.sessions.find(session => session.id === reviewSession)
  const reviewRound = selectedReview?.id ?? ''
  const unresolved = selectedReview?.unscoped ?? cutoff.coverage.unscoped
  const rounds = value.sessions.map(session => <option key={session.id} value={session.id}>
    第 {session.round} 团 · {session.title}{session.date && ' · ' + session.date}
  </option>)

  return <div className="player-dossier">
    <section className="panel">
      <SectionTitle title="玩家卷宗">{initialThrough && <span className="muted">模组 · {moduleName}</span>}</SectionTitle>
      <div className="form-grid player-dossier-controls">
        <label>回顾到<select value={cutoff.id} onChange={event => { setThrough(event.target.value); setPage(1) }}>{rounds}</select></label>
        <label>调查员<select value={person?.id ?? ''} disabled={!person} onChange={event => setInvestigator(event.target.value)}>
          {!person && <option value="">暂无调查员</option>}
          {people.map(candidate => <option key={candidate.id} value={candidate.id}>{personLabel(candidate, people)}</option>)}
        </select></label>
      </div>
      <p className="muted">放映室限制了某一幕时，只有同时符合本幕权限和卷宗知情范围的调查员才能看到对应片段。</p>
      {cutoff.coverage.visible === 0
        ? <Notice tone="info">{cutoff.coverage.pending + cutoff.coverage.unscoped > 0
          ? '截至此团暂无可导出的片段。可在下方「守密人校对」指定知情角色。'
          : '截至此团暂无可导出的剧情片段。'}</Notice>
        : <div className="player-dossier-coverage">
            <span className="player-dossier-pill"><strong>{cutoff.coverage.visible}</strong> 条可写入卷宗</span>
            <span className={'player-dossier-pill' + (cutoff.coverage.pending > 0 ? ' warn' : '')}><strong>{cutoff.coverage.pending}</strong> 条待守密人校对</span>
            {unresolved > 0 && <span className="player-dossier-pill warn"><strong>{unresolved}</strong> 条未确定知情对象</span>}
          </div>}
    </section>
    {person ? <DossierPreview key={forPerson + ':' + revision + ':' + (sourceRevision ?? '')} query={forPerson}
      person={personLabel(person, people)} downloads={<ShareReview label="全团 ZIP" url={'/api'+base+'/export-all'+selection}/>} />
      : <Notice tone="info">这段团史还没有归档的调查员。可先在团次页检查角色识别结果。</Notice>}
    <section className="panel">
      <details>
        <summary className="player-dossier-review-title">
          <span>守密人校对</span>
          {unresolved > 0 && <span className="player-dossier-pill warn"><strong>{unresolved}</strong> 条未确定知情对象</span>}
        </summary>
        <p className="muted">在「未确定知情对象」中可为守密人旁白指定角色，也可标为仅守密人可见。</p>
        <div className="form-grid player-dossier-controls">
          <label>校对团次<select value={reviewRound} onChange={event => { setReviewSession(event.target.value); setPage(1) }}>
            <option value="">截至第 {cutoff.round} 团的所有团次</option>
            {rounds}
          </select></label>
          <label>校对范围<select value={scope} onChange={event => { setScope(event.target.value); setPage(1) }}>
            <option value="pending">待校对</option>
            <option value="unscoped">未确定知情对象（{unresolved}）</option>
            <option value="reviewed">已校对</option><option value="all">全部片段</option>
          </select></label>
        </div>
        <ReviewList key={[reviewRound, cutoff.id, scope, page].join(':')} endpoint={base + '/review' + moduleQuery}
          session={reviewRound} through={cutoff.id} scope={scope} page={page} setPage={setPage} changed={() => {
            setRevision(n => n + 1)
            void refresh().catch(() => {})
          }} />
      </details>
    </section>
  </div>
}
