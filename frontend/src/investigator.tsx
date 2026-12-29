import { ImageButton } from './imageButton'
import { useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { BookOpen, ImagePlus, Pencil, Shield, Sparkles, UserRound, UsersRound } from 'lucide-react'
import { formatChange, investigatorLink, isRunning, pathFor, portraitLink, portraitVersionLink, request, send, sessionDate, sessionLink, sessionTitle, unknown } from './model'
import type { Investigator, Library } from './model'
import { Usage } from './session'
import { InvestigatorStatistics } from './statistics'
import { ConfirmDialog, Dialog, Empty, Feedback, JumpLinks, Loading, Notice, PageHeading, SectionTitle, portraitConsent, useAction, useResource } from './ui'

type Confirmation = Parameters<typeof ConfirmDialog>[0]['confirmation']
type PortraitScopePlan = {
  token: string; mode: 'number' | 'date'; module: string
  changed: ScopeRound[]; preserved: ScopeRound[]; unknown: ScopeRound[]; unnamed: ScopeRound[]
}
type ScopeRound = { id: string; title: string; date?: string | null }

function ScopePreview({ plan }: { plan: PortraitScopePlan }) {
  const list = (rounds: ScopeRound[]) => <ul>{rounds.map(round =>
    <li key={round.id}>{round.title}{round.date && ` · ${round.date}`}</li>)}</ul>
  return <div className="portrait-scope-preview">
    <p>适用于《{plan.module}》，按{plan.mode === 'number' ? '标题中的团次编号' : '团次日期'}排序。</p>
    <p>会更新的已归档团次</p>
    {plan.changed.length ? list(plan.changed) : <p className="muted">没有已归档团次需要换图。</p>}
    {!!plan.preserved.length && <><p>保留单独指定的画像</p>{list(plan.preserved)}</>}
    {!!plan.unknown.length && <><p>缺少排序信息的团次沿用已配版本</p>{list(plan.unknown)}</>}
    {!!plan.unnamed.length && <><p>因未填模组名称而跳过的团次</p><ul>{plan.unnamed.map(round =>
      <li key={round.id}><a href={sessionLink(round.id)}>{round.title}</a>{round.date && ` · ${round.date}`}</li>)}</ul></>}
    <p className="muted">补录或新归档的团次会按同一顺序选用画像。</p>
  </div>
}
type ProfileObservation = {
  session_id: Investigator['id']; title: string; date?: string | null; value: string; refs: number[]
}
type ProfileHistoryField = 'age' | 'occupation' | 'appearance' | 'personality' | 'bio' | 'status'
type AppearanceEvidence = {
  id: string; source_session_id: string; summary: string; excerpt: string; ref?: number
  ambiguous?: boolean; context?: { ref: number; speaker: string; text: string }[]
}
type AppearanceSuggestion = AppearanceEvidence & { starts: { id: string; title: string }[]; start_hint?: string }
type AdoptedAppearance = AppearanceSuggestion & { start_session_id: string; active: boolean }
type AppearanceDismissal = 'ignore' | 'revoke'
type DismissedAppearance = AppearanceEvidence & {
  decision: 'ignored' | 'revoked'; can_restore: boolean; restore_token: string
}
type HistoryInvestigator = Investigator & {
  profile_history?: { field: ProfileHistoryField; observations: ProfileObservation[] }[]
  appearance_suggestions?: AppearanceSuggestion[]
  adopted_appearance_changes?: AdoptedAppearance[]
  dismissed_appearance_changes?: DismissedAppearance[]
}
const fields = [
  ['name', '角色姓名'], ['player', '玩家'], ['age', '年龄'], ['occupation', '职业'],
  ['status', '当前状态'], ['appearance', '外貌与服装'], ['personality', '性格与行为倾向'], ['bio', '人物小传'],
] as const
const fieldLabels: Record<string, string> = Object.fromEntries(fields)
const portraitOrigins = { legacy: '旧版迁入', uploaded: '手工上传', generated: '生成画像' }
const displayValue = (value: unknown) => Array.isArray(value) ? value.join('、')
  : typeof value === 'object' && value !== null ? JSON.stringify(value) : String(value ?? '')

function EditProfile({ person, close, save }: {
  person: Investigator; close: () => void; save: (fields: Record<string, unknown>) => Promise<unknown>
}) {
  const action = useAction()
  const [nameError, setNameError] = useState('')
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const nameValue = String(form.get('name') || '').trim()
    if (!nameValue) {
      setNameError('角色姓名不能为空。')
      return
    }
    setNameError('')
    const result = await action.run(async () => {
      const changed: Record<string, unknown> = {}
      for (const [key] of fields) {
        const value = String(form.get(key) || '').trim()
        if (value !== displayValue(person[key]).trim()) changed[key] = key === 'age' && /^\d+$/.test(value) ? Number(value) : value
      }
      if (Object.keys(changed).length) await save(changed)
      return true
    })
    if (result) close()
  }
  return <Dialog title="编辑调查员档案" close={close} dismissible={!action.busy}>
    <form onSubmit={submit} noValidate>
      <div className="form-grid">
        {fields.map(([key, title], index) => <label className={index >= 5 ? 'full-field' : ''} key={key}>{title}
          {index >= 5 ? <textarea name={key} defaultValue={displayValue(person[key])} rows={key === 'bio' ? 4 : 2} /> :
            <input name={key} required={key === 'name'} aria-invalid={key === 'name' && Boolean(nameError) || undefined}
              defaultValue={displayValue(person[key])} onChange={key === 'name' ? () => setNameError('') : undefined} />}
          {key === 'name' && nameError && <span className="field-error" role="alert">{nameError}</span>}
        </label>)}
      </div>
      <p className="muted">后续日志与已修正的设定冲突时，原设定会保留供你核对。</p>
      <Feedback action={action} />
      <div className="actions dialog-actions">
        <button type="button" className="button quiet" onClick={close} disabled={action.busy}>取消</button>
        <button className="button primary" disabled={action.busy}>{action.busy ? '正在保存…' : '保存设定'}</button>
      </div>
    </form>
  </Dialog>
}

