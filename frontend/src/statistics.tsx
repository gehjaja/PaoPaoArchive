import { useState } from 'react'
import { formatChange, pathFor, sessionLink } from './model'
import type { Id } from './model'
import { Empty, JumpLinks, Loading, Notice, SectionTitle, useResource } from './ui'
import './statistics.css'

type CheckCounts = {
  total: number; success: number; failure: number; critical: number; fumble: number
  success_rate: number | null; failure_rate: number | null
}
type Skill = CheckCounts & { name: string; refs: number[] }
type Speech = { name: string; total: number; story: number; ooc: number; dice: number; system?: number }
type Vital = { value: number | null; delta: number | null; max: number | null }
type VitalPoint = Vital & { ref: number; time: string; derived: boolean }
type DetailedCheck = { ref: number; skill: string; result: string; roll: number | null; target: number | null }
type Character = Speech & {
  player: string; checks: CheckCounts; skills: Skill[]; receipts: DetailedCheck[]
  trends: { san: VitalPoint[]; hp: VitalPoint[] }
}
type SessionReport = {
  checks: CheckCounts; skills: Skill[]; speakers: (Speech & { role: string })[]
  characters: Character[]; unassigned_changes: number; unassigned_checks: number; unlinked_characters: string[]; keeper_checks: number
}
type SessionObservation = Vital & { refs: number[] }
type InvestigatorReport = { sessions: {
  session_id: Id; title: string; date: string; san: SessionObservation; hp: SessionObservation
}[] }

const roles: Record<string, string> = { keeper: '守密人', player: '玩家', dice: '骰娘', unknown: '未知身份' }
const rate = (value: number | null) => value === null ? '—' : `${value}%`
const characterKey = (character: Character) => JSON.stringify([character.name, character.player])

function CheckSummary({ checks }: { checks: CheckCounts }) {
  return <div className="stats-check-summary">
    <dl className="stats-metrics">
      <div><dt>检定次数</dt><dd>{checks.total}</dd></div>
      <div><dt>成功</dt><dd>{checks.success}<small>{rate(checks.success_rate)}</small></dd></div>
      <div><dt>失败</dt><dd>{checks.failure}<small>{rate(checks.failure_rate)}</small></dd></div>
      <div><dt>大成功 / 大失败</dt><dd>{checks.critical} / {checks.fumble}</dd></div>
    </dl>
    {checks.total > 0 && <>
      <div className="stats-ratio" aria-hidden="true">
        <span style={{ width: `${checks.success_rate}%` }} />
      </div>
      <div className="stats-ratio-legend" aria-hidden="true">
        <span><i className="ok" /> 成功 {rate(checks.success_rate)}</span>
        <span><i className="fail" /> 失败 {rate(checks.failure_rate)}</span>
      </div>
    </>}
  </div>
}

function SkillsTable({ skills, sessionId }: { skills: Skill[]; sessionId: Id }) {
  if (!skills.length) return <Empty compact icon="file" title="暂无技能检定" description="日志中未识别到可统计的技能检定回执。" />

  const most = skills[0].total
  return <div className="stats-table-scroll"><table className="stats-table">
    <thead><tr><th scope="col">技能</th><th scope="col">次数</th><th scope="col">成功</th><th scope="col">失败</th><th scope="col">回执</th></tr></thead>
    <tbody>{skills.map(skill => <tr key={skill.name}>
      <th scope="row">{skill.name}<span className="stats-skill-bar" aria-hidden="true" style={{ width: `${skill.total / most * 100}%` }} /></th>
      <td>{skill.total}</td><td>{skill.success}</td><td>{skill.failure}</td>
      <td><JumpLinks id={sessionId} refs={skill.refs.slice(0, 1)} /></td>
    </tr>)}</tbody>
  </table></div>
}

