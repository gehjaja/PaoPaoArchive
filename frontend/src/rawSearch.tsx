import { useEffect, useState } from 'react'
import { Search } from 'lucide-react'
import { errorText, request, sessionLink, unknown } from './model'
import { Loading, Notice } from './ui'

export type RawSearch = { q: string; page: number }
type RawHit = {
  session_id: string; title: string; module?: string | null; date?: string | null
  ref: number; line: number; speaker: string; character?: string | null; time?: string | null
  excerpt: { before: string; match: string; after: string }
}
type SearchResult = { hits: RawHit[]; has_more: boolean }

export function RawSearchPanel({ search, onSearch }: {
  search: RawSearch | null; onSearch: (next: RawSearch | null) => void
}) {
  const [draft, setDraft] = useState(search?.q ?? '')
  const [response, setResponse] = useState<{ search: RawSearch; result: SearchResult } | { search: RawSearch; error: string }>()
  const current = response?.search === search ? response : undefined
  const result = current && 'result' in current ? current.result : undefined
  const error = current && 'error' in current ? current.error : ''

  useEffect(() => {
    if (!search) return
    const controller = new AbortController()
    void request<SearchResult>('/library/raw-search', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(search),
      signal: controller.signal,
    }).then(result => {
      if (!controller.signal.aborted) setResponse({ search, result })
    }).catch(failure => {
      if (!controller.signal.aborted) setResponse({ search, error: errorText(failure) })
    })
    return () => controller.abort()
  }, [search])

  return <section className="panel home-raw-search" aria-labelledby="raw-search-title">
    <h2 id="raw-search-title">跨团原文检索</h2>
    <form className="filter-bar inside" onSubmit={event => {
      event.preventDefault()
      const q = draft.trim()
      if (q) onSearch({ q, page: 1 })
    }}>
      <label className="search-input"><Search aria-hidden /><input type="search" value={draft}
        maxLength={200} aria-label="搜索原文、发言人或角色" placeholder="搜索原文、发言人或角色"
        onKeyDown={event => { if (event.key === 'Escape') { setDraft(''); if (search) onSearch(null) } }}
        onChange={event => setDraft(event.currentTarget.value)} /></label>
      <button className="button primary" disabled={!draft.trim()}>搜索</button>
      {search && <button type="button" className="button quiet" onClick={() => {
        setDraft('')
        onSearch(null)
      }}>清除</button>}
    </form>
    {search && <>
      {!current && <Loading compact label="正在检索跨团原文…" />}
      {error && <Notice>{error} <button type="button" className="inline-link" onClick={() => onSearch({ ...search })}>重试</button></Notice>}
      {result && <>
        <p className="muted" role="status">{result.hits.length
          ? <>「{search.q}」 · 第 {search.page} 页 · 本页 {result.hits.length} 条</>
          : <>没有找到「{search.q}」的原文。</>}</p>
        {result.hits.map(hit => <article className="message raw-search-hit" key={`${hit.session_id}/${hit.ref}`}>
          <div>
            <header>
              <a className="inline-link" href={sessionLink(hit.session_id, true, hit.ref)}>{hit.title} · 原文 #{hit.ref}</a>
              <small>{[hit.module && hit.module !== unknown ? hit.module : '', hit.date, `原文件第 ${hit.line} 行`]
                .filter(Boolean).join(' · ')}</small>
            </header>
            <header>
              <strong>{hit.speaker || '未识别发言人'}</strong>
              {hit.character && hit.character !== hit.speaker && <small>{hit.character}</small>}
              {hit.time && <time>{hit.time}</time>}
            </header>
            <p>{hit.excerpt.before}{hit.excerpt.match && <mark>{hit.excerpt.match}</mark>}{hit.excerpt.after}</p>
          </div>
        </article>)}
      </>}
      {(search.page > 1 || result?.has_more) && <div className="pager">
        <button className="button secondary" disabled={search.page <= 1} onClick={() => onSearch({ ...search, page: search.page - 1 })}>上一页</button>
        <button className="button secondary" disabled={!result?.has_more} onClick={() => onSearch({ ...search, page: search.page + 1 })}>下一页</button>
      </div>}
    </>}
  </section>
}
