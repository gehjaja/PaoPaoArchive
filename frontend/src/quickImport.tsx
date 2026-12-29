import { useEffect, useRef, useState } from 'react'
import { ArrowRight, CheckCircle2, FileText, Film, HardDrive, Plus, Sparkles, Upload, X } from 'lucide-react'
import { ImportReviewDialog, type ImportDraft, type ImportReview } from './importReview'
import { appendLogs, isRunning, send, sessionLink, sessionTitle, textSettingsLink } from './model'
import type { ImportResult, Library } from './model'
import { Feedback, Notice, PageHeading, ParseQualitySummary, useAction } from './ui'

type Opened = ImportResult['sessions'][number]
type Props = { library: Library; refresh: () => void; initial: File[]; consumed: () => void;
  openSingle?: (entry:Opened)=>void }
type LocalOpen = { opened: Opened } | { review: ImportReview; warning: string }
type Outcome = ImportResult & { analyze: boolean; needsSetup: boolean }

function upload(files: File[]) {
  const body = new FormData()
  files.forEach(file => body.append('files', file))
  return body
}

function Scope({ draft, index }: { draft: ImportDraft; index: number }) {
  const record = draft.review.files[index]
  const selected = draft.choices[index]
  if (record.kind === 'duplicate') {
    return <span className="scope-hint">内容重复，自动跳过{record.duplicate_id &&
      <> · <a className="inline-link" href={sessionLink(record.duplicate_id)}>打开已有档案</a></>}</span>
  }
  if (selected === undefined) return <span className="scope-hint needs-review">还需确认从哪里开始导入</span>
  const source = record.candidates.find(c => c.id === selected)
  if (!source) return <span className="scope-hint">新建团次 · {record.total_messages || 0} 条发言</span>
  return <div className="scope-hint">
    只导入新增的 {source.new_messages} 条，已跳过 {source.common_messages} 条旧记录
    <details><summary>查看接续位置</summary>接续《{source.title}》
      {source.first_new && <p>首条新增 · {source.first_new.speaker}　{source.first_new.text}</p>}
    </details>
  </div>
}

function Saved({ outcome, library }: { outcome: Outcome; library: Library }) {
  const unique = outcome.sessions.filter((s,i,all)=>all.findIndex(other=>other.id===s.id)===i)
  return <div className="saved-logs">
    {unique.map(item=>{
      const session = library.sessions.find(s=>String(s.id)===String(item.id))
      const busy = session && isRunning(session.status)
      const quality = item.quality ?? session?.parse_quality
      const warnings = item.warnings ?? session?.warnings ?? []
      const continued = item.continuation
      const previous = continued && library.sessions.find(s=>s.id===continued.from_session_id)
      return <section className="panel saved-log" key={item.id}>
        <div className="log-result-label"><CheckCircle2 />{item.duplicate ? '沿用已有档案' : '已保存到本机'}</div>
        <h2>{session ? sessionTitle(session) : '团次档案'}</h2>
        {session && <p className="muted">{session.filename} · {session.messages_count} 条发言 · {session.investigator_count} 名调查员</p>}
        {continued && <p>本次新增 {quality?.messages ?? session?.messages_count ?? 0} 条，跳过 {continued.skipped_messages} 条旧记录。{previous &&
          <a className="inline-link" href={sessionLink(previous.id)}>查看上一团</a>}</p>}
        {busy && <div role="status" className="quick-progress">
          正在生成卷宗 · {session.progress || 0}%　<a className="inline-link" href="#/tasks">查看后台任务</a>
          <progress value={session.progress || 0} max={100} aria-label="分析进度" />
        </div>}
        {!item.duplicate && outcome.analyze && !session && <p role="status">已提交分析，可在后台任务中查看进度。</p>}
        {session?.status === 'failed' && <Notice>{session.error || 'AI 分析暂停，原文已保留。'}{' '}
          <a className="inline-link" href={sessionLink(item.id)}>打开本团重试</a>{' '}
          <a className="inline-link" href={textSettingsLink(item.id)}>检查模型</a></Notice>}
        <div className="actions">
          <a className="button primary" href={sessionLink(item.id)}>打开档案 <ArrowRight /></a>
          <a className="button secondary" href={sessionLink(item.id)+'?view=screening'}><Film /> 播放本团</a>
        </div>
        {!outcome.analyze && !item.duplicate && (!session || session.status==='imported') && <p className="muted">
          {outcome.needsSetup ? <>以后需要 AI 摘要时，再<a className="inline-link" href={textSettingsLink(item.id)}>设置文本模型</a>。</> :
            '未发送给模型。以后可以在本团继续生成卷宗。'}
        </p>}
        {warnings.map((warning,index)=><Notice key={index} tone="info">{warning}</Notice>)}
        {quality && <details className="quick-diagnostics"><summary>查看解析详情</summary><ParseQualitySummary quality={quality}/></details>}
      </section>
    })}
  </div>
}

