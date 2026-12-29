import { ShareReview } from './shareReview'
import { ImageButton } from './imageButton'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { ChartNoAxesCombined, Clapperboard, Download, FileText, FolderLock, Pencil, ScrollText, Search, Settings2, Sparkles, Trash2 } from 'lucide-react'
import { formatChange, investigatorLink, isRunning, pathFor, portraitVersionLink, searchMessages, send, sessionDate, sessionFieldLabel, sessionLink, sessionTitle, textSettingsLink, unknown } from './model'
import type { Evidence, Id, Message, Session, Settings } from './model'
import { PlayerDossierPanel } from './playerDossier'
import { SessionStatistics } from './statistics'
import { ConfirmDialog, Dialog, Empty, Feedback, InvestigatorCard, JumpLinks, Loading, Notice, PageHeading, ParseQualitySummary, SectionTitle, Status, analysisConsent, portraitConsent, useAction, useResource } from './ui'

type Confirmation = Parameters<typeof ConfirmDialog>[0]['confirmation']
const messageKinds: Record<string, string> = {
  story: '剧情', roleplay: '剧情', narrative: '剧情', action: '角色行动', ooc: '场外', dice: '掷骰',
  command: '骰子指令', dice_command: '骰子指令', dice_reply: '骰娘回复', system: '系统消息', unknown: '未分类', unparsed: '未解析',
}
const roleLabels: Record<string, string> = { keeper: '守密人', kp: '守密人', player: '玩家', bot: '骰娘', dice: '骰娘', dicebot: '骰娘', unknown: '未知身份' }
const rowsPerPage = 100

