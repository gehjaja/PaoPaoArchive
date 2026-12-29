import {ShareReview} from './shareReview'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { BookOpen, Download, Pencil } from 'lucide-react'
import { pathFor, send, sessionLink } from './model'
import { Dialog, Empty, Feedback, JumpLinks, Loading, Notice, useAction, useResource } from './ui'
import './memoir.css'

type Chapter = {
  id: string
  title: string
  date: string
  review_note: string
  investigators: string[]
  sections: { label: string; entries: { text: string; refs: number[] }[] }[]
}
type Memoir = { title: string; intro: string; chapters: Chapter[] }

function EditMemoir({ memoir, endpoint, close, refresh }: {
  memoir: Memoir; endpoint: string; close: () => void; refresh: () => Promise<unknown>
}) {
  const action = useAction()
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const result = await action.run(async () => {
      await send(endpoint, 'PUT', { title: form.get('title'), intro: form.get('intro') })
      await refresh()
      return true
    })
    if (result) close()
  }
  return <Dialog title="编辑回忆录" close={close} dismissible={!action.busy}>
    <form className="memoir-edit" onSubmit={submit}>
      <label>书名<input name="title" maxLength={320} defaultValue={memoir.title} placeholder="输入回忆录书名" /></label>
      <label>序言<textarea name="intro" rows={7} maxLength={12000} defaultValue={memoir.intro} placeholder="记录本模组的背景或结团寄语…" /></label>
      <Feedback action={action} />
      <div className="actions dialog-actions">
        <button type="button" className="button quiet" onClick={close} disabled={action.busy}>取消</button>
        <button className="button primary" disabled={action.busy}>{action.busy ? '保存中…' : '保存回忆录'}</button>
      </div>
    </form>
  </Dialog>
}

export function MemoirPanel({ moduleName }: { moduleName: string }) {
  return <MemoirView key={moduleName} moduleName={moduleName} />
}

function MemoirView({ moduleName }: { moduleName: string }) {
  const moduleQuery = '?module=' + encodeURIComponent(moduleName)
  const endpoint = '/p2/memoir' + moduleQuery
  const { value, error, refresh } = useResource<Memoir>(endpoint)
  const [editing, setEditing] = useState(false)
  if (error) return <Notice>{error} <button type="button" className="inline-link" onClick={() => void refresh().catch(() => {})}>重试</button></Notice>
  if (!value) return <Loading label="正在编排跑团回忆录…" />
  if (!value.chapters.length) return <section className="panel">
    <Empty icon="file" title="还没有回忆录章节" description="将团次卷宗归入这个模组，即可自动编排成章。" />
  </section>

  const exportUrl = '/api/p2/memoir/export' + moduleQuery + '&format='
  return <div className="memoir">
    <header className="panel memoir-cover">
      <div className="memoir-heading">
        <span className="memoir-emblem"><BookOpen aria-hidden /></span>
        <div><h2>{value.title}</h2><p>{value.chapters.length} 个团次章节</p></div>
      </div>
      <div className="actions">
        <button className="button secondary" onClick={() => setEditing(true)}><Pencil /> 编辑书名和序言</button>
        <ShareReview keeper label="Markdown" url={exportUrl+'md'}/>
        <ShareReview keeper label="HTML" url={exportUrl+'html'}/>
      </div>
    </header>
    {value.intro && <section className="panel memoir-preface"><h3>序言</h3><p>{value.intro}</p></section>}
    <div className="memoir-layout">
      <nav className="panel memoir-contents" aria-label="回忆录章节">
        <h3>目录</h3>
        <ol>{value.chapters.map((chapter, index) => <li key={chapter.id}>
          <button onClick={() => {
            const heading = document.getElementById('memoir-chapter-' + pathFor(chapter.id))
            heading?.focus({ preventScroll: true })
            heading?.scrollIntoView({ block: 'start' })
          }}>
            <span>{String(index + 1).padStart(2, '0')}</span><strong>{chapter.title}</strong>
          </button>
        </li>)}</ol>
      </nav>
      <div className="memoir-chapters">
        {value.chapters.map((chapter, index) => <article className="panel memoir-chapter" key={chapter.id}>
          <header>
            <p className="memoir-chapter-label">第 {index + 1} 章 · {chapter.date || '团次日期未知'}</p>
            <h3 id={'memoir-chapter-' + pathFor(chapter.id)} tabIndex={-1}>{chapter.title}</h3>
            {chapter.investigators.length > 0 && <p>调查员　{chapter.investigators.join('、')}</p>}
            <a className="inline-link" href={sessionLink(chapter.id, true)}>打开本团次原文</a>
          </header>
          {chapter.review_note && <Notice tone="info">{chapter.review_note}</Notice>}
          {!chapter.sections.length && <p className="muted">本团次已归档，暂无可写入正文的剧情记录。</p>}
          {chapter.sections.map(section => <section key={section.label} className="memoir-section">
            <h4>{section.label}</h4>
            {section.entries.map((entry, order) => <div className="memoir-entry" key={order}>
              <p>{entry.text}</p>
              <JumpLinks id={chapter.id} refs={entry.refs} />
            </div>)}
          </section>)}
        </article>)}
      </div>
    </div>
    {editing && <EditMemoir memoir={value} endpoint={endpoint} close={() => setEditing(false)} refresh={refresh} />}
  </div>
}