export function ImportPage({ library, refresh, initial, consumed, openSingle }: Props) {
  const [files, setFiles] = useState<File[]>([])
  const [dragging, drag] = useState(false)
  const [warning, warn] = useState('')
  const [result, setResult] = useState<Outcome>()
  const [draft, setDraft] = useState<ImportDraft>()
  const [editor, edit] = useState<ImportDraft>()
  const [submitting, submit] = useState(false)
  const action = useAction()
  const input = useRef<HTMLInputElement>(null)
  const initialized = useRef(false)
  const active = useRef(true)
  const [direct, setDirect] = useState(!!openSingle && initial.length===1 && /\.txt$/i.test(initial[0].name))
  const [opening, setOpening] = useState(false)
  useEffect(()=>{active.current=true;return ()=>{active.current=false}},[])

  function finish(entry:Opened) {
    refresh()
    if (active.current && location.hash==='#/import') openSingle?.(entry)
  }

  async function review(list: File[], sources: (string|null)[] = []): Promise<ImportDraft> {
    const body = upload(list)
    body.append('sources',JSON.stringify(sources))
    const review = await send<ImportReview>('/import/preview','POST',body)
    const choices = review.files.map(file=>file.kind === 'review' ? undefined : file.proposed_source)
    return {review,sources,choices}
  }

  function check(list: File[], message='', immediately=false) {
    if (!immediately) setDirect(false)
    setFiles(list)
    setDraft(undefined)
    edit(undefined)
    setResult(undefined)
    warn(message)
    action.clear()
    if (!list.length) return
    const size = 1024*1024
    const invalid = list.find(f=>f.size>8*size || !f.size)
    if (invalid) return warn(invalid.name + (invalid.size ? ' 超过 8 MB，请拆分后再试。' : ' 是空文件，请换一份日志。'))
    if (list.length>20 || list.reduce((sum,f)=>sum+f.size,0)>80*size) return warn('请分批导入，每批最多 20 份、合计 80 MB。')
    void action.run(async()=>{
      if (immediately) {
        setOpening(true)
        try {
          const response=await send<LocalOpen>('/import/open','POST',upload(list))
          if ('opened' in response) return finish(response.opened)
          const review=response.review
          const choices=review.files.map(file=>file.kind==='review'?undefined:file.proposed_source)
          const pending={review,choices,sources:[]}
          warn(response.warning)
          setDraft(pending)
          if(choices.includes(undefined)) edit(pending)
        } finally { setOpening(false) }
        return
      }
      const next = await review(list)
      setDraft(next)
      if (next.choices.includes(undefined)) edit(next)
    })
  }

  function pick(picked: Iterable<File>) {
    if (action.busy) return
    const selection = appendLogs(files,picked)
    check(selection.files,selection.rejected ? '已略过 '+selection.rejected+' 份非 TXT 文件，请选择骰娘导出的 TXT 日志。' : '')
  }

  useEffect(()=>{
    if (initialized.current || !initial.length) return
    initialized.current=true
    if (direct) check(initial,'',true)
    else pick(initial)
    consumed()
  },[initial,consumed,direct])

  function changeSource(sources:(string|null)[], changedIndex?:number) {
    void action.run(async()=>{
      const next=await review(files,sources)
      if(editor) next.choices=next.choices.map((choice,i)=>
        changedIndex!==i && JSON.stringify(next.review.files[i])===JSON.stringify(editor.review.files[i])
          ? editor.choices[i] : choice)
      edit(next)
    })
  }

  const target = direct ? undefined : draft?.review.target
  const count = draft?.review.files.filter(file=>file.kind!=='duplicate').length || 0
  const needsChoice = draft?.choices.includes(undefined)
  function confirm(analyze:boolean, selected=draft) {
    if (!selected || selected.choices.includes(undefined) || action.busy || (analyze && !target)) return
    void action.run(async()=>{
      submit(true)
      try {
        const body=upload(files)
        body.append('plan',JSON.stringify({token:selected.review.token,sources:selected.sources,choices:selected.choices}))
        if (analyze && target) {
          body.append('analysis_target',target.token)
          body.append('analyze','true')
          body.append('consent','true')
        }
        const saved=await send<ImportResult>('/import','POST',body)
        if (direct && saved.sessions.length===1) return finish(saved.sessions[0])
        setResult({...saved,analyze,needsSetup:!target})
        setDraft(undefined)
        setFiles([])
        warn('')
        refresh()
      } finally {submit(false)}
    })
  }

  if(opening) return <div className="quick-import" role="status"><PageHeading title="正在打开日志…" details="正在本机核对重复内容和新增发言。"/></div>
  return <div className="quick-import">
    {direct && !editor && <a className="inline-link reader-cancel" href="#/">返回首页</a>}
    <PageHeading title={result?'日志已归档':'导入跑团日志'} details={result ? '' : draft ?
      '已在本机检查重复记录和接续位置。' : '选好文件后会自动检查，确认前不会发送给模型。'} />
    <input ref={input} hidden type="file" multiple accept=".txt,text/plain" aria-label="选择跑团日志"
      onChange={event=>{if(event.currentTarget.files?.length) pick(event.currentTarget.files);event.currentTarget.value=''}} />
    {result ? <>
      <Saved outcome={result} library={library}/>
      <button type="button" className="inline-link" onClick={()=>input.current?.click()}><Plus /> 再导入一份</button>
    </> : <section className="panel quick-sheet">
      {!files.length ? <button type="button" className={'drop-zone'+(dragging?' dragging':'')}
        disabled={action.busy} onClick={()=>input.current?.click()} onDragOver={e=>{e.preventDefault();drag(true)}}
        onDragLeave={()=>drag(false)} onDrop={e=>{e.preventDefault();drag(false);pick(e.dataTransfer.files)}}>
        <span className="empty-icon"><Upload /></span>
        <strong>把 TXT 拖到这里，或点击选择</strong><small>每份最多 8 MB · 一次最多 20 份，合计 80 MB</small>
      </button> : <>
        <header className="quick-sheet-heading"><h2>{action.busy ? submitting?'正在保存…':'正在检查日志…' :
          !draft ? '请检查文件' : needsChoice ? '有日志需要核对' : count ? '准备导入 '+count+' 份日志' : '这些日志已经在档案馆里'}</h2>
          <button type="button" className="inline-link" disabled={action.busy} onClick={()=>input.current?.click()}><Plus/> 添加文件</button>
        </header>
        <ul className="quick-files">{files.map((file,i)=><li key={file.name+i}>
          <FileText aria-hidden/><div><strong>{file.name}</strong>{draft && <Scope draft={draft} index={i}/>}</div>
          <button type="button" className="icon-button" aria-label={'移除 '+file.name}
            disabled={action.busy} onClick={()=>check(files.filter((_,j)=>i!==j))}><X /></button>
        </li>)}</ul>
      </>}
      {warning && <Notice tone="info">{warning}</Notice>}
      {draft && count>0 && <>
        <button type="button" className={needsChoice?'button primary':'inline-link scope-adjust'}
          disabled={action.busy} onClick={()=>edit(draft)}>{needsChoice?'核对导入范围':'调整导入范围'}</button>
        {!needsChoice && <div className="quick-choice">
          {target ? <>
            <h2><Sparkles aria-hidden/> 生成 AI 卷宗</h2>
            <p className="quick-channel">{target.source==='dsh'?'DSH NEXT':'自定义 API'} · {target.channel} · {target.model}</p>
            <p className="muted">将发送新增日志原文，整理剧情、线索和人物。按渠道额度计费，已开启的传记续写可能额外收费。</p>
            {target.portraits && <Notice tone="info">自动画像已开启。外貌资料和参考图还会发给图像服务，可能产生生图费用。</Notice>}
          </> : <>
            <h2><HardDrive aria-hidden/> 本机建档</h2>
            <p className="muted">保存原文、整理出场记录并生成基础回放。无需设置模型，日志留在本机。</p>
          </>}
          {!editor && <Feedback action={action} />}
          <div className="actions">
            {target && <button type="button" className="button primary" disabled={action.busy} onClick={()=>confirm(true)}>同意发送并生成档案</button>}
            <button type="button" className={'button '+(target?'secondary':'primary')} disabled={action.busy} onClick={()=>confirm(false)}>
              {direct?'仍然保存在本机并打开':target?'仅在本机建档':'在本机建档'}</button>
            {action.error && <button type="button" className="inline-link" disabled={action.busy} onClick={()=>check(files)}>重新核对</button>}
          </div>
          {target && <small className="muted">仅在本机建档也可以看原文和回放，不调用 AI。</small>}
        </div>}
      </>}
      {draft && !count && <p className="muted">不再重复导入，也不会再次调用模型。</p>}
      {!draft && !editor && <><Feedback action={action}/>{action.error && <button type="button" className="button secondary"
        onClick={()=>check(files)} disabled={action.busy}>重新检查</button>}</>}
    </section>}
    {editor && <ImportReviewDialog draft={editor} sessions={library.sessions} action={action}
      choose={(index,source)=>edit(current=>current && {...current,choices:current.choices.map((choice,i)=>i===index?source:choice)})}
      changeSource={(index,source)=>changeSource(files.map((_,i)=>i===index?source:editor.sources[i]??null),index)}
      refresh={()=>changeSource(editor.sources)} close={()=>{if(!action.busy) {
        edit(undefined);action.clear()
        if(direct)location.replace('#/')
      }}}
      confirmLabel={direct?'按此范围打开':undefined}
      confirm={()=>{if (direct) {confirm(false,editor);return}setDraft(editor);edit(undefined);action.clear()}}/>}
    {!files.length && !result && library.sessions.some(item=>isRunning(item.status)) &&
      <a className="inline-link" href="#/tasks">有日志正在分析，查看进度 <ArrowRight/></a>}
  </div>
}