function RawLog({ messages, refId, session }: { messages: Message[]; refId: string | null; session: Session }) {
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState('all')
  const [page, setPage] = useState(0)
  const targetRef = useRef<HTMLElement>(null)
  const selected = messages.findIndex(message => String(message.id) === refId)
  const [role, setRole] = useState('all')
  const found = searchMessages(messages, query, kind).filter(m => role === 'all' || (role === 'other' ? m.role !== 'keeper' : m.role === role))
  const maxPage = Math.max(0, Math.ceil(found.length / rowsPerPage) - 1)
  const visiblePage = Math.min(page, maxPage)
  const scrollPage = Math.max(0, Math.floor(selected / rowsPerPage))
  const initialJump = useRef(false)
  useEffect(() => {
    if (refId === null || initialJump.current) return
    if (selected >= 0) {
      initialJump.current = true
      setPage(scrollPage)
    }
  }, [refId, selected, scrollPage])
  useEffect(() => {
    if (refId !== null && visiblePage === scrollPage && selected >= 0)
      targetRef.current?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  }, [refId, selected, visiblePage, scrollPage])

  const kinds = [...new Set(messages.map(message => message.kind).filter(Boolean))]
  const filtering = Boolean(query.trim() || role !== 'all' || kind !== 'all')
  const clearFilters = () => { setQuery(''); setRole('all'); setKind('all'); setPage(0) }
  return <section className="panel raw-log" aria-label="原始日志">
    <SectionTitle title="原始日志">
      <div className="actions"><span className="muted">{session.encoding || unknown} · {messages.length} 条</span>
        <a href={'/api/sessions/' + pathFor(session.id) + '/raw'} download className="button secondary"><Download /> 下载原始 TXT</a>
      </div>
    </SectionTitle>
    {session.continuation && <Notice tone="info">本团次已略过开头的 {session.continuation.skipped_messages} 条已归档发言。下载的 TXT 保留导出全文。</Notice>}
    <div className="filter-bar inside">
      <label className="search-input"><Search /><input type="search" placeholder="搜索原文或发言人" value={query}
        onKeyDown={event => { if (event.key === 'Escape' && query) { setQuery(''); setPage(0) } }}
        onChange={event => { setQuery(event.currentTarget.value); setPage(0) }} /></label>
      <select aria-label="按身份筛选" value={role} onChange={e => { setRole(e.target.value); setPage(0) }}>
        <option value="all">全部身份</option><option value="keeper">只看主持人</option>
        <option value="other">隐藏主持人</option><option value="player">只看玩家</option>
        <option value="dice">只看骰娘</option><option value="unknown">身份待确认</option>
      </select>
      <select aria-label="按发言类型筛选" value={kind} onChange={event => { setKind(event.currentTarget.value); setPage(0) }}>
        <option value="all">全部发言</option>
        {kinds.map(value => <option value={value} key={value}>{messageKinds[value] || value}</option>)}
      </select>
    </div>
    {filtering && <p className="results-summary raw-log-summary" role="status">
      共 <strong>{messages.length}</strong> 条，当前匹配 <strong>{found.length}</strong> 条
      <button type="button" className="inline-link" onClick={clearFilters}>清除筛选</button>
    </p>}
    {refId !== null && selected < 0 && <Notice tone="info">找不到引用的原文 #{refId}。</Notice>}
    {!found.length && <Empty compact icon="file" title={messages.length ? '没有符合条件的原文' : '原始日志为空'}
      description={messages.length ? '试试调整搜索词、发言身份或发言类型。' : '未读取到可显示的日志发言。'}
      action={filtering ? <button type="button" className="button secondary sm" onClick={clearFilters}>清除筛选</button> : undefined} />}
    {found.slice(visiblePage * rowsPerPage, (visiblePage + 1) * rowsPerPage).map(message => {
      const active = refId !== null && String(message.id) === refId
      return <article key={message.id} data-host={message.role === 'keeper'} className={'message' + (active ? ' highlighted' : '')} ref={active ? targetRef : undefined}>
        <span className="message-id" title={'原文件第 ' + message.line + ' 行'}>#{message.id}</span>
        <div>
          <header>
            {message.role === 'keeper' && <b className="host-tag">主持人</b>}
            <strong>{message.speaker || '未识别发言人'}</strong>
            <small>{roleLabels[message.role] || message.role || '未知身份'} · {messageKinds[message.kind] || message.kind || '未分类'}</small>
            {message.time && <time>{message.time}</time>}
          </header>
          <p>{message.text}</p>
        </div>
      </article>
    })}
    {!!maxPage && <div className="pager">
      <button className="button secondary" disabled={visiblePage === 0} onClick={() => setPage(visiblePage - 1)}>上一页</button>
      <span>第 {visiblePage + 1} / {maxPage + 1} 页 · {found.length} 条</span>
      <button className="button secondary" disabled={visiblePage === maxPage} onClick={() => setPage(visiblePage + 1)}>下一页</button>
    </div>}
  </section>
}

function EvidenceSection({ id, title, items, timeline = false }: { id: Id; title: string; items?: Evidence[]; timeline?: boolean }) {
  return <section className="paper-section">
    <h2>{title}</h2>
    {items?.length ? <ol className={timeline ? 'evidence timeline' : 'evidence'}>
      {items.map((item, index) => <li key={index}>{item.label && <strong>{item.label}</strong>}<p>{item.text}</p><JumpLinks id={id} refs={item.refs} /></li>)}
    </ol> : <p>暂无可确认记录。</p>}
  </section>
}

const editFields = [
  ['title', '团次标题'], ['module', '模组名称'], ['era', '时代背景'], ['date', '跑团日期'],
  ['summary', '剧情摘要'], ['recap', '完整回顾'], ['ending', '结局'],
] as const

type PortraitImpact = {
  token: string
  portraits: { investigator_id: Id; name: string; before: string | null; after: string | null }[]
  retained_rules?: { investigator_id: Id; name: string; module: string; mode: 'number' | 'date'; start_key: string }[]
}

function EditSession({ session, close, refresh }: { session: Session; close: () => void; refresh: () => Promise<unknown> }) {
  const action = useAction()
  const [impact, setImpact] = useState<PortraitImpact>()
  const [titleError, setTitleError] = useState('')
  const endpoint = '/sessions/' + pathFor(session.id)
  const draftKey = 'draft:' + endpoint + ':' + session.modified
  const [draft] = useState<Record<string, string>>(() => JSON.parse(sessionStorage.getItem(draftKey) || '{}'))
  const original = (key: typeof editFields[number][0]) => key === 'date' ? sessionDate(session) : session[key] || ''
  const requestClose = () => {
    if (!sessionStorage.getItem(draftKey) || confirm('还有未保存的更改。关闭后将在本次会话中保留草稿，继续吗？')) close()
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const rawForm = new FormData(event.currentTarget)
    const rawTitle = String(rawForm.get('title') || '')
    if (original('title').trim() && !rawTitle.trim()) {
      setTitleError('团次标题不能为空。')
      return
    }
    setTitleError('')
    const fields = Object.fromEntries([...rawForm]
      .filter(([key, value]) => value !== original(key as typeof editFields[number][0])))
    const saved = await action.run(async () => {
      if (Object.keys(fields).length) {
        const review = impact || (['module', 'title', 'date'].some(field => field in fields)
          ? await send<PortraitImpact>(endpoint + '/portrait-impact', 'POST', fields) : undefined)
        if (!impact && (review?.portraits.length || review?.retained_rules?.length)) {
          setImpact(review)
          return false
        }
        const query = review ? '?' + new URLSearchParams({ portrait_impact_token: review.token }) : ''
        await send(endpoint + query, 'PATCH', fields)
        await refresh()
      }
      return true
    })
    if (saved) { sessionStorage.removeItem(draftKey); close() }
  }
  return <Dialog title={impact ? '确认团次画像变化' : '编辑团次卷宗'} close={requestClose} dismissible={!action.busy}>
    <form onSubmit={submit} onInput={e => sessionStorage.setItem(draftKey, JSON.stringify(Object.fromEntries(new FormData(e.currentTarget))))}>
      {Object.keys(draft).length > 0 && <Notice tone="info">已恢复上次编辑草稿。 <button type="button" className="inline-link" onClick={() => { sessionStorage.removeItem(draftKey); close() }}>放弃草稿</button></Notice>}
      <div hidden={!!impact}><div className="form-grid">{editFields.map(([key, label], index) =>
        <label className={index >= 4 ? 'full-field' : ''} key={key}>{label}
          {index >= 4 ? <textarea name={key} defaultValue={draft[key] ?? original(key)} rows={index === 5 ? 5 : 3} />
            : <input name={key} type={key === 'date' ? 'date' : 'text'} aria-invalid={key === 'title' && Boolean(titleError) || undefined}
              defaultValue={draft[key] ?? original(key)} onChange={key === 'title' ? () => setTitleError('') : undefined} />}
          {key === 'title' && titleError && <span className="field-error" role="alert">{titleError}</span>}
        </label>)}</div></div>
      {!!impact?.portraits.length && <>
        <p role="status">保存后，本团卷宗和离线 HTML 会使用「保存后」列的画像。</p>
        <ul className="portrait-impact-list">{impact.portraits.map(person => <li key={person.investigator_id}>
          <strong>{person.name}</strong>
          <div>{([['当前', person.before], ['保存后', person.after]] as const).map(([label, version]) =>
            <figure key={label}><figcaption>{label}</figcaption>{version
              ? <img src={portraitVersionLink(person.investigator_id, version)} alt={`${person.name}的${label}画像`} />
              : <span>无画像</span>}</figure>)}</div>
        </li>)}</ul>
      </>}
      {!!impact?.retained_rules?.length && <>
        <p>已有画像沿用规则仍从原模组的原起点生效。</p>
        <ul>{impact.retained_rules.map(rule => <li key={`${rule.investigator_id}/${rule.module}/${rule.start_key}`}>
          {rule.name} · 《{rule.module}》 · {rule.mode === 'number' ? `第${Number(rule.start_key)}团` : rule.start_key}起
        </li>)}</ul>
      </>}
      <Feedback action={action} />
      <div className="actions dialog-actions">
        <button type="button" className="button quiet" onClick={requestClose} disabled={action.busy}>取消</button>
        {impact && <button type="button" className="button secondary" onClick={() => setImpact(undefined)} disabled={action.busy}>返回编辑</button>}
        <button className="button primary" disabled={action.busy}>{action.busy ? '处理中…' : impact ? '确认保存' : '保存修改'}</button>
      </div>
    </form>
  </Dialog>
}

const usageLabels: Record<string, string> = {
  prompt_tokens: '输入令牌', completion_tokens: '输出令牌', total_tokens: '令牌总数',
  input_tokens: '输入令牌', output_tokens: '输出令牌', cost: '费用', currency: '币种',
  total_cost: '总费用', requests: '请求次数',
}

export function Usage({ usage }: { usage?: Record<string, unknown> }) {
  return <>{Object.entries(usage || {}).filter(([, value]) => typeof value === 'string' || typeof value === 'number').map(([key, value]) =>
    <div key={key}><dt>{usageLabels[key] || key}</dt><dd>{String(value)}</dd></div>)}</>
}

export function SessionPage({ id, raw, statistics, players, refId, changed }: {
  id: string; raw: boolean; statistics: boolean; players: boolean; refId: string | null; changed: () => void
}) {
  const endpoint = '/sessions/' + pathFor(id)
  const { value: session, error, refresh } = useResource<Session>(endpoint, undefined, 2200)
  const { value: settings, error: settingsError } = useResource<Settings>('/settings')
  const [editing, setEditing] = useState(false)
  const [confirmation, setConfirmation] = useState<Confirmation>()
  const [notice, setNotice] = useState('')
  if (!session) return error ? <Notice>{error} <button type="button" className="inline-link" onClick={() => void refresh().catch(() => {})}>重试</button></Notice> : <Loading label="正在读取团次卷宗…" />

  const running = isRunning(session.status)
  const needsTextModel = settings && settings.text_source !== 'dsh' && (!settings.text_url || !settings.text_model)
  const moduleLabel = (session.module || '').normalize('NFKC').trim().toLowerCase()
  const canExportPlayers = !['', unknown, '未提及', 'unknown', 'none', 'n/a'].includes(moduleLabel)
  function proposeAnalysis(reset: boolean) {
    const retryOnly = !reset && session?.status === 'failed'
    setConfirmation({
      title: reset ? '重新分析日志' : '发送日志进行分析',
      text: analysisConsent,
      label: reset ? '同意并重新分析' : '同意并开始分析',
      run: async () => { await send(endpoint + '/analyze', 'POST', { consent: true, reset, retry_only: retryOnly }); await refresh(); changed() },
    })
  }

  function changeHost(pid: string, name: string, undo = false) {
    setConfirmation({
      title: undo ? '恢复调查员身份？' : '将「' + name + '」设为本团主持人？',
      label: undo ? '恢复调查员' : '确认设为主持人',
      text: (undo ? '恢复「' + name + '」在本团原有的出场和发言身份。' : '从本团调查员名单移除，放映室保留旁白和检定，不再显示角色立绘。若没有其他团次出场，档案将隐藏，可在此恢复。') + ' 本团分析断点会清空，已写好的卷宗正文保留。',
      run: async () => {
        await send(endpoint + '/host/' + pathFor(pid) + (undo ? '?undo=true' : ''), 'POST', {})
        await refresh()
        changed()
        setNotice(undo ? '已恢复调查员身份。' : '已设为主持人。需要重写已有摘要时，请重新分析本团。')
      },
    })
  }

  function proposePortraits() {
    setConfirmation({
      title: '生成本团调查员画像',
      text: portraitConsent + ' 本团已有采用的画像会继续使用。缺少团次画像时，可沿用调查员的当前版本。',
      label: '同意并生成',
      run: async () => {
        const result = await send<{ needs_selection: number }>(endpoint + '/portraits', 'POST', { consent: true })
        await refresh()
        changed()
        setNotice(result.needs_selection
          ? `有 ${result.needs_selection} 位调查员正在生成画像。完成后可在调查员档案为本团选用。`
          : '已处理本团画像请求，可在调查员档案查看。')
      },
    })
  }

  const hosts = [...new Set(session.messages?.filter(m => m.role === 'keeper').map(m => m.speaker))]
  const investigate = session.investigators || []
  return <>
    <PageHeading title={sessionTitle(session)} details={[session.sample && '示例档案', sessionFieldLabel(session, 'module'), sessionFieldLabel(session, 'era'), sessionDate(session) || '日期未知'].filter(Boolean).join(' · ')}
      actions={<>
        <button className="button secondary" onClick={() => setEditing(true)}><Pencil /> 编辑卷宗</button>
        {needsTextModel && !running
          ? <a className="button primary" href={textSettingsLink(id)}><Settings2 /> 配置文本模型</a>
          : <button className="button primary" onClick={() => proposeAnalysis(session.status === 'complete')} disabled={running || (!settings && !settingsError)}>
            <Sparkles /> {session.status === 'complete' ? '重新分析' : session.status === 'failed' ? '继续生成卷宗' : '生成卷宗'}
          </button>}
      </>}
    />
    {error && <Notice>{error}</Notice>}
    {session.sample && <Notice tone="info">此卷宗使用虚构日志展示功能。</Notice>}
    {notice && <Notice tone="success" onDismiss={() => setNotice('')}>{notice}</Notice>}
    <section className="panel session-toolbar">
      <div className="tabs" aria-label="团次视图">
        <a href={sessionLink(id) + '?view=screening'}><Clapperboard aria-hidden /> 泡泡放映室</a>
        <a href={sessionLink(id)} aria-current={!raw && !statistics && !players ? 'page' : undefined}><FileText aria-hidden /> 查看守密人卷宗</a>
        <a href={sessionLink(id) + '?view=players'} aria-current={players ? 'page' : undefined}><FolderLock aria-hidden /> 导出玩家卷宗</a>
        <a href={`${sessionLink(id)}?view=statistics`} aria-current={statistics ? 'page' : undefined}><ChartNoAxesCombined aria-hidden /> 跑团统计</a>
        <a href={sessionLink(id, true)} aria-current={raw ? 'page' : undefined}><ScrollText aria-hidden /> 原始日志</a>
      </div>
      <div className="actions">
        <Status status={session.status} />
        {running && <progress value={session.progress || 0} max={100} aria-label="分析进度" />}
      </div>
    </section>
    {session.error && <Notice tone={running ? 'info' : 'error'}>{session.error} <a className="inline-link" href={textSettingsLink(id)}>检查文本模型配置</a></Notice>}
    {session.warnings?.map((warning, i) => <Notice tone="info" key={i}>{warning}</Notice>)}
    {session.status === 'imported' && <Notice tone="info">{needsTextModel
      ? '原文已归档。配置并测试文本模型后，可回到本团生成卷宗。'
      : '原文已归档。选择「生成卷宗」即可整理剧情、线索和调查员。'}</Notice>}
    {session.parse_quality && <div className="panel session-parse-quality"><ParseQualitySummary quality={session.parse_quality} /></div>}
    {players ? canExportPlayers
      ? <PlayerDossierPanel key={session.module} moduleName={session.module} initialThrough={id}
        sourceRevision={session.modified} sourceBusy={running} />
      : <Notice tone="info">请填写本团模组名称，再导出玩家卷宗。 <button className="inline-link" onClick={() => setEditing(true)}>填写模组名称</button></Notice>
      : statistics ? <SessionStatistics sessionId={id} /> : raw ? <RawLog key={refId ?? 'raw'} refId={refId} session={session} messages={session.messages || []} /> :
      <div className="content-columns dossier-columns">
        <article className="paper">
          <section className="paper-section summary">
            <h2>剧情摘要</h2><p>{session.summary || '分析日志后可在这里阅读剧情摘要。'}</p><JumpLinks id={id} refs={session.sources?.summary} />
          </section>
          <section className="paper-section"><h2>完整回顾</h2><p>{session.recap || '暂无回顾。'}</p><JumpLinks id={id} refs={session.sources?.recap} /></section>
          <EvidenceSection id={id} title="事件时间线" items={session.events} timeline />
          <EvidenceSection id={id} title="重要线索" items={session.clues} />
          <EvidenceSection id={id} title="精彩片段与台词" items={session.quotes} />
          <section className="paper-section"><h2>结局</h2><p>{sessionFieldLabel(session, 'ending')}</p><JumpLinks id={id} refs={session.sources?.ending} /></section>
        </article>
        <aside className="panel dossier-aside">
          {!!hosts.length && <div className="host-block"><b className="host-tag">主持人</b> {hosts.join('、')}</div>}
          {Object.entries(session.manual_hosts || {}).map(([pid, name]) => <button key={pid} disabled={running} className="button secondary" onClick={() => changeHost(pid, name, true)}>恢复「{name}」为调查员</button>)}
          <SectionTitle title="出场调查员" />
          {investigate.length ? <>
            <div className="aside-portraits">{investigate.map(person => <div className="session-cast-item" key={person.id}>
              <InvestigatorCard person={person} sessionScoped />
              {person.appearance_record && <div className="appearance-record">
                {(person.appearance_record.san || person.appearance_record.hp) && <p>SAN {formatChange(person.appearance_record.san)} · HP {formatChange(person.appearance_record.hp)}</p>}
                <JumpLinks id={id} refs={person.appearance_record.refs} />
              </div>}
              <div className="session-cast-foot">
                <a className="inline-link" href={investigatorLink(person.id) + '?view=life'}>查看生涯 ↗</a>
                <button type="button" className="button quiet sm" disabled={running} onClick={() => changeHost(String(person.id), person.name)}>设为主持人</button>
              </div>
            </div>)}</div>
            <ImageButton className="button secondary" onClick={proposePortraits}><Sparkles /> 批量生成画像</ImageButton>
          </> : <Empty compact icon="person" title="暂无出场调查员" description="分析本团日志后将自动识别出场调查员。" />}
          <div className="aside-divider" />
          <SectionTitle title="团次信息" />
          <dl className="metadata"><div><dt>源文件</dt><dd>{session.filename}</dd></div>
            <div><dt>文件编码</dt><dd>{session.encoding || unknown}</dd></div><div><dt>消息</dt><dd>{session.messages_count ?? session.messages?.length ?? 0} 条</dd></div>
            <Usage usage={session.usage} />
          </dl>
          <div className="aside-divider" />
          <SectionTitle title="下载守密人完整版" />
          <div className="actions">
            <ShareReview keeper label="Markdown" url={'/api' + endpoint + '/export?format=md'} />
            <ShareReview keeper label="HTML" url={'/api' + endpoint + '/export?format=html'} />
          </div>
          <button className="button quiet danger-text" disabled={running} onClick={() => setConfirmation({
            title: '删除这个团次？', text: '此操作将删除卷宗、原始日志以及本团对应的人生传记章节、版本、事件和收藏。请先备份。', label: '删除团次', danger: true,
            run: async () => { await send(endpoint, 'DELETE'); changed(); location.hash = '#/sessions' },
          })}><Trash2 /> 删除团次</button>
        </aside>
      </div>}
    {editing && <EditSession session={session} close={() => setEditing(false)} refresh={async () => { await refresh(); changed() }} />}
    {confirmation && <ConfirmDialog confirmation={confirmation} close={() => setConfirmation(undefined)} />}
  </>
}