function MergeRoundList({ person }: { person: Investigator }) {
  return <div className="merge-rounds">
    <strong>{person.name} · {person.sessions?.length ?? 0} 次团次</strong>
    {!!person.sessions?.length && <ul>{person.sessions.map(session =>
      <li key={session.id}>{sessionTitle(session)} {sessionDate(session) && `· ${sessionDate(session)}`}</li>)}</ul>}
  </div>
}

function MergePreview({ target }: { target: Investigator }) {
  const { value, error } = useResource<Investigator>('/investigators/' + pathFor(target.id))
  return value ? <MergeRoundList person={value} /> : error ? <Notice>{error}</Notice> : <Loading />
}

function MergeProfile({ person, options, close, merge }: {
  person: Investigator; options: Investigator[]; close: () => void; merge: (id: Investigator['id']) => Promise<unknown>
}) {
  const action = useAction()
  const [selected, setSelected] = useState('')
  const target = options.find(option => String(option.id) === selected)
  const name = person.name.normalize('NFKC').toLowerCase()
  function relevance(option: Investigator) {
    const candidate = option.name.normalize('NFKC').toLowerCase()
    return candidate === name ? 2 : candidate.startsWith(name) || name.startsWith(candidate) ? 1 : 0
  }
  const ordered = [...options].sort((a, b) => relevance(b) - relevance(a))
  function submit(event: FormEvent) {
    event.preventDefault()
    if (target) void action.run(() => merge(target.id))
  }
  return <Dialog title="关联同一调查员" close={close} dismissible={!action.busy}>
    <form onSubmit={submit}>
      <p>确认两份档案属于同一角色后，可将历次团次归到一处。以后归档时也会识别已确认的别名。</p>
      <MergeRoundList person={person} />
      <label>保留的调查员
        <select value={selected} onChange={event => setSelected(event.currentTarget.value)} required>
          <option value="">选择调查员</option>
          {ordered.map(option => <option value={option.id} key={option.id}>{[option.name, option.player, option.occupation].filter(Boolean).join(' · ')}</option>)}
        </select>
      </label>
      {target && <MergePreview key={target.id} target={target} />}
      <Feedback action={action} />
      <div className="actions dialog-actions">
        <button type="button" className="button quiet" onClick={close} disabled={action.busy}>取消</button>
        <button className="button primary" disabled={!selected || action.busy}>{action.busy ? '正在合并…' : '确认合并'}</button>
      </div>
    </form>
  </Dialog>
}

