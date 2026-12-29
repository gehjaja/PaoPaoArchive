import { useCallback, useEffect, useId, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { AlertCircle, BookOpen, Check, CircleHelp, FileText, Folder, LoaderCircle, UserRound, X } from 'lucide-react'
import { errorText, formatParseQuality, investigatorLink, portraitLink, portraitVersionLink, request, sessionDate, sessionFieldLabel, sessionLink, sessionTitle, statusLabel } from './model'
import type { Id, Investigator, ParseQuality, Session } from './model'

export function useResource<T>(path: string, initial?: T, interval = 0) {
  const [value, setValue] = useState<T | undefined>(initial)
  const [error, setError] = useState('')
  const revision = useRef(0)
  const refresh = useCallback(async () => {
    const requestId = ++revision.current
    try {
      const result = await request<T>(path)
      if (requestId === revision.current) {
        setValue(result)
        setError('')
      }
      return result
    } catch (failure) {
      if (requestId === revision.current) setError(errorText(failure))
      throw failure
    }
  }, [path])
  useEffect(() => {
    if(!path)return
    const run = () => { void refresh().catch(() => {}) }
    run()
    const visible=()=>{if(!document.hidden)run()}
    const timer = interval ? window.setInterval(visible, interval) : 0
    if(interval)document.addEventListener('visibilitychange',visible)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange',visible)
      revision.current += 1
    }
  }, [refresh, interval,path])
  return { value, error, refresh }
}

export function useAction() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const pending = useRef(false)
  async function run<T>(execute: () => Promise<T>, message?: string) {
    if (pending.current) return undefined
    pending.current = true
    setBusy(true)
    setError('')
    setSuccess('')
    try {
      const result = await execute()
      if (message) setSuccess(message)
      return result
    } catch (failure) {
      setError(errorText(failure))
      return undefined
    } finally {
      pending.current = false
      setBusy(false)
    }
  }
  const clear = useCallback(() => {
    setError('')
    setSuccess('')
  }, [])
  return { busy, error, success, run, clear }
}

export function Notice({ children, tone = 'error', onDismiss }: {
  children: ReactNode; tone?: 'error' | 'success' | 'info'; onDismiss?: () => void
}) {
  return <div className={'notice ' + tone} role={tone === 'error' ? 'alert' : 'status'}>
    {tone === 'success' ? <Check aria-hidden /> : tone === 'error' ? <AlertCircle aria-hidden /> : <CircleHelp aria-hidden />}
    <div className="notice-body">{children}</div>
    {onDismiss && <button type="button" className="icon-button notice-dismiss" aria-label="关闭提示" onClick={onDismiss}><X /></button>}
  </div>
}

const logFormatLabels: Record<string, string> = {
  angle: '时间戳尖括号', qq: 'SealDice／QQ 整块', inline: '逐行文本', unknown: '日志格式未识别',
}

export function ParseQualitySummary({ quality }: { quality: ParseQuality }) {
  return <div className="parse-quality">
    <strong>本地解析</strong><span>{logFormatLabels[quality.format] ?? quality.format}</span>
    <p>{formatParseQuality(quality)}</p>
  </div>
}

export function Feedback({ action }: { action: ReturnType<typeof useAction> }) {
  return <>
    {action.error && <Notice onDismiss={action.clear}>{action.error}</Notice>}
    {action.success && <Notice tone="success" onDismiss={action.clear}>{action.success}</Notice>}
  </>
}

export function Loading({ label = '正在读取档案…', compact = false }: { label?: string; compact?: boolean }) {
  return <div className={'loading' + (compact ? ' compact' : '')} role="status" aria-live="polite">
    <LoaderCircle className="spin" aria-hidden /> <span>{label}</span>
  </div>
}

export function Status({ status }: { status: string }) {
  return <span className={'status ' + status}><span />{statusLabel(status)}</span>
}

export function Empty({ icon, title, description, action, compact = false }: {
  icon: 'file' | 'person' | 'folder'; title: string; description: string; action?: ReactNode; compact?: boolean
}) {
  const Icon = icon === 'person' ? UserRound : icon === 'folder' ? Folder : FileText
  return <div className={'empty' + (compact ? ' compact' : '')}>
    <div className="empty-icon"><Icon aria-hidden /></div>
    <strong>{title}</strong><p>{description}</p>{action}
  </div>
}

