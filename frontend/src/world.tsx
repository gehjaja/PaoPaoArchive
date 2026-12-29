import { useState } from 'react'
import { Building2, MapPin, Network, ScrollText, Users } from 'lucide-react'
import { send, sessionLink } from './model'
import { Empty, Feedback, Loading, Notice, SectionTitle, useAction, useResource } from './ui'
import './world.css'

type Source = { session_id: string; title: string; date: string; ref: number; line: number; quote: string }
type Kind = 'npc' | 'investigator' | 'place' | 'organization' | 'lore'
type Entity = { id: string; kind: Kind; name: string; observations: Source[] }
type Edge = { from: string; to: string; observations: { label: string; source: Source }[] }
type Report = { entities: Entity[]; relationships: Edge[]; sessions: { id: string; title: string; date: string }[]; analyzed: string[] }

const kindLabels: Record<Kind, string> = { npc: 'NPC', investigator: '调查员', place: '地点', organization: '组织', lore: '世界设定与传闻' }
const kindIcons = { npc: Users, place: MapPin, organization: Building2, lore: ScrollText } as const
const peopleKinds: Kind[] = ['investigator', 'npc']

function References({ sources }: { sources: Source[] }) {
  return <ol className="world-sources">
    {sources.map((source, index) => <li key={source.session_id + ':' + source.ref + ':' + index}>
      <blockquote>{source.quote}</blockquote>
      <a href={sessionLink(source.session_id, true, source.ref)}>{source.title} · 原文第 {source.line} 行</a>
      {source.date && <small> · {source.date}</small>}
    </li>)}
  </ol>
}

function RelationGraph({ people, edges, selected, select }: {
  people: Entity[]; edges: Edge[]; selected: string; select: (id: string) => void
}) {
  const neighbors = new Set<string>()
  for (const edge of edges) {
    if (edge.from === selected) neighbors.add(edge.to)
    if (edge.to === selected) neighbors.add(edge.from)
  }
  const selectedPerson = people.find(item => item.id === selected)
  const others = people.filter(item => item.id !== selected).sort((left, right) => Number(neighbors.has(right.id)) - Number(neighbors.has(left.id)))
  const nodes = selectedPerson ? [selectedPerson, ...others.slice(0, 7)] : others.slice(0, 8)
  const positions = new Map(nodes.map((item, index) => {
    if (nodes.length === 1) return [item.id, { x: 50, y: 50 }]
    const angle = index * Math.PI * 2 / nodes.length - Math.PI / 2
    return [item.id, { x: 50 + 34 * Math.cos(angle), y: 50 + 35 * Math.sin(angle) }]
  }))
  return <div className="world-graph" aria-label="人物关系图谱">
    <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
      {edges.map(edge => {
        const start = positions.get(edge.from), end = positions.get(edge.to)
        if (!start || !end) return null
        return <line key={edge.from + ':' + edge.to} className={edge.from === selected || edge.to === selected ? 'world-active-line' : ''}
          x1={start.x} y1={start.y} x2={end.x} y2={end.y} vectorEffect="non-scaling-stroke" />
      })}
    </svg>
    {nodes.map(item => {
      const position = positions.get(item.id)!
      return <button key={item.id} type="button" aria-pressed={item.id === selected} onClick={() => select(item.id)}
        className={'world-node world-node--' + item.kind} style={{ left: position.x + '%', top: position.y + '%' }}>
        <span>{item.name}</span><small>{kindLabels[item.kind]}</small>
      </button>
    })}
  </div>
}

