import { PreviewDownload, ShareReview } from './shareReview'
import { limitChanges, sameLimit } from './scenePermissions'
import { ImageButton } from './imageButton'
import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, RotateCcw, RefreshCw, Sparkles, Trash2 } from 'lucide-react'
import { errorText, request, send, sessionLink } from './model'
import { Empty, Loading, Notice } from './ui'
import './screening.css'

type Person = { id: string; name: string }
type Session = { id: string; title: string; round: number }
type Clip = { start: string; end: string; title: string; tags: string; note: string }
type Cut = {
  boundary?: string; title?: string; adaptation?: string; clue?: string | null; npc?: string
  audience?: string[] | null; background?: string; music?: string; ambience?: string; share?: string[]
}
type Edits = { cuts: Record<string, Cut>; clips: Clip[]; recaps: Record<string, string>; style: string; unlocked: string[] }
type Library = { sessions: Session[]; people: Person[]; edits: Edits; revision: number; guard: string; size: number }
type Row = {
  id: string; sid: string; round: number; ref: number; title: string; intro: string; place: string
  split: boolean; text: string; clue: string; highlight: string; speaker: string; adaptation: string
}
type Movie = { rows: Row[]; resume?: string; preview: string }
const emptyClip = { start: '', end: '', title: '', tags: '', note: '' }
const base = '/screening'
const views = [{ id: 'keeper', name: '守密人完整视角' }, { id: 'public', name: '公共剧情' }]
const fields = [['background', '背景图片'], ['music', '背景音乐'], ['ambience', '环境音']] as const
const describe = (row: Row) => '第 ' + row.round + ' 团 · #' + row.ref + ' ' + row.text.slice(0, 34)

function ScenePermissions({rows, current, cuts, people, seek}: {
  rows: Row[]; current: string; cuts: Edits['cuts']; people: Person[]; seek: (id: string) => void
}) {
  const original = cuts[current]?.audience
  const mixed = rows.some(r => !sameLimit(cuts[r.id]?.audience, original))
  const [range, setRange] = useState(mixed ? 'keep' : 'scene')
  const [enabled, setEnabled] = useState(original != null)
  const [changed, setChanged] = useState(false)
  const [expanded, setExpanded] = useState(false)
  const label = (id: string) => {
    const ids = cuts[id]?.audience
    if (ids == null) return '按卷宗判定'
    if (!ids.length) return '仅守密人'
    return ids.map(pid => people.find(p => p.id === pid)?.name || '未出场角色').join('、')
  }
  return <div className="cinema-permission">
    <strong>本句限阅 · {label(current)}</strong>
    {mixed && <details onToggle={event => setExpanded(event.currentTarget.open)}>
      <summary>本幕各句限阅不同 · 查看 {rows.length} 句</summary>
      {expanded && <div className="cinema-limits">{rows.map(r =>
        <button type="button" key={r.id} aria-pressed={current === r.id} onClick={() => seek(r.id)}>
          <span>#{r.ref} {r.text.slice(0, 42)}</span><b>{label(r.id)}</b>
        </button>)}</div>}
    </details>}
    <label className="cinema-limit-range">限阅修改范围
      <select value={range} onChange={e => {
        setRange(e.target.value)
        setEnabled(original != null)
        setChanged(mixed && e.target.value === 'scene')
      }}>
        {mixed && <option value="keep">保留逐句限阅</option>}
        <option value="line">只改本句</option>
        <option value="scene">整幕 · {rows.length} 句</option>
      </select>
    </label>
    <input type="hidden" name="limit-range" value={changed ? range : 'keep'} />
    {range !== 'keep' && <div key={range} className="cinema-limit-controls">
      <label><input type="checkbox" name="limit" checked={enabled} onChange={e => {
        setEnabled(e.target.checked)
        setChanged(true)
      }} />{range === 'line' ? '本句' : '本幕'}仅限勾选的知情人</label>
      {enabled && <div className="cinema-permission-people">
        {people.map(p => <label key={p.id}><input type="checkbox" name="person" value={p.id}
          defaultChecked={original?.includes(p.id)} onChange={() => setChanged(true)} />{p.name}</label>)}
      </div>}
      <small>{enabled ? '未选人时仅守密人可见。即使全选也不会进入公共版。' : '按玩家卷宗判定。取消限阅后，所有人知情的内容可能进入公共版。'}</small>
    </div>}
  </div>
}