export function SectionTitle({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="section-heading"><h2>{title}</h2>{children}</div>
}

export function PageHeading({ title, details, actions }: { title: string; details?: ReactNode; actions?: ReactNode }) {
  return <header className="page-heading">
    <div><h1>{title}</h1>{details && <p>{details}</p>}</div>
    {actions && <div className="actions">{actions}</div>}
  </header>
}

export function SessionRow({ session, showFile = false }: { session: Session; showFile?: boolean }) {
  return <a href={sessionLink(session.id)} className="session-row">
    <span className="row-icon"><BookOpen /></span>
    <span className="row-main">
      <strong>{sessionTitle(session)}</strong>
      <small>{showFile ? session.filename : [sessionFieldLabel(session, 'module'), sessionFieldLabel(session, 'era')].join(' · ')}</small>
    </span>
    {sessionDate(session) && <span className="row-date">{session.date}</span>}
    {session.sample && <span className="sample-label">示例</span>}
    <Status status={session.status} />
  </a>
}

export function InvestigatorCard({ person, sessionScoped = false }: { person: Investigator; sessionScoped?: boolean }) {
  const title = person.occupation || (person.player ? '玩家 ' + person.player : '职业未知')
  const version = sessionScoped ? person.session_portrait_id : person.portrait_version_id
  const image = version ? portraitVersionLink(person.id, version) : !sessionScoped && person.portrait ? portraitLink(person.id) : ''
  return <div className="life-shortcut"><a className="investigator-card" href={investigatorLink(person.id)}>
    <div className="card-portrait">
      {image ? <img loading="lazy" src={image+'&thumb=true'} alt={person.name + '的画像'} /> : <UserRound aria-hidden />}
    </div>
    <span><strong>{person.name}</strong><small>{title}{person.session_count !== undefined && ` · ${person.session_count} 次团次`}</small></span>
  </a><a className="inline-link" href={investigatorLink(person.id)+'?view=life'}>查看生涯 ↗</a></div>
}

export function Dialog({ title, children, close, dismissible = true }: {
  title: string; children: ReactNode; close: () => void; dismissible?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const headingId = useId()
  useEffect(() => {
    const dialog = ref.current
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
    if (dialog && !dialog.open) dialog.showModal()
    return () => {
      dialog?.close()
      if (previousFocus && document.contains(previousFocus)) previousFocus.focus()
    }
  }, [])
  return <dialog
    ref={ref}
    className="dialog"
    aria-labelledby={headingId}
    onCancel={event => { event.preventDefault(); if (dismissible) close() }}
    onClick={event => { if (dismissible && event.target === ref.current) close() }}
  >
    <header><h2 id={headingId}>{title}</h2><button type="button" className="icon-button" aria-label="关闭" disabled={!dismissible} onClick={close}><X /></button></header>
    {children}
  </dialog>
}

type Confirmation = { title: string; text: ReactNode; label: string; run: () => Promise<unknown>; danger?: boolean }

export function ConfirmDialog({ confirmation, close }: { confirmation: Confirmation; close: () => void }) {
  const action = useAction()
  async function submit(event: FormEvent) {
    event.preventDefault()
    const success = await action.run(async () => { await confirmation.run(); return true })
    if (success) close()
  }
  return <Dialog title={confirmation.title} close={close} dismissible={!action.busy}>
    <form onSubmit={submit}>
      <div className="confirmation-text">{confirmation.text}</div>
      <Feedback action={action} />
      <div className="actions dialog-actions">
        <button type="button" className="button quiet" onClick={close} disabled={action.busy}>取消</button>
        <button className={'button ' + (confirmation.danger ? 'danger' : 'primary')} disabled={action.busy}>
          {action.busy ? '处理中…' : confirmation.label}
        </button>
      </div>
    </form>
  </Dialog>
}

export function JumpLinks({ id, refs }: { id: Id; refs?: number[] }) {
  if (!refs?.length) return null
  return <span className="evidence-links">
    {refs.map(ref => <a key={ref} href={sessionLink(id, true, ref)} title={'查看原文第 ' + ref + ' 条'}>原文 #{ref}</a>)}
  </span>
}

export const portraitConsent = '生成画像时，人物资料及已上传的参考图片会发送到设置中的图像服务。'
export const analysisConsent = '分析日志时，跑团原文会发送到设置中的文本服务。已开启自动续写的调查员还会发送本团相关原文生成传记，可能额外消耗额度。如果启用了自动生成画像，角色职业、外貌等资料及参考图也会发送到图像服务。'