function VitalPlot({ points, label }: { points: (number | null)[]; label: string }) {
  const values = points.filter(value => value !== null)
  if (!values.length) return null

  const low = values.reduce((lowest, value) => Math.min(lowest, value))
  const high = values.reduce((highest, value) => Math.max(highest, value))
  const top = high === low ? high + 1 : high
  const bottom = high === low ? high - 1 : low
  const x = (index: number) => points.length === 1 ? 265 : 42 + 445 * index / (points.length - 1)
  const y = (value: number) => 14 + 77 * (top - value) / (top - bottom)
  return <svg className="stats-vital-plot" viewBox="0 0 505 106" role="img" aria-label={`${label} 数值图，未知数值留空`}>
    {[top, bottom].map(value => <g className="stats-chart-grid" key={value}>
      <line x1="42" x2="487" y1={y(value)} y2={y(value)} />
      <text x="35" y={y(value) + 4} textAnchor="end">{value}</text>
    </g>)}
    {points.map((value, index) => {
      if (value === null) return null
      const previous = index > 0 ? points[index - 1] : null
      return <g className="stats-chart-point" key={index}>
        {previous !== null && <line x1={x(index - 1)} x2={x(index)} y1={y(previous)} y2={y(value)} />}
        <circle cx={x(index)} cy={y(value)} r="3.5"><title>{`记录 ${index + 1} · ${value}`}</title></circle>
      </g>
    })}
  </svg>
}

function VitalSection({ label, points, sessionId }: { label: string; points: VitalPoint[]; sessionId: Id }) {
  return <section className="stats-vital-section">
    <h3>{label}</h3>
    {!points.length ? <p className="muted">没有可归属的{label}记录。</p> : <>
      <VitalPlot label={label} points={points.map(point => point.value)} />
      <div className="stats-table-scroll"><table className="stats-table">
        <thead><tr><th scope="col">原文</th><th scope="col">时间</th><th scope="col">数值</th></tr></thead>
        <tbody>{points.map((point, index) => <tr key={`${point.ref}-${index}`}>
          <td><JumpLinks id={sessionId} refs={[point.ref]} /></td><td>{point.time || '—'}</td>
          <td>{formatChange(point)}{point.value === null && point.delta !== null && ' · 当前值未知'}{point.derived && ' · 计算值'}{point.value !== null && point.max !== null && point.value > point.max && ' · 当前值超过上限，请核对原文'}</td>
        </tr>)}</tbody>
      </table></div>
    </>}
  </section>
}

function CharacterReport({ characters, sessionId }: { characters: Character[]; sessionId: Id }) {
  const [selection, setSelection] = useState('')
  const person = characters.find(character => characterKey(character) === selection) ?? characters[0]
  return <section className="panel stats-section stats-character">
    <SectionTitle title="角色统计">
      {!!characters.length && <label className="stats-select">角色<select value={characterKey(person)} onChange={event => setSelection(event.target.value)}>
        {characters.map(character => <option key={characterKey(character)} value={characterKey(character)}>
          {character.name}{character.player && ` · ${character.player}`}
        </option>)}
      </select></label>}
    </SectionTitle>
    {person ? <>
      <CheckSummary checks={person.checks} />
      <p className="stats-caption">关联发言 {person.total} 条 · 剧情 {person.story} · 场外 {person.ooc} · 骰务 {person.dice}</p>
      {!!person.skills.length && <div className="stats-character-skills">
        <h3>技能使用</h3><SkillsTable skills={person.skills} sessionId={sessionId} />
      </div>}
      {!!person.receipts.length && <details className="stats-receipts"><summary>全部检定原文（{person.receipts.length}）</summary>
        <div className="stats-table-scroll"><table className="stats-table">
          <thead><tr><th scope="col">技能</th><th scope="col">骰值 / 目标</th><th scope="col">结果</th><th scope="col">原文</th></tr></thead>
          <tbody>{person.receipts.map((receipt, index) => <tr key={`${receipt.ref}-${index}`}>
            <th scope="row">{receipt.skill || '未知'}</th><td>{receipt.roll ?? '—'} / {receipt.target ?? '—'}</td>
            <td>{receipt.result}</td><td><JumpLinks id={sessionId} refs={[receipt.ref]} /></td>
          </tr>)}</tbody>
        </table></div>
      </details>}
      <div className="stats-vitals-grid">
        <VitalSection label="理智 SAN" points={person.trends.san} sessionId={sessionId} />
        <VitalSection label="生命 HP" points={person.trends.hp} sessionId={sessionId} />
      </div>
    </> : <Empty compact icon="person" title="暂无可归属的角色数据" description="当日志包含角色检定、发言或状态变化时，将在此展示单人统计。" />}
  </section>
}

