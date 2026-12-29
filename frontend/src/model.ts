export type Id = number | string
export type Evidence = { text: string; refs: number[]; label?: string }
export type Change = number | string | { value?: number | null; delta?: number | null; max?: number | null } | null
export type Message = {
  id: number; line: number; speaker: string; role: string; kind: string; text: string; time?: string | null
}
export type ParseQuality = {
  speakers: number; checks: number; dice: number; ooc: number; unmatched: number; format: string; messages?: number;
}
export type LogContinuation = { from_session_id: Id; skipped_messages: number }
export type Session = {
  id: Id; title: string; module: string; era: string; date?: string | null; filename: string; encoding: string;
  status: string; progress: number; error?: string | null; messages_count: number; investigator_count: number;
  created?: string; modified?: string; sample?: boolean;
  summary: string; recap: string; ending: string; warnings?: string[]; parse_quality?: ParseQuality;
  events?: Evidence[]; clues?: Evidence[]; quotes?: Evidence[]; usage?: Record<string, unknown>; sources?: Record<string, number[]>;
  manual_hosts?: Record<string,string>; messages?: Message[]; investigators?: Investigator[]; continuation?: LogContinuation; portrait_scope_available?: boolean;
}
type CardValue = number | { value: number; max: number }
type CharacterCard = { values: Record<string, CardValue>; refs: number[] }
type AppearanceRecord = { text: string; refs?: number[]; san?: Change; hp?: Change; character_cards?: CharacterCard[] }
export type Experience = AppearanceRecord & { session_id: Id; title: string }
export type Conflict = { session_id: Id; field: string; current: unknown; suggested: unknown; refs?: number[] }
export type PortraitVersion = {
  id: string; session_id: Id | null; origin: 'legacy' | 'uploaded' | 'generated'; note: string
  created: string; is_current: number; session_title?: string | null; session_date?: string | null
  is_assigned?: number
}
export type Investigator = {
  id: Id; name: string; player?: string; age?: number | string | null; occupation?: string;
  appearance?: string; personality?: string | string[]; bio?: string; status?: string;
  portrait?: boolean; reference?: boolean; portrait_prompt?: string; creative_appearance?: string;
  portrait_status?: string; portrait_error?: string; portrait_usage?: Record<string, unknown>;
  portrait_version_id?: string | null; session_portrait_id?: string | null;
  portrait_versions?: PortraitVersion[]; portrait_assignments?: Record<string, string>; portrait_manual_sessions?: string[];
  appearance_record?: AppearanceRecord; experiences?: Experience[]; conflicts?: Conflict[];
  field_sources?: Record<string, { session_id: Id; refs: number[] }>;
  refs?: number[]; sessions?: Session[]; session_count?: number;
}
export type Bookmark = { session_id: Id; position: number }
export type Library = { sessions: Session[]; investigators: Investigator[]; upgrade_point?: string; reading?: Bookmark }
export type Settings = {
  text_source: 'api' | 'dsh'; dsh_provider: string; dsh_model: string; image_enabled: boolean;
  text_url: string; text_model: string; text_key_set: boolean; text_prompt: string;
  image_url: string; image_model: string; image_key_set: boolean; image_style: string; auto_portraits: boolean;
  text_key_error?: string; image_key_error?: string;
}
export type ImportResult = { sessions: { id: Id; duplicate: boolean; quality?: ParseQuality; warnings?: string[]; continuation?: LogContinuation }[] }

export const emptyLibrary: Library = { sessions: [], investigators: [] }
export const unknown = '未知'
const stages: Record<string, string> = {
  imported: '待分析', queued: '已排队', running: '分析中', failed: '需重试', complete: '已归档',
}
export const statusLabel = (status: string) => stages[status] || status || unknown
export const isRunning = (status?: string) => status === 'queued' || status === 'running'
export const pathFor = (id: Id) => encodeURIComponent(id)
export const sessionLink = (id: Id, raw = false, ref?: number) =>
  '#/sessions/' + pathFor(id) + (raw ? '?view=raw' + (ref !== undefined ? '&ref=' + ref : '') : '')
export const readingLink = (id: Id) => sessionLink(id) + '?view=read'
export const textSettingsLink = (session: Id) => '#/settings?return_session=' + pathFor(session)
export const investigatorLink = (id: Id) => '#/investigators/' + pathFor(id)
export const portraitLink = (id: Id, kind: string = 'portrait') =>
  '/api/investigators/' + pathFor(id) + '/image?kind=' + kind
