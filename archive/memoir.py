"""Compile campaign memoirs from the local archive and their recorded evidence."""

import html
import re
from datetime import date
from typing import Annotated, Literal

from .analysis import is_story_evidence
from .exports import STYLE, attachment, md_text
from .store import known,portrait_module


def _calendar_date(value):
    try:
        return date.fromisoformat(value).isoformat() if value else ''
    except (ValueError, TypeError):
        return ''


def _order(session):
    stamp = _calendar_date(session.get('date'))
    created=session.get('created') or ''
    return (stamp or created[:10],created,session.get('id') or session['sid'])


def _chapter(session):
    sources = {item['id']: item for item in session.get('messages', []) if is_story_evidence(item)}
    sections = []
    emitted = {}

    def add(label, candidates, *, quotes=False):
        entries = []
        for candidate in candidates:
            text = str(candidate.get('text') or '').strip()
            if not known(text):
                continue
            refs = sorted({ref for ref in candidate.get('refs', []) if type(ref) is int and ref in sources
                           and (not quotes or text in sources[ref]['text'])})
            if quotes and not refs:
                continue
            if text in emitted:
                entry = emitted[text]
                entry['refs'] = sorted(set(entry['refs'] + refs))
                continue
            entry = {'text': text, 'refs': refs}
            emitted[text] = entry
            entries.append(entry)
        if entries:
            sections.append({'label': label, 'entries': entries})

    citations = session.get('sources', {})
    for field, label in [('summary', '本章提要'), ('recap', '完整回顾')]:
        add(label, [{'text': session.get(field), 'refs': citations.get(field, [])}])
    for field, label in [('events', '关键事件'), ('clues', '线索'), ('quotes', '留存台词')]:
        add(label, session.get(field, []), quotes=field == 'quotes')
    add('结局', [{'text': session.get('ending'), 'refs': citations.get('ending', [])}])
    if not sections:
        # An unanalysed transcript can contribute a few verbatim excerpts. Leave generated prose blank.
        excerpts = [msg for msg in sources.values() if msg.get('speaker') and msg.get('kind') == 'story'
                    and 0 < len(msg['text']) <= 800]
        add('原文片段', [{'text': msg['text'], 'refs': [msg['id']]} for msg in excerpts[:3]])
    refs = sorted({ref for section in sections for entry in section['entries'] for ref in entry['refs']})
    return {'id': session['id'], 'title': session.get('title') or session.get('filename') or '未命名团次',
            'date': _calendar_date(session.get('date')), 'status': session.get('status', ''),
            'review_note': session.get('review_note', ''), 'sections': sections,
            'investigators': list(dict.fromkeys(person['name'] for person in session.get('investigators', [])
                                                if person.get('name'))),
            'evidence': [sources[ref] for ref in refs]}


def build_memoir(module, sessions, edits=None):
    edits = edits or {}
    selected = [session for session in sessions if (session.get('module') or '未知') == module]
    return {'module': module, 'title': edits.get('title') or f'{module} · 跑团回忆录',
            'intro': edits.get('intro', ''), 'chapters': [_chapter(session) for session in sorted(selected, key=_order)]}


def _token(value):
    token = str(value)
    return token if re.fullmatch(r'[a-zA-Z0-9_-]+', token) else token.encode('utf-8').hex()


def _source(chapter, reference):
    return f"memoir-source-{_token(chapter['id'])}-{reference}"


def _chapter_line(chapter):
    date_label = chapter['date'] or '团次日期未知'
    participants = '调查员 ' + '、'.join(chapter['investigators']) if chapter['investigators'] else ''
    return ' · '.join(filter(None, (date_label, participants)))


def _provenance(message):
    return ' · '.join(filter(None, (f"原文 #{message['id']}", f"第 {message['line']} 行",
                                  message.get('speaker', ''), message.get('time', ''))))