function Relationships({ report }: { report: Report }) {
  const people = report.entities.filter(item => peopleKinds.includes(item.kind))
  const [active, select] = useState('')
  const selected = people.find(item => item.id === active) ?? people[0]
  const edges = selected ? report.relationships.filter(edge => edge.from === selected.id || edge.to === selected.id) : []
  const names = new Map(people.map(item => [item.id, item.name]))
  return <section className="panel world-panel">
    <SectionTitle title="人物关系图谱" />
    {selected ? <>
      <div className="world-graph-head">
        <label className="world-label">选择人物
          <select value={selected.id} onChange={event => select(event.target.value)}>
            {people.map(item => <option key={item.id} value={item.id}>{item.name} · {kindLabels[item.kind]}</option>)}
          </select>
        </label>
        <div className="world-legend" aria-hidden="true">
          <span><i /> 调查员</span>
          <span><i className="npc" /> NPC</span>
        </div>
      </div>
      <RelationGraph people={people} edges={report.relationships} selected={selected.id} select={select} />
      <p className="muted world-graph-note">点击人物查看有原文依据的关系记录。图上最多显示 8 位人物，可用上方列表切换。</p>
      {selected.observations.length > 0 && <details><summary>{selected.name}的出场依据（{selected.observations.length}）</summary><References sources={selected.observations} /></details>}
      {edges.length > 0 ? <ul className="world-records" aria-label={selected.name + '的关系记录'}>
        {edges.map(edge => <li key={edge.from + ':' + edge.to}>
          <h3>{names.get(edge.from)} <span aria-label="对">→</span> {names.get(edge.to)}</h3>
          <ol className="world-events">
            {edge.observations.map((event, index) => <li key={event.source.session_id + ':' + event.source.ref + ':' + index}>
              <strong>{event.label}</strong>
              <References sources={[event.source]} />
            </li>)}
          </ol>
        </li>)}
      </ul> : <p className="muted world-graph-note">这个人物暂无有明确原文依据的关系记录。</p>}
    </> : <Empty compact icon="person" title="暂无可识别人物" description="在上方选择一场团次，提取原文中的 NPC 与人物关系后将在此展示图谱。" />}
  </section>
}

function WorldEntries({ entities }: { entities: Entity[] }) {
  return <section className="panel world-panel">
    <SectionTitle title="世界观档案" />
    <div className="world-groups">
      {(['npc', 'place', 'organization', 'lore'] as const).map(kind => {
        const group = entities.filter(item => item.kind === kind)
        const Icon = kindIcons[kind]
        return <section key={kind} aria-label={kindLabels[kind]} className="world-group">
          <div className="world-group-head">
            <h3><Icon aria-hidden /> {kindLabels[kind]}</h3>
            <span className="world-count">{group.length}</span>
          </div>
          {group.length ? <ul className="world-records">
            {group.map(item => <li key={item.id}>
              <details><summary>{item.name} <small className="muted">· {item.observations.length} 处依据</small></summary><References sources={item.observations} /></details>
            </li>)}
          </ul> : <p className="muted">暂无可引用的记录。</p>}
        </section>
      })}
    </div>
  </section>
}

export function WorldPanel({ moduleName }: { moduleName: string }) {
  return <ModuleWorld key={moduleName} moduleName={moduleName} />
}

function ModuleWorld({ moduleName }: { moduleName: string }) {
  const query = '?module=' + encodeURIComponent(moduleName)
  const { value, error, refresh } = useResource<Report>('/p2/world' + query)
  const [session, choose] = useState('')
  const [consent, setConsent] = useState(false)
  const action = useAction()
  if (!value) return error ? <Notice>{error} <button type="button" className="inline-link" onClick={() => void refresh().catch(() => {})}>重试</button></Notice> : <Loading label="正在读取世界观档案…" />
  const current = value.sessions.some(item => item.id === session) ? session : (value.sessions.at(-1)?.id ?? '')
  return <div className="world-layout">
    <section className="panel world-panel">
      <SectionTitle title="提取世界观线索" />
      <p className="muted">页面会先读取日志中明确标注的线索。模型可补充已有原文依据的实体和关系。</p>
      <form className="world-form" onSubmit={event => {
        event.preventDefault()
        if (!consent || !current) return
        void action.run(async () => {
          await send('/p2/world/analyze' + query, 'POST', { session_id: current, consent })
          await refresh()
          setConsent(false)
        }, '已保存本团次的世界观和人物关系记录。')
      }}>
        <label className="world-label">分析团次
          <select value={current} onChange={event => { choose(event.target.value); setConsent(false) }} disabled={action.busy}>
            {value.sessions.map(item => <option key={item.id} value={item.id}>
              {item.title}{value.analyzed.includes(item.id) && ' · 已提取'}
            </option>)}
          </select>
        </label>
        <label className="world-consent"><input type="checkbox" checked={consent} onChange={event => setConsent(event.target.checked)} disabled={action.busy} />
          同意将所选团次的剧情原文发送到已配置的文本服务
        </label>
        <button className="button primary" type="submit" disabled={!consent || !current || action.busy}>
          <Network size={16} /> {action.busy ? '正在提取…' : '提取本团次'}
        </button>
      </form>
      <Feedback action={action} />
    </section>
    <Relationships report={value} />
    <WorldEntries entities={value.entities} />
  </div>
}