export const portraitVersionLink = (id: Id, version: string) => portraitLink(id) + '&version_id=' + encodeURIComponent(version)
export const sessionTitle = (session: Session) => session.title || session.filename || '未命名卷宗'
export const sessionDate = (session: Session) => /^\d{4}-\d{2}-\d{2}$/.test(session.date || '') ? session.date || '' : ''

const analyzedSessionFields = { module: '模组', era: '时代', ending: '结局' }

export function sessionFieldLabel(session: Session, field: keyof typeof analyzedSessionFields) {
  const value = session[field]?.trim()
  if (value && value !== unknown) return value
  const pending = session.status === 'imported' || isRunning(session.status)
  return analyzedSessionFields[field] + (pending ? '待分析' : unknown)
}

export function formatParseQuality(quality: ParseQuality) {
  const metrics = [`发言人 ${quality.speakers} 位`, `检定 ${quality.checks} 次`]
  if (quality.dice !== quality.checks) metrics.push(`掷骰消息 ${quality.dice} 条`)
  metrics.push(`场外 ${quality.ooc} 条`, `未识别发言人 ${quality.unmatched} 条`)
  return metrics.join(' · ')
}

export function appendLogs(existing: File[], picked: Iterable<File>) {
  const files = [...existing]
  // Distinct logs can have identical names, sizes and timestamps. Only the
  // server knows which ones have the same contents, including within a batch.
  const seen = new Set(existing)
  let rejected = 0
  for (const file of picked) {
    if (!/\.txt$/i.test(file.name)) {
      rejected += 1
    } else if (!seen.has(file)) {
      files.push(file)
      seen.add(file)
    }
  }
  return { files, rejected }
}

export function filterSessions(items: Session[], query: string, module: string, status: string, order: string) {
  const normalized = query.trim().toLocaleLowerCase()
  return items.filter(item =>
    (module === 'all' || (item.module || unknown) === module) &&
    (status === 'all' || item.status === status) &&
    (!normalized || [item.title, item.module, item.era, item.summary, item.filename]
      .some(value => value?.toLocaleLowerCase().includes(normalized))),
  ).sort((a, b) => {
    const direction = order === 'oldest' ? 1 : -1
    const left = sessionDate(a) || (a.created || a.modified || '').slice(0, 10)
    const right = sessionDate(b) || (b.created || b.modified || '').slice(0, 10)
    return direction * (left.localeCompare(right) || (a.created || a.modified || '').localeCompare(b.created || b.modified || '') ||
      String(a.id).localeCompare(String(b.id), 'zh', { numeric: true }))
  })
}

export function searchMessages(messages: Message[], query: string, kind: string) {
  const normalized = query.trim().toLocaleLowerCase()
  return messages.filter(message =>
    (kind === 'all' || message.kind === kind) &&
    (!normalized || [message.text, message.speaker].some(value => value?.toLocaleLowerCase().includes(normalized))),
  )
}

export function formatChange(value: Change | undefined): string {
  if (value === null || value === undefined || value === '') return '未知'
  if (typeof value !== 'object') return String(value).replace(/^-/, '−')
  const pieces: string[] = []
  if (typeof value.delta === 'number') pieces.push((value.delta > 0 ? '+' : '') + String(value.delta).replace(/^-/, '−'))
  if (typeof value.value === 'number') pieces.push('当前 ' + value.value + (typeof value.max === 'number' ? ' / ' + value.max : ''))
  return pieces.join('，') || '未知'
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch('/api' + path, init)
  if (!response.ok) {
    const payload = await response.json().catch(() => null)
    const detail = payload?.detail
    const explanation = typeof detail === 'string' ? detail : Array.isArray(detail) ? detail.map(value => value.msg).join('，') : ''
    throw new Error(explanation || '本地服务请求失败（' + response.status + '）')
  }
  if (response.status === 204) return undefined as T
  return response.json()
}

export function send<T = unknown>(path: string, method: string, body?: object | FormData) {
  return request<T>(path, { method, ...(
    body instanceof FormData ? { body } :
      body ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}
  ) })
}

export function errorText(error: unknown) {
  if (error instanceof TypeError) return '无法连接本地服务，请确认泡泡档案馆已启动。'
  return error instanceof Error ? error.message : '操作失败，请重试。'
}
