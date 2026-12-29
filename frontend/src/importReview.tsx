import type { Session } from './model'
import { sessionTitle } from './model'
import { Dialog, Feedback, useAction } from './ui'
import './importReview.css'

type Excerpt = { speaker: string; text: string; line: number; time: string }
type Candidate = {
  id: string; title: string; module: string; round: number | null; can_continue: boolean
  common_messages: number; new_messages?: number; matching: Excerpt | null; first_new?: Excerpt
  difference?: { number: number; unit?: 'line'; old: Excerpt | null; new: Excerpt | null }
}
export type ImportReview = {
  token: string
  target?: { model: string; channel: string; source: string; portraits: boolean; token: string } | null
  files: { filename: string; kind: 'new' | 'duplicate' | 'continue' | 'review'; total_messages?: number; warning?: string;
    duplicate_id?: string | null; candidates: Candidate[]; proposed_source: string | null }[]
}
export type ImportDraft = {
  review: ImportReview; sources: (string | null)[]; choices: (string | null | undefined)[]
}

function sourceLabel(candidate: Candidate) {
  return candidate.round === null ? `《${candidate.title}》` : `《${candidate.module}》第 ${candidate.round} 团`
}

function ExcerptText({ excerpt }: { excerpt?: Excerpt | null }) {
  return <p className="import-review-excerpt">{excerpt ? <>
    <small className="muted">原文件第 {excerpt.line} 行{excerpt.time && ' · ' + excerpt.time}{excerpt.speaker && ' · ' + excerpt.speaker}</small>
    {excerpt.text}
  </> : '此处没有发言。'}</p>
}

export function ImportReviewDialog({ draft, sessions, action, choose, changeSource, refresh, close, confirm, confirmLabel }: {
  draft: ImportDraft; sessions: Session[]; action: ReturnType<typeof useAction>
  confirmLabel?:string
  choose: (index: number, source: string | null) => void
  changeSource: (index: number, source: string | null) => void
  refresh: () => void; close: () => void; confirm: () => void
}) {
  return <Dialog title="核对导入范围" close={close} dismissible={!action.busy}>
    <p className="muted">同名或开头相似的日志可能属于不同团次。只想补上新内容时选「接续」，不同团次选「整份新建」。{confirmLabel?'确认后只在本机保存。':'这一步不会发送日志。'}</p>
    <div className="import-review-files">
      {draft.review.files.map((file, index) => <section className="import-review-file" key={index} aria-labelledby={`import-log-${index}`}>
        <h3 id={`import-log-${index}`}>{file.filename}</h3>
        {file.warning && <p className="muted">{file.warning}</p>}
        {file.kind === 'duplicate' ? <p>内容重复。确认后沿用同一份档案。</p> : <>
          <fieldset disabled={action.busy}>
            <legend>导入方式</legend>
            {file.candidates.map(candidate => <div className="import-review-candidate" key={candidate.id}>
              {candidate.can_continue ? <label className="import-review-option">
                <input type="radio" name={`import-mode-${index}`} checked={draft.choices[index] === candidate.id}
                  onChange={() => choose(index, candidate.id)} />
                接续{sourceLabel(candidate)}，已有 {candidate.common_messages} 条，新增 {candidate.new_messages} 条
              </label> : <p><strong>{sourceLabel(candidate)}</strong> · {candidate.difference
                ? `第 ${candidate.difference.number} ${candidate.difference.unit === 'line' ? '行原文' : '条发言'}不同`
                : '无法确认续导边界'}</p>}
              {candidate.matching && <details open={file.kind === 'review'}>
                <summary>第 {candidate.common_messages} 条匹配发言</summary>
                <ExcerptText excerpt={candidate.matching} />
              </details>}
              {candidate.first_new && draft.choices[index] === candidate.id && <div>
                <span className="muted">第一条新增发言</span>
                <ExcerptText excerpt={candidate.first_new} />
              </div>}
              {candidate.difference && <div className="import-review-difference">
                <div><strong>旧日志</strong><ExcerptText excerpt={candidate.difference.old} /></div>
                <div><strong>新文件</strong><ExcerptText excerpt={candidate.difference.new} /></div>
              </div>}
            </div>)}
            <label className="import-review-option">
              <input type="radio" name={`import-mode-${index}`} checked={draft.choices[index] === null}
                onChange={() => choose(index, null)} />
              整份新建 · {file.total_messages} 条
            </label>
          </fieldset>
          {sessions.some(session => session.messages_count > 0) && <details className="import-review-source">
            <summary>指定核对来源</summary>
            <select aria-label={'核对来源 · ' + file.filename} disabled={action.busy} value={draft.sources[index] || ''}
              onChange={event => changeSource(index, event.currentTarget.value || null)}>
              <option value="">自动寻找来源</option>
              {sessions.filter(session => session.messages_count > 0).map(session => <option value={session.id} key={session.id}>
                {sessionTitle(session)} · {session.module} · {session.date || session.created?.slice(0, 10)} · {session.messages_count} 条
              </option>)}
            </select>
          </details>}
        </>}
      </section>)}
    </div>
    <Feedback action={action} />
    <div className="actions dialog-actions">
      {action.error && <button type="button" className="button secondary" onClick={refresh} disabled={action.busy}>重新核对</button>}
      <button type="button" className="button quiet" onClick={close} disabled={action.busy}>取消</button>
      <button type="button" className="button primary" onClick={confirm}
        disabled={action.busy || draft.choices.some(choice => choice === undefined)}>{action.busy ? '正在处理…' : confirmLabel || '确认范围'}</button>
    </div>
  </Dialog>
}
