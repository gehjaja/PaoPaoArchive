import { useEffect, useRef, useState } from 'react'
import {Vault} from './capsule'
import {RestoreSummary, type RestoreDifference} from './restoreReview'
import type { FormEvent } from 'react'
import { Download, HardDrive, Save, Settings2, Upload } from 'lucide-react'
import { send, sessionLink, textSettingsLink } from './model'
import type { Settings } from './model'
import { ConfirmDialog, Feedback, Loading, Notice, PageHeading, SectionTitle, useAction, useResource } from './ui'

function isHttpUrl(raw: string) {
  try {
    const parsed = new URL(raw)
    return parsed.protocol === 'http:' || parsed.protocol === 'https:'
  } catch {
    return false
  }
}

function Providers({ settings, refresh, returnSession, section, onSelectSection }: {
  settings: Settings; refresh: () => Promise<unknown>; returnSession?: string
  section: string; onSelectSection: (next: string) => void
}) {
  const action = useAction()
  const [source, setSource] = useState(settings.text_source)
  const link = useResource<{ok:boolean}>(source==='dsh'?'/settings/dsh':'', undefined, source === 'dsh' ? 8000 : 0)
  const imageAction = useAction()
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
  const clearFieldError = (name: string) => setFieldErrors(prev => {
    if (!prev[name]) return prev
    const next = { ...prev }
    delete next[name]
    return next
  })
  async function toggleImage(enabled: boolean) {
    await imageAction.run(async () => {
      await send('/settings', 'PUT', {image_enabled:enabled})
      await refresh()
    }, enabled ? '生图已开启，按服务商规则计费。' : '生图已关闭，排队任务已取消。已提交的请求仍可能产生费用。')
  }
  const [operation, setOperation] = useState<'test' | 'save'>()

  async function applySettings(element: HTMLFormElement, testOnly: boolean) {
    const form = new FormData(element)
    const fields: Record<string, unknown> = Object.fromEntries(form)
    if (settings.image_enabled) fields.auto_portraits = form.has('auto_portraits')
    fields.text_source = source
    for (const field of ['text_key', 'image_key']) {
      const input = element.elements.namedItem(field) as HTMLInputElement
      if (form.has('clear_' + field)) fields[field] = ''
      else if (!input.value.trim()) delete fields[field]
      delete fields['clear_' + field]
    }
    const test = testOnly || !!returnSession
    const errors: Record<string, string> = {}
    const textUrl = String(fields.text_url || '').trim()
    const textModel = String(fields.text_model || '').trim()
    const imageUrl = String(fields.image_url || '').trim()
    if (source === 'api') {
      if (test && !textUrl) errors.text_url = '请先填写文本模型的 API 地址。'
      else if (textUrl && !isHttpUrl(textUrl)) errors.text_url = 'API 地址需以 http:// 或 https:// 开头。'
      if (test && !textModel) errors.text_model = '请先填写语言模型名称。'
    }
    if (!testOnly && imageUrl && !isHttpUrl(imageUrl)) {
      errors.image_url = '图像服务 API 地址需以 http:// 或 https:// 开头。'
    }
    if (Object.keys(errors).length) {
      setFieldErrors(errors)
      if ((errors.text_url || errors.text_model) && section !== 'text') onSelectSection('text')
      else if (errors.image_url && section !== 'image') onSelectSection('image')
      return
    }
    setFieldErrors({})
    setOperation(testOnly ? 'test' : 'save')
    const result = await action.run(async () => {
      if (test) {
        const fieldsToTest = Object.fromEntries(Object.entries(fields).filter(([name]) =>
          ['text_source', 'text_url', 'text_model', 'text_key'].includes(name)))
        await send('/settings/test-text', 'POST', fieldsToTest)
      }
      if (testOnly) return false
      await send('/settings', 'PUT', fields)
      if (returnSession) location.hash = sessionLink(returnSession)
      else await refresh()
      return true
    }, testOnly ? '连接测试通过。可以保存当前模型设置。' : '模型设置已保存。')
    if (result) for (const key of ['text_key', 'image_key', 'clear_text_key', 'clear_image_key']) {
      const input = element.elements.namedItem(key) as HTMLInputElement | null
      if (input) {
        input.value = ''
        input.checked = false
      }
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void applySettings(event.currentTarget, false)
  }

  return <form className="settings-form" onSubmit={submit} aria-busy={action.busy} noValidate>
    <div className="providers-grid settings-single">
      <section className="panel settings-section" hidden={section !== 'text'}>
        <SectionTitle title="文本分析" />
        <fieldset><legend>文本模型来源</legend>
          <label className="consent-checkbox"><input type="radio" checked={source === 'api'} onChange={()=>setSource('api')} />自定义 API</label>
          <label className="consent-checkbox"><input type="radio" checked={source === 'dsh'} onChange={()=>setSource('dsh')} />DSH NEXT</label>
        </fieldset>
        {source === 'dsh' && <>
          <p role="status">{link.error || (link.value?.ok ? '● 本机连接器已连接' : '正在连接…')}</p>
          <p>当前模型　{settings.dsh_model || '尚未同步'}<br/>模型渠道　{settings.dsh_provider || '尚未同步'}</p>
          <p className="muted">首次同步或换模型时，请打开 DSH 聊天。同步后立即保存并启用，收进托盘仍使用已保存的渠道和模型，按该渠道额度计费。发送前离线会等待重连，已提交的请求不会自动重发。</p>
          <button type="button" className="button secondary" disabled={action.busy} onClick={()=>{
            setOperation('test')
            void action.run(async()=>{
              await send('/settings/dsh/sync','POST',{})
              await refresh()
              await link.refresh()
            }, '已同步并启用 DSH 模型。')
          }}>同步当前聊天模型</button>
        </>}
        <fieldset hidden={source !== 'api'} disabled={source !== 'api'}>
        <p className="muted">使用 OpenAI 兼容的聊天补全接口，提取事件、线索和调查员。</p>
        <label>API 地址<input type="url" name="text_url" spellCheck={false} aria-invalid={Boolean(fieldErrors.text_url) || undefined}
          defaultValue={settings.text_url || ''} placeholder="https://api.example.com/v1" onChange={() => clearFieldError('text_url')} />
          {fieldErrors.text_url && <span className="field-error" role="alert">{fieldErrors.text_url}</span>}</label>
        <label>语言模型<input name="text_model" spellCheck={false} aria-invalid={Boolean(fieldErrors.text_model) || undefined}
          defaultValue={settings.text_model || ''} placeholder="填写服务商提供的模型名称" onChange={() => clearFieldError('text_model')} />
          {fieldErrors.text_model && <span className="field-error" role="alert">{fieldErrors.text_model}</span>}</label>
        <label>API Key<input type="password" name="text_key" autoComplete="new-password" placeholder={settings.text_key_set ? '已保存，留空沿用' : '填写密钥'} /></label>
        {settings.text_key_error && <Notice>{settings.text_key_error}</Notice>}
        {(settings.text_key_set || settings.text_key_error) && <label className="consent-checkbox small"><input type="checkbox" name="clear_text_key" /> <span>清除保存的文本密钥</span></label>}
        </fieldset>
        <label>补充系统提示词<textarea name="text_prompt" rows={4} defaultValue={settings.text_prompt || ''} placeholder="可指定摘要偏好或团内术语" /></label>
        <p className="muted">连接测试只向文本服务发送内置虚构日志。</p>
        <button type="button" className="button secondary" disabled={action.busy} onClick={event => {
          if (event.currentTarget.form) void applySettings(event.currentTarget.form, true)
        }}>{action.busy && operation === 'test' ? '正在测试连接…' : '测试连接'}</button>
        {operation === 'test' && <Feedback action={action} />}
      </section>
      <section className="panel settings-section" hidden={section !== 'image'}>
        <SectionTitle title="图像生成" />
        <label className="consent-checkbox"><input type="checkbox" role="switch" checked={settings.image_enabled}
          disabled={imageAction.busy || action.busy} onChange={e=>void toggleImage(e.target.checked)} />
          <span>启用图像生成<small>立即生效。关闭后仍能上传和复用图片，已提交的请求可能产生费用。</small></span>
        </label>
        <Feedback action={imageAction} />
        <label>API 地址<input type="url" name="image_url" spellCheck={false} aria-invalid={Boolean(fieldErrors.image_url) || undefined}
          defaultValue={settings.image_url || ''} placeholder="https://api.example.com/v1" onChange={() => clearFieldError('image_url')} />
          {fieldErrors.image_url && <span className="field-error" role="alert">{fieldErrors.image_url}</span>}</label>
        <label>图像模型<input name="image_model" spellCheck={false} defaultValue={settings.image_model || ''} placeholder="填写服务商提供的模型名称" /></label>
        <label>API Key<input type="password" name="image_key" autoComplete="new-password" placeholder={settings.image_key_set ? '已保存，留空沿用' : '填写密钥'} /></label>
        {settings.image_key_error && <Notice>{settings.image_key_error}</Notice>}
        {(settings.image_key_set || settings.image_key_error) && <label className="consent-checkbox small"><input type="checkbox" name="clear_image_key" /> <span>清除保存的图像密钥</span></label>}
        <label>团内画风<textarea name="image_style" rows={4} defaultValue={settings.image_style || ''} placeholder="例如 1920 年代照相馆，暖灰调半身像" /></label>
        <label className="consent-checkbox"><input type="checkbox" name="auto_portraits" disabled={!settings.image_enabled} defaultChecked={settings.auto_portraits} />
          <span>分析团次后自动生成新角色画像<small>已保存画像的角色会沿用当前画像。</small></span>
        </label>
      </section>
    </div>
    {operation === 'save' && <Feedback action={action} />}
    <div className="actions settings-savebar">
      <span className="muted">{section === 'text' ? '文本分析' : '图像生成'} · 修改后点击保存生效</span>
      <button className="button primary" disabled={action.busy}><Save /> {action.busy && operation === 'save'
        ? returnSession ? '正在测试并保存…' : '正在保存…'
        : returnSession ? '测试并保存，返回团次' : '保存模型设置'}</button>
    </div>
  </form>
}

export function SettingsPage({ storage, changed, returnSession }: {
  storage: boolean; changed: () => void; returnSession?: string
}) {
  const { value, error, refresh } = useResource<Settings>('/settings')
  const [restore, setRestore] = useState<{file: File; diff: RestoreDifference}>()
  const [checkingBackup, setCheckingBackup] = useState(false)
  const [restoreError, setRestoreError] = useState('')
  const [restored, setRestored] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)
  const [section, setSection] = useState('text')
  useEffect(() => { setSection('text') }, [storage])
  return <>
    <PageHeading title={storage ? '本地数据管理' : '系统设置'} details={storage ? '备份、恢复和空间管理。' : '管理生成服务和本地档案。'}
      actions={returnSession && <a className="button secondary" href={sessionLink(returnSession)}>返回团次</a>} />
    {returnSession && !storage && <Notice tone="info">原文已归档。测试并保存文本模型后，即可回到这团继续生成卷宗。</Notice>}
    <div className="panel tabs settings-tabs" aria-label="设置视图">
      <a href={returnSession ? textSettingsLink(returnSession) : '#/settings'} aria-current={!storage ? 'page' : undefined}><Settings2 /> 模型配置</a>
      <a href={returnSession ? textSettingsLink(returnSession) + '&view=storage' : '#/settings?view=storage'} aria-current={storage ? 'page' : undefined}><HardDrive /> 备份与恢复</a>
    </div>
    {error && <Notice>{error} <button type="button" className="inline-link" onClick={() => void refresh().catch(() => {})}>重试</button></Notice>}
    {storage ? <section className="panel storage-panel">
      <SectionTitle title="本地档案备份"><span className="muted">原始日志、卷宗、调查员与图片</span></SectionTitle>
      <div className="storage-actions">
        <div className="storage-action">
          <span className="stat-icon"><Download /></span>
          <div><strong>下载档案备份</strong><p className="muted">保存一份完整 ZIP 到磁盘，模型密钥不会包含在备份里。</p></div>
          <a className="button primary" href="/api/backup" download><Download /> 下载备份</a>
        </div>
        <div className="storage-action">
          <span className="stat-icon"><Upload /></span>
          <div><strong>从备份恢复</strong><p className="muted">恢复前会展示差异并自动保存当前档案。</p></div>
          <button type="button" className="button secondary" disabled={checkingBackup} onClick={() => fileInput.current?.click()}><Upload /> {checkingBackup ? '正在校验…' : '选择备份文件'}</button>
        </div>
      </div>
      <input ref={fileInput} type="file" accept=".zip,application/zip" hidden onChange={event => {
        const file = event.currentTarget.files?.[0]
        if (file) {
          const form = new FormData()
          form.append('file', file)
          setCheckingBackup(true)
          setRestoreError('')
          setRestore(undefined)
          send<RestoreDifference>('/restore/preview', 'POST', form)
            .then(diff => setRestore({file, diff}))
            .catch(e => setRestoreError(e instanceof Error ? e.message : String(e)))
            .finally(() => setCheckingBackup(false))
        }
        event.currentTarget.value = ''
        setRestored(false)
      }} />
      {checkingBackup && <Loading compact label="正在校验备份文件…" />}
      {restoreError && <Notice onDismiss={() => setRestoreError('')}>{restoreError}</Notice>}
      <Vault key={Number(restored)} changed={changed} />
      {restored && <Notice tone="success" onDismiss={() => setRestored(false)}>备份已恢复。可以回到档案馆查看卷宗。</Notice>}
    </section> : value ? <>
      <div className="panel tabs settings-tabs settings-subtabs" aria-label="模型配置分组">
        <a href="#/settings" onClick={event => { event.preventDefault(); setSection('text') }} aria-current={section === 'text' ? 'page' : undefined}><Settings2 /> 文本分析</a>
        <a href="#/settings" onClick={event => { event.preventDefault(); setSection('image') }} aria-current={section === 'image' ? 'page' : undefined}><Upload /> 图像生成</a>
      </div>
      <Providers settings={value} refresh={refresh} returnSession={returnSession} section={section} onSelectSection={setSection} />
    </> : !error && <Loading label="正在读取系统设置…" />}
    {storage && restore && <ConfirmDialog close={() => setRestore(undefined)} confirmation={{
      title: '恢复本地档案？',
      text: <RestoreSummary name={restore.file.name} diff={restore.diff} />,
      label: '确认恢复',
      danger: true,
      run: async () => {
        const body = new FormData()
        body.append('file', restore.file)
        await send('/restore?guard=' + restore.diff.guard, 'POST', body)
        void refresh().catch(() => {})
        changed()
        setRestored(true)
      },
    }} />}
  </>
}
