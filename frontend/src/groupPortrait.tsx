import { ImageButton } from './imageButton'
import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Download, Images, Sparkles } from 'lucide-react'
import { investigatorLink, send } from './model'
import { Empty, Feedback, Loading, Notice, SectionTitle, useAction, useResource } from './ui'
import './groupPortrait.css'

type Member = { id: string; name: string; appearance: string }
type Portrait = { version: string; style: string; members: Member[] }
type ModulePortrait = { roster: Member[]; current: Portrait | null; default_style: string; busy: boolean }

const maximumMembers = 12

export function GroupPortraitPanel({ moduleName }: { moduleName: string }) {
  return <ModulePortraitForm key={moduleName} moduleName={moduleName} />
}

function ModulePortraitForm({ moduleName }: { moduleName: string }) {
  const query = '?module=' + encodeURIComponent(moduleName)
  const endpoint = '/p2/portrait' + query
  const imagePath = '/api/p2/portrait/image' + query
  const { value, error, refresh } = useResource<ModulePortrait>(endpoint)
  const action = useAction()
  const [selection, setSelection] = useState<string[] | null>(null)
  const [style, setStyle] = useState<string | null>(null)
  const [consent, setConsent] = useState(false)

  useEffect(() => {
    if (!value?.busy) return
    const interval = window.setInterval(() => { void refresh().catch(() => {}) }, 2500)
    return () => window.clearInterval(interval)
  }, [value?.busy, refresh])

  if (!value) return error ? <Notice>{error} <button type="button" className="inline-link" onClick={() => void refresh().catch(() => {})}>重试</button></Notice> : <Loading label="正在读取团体画像…" />

  const previous = value.current
  const available = new Set(value.roster.map(member => member.id))
  const saved = previous?.members.map(member => member.id).filter(identity => available.has(identity)) ?? []
  const selected = selection?.filter(identity => available.has(identity))
    ?? (saved.length >= 2 ? saved : value.roster.slice(0, maximumMembers).map(member => member.id))
  const drawingStyle = style ?? previous?.style ?? value.default_style
  const busy = action.busy || value.busy

  function toggle(id: string, checked: boolean) {
    setSelection(checked ? [...selected, id] : selected.filter(identity => identity !== id))
    setConsent(false)
  }

  function generate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (selected.length < 2 || selected.length > maximumMembers || !consent || busy) return
    void action.run(async () => {
      await send(endpoint, 'POST', { investigator_ids: selected, style: drawingStyle, consent })
      setConsent(false)
      await refresh()
    }, '团体画像已保存。')
  }

  return <div className="group-portrait-grid">
    <section className="panel group-portrait-result">
      <SectionTitle title="团体画像" />
      {previous ? <figure className="group-portrait-figure">
        <img src={imagePath + '&v=' + encodeURIComponent(previous.version)} alt={`${moduleName}的团体画像`} />
        <figcaption>
          <p>{previous.members.map(member => member.name).join('、')}</p>
          <p className="muted">{previous.style}</p>
        </figcaption>
        <a className="button secondary" href={imagePath + '&download=true'} download><Download /> 下载画像</a>
      </figure> : <div className="group-portrait-empty">
        <Images aria-hidden="true" />
        <p>还没有团体画像</p>
      </div>}
    </section>
    <section className="panel group-portrait-editor">
      <SectionTitle title="生成设定" />
      {error && <Notice>{error}</Notice>}
      {value.roster.length < 2 ? <Empty compact icon="person" title="成员数量不足" description="至少需要两位出场调查员。为本模组归档含多名调查员的团次后，即可在此选取成员生成合影。" action={<a className="button secondary sm" href="#/sessions">查看团次卷宗</a>} />
        : <form onSubmit={generate}>
          <fieldset disabled={busy}>
            <legend>
              <span>出场调查员</span>
              <span className="muted">已选 {selected.length} 位，最多 {maximumMembers} 位</span>
              <span className="group-portrait-legend-actions">
                <button type="button" className="inline-link" onClick={() => { setSelection(value.roster.slice(0, maximumMembers).map(m => m.id)); setConsent(false) }}>全选</button>
                <button type="button" className="inline-link" onClick={() => { setSelection([]); setConsent(false) }}>清空</button>
              </span>
            </legend>
            <ul className="group-portrait-roster">
              {value.roster.map(member => <li key={member.id}>
                <label>
                  <input type="checkbox" checked={selected.includes(member.id)}
                    disabled={selected.length >= maximumMembers && !selected.includes(member.id)}
                    onChange={event => toggle(member.id, event.currentTarget.checked)} />
                  <span>{member.name}<small>{member.appearance || '外貌待创作补充'}</small></span>
                </label>
                <a className="inline-link" href={investigatorLink(member.id)}>人物档案<span className="sr-only"> · {member.name}</span></a>
              </li>)}
            </ul>
            <label className="group-portrait-style">画风
              <textarea rows={3} maxLength={1200} value={drawingStyle} onChange={event => {
                setStyle(event.currentTarget.value)
                setConsent(false)
              }} />
            </label>
            <p className="muted group-portrait-privacy">本次发送范围仅包括所选角色的姓名、外貌与画风。缺少的外貌细节由绘图模型创作补充。</p>
            <label className="consent-checkbox">
              <input type="checkbox" checked={consent} onChange={event => setConsent(event.currentTarget.checked)} />
              <span>同意将这些绘图资料发送给图像服务</span>
            </label>
          </fieldset>
          <div className="actions">
            <ImageButton className="button primary" type="submit" disabled={busy || selected.length < 2 || !consent}>
              <Sparkles />{busy ? '正在生成…' : previous ? '重新生成团体画像' : '生成团体画像'}
            </ImageButton>
            <a className="inline-link" href="#/settings">图像服务设置</a>
          </div>
          {!busy && selected.length < 2 && <p className="group-portrait-hint" role="status">请至少勾选 2 位出场调查员。</p>}
          <Feedback action={action} />
        </form>}
    </section>
  </div>
}