function ProfileHistory({ person, adopt }: {
  person: HistoryInvestigator; adopt: (field: ProfileHistoryField, item: ProfileObservation) => Promise<void>
}) {
  const action = useAction()
  const history = person.profile_history
  if (!history?.length) return null
  return <section className="paper-section profile-history">
    <h2>跨团设定记录</h2>
    <Feedback action={action} />
    {history.map(({ field, observations }) => <details key={field}>
      <summary>{fieldLabels[field]} <span>{observations.length} 条记录</span></summary>
      <ol className="evidence timeline">
        {observations.map(item => <li key={item.session_id}>
          <a className="paper-link" href={sessionLink(item.session_id)}>{item.title}</a>
          {item.date && item.date !== unknown && <small> · {item.date}</small>}
          <p>{item.value}</p>
          <div className="profile-history-actions">
            <JumpLinks id={item.session_id} refs={item.refs} />
            {item.refs.length > 0 && item.value.trim() !== displayValue(person[field]).trim() &&
              <button className="history-adopt" disabled={action.busy} onClick={() => {
                void action.run(() => adopt(field, item), '已采用为当前设定，并保留原文引用。')
              }}>采用此设定</button>}
          </div>
        </li>)}
      </ol>
    </details>)}
  </section>
}

function AppearanceChanges({ person, adopt, dismiss, restore }: {
  person: HistoryInvestigator; adopt: (suggestion: string, start: string) => Promise<void>
  dismiss: (suggestion: string, decision: AppearanceDismissal) => Promise<void>
  restore: (item: DismissedAppearance) => Promise<void>
}) {
  const action = useAction()
  const suggestions = person.appearance_suggestions || []
  const accepted = person.adopted_appearance_changes || []
  const dismissed = person.dismissed_appearance_changes || []
  if (!suggestions.length && !accepted.length && !dismissed.length) return null
  const title = (id: string) => {
    const session = person.sessions?.find(item => String(item.id) === id)
    return session ? sessionTitle(session) : '打开团次'
  }
  const evidence = (item: AppearanceEvidence) => <>
    <blockquote>{item.excerpt}</blockquote>
    {item.ref === undefined ? <p className="muted">当前档案中找不到原文定位。</p>
      : <JumpLinks id={item.source_session_id} refs={[item.ref]} />}
    {item.ambiguous && !!item.context?.length && <>
      <p className="muted">指代不明，请根据上下文确认是否指这位调查员。</p>
      <ol className="evidence" aria-label="原文上下文">
        {item.context.map(message => <li key={message.ref}>
          <strong>#{message.ref}{message.speaker ? ` · ${message.speaker}` : ''}</strong>
          <p>{message.text}</p>
        </li>)}
      </ol>
    </>}
  </>
  const dismissal = (item: AppearanceEvidence, decision: AppearanceDismissal) =>
    <button type="button" className="history-adopt" disabled={action.busy} onClick={() => {
      void action.run(() => dismiss(item.id, decision), decision === 'ignore'
        ? '已忽略这条外貌建议。' : '已撤销采用。后续绘图会使用恢复后的外貌设定。')
    }}>{decision === 'ignore' ? '忽略此建议' : '撤销采用'}</button>
  const picker = (item: AppearanceSuggestion, label: string) => <form className="profile-history-actions" onSubmit={event => {
    event.preventDefault()
    const start = String(new FormData(event.currentTarget).get('start') || '')
    void action.run(() => adopt(item.id, start), '已采用外貌变化，可为所选团次绘图。')
  }}>
    <label>生效团次<select name="start" disabled={action.busy}>
      {item.starts.map(session => <option key={session.id} value={session.id}>{session.title}</option>)}
    </select></label>
    {item.start_hint && <p className="muted">{item.start_hint}</p>}
    <button className="history-adopt" disabled={action.busy}>{label}</button>
  </form>
  return <section className="paper-section profile-history appearance-changes">
    <h2>日志外貌变化</h2>
    <Feedback action={action} />
    {suggestions.map(item => <details key={item.id}>
      <summary>{item.summary}<span>{title(item.source_session_id)}{item.ambiguous ? ' · 指代待核对' : ''}</span></summary>
      {evidence(item)}
      {picker(item, '采用此变化')}
      {dismissal(item, 'ignore')}
    </details>)}
    {accepted.map(item => <details key={item.id}>
      <summary>{item.summary}<span>{item.active ? `已采用 · ${title(item.start_session_id)}生效` : '生效团次需重新确认'}</span></summary>
      {evidence(item)}
      {!item.active && picker(item, '确认新的生效团次')}
      {dismissal(item, 'revoke')}
    </details>)}
    {!!dismissed.length && <details>
      <summary>已处理的外貌建议 <span>{dismissed.length} 条</span></summary>
      {dismissed.map(item => <details key={item.id}>
        <summary>{item.summary}<span>{item.decision === 'ignored' ? '已忽略' : '已撤销'}</span></summary>
        {evidence(item)}
        {item.can_restore
          ? <button type="button" className="history-adopt" disabled={action.busy} onClick={() => {
            void action.run(() => restore(item), '已恢复为待选建议，可重新选择生效团次。')
          }}>恢复为待选</button>
          : <p className="muted">当前原文已无法识别为这位调查员的建议。</p>}
      </details>)}
    </details>}
  </section>
}