export function Screening({ moduleName, initial = '', initialFrame = '', highlights = false, backHref, backLabel, title }: {
  moduleName: string; initial?: string; initialFrame?: string; highlights?: boolean; backHref?: string; backLabel?: string; title?: string
}) {
  const moduleQuery = new URLSearchParams({ module: moduleName }).toString()
  const url = base + '?' + moduleQuery
  const [library, setLibrary] = useState<Library & { snapshot: string }>()
  const [template, setTemplate] = useState('')
  const [movie, setMovie] = useState<Movie>()
  const [view, setView] = useState('keeper')
  const [through, setThrough] = useState('')
  const [only, setOnly] = useState(initial)
  const [mode, setMode] = useState('story')
  const [clip, setClip] = useState<Clip>(emptyClip)
  const [playingClip, setPlayingClip] = useState<Clip>(emptyClip)
  const [current, setCurrent] = useState('')
  const [tab, setTab] = useState(highlights ? '名场面收藏' : '分幕与原文')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const [status, setStatus] = useState('')
  const player = useRef<HTMLIFrameElement>(null)
  const scope = JSON.stringify([view, through, only, mode, mode === 'clip' ? playingClip.start : '', mode === 'clip' ? playingClip.end : ''])
  const query = new URLSearchParams({ module: moduleName, view, through, only, mode, start: playingClip.start, end: playingClip.end, scope })
  const playUrl = base + '/play?' + query
  const snapshot = JSON.stringify([url, refresh])
  const playKey = JSON.stringify([playUrl, snapshot])
  const guard = library?.snapshot === snapshot ? library.guard : ''
  const [loaded, setLoaded] = useState('')
  const [html, setHtml] = useState('')
  const resume = useRef(initialFrame)
  useEffect(() => {
    let valid = true
    setError('')
    Promise.all([request<Library>(url), request<string>(base + '/template')]).then(([data, source]) => {
      if (valid) { setLibrary({ ...data, snapshot }); setTemplate(source) }
    }).catch(reason => { if (valid) setError(errorText(reason)) })
    return () => { valid = false }
  }, [url, snapshot])
  useEffect(() => {
    if (!template || !guard) return
    let valid = true
    setLoaded('')
    setError('')
    request<Movie>(playUrl + '&guard=' + guard).then(data => {
      if (!valid) return
      if (resume.current && data.rows.some(r => r.id === resume.current)) data.resume = resume.current
      resume.current = ''
      setMovie(data)
      setCurrent(data.resume || data.rows[0]?.id || '')
      setHtml(template.replace('/*MOVIE*/null', () => JSON.stringify(data).replaceAll('<', '\\u003c')))
      setLoaded(playKey)
    }).catch(reason => { if (valid) setError(errorText(reason)) })
    return () => { valid = false }
  }, [template, playUrl, playKey, guard])
  useEffect(() => {
    function position(event: MessageEvent) {
      if (event.source !== player.current?.contentWindow || !event.data?.screening || loaded !== playKey) return
      const frame = event.data.screening
      setCurrent(frame)
      const params = new URLSearchParams({ module: moduleName, scope, frame })
      fetch('/api/screening/progress?' + params, { method: 'PUT', keepalive: true })
        .then(response => { if (!response.ok) setError('播放进度保存失败') }).catch(() => setError('播放进度保存失败'))
    }
    window.addEventListener('message', position)
    return () => window.removeEventListener('message', position)
  }, [moduleName, scope, loaded, playKey])
  if (!library) return <section className="panel cinema">
    {backHref && <div className="cinema-head">
      <div className="cinema-head-title"><h2>{title || '泡泡放映室'}</h2></div>
      <a className="button secondary sm" href={backHref}><ArrowLeft aria-hidden /> {backLabel || '返回团次卷宗'}</a>
    </div>}
    {error ? <Notice>{error} <button type="button" className="inline-link" onClick={() => setRefresh(n => n + 1)}>重试</button></Notice>
      : <Loading label="正在加载泡泡放映室…" />}
  </section>
  const { edits, people, sessions, revision } = library
  const rows = loaded === playKey ? movie?.rows || [] : []
  const at = Math.max(0, rows.findIndex(r => r.id === current))
  const row = rows[at]
  let first = at
  while (first > 0 && !rows[first].split) first--
  const scene = rows[Math.max(0, first)]
  const scenes = rows.filter(r => r.split)
  const nextScene = rows.findIndex((r, i) => i > first && r.split)
  const sceneRows = rows.slice(first, nextScene < 0 ? undefined : nextScene)
  const audience = [...views.slice(1), ...people]
  const cut = edits.cuts[current] || {}
  const stage = edits.cuts[scene?.id] || {}
  const cutoff = through ? sessions.findIndex(s => s.id === through) + 1 : sessions.length
  const available = sessions.slice(0, cutoff)
  const keeper = view === 'keeper'
  const edit = keeper && mode === 'story'
  const startIndex = rows.findIndex(r => r.id === clip.start)
  const endIndex = rows.findIndex(r => r.id === clip.end)
  const clipInvalidReason = !clip.title.trim() ? '请填写片段标题'
    : startIndex < 0 || endIndex < 0 ? '请选择开始与结束原句'
      : endIndex < startIndex ? '结束原句不能早于开始原句' : ''
  async function run(work: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setError('')
    setStatus('')
    try { await work() } catch (reason) { setError(errorText(reason)) } finally { setBusy(false) }
  }
  async function save(next: Edits, message?: string, audienceChanges: string[] = []) {
    await send<number>(url, 'PUT', { edits: next, revision, guard: library!.guard, audience_changes: audienceChanges })
    resume.current = current
    setRefresh(v => v + 1)
    if (message) setStatus(message)
  }
  function change(ids: string[], values: Cut, message?: string) {
    const cuts = { ...edits.cuts }
    for (const id of ids) cuts[id] = { ...cuts[id], ...values }
    return save({ ...edits, cuts }, message)
  }
  function seek(id: string) {
    resume.current = id
    setRefresh(v => v + 1)
  }
  function updateClips(clips: Clip[], message?: string) { void run(() => save({ ...edits, clips }, message)) }
  async function illustrate(targets: Row[]) {
    const { image_epoch } = await request<{ image_epoch: number }>('/settings')
    const prompts = targets.map(r => edits.style + '。横版场景背景，无文字，无人物。' + r.place + ' ' + r.intro)
    if (!confirm('将向已配置的图像服务发送以下提示词，可能产生费用。\n\n' + prompts.join('\n\n'))) return
    const cuts = { ...edits.cuts }
    const costs: string[] = []
    let completed = 0
    try {
      for (const target of targets) {
        setStatus('正在绘制 ' + (completed + 1) + ' / ' + targets.length)
        const result = await send<{ digest: string; usage: { cost?: number; currency?: string } }>(base + '/illustrate', 'POST', { prompt: prompts[completed], consent: true, image_epoch })
        cuts[target.id] = { ...cuts[target.id], background: result.digest, share: [] }
        if (result.usage.cost != null) costs.push(result.usage.cost + ' ' + (result.usage.currency || ''))
        completed++
      }
    } finally {
      if (completed) await save({ ...edits, cuts })
      setStatus('已绘制 ' + completed + ' 幕 · ' + (costs.length ? '服务商费用 ' + costs.join(' + ') : '服务商未返回费用'))
    }
  }
  return <section className="panel cinema">
    {backHref && <div className="cinema-head">
      <div className="cinema-head-title">
        <h2>{title || '泡泡放映室'}</h2>
        <small>点击台词继续，方向键切换，A 自动播放或暂停，F 全屏</small>
      </div>
      <a className="button secondary sm" href={backHref}><ArrowLeft aria-hidden /> {backLabel || '返回团次卷宗'}</a>
    </div>}
    <fieldset disabled={busy} className={highlights ? 'highlights' : ''}>
      <div className="cinema-bar">
        <label>截止团次<select value={through} onChange={e => { setThrough(e.target.value); setOnly(''); setMode('story'); if (view === 'unlocked') setView('public') }}>
          <option value="">最新团次</option>{sessions.map(s => <option value={s.id} key={s.id}>{s.title}</option>)}
        </select></label>
        <label>播放范围<select value={only} onChange={e => { setOnly(e.target.value); setMode('story') }}>
          <option value="">整个模组</option>{available.map(s => <option key={s.id} value={s.id}>{s.title}</option>)}
        </select></label>
        <label>视角<select value={view} onChange={e => { setView(e.target.value) }}>
          {[...views, ...people].map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
          {available.every(s => edits.unlocked.includes(s.id)) && <option value="unlocked">结团解密</option>}
        </select></label>
        <button type="button" className="button secondary" onClick={() => { setMode(mode === 'recap' ? 'story' : 'recap'); setPlayingClip(emptyClip) }}>
          {mode === 'recap' ? '连续剧情' : '上集回顾'}
        </button>
        {mode === 'clip' && <button type="button" className="button secondary" onClick={() => { setMode('story'); setPlayingClip(emptyClip) }}>返回正片</button>}
      </div>
      {error && <Notice onDismiss={() => setError('')}>{error} <button type="button" className="inline-link" onClick={() => setRefresh(n => n + 1)}>重试</button></Notice>}
      {status && <Notice tone="success" onDismiss={() => setStatus('')}>{status}</Notice>}
      <div className="cinema-stage">
        {loaded === playKey
          ? <iframe title="泡泡放映室" ref={player} allowFullScreen srcDoc={html} sandbox="allow-scripts" />
          : <div className="cinema-stage-loading"><Loading label="正在载入放映室画面…" /></div>}
      </div>
      <div className="cinema-actions">
        {row && movie && <PreviewDownload key={playUrl + movie.preview} label="导出当前预览 HTML"
          url={'/api' + playUrl + '&download=true&preview=' + movie.preview} refresh={() => setRefresh(n => n + 1)} />}
        {mode === 'story' && people.length > 0 && <ShareReview label="全员分视角 ZIP" url={'/api/screening/batch?' + new URLSearchParams({ module: moduleName, through, only })} />}
        {row && <button type="button" className="button secondary" onClick={() => seek(rows[0].id)}><RotateCcw aria-hidden /> 从头播放</button>}
        <button type="button" className="button secondary" onClick={() => setRefresh(n => n + 1)}><RefreshCw aria-hidden /> 重新分析并接续新团次</button>
        {keeper && row && <a className="inline-link" href={sessionLink(row.sid, true, row.ref)}>定位原始日志 ↗</a>}
      </div>
      {keeper && <Notice tone="info">守密人版包含私密剧情。分享前请选择玩家或公共视角，逐份核对预览。</Notice>}
      {view === 'unlocked' && <Notice tone="info">结团解密版包含全部秘密，请仅交给获准查看完整剧情的人。</Notice>}
      {!keeper && view !== 'unlocked' && <Notice tone="info">仅播放已确认知情的片段。{!initial && <> <a className="inline-link" href={'#/modules?name=' + encodeURIComponent(moduleName) + '&view=dossiers'}>前往玩家卷宗校对</a></>}</Notice>}
      {mode === 'recap' && keeper && row && <div className="cinema-card">
        <h3>上集回顾旁白</h3>
        <form className="cinema-form" key={row.sid} onSubmit={e => {
          e.preventDefault()
          const text = String(new FormData(e.currentTarget).get('text'))
          void run(() => save({ ...edits, recaps: { ...edits.recaps, [row.sid]: text } }, '回顾旁白已保存。'))
        }}>
          <label>回顾开场旁白<textarea name="text" rows={3} defaultValue={edits.recaps[row.sid]} /></label>
          <div className="actions"><button className="button primary">保存回顾</button></div>
        </form>
      </div>}
      {edit && <>
        {!highlights && <nav className="cinema-tabs" aria-label="放映室编辑分页">{['分幕与原文', '名场面收藏', '场景素材', '管理'].map(t =>
          <button type="button" key={t} aria-pressed={tab === t} onClick={() => setTab(t)}>{t}</button>)}</nav>}
        {tab === '分幕与原文' && row && <div className="cut">
          <div className="reel" aria-label="分幕目录">{scenes.map((s, i) => <button type="button" key={s.id} aria-pressed={scene.id === s.id} onClick={() => seek(s.id)}>
            <strong>第 {s.round} 团 · {i + 1} 幕　{s.title}</strong><small>{s.intro}</small></button>)}</div>
          <div className="cinema-card">
            <form className="cinema-form" key={current + revision} onSubmit={e => {
              e.preventDefault()
              const data = new FormData(e.currentTarget)
              const field = (key: string) => String(data.get(key) || '')
              const cuts = { ...edits.cuts }
              const limit = data.has('limit') ? data.getAll('person').map(String) : null
              const range = field('limit-range')
              const ids = range === 'scene' ? sceneRows.map(r => r.id) : range === 'line' ? [current] : []
              const { changed, wider } = limitChanges(ids, cuts, limit)
              if (wider.length && !confirm('这次修改可能扩大 ' + wider.length + ' 句原文的可见范围。玩家卷宗、回放、团报和人生档案都会随之更新。确认修改限阅？')) return
              for (const id of changed) cuts[id] = { ...cuts[id], audience: limit }
              cuts[scene.id] = { ...cuts[scene.id], title: field('title') }
              cuts[current] = {
                ...cuts[current], clue: field('clue') === row.clue ? cut.clue : field('clue'), npc: field('npc'),
                adaptation: field('adaptation') === row.adaptation ? cut.adaptation : field('adaptation')
              }
              void run(() => save({ ...edits, cuts }, changed.length ? '已更新 ' + changed.length + ' 句限阅。' : '分幕与校对已保存，逐句限阅保持不变。', changed))
            }}>
              <div className="cinema-line-quote">{describe(row)}</div>
              <div className="strip">
                <button type="button" className="button secondary sm" disabled={row.split} onClick={() => void run(() => change([current], { boundary: 'split' }, '已从当前句拆出新幕。'))}>从此句拆幕</button>
                <button type="button" className="button secondary sm" disabled={first <= 0 || rows[first - 1].sid !== scene.sid} onClick={() => void run(() => change([scene.id], { boundary: 'merge' }, '已并入前一幕。'))}>并入前一幕</button>
                <button type="button" className="button quiet sm" onClick={() => void run(() => change([current], { boundary: 'auto' }, '已恢复自动分幕。'))}>恢复自动分幕</button>
              </div>
              <label>幕标题<input name="title" defaultValue={stage.title || scene.title} /></label>
              <label>本句改编旁白<input name="adaptation" defaultValue={row.adaptation} /></label>
              <label>线索名称（相同名称关联）<input name="clue" defaultValue={row.clue} /></label>
              <label>NPC 资料<input name="npc" defaultValue={cut.npc} /></label>
              <ScenePermissions rows={sceneRows} current={current} people={people} cuts={edits.cuts} seek={seek} />
              <div className="actions"><button className="button primary">保存分幕与校对</button></div>
            </form>
          </div>
        </div>}
        {tab === '名场面收藏' && <section className="collection cinema-card">
          <h3>名场面收藏</h3>
          {rows.some(r => r.highlight) && <>
            <p className="cinema-hint">点击下方检测到的高光时刻可快速填入起止原句：</p>
            <div className="cinema-highlights-list">{rows.filter(r => r.highlight).map(r =>
              <button type="button" className="button secondary sm" key={r.id} onClick={() => { seek(r.id); setClip({ ...emptyClip, start: r.id, end: r.id, title: r.highlight }) }}>
                {r.highlight} · {describe(r)}
              </button>)}</div>
          </>}
          <div className="strip align-end">{(['start', 'end'] as const).map((key, i) => <label key={key}>{i ? '结束' : '开始'}<select value={clip[key]} onChange={e => setClip({ ...clip, [key]: e.target.value })}>
            <option value="">选择原句</option>{rows.map(r => <option key={r.id} value={r.id}>{describe(r)}</option>)}
          </select></label>)}</div>
          <div className="strip align-end">{(['title', 'tags', 'note'] as const).map((key, i) => <label key={key}>{['标题', '标签', '备注'][i]}<input value={clip[key]} onChange={e => setClip({ ...clip, [key]: e.target.value })} /></label>)}
            <button type="button" className="button primary" disabled={Boolean(clipInvalidReason)}
              onClick={() => { updateClips([...edits.clips, clip], '已加入名场面收藏。'); setClip(emptyClip) }}>收藏片段</button></div>
          {clipInvalidReason && (clip.title || clip.start || clip.end) && <p className="cinema-hint" role="status">{clipInvalidReason}</p>}
          {edits.clips.length ? edits.clips.map((c, i) => <div className="cinema-clip-item" key={i}>
            <div className="cinema-clip-meta"><strong>{c.title}</strong>{(c.tags || c.note) && <small>{[c.tags, c.note].filter(Boolean).join(' · ')}</small>}</div>
            <div className="actions">
              <button type="button" className="button secondary sm" onClick={() => { setPlayingClip(c); setMode('clip') }}>播放与导出</button>
              <button type="button" className="button quiet sm" disabled={!i} onClick={() => { const list = edits.clips.slice(); list.splice(i, 1); list.splice(i - 1, 0, c); updateClips(list) }}>上移</button>
              <button type="button" className="button quiet sm danger-text" onClick={() => updateClips(edits.clips.filter((_, n) => n !== i), '已移除收藏片段。')}>删除</button>
            </div>
          </div>) : <Empty compact icon="file" title="还没有收藏的名场面" description="从上方选择开始与结束原句并填写标题，即可将精彩片段收藏以便单独回放与导出。" />}
        </section>}
        {tab === '场景素材' && scene && <div className="cinema-card" key={scene.id + revision}>
          <h3>{scene.title}</h3>
          <form className="strip align-end" onSubmit={e => { e.preventDefault(); const style = String(new FormData(e.currentTarget).get('style')); void run(() => save({ ...edits, style }, '模组画风已保存。')) }}>
            <label>模组画风<input name="style" defaultValue={edits.style} /></label>
            <button className="button primary">保存画风</button>
          </form>
          <div className="actions">
            <ImageButton className="button secondary" onClick={() => void run(() => illustrate([scene]))}><Sparkles aria-hidden /> 生成 / 替换本幕背景</ImageButton>
            <ImageButton className="button secondary" onClick={() => void run(() => illustrate(scenes))}><Sparkles aria-hidden /> 批量生成 {scenes.length} 幕</ImageButton>
            {scene.place && stage.background && <button type="button" className="button secondary" onClick={() => void run(() => change(scenes.filter(s => s.place === scene.place).map(s => s.id), { background: stage.background, share: [] }, '已复用到同地点各幕。'))}>同地点复用</button>}
          </div>
          {fields.map(([key, label]) => <div className="cinema-asset-row" key={key}><label>{label}<input type="file" accept={key === 'background' ? 'image/png,image/jpeg,image/webp' : '.mp3,.ogg,.wav'} onChange={e => {
            const file = e.target.files?.[0]
            if (!file) return
            void run(async () => {
              const form = new FormData()
              form.append('file', file)
              const asset = await send<{ digest: string; mime: string }>(base + '/assets', 'POST', form)
              if (asset.mime.startsWith('image/') !== (key === 'background')) throw Error('素材格式不符')
              await change([scene.id], { [key]: asset.digest, share: [] }, label + '已更新。')
            })
          }} /></label>{stage[key] && <button type="button" className="button quiet sm danger-text" onClick={() => void run(() => change([scene.id], { [key]: '' }, '已移除' + label + '。'))}>移除{label}</button>}</div>)}
          <div className="cinema-permission">
            <strong>本幕起始句素材授权</strong>
            <div className="cinema-permission-people">
              {audience.map(p => <label key={p.id}><input type="checkbox" checked={stage.share?.includes(p.id) || false} onChange={e => {
                const ids = stage.share || []
                void run(() => change([scene.id], { share: e.target.checked ? [...ids, p.id] : ids.filter(id => id !== p.id) }))
              }} />{p.name}</label>)}
            </div>
          </div>
        </div>}
        {tab === '管理' && <div className="cinema-card">
          <h3>放映室素材与权限管理</h3>
          <div className="cinema-manage-grid">
            <span className="muted">全馆放映素材 {(library.size / 1048576).toFixed(2)} MiB</span>
            <div className="actions">
              <button type="button" className="button secondary" onClick={() => void run(async () => { const count = await send<number>(base + '/unused', 'DELETE'); setStatus('已清理 ' + count + ' 份素材'); setRefresh(n => n + 1) })}>清理未使用素材</button>
              <button type="button" className="button secondary" onClick={() => void run(() => save({ ...edits, unlocked: available.every(s => edits.unlocked.includes(s.id)) ? [] : available.map(s => s.id) }, available.every(s => edits.unlocked.includes(s.id)) ? '已撤销结团解密授权。' : '已授权截至本团的全部秘密。'))}>
                {available.every(s => edits.unlocked.includes(s.id)) ? '撤销解密' : '授权截至本团的全部秘密'}</button>
              <button type="button" className="button quiet danger-text" onClick={() => {
                if (confirm('删除本模组回放校对、收藏和播放进度，并撤销素材分享与解密授权？原始日志和逐句限阅会保留。')) void run(async () => {
                  await send(url + '&revision=' + revision + '&guard=' + library.guard, 'DELETE')
                  setRefresh(n => n + 1); setTab('分幕与原文'); setStatus('已重新生成回放，逐句限阅已保留。')
                })
              }}><Trash2 aria-hidden /> 删除回放并重新生成</button>
            </div>
          </div>
        </div>}
      </>}
    </fieldset>
  </section>
}
