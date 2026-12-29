/// <reference types="vite/client" />
import type { MouseEvent } from 'react'
import tutorial from '../quick-start.html?raw'

// The installer and app use the same bundled HTML. No archive data enters this markup.
const guideMarkup = new DOMParser().parseFromString(tutorial, 'text/html').querySelector('main')!.innerHTML

function jumpToSection(event: MouseEvent<HTMLElement>) {
  const target = event.target
  if (!(target instanceof Element)) return
  const link = target.closest<HTMLAnchorElement>('a[href^="#"]')
  if (!link) return
  const section = document.getElementById(link.hash.slice(1))
  if (!section) return
  event.preventDefault()
  section.focus({ preventScroll: true })
  section.scrollIntoView()
}

export function GuidePage() {
  return <article className="paper guide-article" aria-labelledby="guide-title"
    onClick={jumpToSection} dangerouslySetInnerHTML={{ __html: guideMarkup }} />
}