export function InvestigatorPage({ id, library, changed }: { id: string; library: Library; changed: () => void }) {
  const endpoint = '/investigators/' + pathFor(id)
  const { value: person, error, refresh } = useResource<HistoryInvestigator>(endpoint, undefined, 2200)
  const [editing, setEditing] = useState(false)
  const [hostOpen,setHostOpen]=useState(false)
  const [merging, setMerging] = useState(false)
  const [imageVersion, setImageVersion] = useState(0)
  const [portraitSession, setPortraitSession] = useState('')
  const [portraitScope, setPortraitScope] = useState<'single' | 'forward'>('single')
  const [portraitNote, setPortraitNote] = useState('')
  const [confirmation, setConfirmation] = useState<Confirmation>()
  const action = useAction()
  const portraitInput = useRef<HTMLInputElement>(null)
  const referenceInput = useRef<HTMLInputElement>(null)
  if (!person) return error ? <Notice>{error} <button type="button" className="inline-link" onClick={() => void refresh().catch(() => {})}>重试</button></Notice> : <Loading label="正在读取调查员档案…" />

  const options = library.investigators.filter(item => String(item.id) !== id)
  const busyPortrait = isRunning(person.portrait_status)
  const selectedSession = person.sessions?.find(session => String(session.id) === portraitSession)
  const canApplyForward = Boolean(selectedSession?.portrait_scope_available)
  const scope = canApplyForward ? portraitScope : 'single'

  function confirmScope(version: string | undefined, options: Omit<Confirmation, 'run'>, run: (token?: string) => Promise<void>) {
    if (scope === 'single') {
      setConfirmation({ ...options, run: () => run() })
      return
    }
    void action.run(async () => {
      const query = new URLSearchParams({ session_id: portraitSession })
      if (version) query.set('version_id', version)
      const plan = await request<PortraitScopePlan>(endpoint + '/portrait/plan?' + query)
      setConfirmation({ ...options, text: <>{options.text}<ScopePreview plan={plan} /></>, run: () => run(plan.token) })
    })
  }

  function upload(file: File, kind: 'portrait' | 'reference') {
    async function save(token?: string) {
      const body = new FormData()
      body.append('file', file)
      if (kind === 'portrait') {
        if (portraitSession) body.append('session_id', portraitSession)
        body.append('note', portraitNote)
        body.append('scope', scope)
        if (token) body.append('scope_token', token)
      }
      await send(endpoint + '/image?kind=' + kind, 'POST', body)
      await refresh()
      setImageVersion(Date.now())
      changed()
    }
    if (kind === 'portrait' && scope === 'forward') {
      confirmScope(undefined, { title: '确认画像生效范围', text: '保存这张新画像。', label: '确认保存' }, save)
    } else {
      void action.run(() => save(), kind === 'portrait' ? '画像版本已保存。' : '参考图已保存。')
    }
  }
  function generate(regenerate: boolean) {
    confirmScope(undefined, {
      title: regenerate ? '重新生成画像' : '生成调查员画像',
      text: portraitConsent + (portraitNote.trim() ? ' 填写的画像变化也会发送。' : ''),
      label: '同意并生成',
    }, async token => {
      await send(endpoint + '/portrait', 'POST', { consent: true, regenerate, session_id: portraitSession || null,
        note: portraitNote, scope, scope_token: token })
      await refresh()
      changed()
    })
  }

  function assignPortrait(version: string) {
    async function save(token?: string) {
      await send(endpoint + '/portrait/assignment', 'PUT', { session_id: portraitSession, version_id: version, scope, scope_token: token })
      await refresh()
      changed()
    }
    if (scope === 'forward') {
      confirmScope(version, { title: '确认画像生效范围', text: '沿用这张已有画像。', label: '确认沿用' }, save)
    } else {
      void action.run(() => save(), '已更新所选团次采用的画像。')
    }
  }

  function deletePortrait(version: string) {
    setConfirmation({
      title: '删除这个画像版本？', text: '此版本的图片和备注将一并删除。', label: '删除版本', danger: true,
      run: async () => {
        await send(endpoint + '/portrait/versions/' + pathFor(version), 'DELETE')
        await refresh()
        changed()
      },
    })
  }

  function profileEvidence(field: string) {
    const evidence = person?.field_sources?.[field]
    return evidence && <JumpLinks id={evidence.session_id} refs={evidence.refs} />
  }

  return <>
    <PageHeading title={person.name} details={[person.occupation || '职业未知', person.player && '玩家 ' + person.player].filter(Boolean).join(' · ')}
      actions={<>
        <a className="button primary" href={"#/investigators/"+id+"?view=life"}><BookOpen aria-hidden /> 人生档案</a>
        <button type="button" onClick={() => setEditing(true)} className="button secondary"><Pencil aria-hidden /> 编辑档案</button>
        {!!options.length && <button type="button" onClick={() => setMerging(true)} className="button secondary"><UsersRound aria-hidden /> 关联同一调查员</button>}
        {!!person.sessions?.length && <button type="button" className="button quiet" onClick={()=>setHostOpen(true)}><Shield aria-hidden /> 设为主持人</button>}
      </>} />
    {error && <Notice>{error}</Notice>}
    <div className="content-columns person-columns">
      <section className="panel portrait-panel">
        <SectionTitle title="当前画像" />
        <div className="portrait-large">
          {person.portrait ? <img src={person.portrait_version_id ? portraitVersionLink(id, person.portrait_version_id) : portraitLink(id)}
            alt={person.name + '的画像'} /> : <><UserRound /><p>尚无画像</p></>}
        </div>
        {person.portrait_error && <Notice>{person.portrait_error}</Notice>}
        <Feedback action={action} />
        <div className="portrait-version-fields">
          <label>关联团次<select value={portraitSession} disabled={action.busy || busyPortrait}
            onChange={event => { setPortraitSession(event.currentTarget.value); setPortraitScope('single') }}>
            <option value="">更新当前画像，并补齐未配图团次</option>
            {person.sessions?.map(session => <option key={session.id} value={session.id}>
              {sessionTitle(session)}{session.portrait_scope_available && ` · ${session.module}`}{session.date && ' · ' + session.date}
            </option>)}
          </select></label>
          {selectedSession && <label>画像生效范围<select value={scope} disabled={action.busy || busyPortrait}
            onChange={event => setPortraitScope(event.currentTarget.value === 'forward' ? 'forward' : 'single')}>
            <option value="single">仅此团</option>
            <option value="forward" disabled={!canApplyForward}>从此团起沿用</option>
          </select></label>}
          {selectedSession && !canApplyForward && <p className="muted">在<a className="inline-link" href={sessionLink(selectedSession.id)}>所选团次的卷宗</a>填写模组名称后，可选择「从此团起沿用」。</p>}
          <p className="muted">团次卷宗和 HTML 导出使用该团已采用的画像。可在「历次画像」中按团次调整。</p>
          <label>画像变化（可选）<textarea rows={2} maxLength={500} value={portraitNote} disabled={action.busy || busyPortrait}
            placeholder="例如，离开钟楼时肩上多了一条绷带" onChange={event => setPortraitNote(event.currentTarget.value)} /></label>
        </div>
        <div className="actions">
          <ImageButton className="button primary" disabled={busyPortrait} onClick={() => generate(Boolean(person.portrait))}>
            <Sparkles /> {busyPortrait ? '画像生成中…' : person.portrait ? '重新生成' : '生成画像'}
          </ImageButton>
          <button className="button secondary" disabled={action.busy || busyPortrait} onClick={() => portraitInput.current?.click()}>
            <ImagePlus /> {person.portrait ? '上传新版本' : '上传画像'}
          </button>
        </div>
        <div className="aside-divider" />
        <div className="reference-image">
          {person.reference && <img src={portraitLink(id, 'reference') + '&v=' + imageVersion} alt="生成画像参考图" />}
          <div><strong>参考图</strong><p>{person.reference ? '生成时可使用这张参考图。' : '可上传肖像、立绘或服装示意。'}</p></div>
          <button className="button quiet" disabled={action.busy || busyPortrait} onClick={() => referenceInput.current?.click()}>
            {person.reference ? '替换' : '上传'}
          </button>
        </div>
        <input type="file" accept="image/png,image/jpeg,image/webp" hidden ref={portraitInput} onChange={event => {
          const file = event.currentTarget.files?.[0]
          if (file) upload(file, 'portrait')
          event.currentTarget.value = ''
        }} />
        <input type="file" accept="image/png,image/jpeg,image/webp" hidden ref={referenceInput} onChange={event => {
          const file = event.currentTarget.files?.[0]
          if (file) upload(file, 'reference')
          event.currentTarget.value = ''
        }} />
        {person.portrait_prompt && <details className="prompt-details"><summary>绘图提示词</summary><p>{person.portrait_prompt}</p></details>}
        {person.creative_appearance && <details className="prompt-details"><summary>绘图创作补全</summary><p>{person.creative_appearance}</p></details>}
        {!!Object.keys(person.portrait_usage || {}).length && <details className="prompt-details">
          <summary>图像服务用量</summary><dl className="metadata"><Usage usage={person.portrait_usage} /></dl>
        </details>}
        <section className="portrait-history" aria-label="历次画像">
          <h3>历次画像</h3>
          {person.portrait_versions?.length ? <ul>
            {person.portrait_versions.map(version => {
              const applied = person.portrait_assignments?.[portraitSession] === version.id
              const pinned = applied && person.portrait_manual_sessions?.includes(portraitSession)
              return <li key={version.id}>
                <a href={portraitVersionLink(id, version.id)} target="_blank" rel="noreferrer">
                  <img src={portraitVersionLink(id, version.id)} loading="lazy" alt={person.name + '的历史画像'} />
                </a>
                <div>
                  <small className="muted">{portraitOrigins[version.origin]} · {new Date(version.created).toLocaleString('zh-CN', {
                    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
                  })}
                    {!!version.is_current && <span className="badge-current">当前画像</span>}</small>
                  {version.session_id ? <a className="inline-link" href={sessionLink(version.session_id)}>{version.session_title || '打开团次'}</a>
                    : <small className="muted">{version.session_title ? `来源团次已删除 · ${version.session_title}` : '未指定团次'}</small>}
                  {version.note && <p>{version.note}</p>}
                  <div className="portrait-history-actions">
                    {portraitSession && <button type="button" className="button secondary sm" disabled={action.busy || busyPortrait || pinned && scope === 'single'}
                      onClick={() => assignPortrait(version.id)}>{scope === 'forward' ? '从此团起沿用' : pinned ? '此团已单独指定' : '设为此团画像'}</button>}
                    {!version.is_current && !version.is_assigned && <button type="button" className="button quiet sm danger-text"
                      disabled={action.busy || busyPortrait} onClick={() => deletePortrait(version.id)}>删除此版本</button>}
                  </div>
                </div>
              </li>
            })}
          </ul> : <Empty compact icon="person" title="暂无画像版本" description="上传图片或开启生图后，历次版本将保存在这里。" />}
        </section>
      </section>
      <article className="paper person-paper">
        <section className="paper-section">
          <h2>基础资料</h2>
          <dl className="profile-metadata">{fields.slice(0, 5).map(([key, label]) =>
            <div key={key}><dt>{label}</dt><dd>{displayValue(person[key]) || unknown}{profileEvidence(key)}</dd></div>)}</dl>
        </section>
        <section className="paper-section"><h2>外貌设定</h2><p>{person.appearance || unknown}</p>{profileEvidence('appearance')}</section>
        <AppearanceChanges person={person} adopt={async (suggestion, start) => {
          await send(endpoint + '/appearance/adopt', 'POST', { suggestion_id: suggestion, session_id: start })
          await refresh()
          setPortraitSession(start)
          setPortraitScope('single')
          changed()
        }} dismiss={async (suggestion, decision) => {
          await send(endpoint + '/appearance/' + decision, 'POST', { suggestion_id: suggestion })
          await refresh()
          changed()
        }} restore={async item => {
          await send(endpoint + '/appearance/restore', 'POST', { suggestion_id: item.id, restore_token: item.restore_token })
          await refresh()
          changed()
        }} />
        <section className="paper-section"><h2>人物特点</h2><p>{displayValue(person.personality) || unknown}</p>{profileEvidence('personality')}</section>
        <section className="paper-section"><h2>人物小传</h2><p>{person.bio || '暂无记录。'}</p>{profileEvidence('bio')}</section>
        <section className="paper-section"><h2>跑团经历</h2>
          {person.experiences?.length ? <ol className="evidence timeline">{person.experiences.map((experience, index) =>
            <li key={String(experience.session_id) + index}>
              <a className="paper-link" href={sessionLink(experience.session_id)}>{experience.title || '打开团次'}</a>
              {experience.text ? <p>{experience.text}</p> : !experience.character_cards?.length && <p>暂无经历摘要。</p>}
              <div className="vitals">SAN {formatChange(experience.san)} <span /> HP {formatChange(experience.hp)}</div>
              <JumpLinks id={experience.session_id} refs={experience.refs} />
              {experience.character_cards?.map(card => <details className="character-card-data" key={card.refs.join(',')}>
                <summary>原始人物卡数值</summary>
                <dl className="profile-metadata">{Object.entries(card.values).map(([label, value]) =>
                  <div key={label}><dt>{label}</dt><dd>{typeof value === 'number' ? value : `${value.value} / ${value.max}`}</dd></div>)}</dl>
                <JumpLinks id={experience.session_id} refs={card.refs} />
              </details>)}
            </li>)}</ol> : person.sessions?.length ? <ul className="evidence">{person.sessions.map(session =>
              <li key={session.id}><a className="paper-link" href={sessionLink(session.id)}>{session.title || session.filename}</a></li>
            )}</ul> : <p>暂无团次记录。</p>}
        </section>
        <ProfileHistory person={person} adopt={async (field, item) => {
          await send(endpoint + '/adopt', 'POST', { field, session_id: item.session_id })
          await refresh()
          changed()
        }} />
        {!!person.conflicts?.length && <section className="paper-section"><h2>待核对的设定</h2>
          <ol className="evidence">{person.conflicts.map((conflict, index) =>
            <li key={index}><strong>{fieldLabels[conflict.field] || conflict.field}</strong>
              <p>现有设定　{displayValue(conflict.current) || unknown}</p>
              <p>本次日志　{displayValue(conflict.suggested) || unknown}</p>
              <JumpLinks id={conflict.session_id} refs={conflict.refs} />
            </li>)}</ol>
        </section>}
      </article>
    </div>
    <InvestigatorStatistics investigatorId={id} />
    {editing && <EditProfile person={person} close={() => setEditing(false)} save={async fields => {
      await send(endpoint, 'PATCH', fields)
      await refresh()
      changed()
    }} />}
    {hostOpen&&<Dialog title="选择主持的团次" close={()=>setHostOpen(false)} dismissible={!action.busy}>
      <p className="muted">只移除所选团次的调查员身份，其他团次保持不变。放映室保留旁白、原文与检定。若没有其他出场，调查员档案将隐藏。可从本团卷宗恢复。</p>
      <div className="host-session-list">{person.sessions?.map(s=><button type="button" key={s.id} className="button secondary" disabled={action.busy||isRunning(s.status)} onClick={()=>{
        if(!confirm('将「'+person.name+'」设为《'+sessionTitle(s)+'》的主持人？将清空本团分析断点，保留已写好的卷宗正文。'))return
        void action.run(async()=>{
          await send('/sessions/'+pathFor(s.id)+'/host/'+pathFor(id),'POST',{})
          setHostOpen(false)
          changed()
          location.hash=sessionLink(s.id)
        })
      }}><span>{sessionTitle(s)}</span><small className="muted">{sessionDate(s) || '日期未知'} · 设为主持人</small></button>)}</div>
      <Feedback action={action}/>
      <div className="actions dialog-actions">
        <button type="button" className="button quiet" onClick={()=>setHostOpen(false)} disabled={action.busy}>取消</button>
      </div>
    </Dialog>}
    {merging && <MergeProfile person={person} options={options} close={() => setMerging(false)} merge={async target => {
      await send(endpoint + '/merge', 'POST', { target_id: target })
      changed()
      location.hash = investigatorLink(target)
    }} />}
    {confirmation && <ConfirmDialog confirmation={confirmation} close={() => setConfirmation(undefined)} />}
  </>
}