def render_markdown(memoir):
    parts = [f"# {md_text(' '.join(memoir['title'].splitlines()))}"]
    if memoir['intro']:
        parts.extend(['## 序言', md_text(memoir['intro'])])
    if memoir['chapters']:
        parts.extend(['## 目录', '\n'.join(f"- [{md_text(' '.join(chapter['title'].splitlines()))}](#memoir-chapter-{_token(chapter['id'])})"
                                          for chapter in memoir['chapters'])])
    for chapter in memoir['chapters']:
        parts.extend([f'<a id="memoir-chapter-{_token(chapter["id"])}"></a>',
                      f"## {md_text(' '.join(chapter['title'].splitlines()))}", md_text(_chapter_line(chapter))])
        if chapter['review_note']:
            parts.append(md_text(chapter['review_note']))
        if not chapter['sections']:
            parts.append('本团次已归档，暂无可写入正文的剧情记录。')
        for section in chapter['sections']:
            parts.append(f"### {section['label']}")
            for entry in section['entries']:
                links = ' '.join(f"[原文 #{ref}](#{_source(chapter, ref)})" for ref in entry['refs'])
                parts.append(' '.join(filter(None, (md_text(entry['text']), links))))
        if chapter['evidence']:
            parts.append('### 本章引用原文')
            for message in chapter['evidence']:
                parts.extend([f'<a id="{_source(chapter, message["id"])}"></a>',
                              f"**{md_text(_provenance(message))}**\n\n{md_text(message['text'])}"])
    return '\n\n'.join(parts) + '\n'


def render_html(memoir):
    safe = html.escape
    title = safe(memoir['title'])
    parts = ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width,initial-scale=1">',
             """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">""",
             f'<title>{title}</title><style>{STYLE}</style></head><body><main>',
             f'<header class="dossier-header"><p class="collection">跑团回忆录</p><h1>{title}</h1></header>']
    if memoir['intro']:
        parts.append(f'<section class="section"><h2>序言</h2><p class="prose">{safe(memoir["intro"])}</p></section>')
    if memoir['chapters']:
        parts.append('<nav class="section contents" aria-label="章节目录">')
        parts.extend(f'<a href="#memoir-chapter-{_token(chapter["id"])}">{safe(chapter["title"])}</a>'
                     for chapter in memoir['chapters'])
        parts.append('</nav>')
    for chapter in memoir['chapters']:
        parts.extend([f'<section id="memoir-chapter-{_token(chapter["id"])}" class="section">',
                      f'<h2>{safe(chapter["title"])}</h2><p class="source-meta">{safe(_chapter_line(chapter))}</p>'])
        if chapter['review_note']:
            parts.append(f'<p class="source-meta">{safe(chapter["review_note"])}</p>')
        if not chapter['sections']:
            parts.append('<p>本团次已归档，暂无可写入正文的剧情记录。</p>')
        for section in chapter['sections']:
            parts.append(f'<h3>{safe(section["label"])}</h3>')
            for entry in section['entries']:
                links = ' '.join(f'<a href="#{_source(chapter, ref)}">原文 #{ref}</a>' for ref in entry['refs'])
                parts.append(f'<p class="prose">{safe(entry["text"])} {links}</p>')
        if chapter['evidence']:
            parts.append('<h3>本章引用原文</h3>')
            for message in chapter['evidence']:
                parts.append(f'<article id="{_source(chapter, message["id"])}" class="log-entry">'
                             f'<h4>{safe(_provenance(message))}</h4><p class="prose">{safe(message["text"])}</p></article>')
        parts.append('</section>')
    return '\n'.join([*parts, '</main></body></html>'])


def register_memoir(app, store, _service):
    from fastapi import Query, Response
    from pydantic import BaseModel, Field

    class MemoirEdits(BaseModel):
        title: str = Field(default='', max_length=320)
        intro: str = Field(default='', max_length=12000)

    ModuleQuery = Annotated[str, Query(min_length=1, max_length=300)]

    def session_ids(module):
        if not portrait_module(module):
            raise KeyError(module)
        identifiers = [summary['id'] for summary in store.library()['sessions'] if summary.get('module') == module]
        if not identifiers:
            raise KeyError(module)
        return identifiers

    def compose(module):
        with store.lock:
            sessions = [store.get_session(identifier) for identifier in session_ids(module)]
            edits = store.get_module_feature(module, 'memoir')
        return build_memoir(module, sessions, edits)

    @app.get('/api/p2/memoir')
    def read_memoir(module: ModuleQuery):
        return compose(module)

    @app.put('/api/p2/memoir')
    def save_memoir(module: ModuleQuery, edits: MemoirEdits):
        with store.lock:
            session_ids(module)
            store.put_module_feature(module, 'memoir', {'title': edits.title.strip(), 'intro': edits.intro.strip()})
            return compose(module)

    @app.get('/api/p2/memoir/export')
    def export_memoir(module: ModuleQuery, format: Literal['md', 'html'] = 'md'):
        memoir = compose(module)
        render = render_html if format == 'html' else render_markdown
        return Response(render(memoir), media_type='text/html' if format == 'html' else 'text/markdown',
                        headers={'Content-Disposition': attachment(f'{memoir["title"]}.{format}')})
