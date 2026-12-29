import type { ButtonHTMLAttributes } from 'react'
import type { Settings } from './model'
import { useResource } from './ui'

export function ImageButton(props: ButtonHTMLAttributes<HTMLButtonElement>) {
  const {value} = useResource<Settings>('/settings')
  if (value?.image_enabled) return <button {...props} />
  const hint = '生图功能已关闭，前往设置开启'
  return <span className="image-button-wrap" title={hint}>
    <button {...props} type={props.type ?? 'button'} disabled title={hint} className={(props.className || '') + ' image-button-off'} />
    <a href="#/settings" className="inline-link image-button-hint">{hint}</a>
  </span>
}