export function SessionStatistics({ sessionId }: { sessionId: Id }) {
  const { value, error, refresh } = useResource<SessionReport>(`/sessions/${pathFor(sessionId)}/statistics`)
  if (error) return <Notice>{error} <button type="button" className="inline-link" onClick={() => void refresh().catch(() => {})}>重试</button></Notice>
  if (!value) return <Loading label="正在计算跑团统计…" />
  const notes = [
    value.keeper_checks > 0 && `守密人账号的 ${value.keeper_checks} 条检定已计入团次总数，可从技能表打开回执。`,
    value.unlinked_characters.length > 0 && `尚未关联调查员档案的角色（已有检定或状态记录）　${value.unlinked_characters.join('、')}`,
    value.unassigned_checks > 0 && `${value.unassigned_checks} 条检定回执缺少可靠的角色归属，已计入团次检定总数。`,
    value.unassigned_changes > 0 && `另有 ${value.unassigned_changes} 条 SAN／HP 变化缺少可靠的角色归属。`,
  ].filter(Boolean) as string[]
  return <div className="stats-page">
    <section className="panel stats-section">
      <SectionTitle title="检定概览" />
      <CheckSummary checks={value.checks} />
      <p className="stats-caption">成功率与失败率按可识别结果的检定回执计算。大成功计入成功，大失败计入失败。</p>
    </section>
    <div className="stats-tables-grid">
      <section className="panel stats-section">
        <SectionTitle title="技能使用" />
        <SkillsTable skills={value.skills} sessionId={sessionId} />
      </section>
      <section className="panel stats-section">
        <SectionTitle title="发言统计" />
        {value.speakers.length ? <div className="stats-table-scroll"><table className="stats-table">
          <thead><tr><th scope="col">发言人</th><th scope="col">总计</th><th scope="col">剧情</th><th scope="col">场外</th><th scope="col">骰务</th><th scope="col">系统</th></tr></thead>
          {['keeper','player','unknown','dice'].map(role=>{
            const group=value.speakers.filter(person=>person.role===role)
            return group.length>0 && <tbody key={role}>
            <tr><th className="role-heading" scope="rowgroup" colSpan={6}>{role==='keeper'?'主持人 · 守密人':roles[role]}</th></tr>
            {group.map(person => <tr key={`${person.name}-${person.role}`}>
            <th scope="row">{person.name}<small>{roles[person.role] ?? person.role}</small></th><td>{person.total}</td>
            <td>{person.story}</td><td>{person.ooc}</td><td>{person.dice}</td><td>{person.system ?? 0}</td>
          </tr>)}</tbody>})}
        </table></div> : <Empty compact icon="person" title="没有可识别的发言人" description="导入带发言人信息的跑团 TXT 后即可统计各角色发言。" />}
      </section>
    </div>
    <CharacterReport characters={value.characters} sessionId={sessionId} />
    {notes.length > 0 && <div className="stats-notes">{notes.map((text, index) => <p className="stats-caption" key={index}>{text}</p>)}</div>}
  </div>
}

export function InvestigatorStatistics({ investigatorId }: { investigatorId: Id }) {
  const { value, error, refresh } = useResource<InvestigatorReport>(`/investigators/${pathFor(investigatorId)}/statistics`)
  if (error) return <Notice>{error} <button type="button" className="inline-link" onClick={() => void refresh().catch(() => {})}>重试</button></Notice>
  if (!value) return <Loading compact label="正在读取跨团状态趋势…" />
  if (!value.sessions.some(observation => observation.san.refs.length || observation.hp.refs.length)) return null
  return <section className="panel stats-section stats-investigator" aria-label="跨团次状态趋势">
    <SectionTitle title="跨团次状态趋势" />
    <p className="stats-caption">按团次显示最后一次可确认的绝对值与本次记录的增减。缺值处留空。</p>
    <div className="stats-vitals-grid">
      <div className="stats-vital-section"><h3>理智 SAN</h3><VitalPlot label="理智 SAN" points={value.sessions.map(observation => observation.san.value)} /></div>
      <div className="stats-vital-section"><h3>生命 HP</h3><VitalPlot label="生命 HP" points={value.sessions.map(observation => observation.hp.value)} /></div>
    </div>
    <div className="stats-table-scroll"><table className="stats-table">
      <thead><tr><th scope="col">团次</th><th scope="col">日期</th><th scope="col">SAN</th><th scope="col">HP</th></tr></thead>
      <tbody>{value.sessions.map(session => <tr key={session.session_id}>
        <th scope="row"><a className="inline-link" href={sessionLink(session.session_id)}>{session.title}</a></th>
        <td>{session.date || '—'}</td>
        {[session.san, session.hp].map((vital, index) => <td key={index}>{formatChange(vital)}<JumpLinks id={session.session_id} refs={vital.refs} /></td>)}
      </tr>)}</tbody>
    </table></div>
  </section>
}
