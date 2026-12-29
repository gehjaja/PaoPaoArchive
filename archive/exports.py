import base64
import html
import re
from urllib.parse import quote

from .statistics import session_statistics


SECTIONS = (
    ('summary', '摘要'), ('recap', '完整回顾'), ('events', '时间线'), ('clues', '线索'),
    ('quotes', '精彩片段'), ('ending', '结局'), ('statistics', '检定统计'),
    ('investigators', '调查员'), ('source-log', '原始日志'),
)
GROUPS = {'events', 'clues', 'quotes'}
CHECK_FIELDS = (('total', '检定'), ('success', '成功'), ('failure', '失败'), ('critical', '大成功'), ('fumble', '大失败'))
SKILL_COLUMNS = ('技能', *(title for _, title in CHECK_FIELDS), '原文')
METADATA = (('module', '模组'), ('era', '时代背景'), ('date', '团次日期'))
PERSON_FIELDS = (('occupation', '职业'), ('player', '玩家'), ('age', '年龄'), ('appearance', '外貌'),
                 ('personality', '性格'), ('bio', '背景'))
ROLES = {'keeper': '守密人', 'player': '玩家', 'dice': '骰娘'}
KINDS = {'story': '剧情', 'ooc': '场外', 'dice': '检定回执', 'dice_command': '骰子指令',
         'dice_reply': '骰娘回复', 'system': '系统', 'unknown': '未分类'}
IMAGE_TYPES = {'image/png', 'image/jpeg', 'image/webp'}
MD_PUNCTUATION = re.compile(r"([\\!*_#+|>\[\]~(){}=$`])")
BACKTICKS = re.compile(r"`+")

STYLE = """
:root{color-scheme:light;font:16px/1.72 system-ui,"Microsoft YaHei",sans-serif;color:#25332c;background:#e8e5da}
*{box-sizing:border-box}
body{margin:0}
main{width:min(1060px,calc(100% - 3rem));margin:2rem auto;background:#fbf8ee;border:1px solid #d5cdb9;
     box-shadow:0 16px 60px #29382a1c;overflow-wrap:anywhere}
.dossier-header,.section{padding-inline:clamp(1.25rem,7vw,5.25rem)}
.dossier-header{background:#24372e;color:#f8f0d8;padding-block:clamp(2rem,6vw,4rem) 2.25rem;border-bottom:.35rem solid #9f793c}
.collection{font-size:.83rem;letter-spacing:.22em;margin:0 0 .5rem;color:#e7cd96}
h1,h2,h3{font-family:"Noto Serif SC","Songti SC",SimSun,serif;line-height:1.22}
h1{font-size:clamp(2.2rem,6.6vw,4rem);margin:.1em 0 .6em}
h2{font-size:1.8rem;margin:0 0 1rem}
h3{font-size:1.25rem;margin:0 0 .65rem}
h4{font-size:1rem;margin:1.2rem 0 .3rem}
.header-meta,.card-values{display:grid;gap:.65rem 1rem;grid-template-columns:repeat(auto-fit,minmax(8rem,1fr));margin-block:.8rem}
.header-meta{border-top:1px solid #ffffff48;padding-top:.85rem}
dt{font-size:.82rem;color:#5e675d}
.header-meta dt{color:#decda6}
dd{margin:0;font-weight:650}
.sample{display:inline-block;padding:.15em .5em;border:1px solid #e7cd96;color:#f1dcae}
.contents{display:flex;flex-wrap:wrap;gap:.4rem 1rem;padding-block:1rem;background:#efe8d7}
a{color:#3e6046;text-underline-offset:.2em}
a:focus-visible,.log-entry:target{outline:2px solid #8c6831;outline-offset:2px}
.section{padding-block:1.75rem;border-bottom:1px solid #e4dac4}
.summary{background:#f2eddd}
.prose{white-space:pre-wrap;margin:0}
.evidence{margin:.35rem 0 0;padding-left:1.45rem}
.evidence li{padding-block:.5rem;border-bottom:1px solid #e4dac4}
.evidence li:last-child{border:0}
.evidence li::marker{color:#88662c;font-weight:700}
blockquote{margin:0;padding-left:.7rem;border-left:2px solid #b49660}
.references{display:inline-flex;flex-wrap:wrap;gap:.3em;margin-inline-start:.35em;vertical-align:baseline;
            font-size:.78rem;font-family:system-ui,sans-serif}
.references a{padding:0 .35em;background:#eae5d4;border:1px solid #d8cbb2;border-radius:.2rem;line-height:1.65}
.profile{border:1px solid #d7cbb3;padding:1rem 1.2rem;margin:0 0 1rem;background:#fffdf5}
.profile:last-child{margin-bottom:0}
.profile.with-portrait .profile-top{display:grid;grid-template-columns:minmax(7rem,26%) 1fr;gap:1rem}
.portrait{width:100%;aspect-ratio:3 / 4;object-fit:contain;background:#efe9d9;align-self:start}
.profile-notes{display:grid;gap:.4rem;margin:.65rem 0 0}
.card-values{padding:.6rem;background:#f4f0e3;font-variant-numeric:tabular-nums}
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;margin:.7rem 0;font-variant-numeric:tabular-nums}
th,td{padding:.5rem .65rem;border-bottom:1px solid #e4dac4;text-align:left;vertical-align:top}
thead th{font-size:.85rem;color:#4e5a4e}
.source-meta,.log-header{color:#5e675d;font-size:.85rem}
.log-entry{padding:.8rem .9rem;margin:.6rem 0;background:#fffdf5;border-inline-start:2px solid #c8b791;scroll-margin:1rem}
.log-entry:target{background:#f3e7c8}
.log-header{display:flex;align-items:baseline;flex-wrap:wrap;gap:.15rem .7rem;margin-bottom:.3rem}
.log-header strong{color:#25332c}
.footer{display:flex;justify-content:space-between;padding-block:.9rem;font-size:.83rem;color:#5e675d}
@media(max-width:560px){
  main{width:100%;margin:0;border-inline:0}
  .profile.with-portrait .profile-top{display:block}
  .portrait{width:min(9rem,100%);margin-bottom:.8rem}
}
@page{size:A4;margin:14mm}
@media print{
  :root,body,main{background:#fff;color:#222}
  :root{font-size:10.5pt}
  main{width:auto;margin:0;box-shadow:none;border:0}
  .dossier-header,.section{padding-inline:0}
  .dossier-header{padding-block:0 .75rem;background:#fff;color:#222;border-bottom:1.5pt solid #755a32}
  h1{font-size:25pt}
  h2{font-size:16pt}
  .header-meta{border-color:#b8af9c;grid-template-columns:repeat(3,minmax(0,1fr))}
  .header-meta dt,.collection,.sample,.source-meta,.log-header,.footer,dt{color:#333}
  .sample{border-color:#755a32}
  .contents,.footer a{display:none}
  .section{padding-block:.9rem}
  .summary,.profile,.card-values,.log-entry,.references a{background:#fff}
  .profile-top,.evidence li,.log-header{break-inside:avoid}
  .table-wrap{overflow:visible}
  th,td{padding:.25rem .35rem}
  tr{break-inside:avoid}
  .statistics>.prose{break-after:avoid}
  h1,h2,h3,h4,.log-header{break-after:avoid}
  p{orphans:3;widows:3}
  a{color:#24372e}
}
"""


def attachment(filename):
    return "attachment; filename*=UTF-8''" + quote(filename, safe='')


def _text(value):
    return '' if value is None else str(value)


def _safe(value):
    return html.escape(_text(value))


def _single_line(value):
    return ' '.join(_text(value).splitlines()).strip()


def md_text(value):
    escaped = MD_PUNCTUATION.sub(r'\\\1', html.escape(_text(value), quote=False))
    return '\n'.join(re.sub(r'^(\s*)(-|\d+\.)(?=\s)', lambda m: m[1] + m[2][:-1] + '\\' + m[2][-1], line)
                     for line in escaped.split('\n'))


def _md_fence(value):
    text = _text(value)
    width = max((len(match[0]) + 1 for match in BACKTICKS.finditer(text)), default=3)
    fence = '`' * max(3, width)
    return f'{fence}\n{text}\n{fence}'


def _available_sources(session):
    return {message['id'] for message in session['messages'] if type(message['id']) is int and message['id'] > 0}


def _refs(values, available):
    return dict.fromkeys(value for value in (values or []) if type(value) is int and value in available)


def _source_md(values, available):
    links = [f'[#{item}](#source-{item})' for item in _refs(values, available)]
    return ' ' + ' '.join(links) if links else ''


def _source_html(values, available):
    links = [f'<a href="#source-{item}" aria-label="原文 {item}">#{item}</a>' for item in _refs(values, available)]
    return '<span class="references">' + ''.join(links) + '</span>' if links else ''


def _present_sections(session, stats):
    populated = {key for key, _ in SECTIONS if session.get(key)} | {'source-log'}
    if stats['checks']['total']:
        populated.add('statistics')
    return [(key, label) for key, label in SECTIONS if key in populated]


def _person_fields(person, session_id):
    record = person.get('appearance_record') or {}
    sources = person.get('field_sources', {})
    for field, label in PERSON_FIELDS:
        if person.get(field) in (None, ''):
            continue
        source = sources.get(field, {})
        refs = source.get('refs', []) if source.get('session_id') == session_id else []
        yield label, person[field], refs
    if record.get('status'):
        yield '本团次状态', record['status'], record.get('status_refs', [])
    if record.get('text'):
        yield '本团次经历', record['text'], record.get('refs', [])
    for key, label in (('san', 'SAN'), ('hp', 'HP')):
        entry = record.get(key) or {}
        value, maximum, delta = (entry.get(field) for field in ('value', 'max', 'delta'))
        segments = []
        if type(value) is int:
            segments.append(f'{value} / {maximum}' if type(maximum) is int else str(value))
        if type(delta) is int:
            segments.append(f'变化 {delta:+d}')
        if segments:
            yield label, ' · '.join(segments), entry.get('refs', [])


def _cards(person):
    return (person.get('appearance_record') or {}).get('character_cards', [])


def _value_label(value):
    if isinstance(value, dict):
        return f"{value['value']} / {value['max']}"
    return _text(value)


def _source_metadata(message):
    time = message.get('time')
    role = ROLES.get(message.get('role'))
    kind = KINDS.get(message.get('kind'))
    line = message.get('line')
    return [part for part in (time, role, kind if kind != role else None,
                              f'原文件第 {line} 行' if type(line) is int else None) if part]


def _log_metadata(session):
    filename = session.get('filename')
    encoding = session.get('encoding')
    return [part for part in (filename, encoding, f"{len(session['messages'])} 条消息") if part]


def _dossier_metadata(session, stats):
    metadata = [(label, session[key]) for key, label in METADATA if session.get(key)]
    checks = stats['checks']
    if checks['total']:
        metadata.extend((('已识别检定', checks['total']), ('成功率', f"{checks['success_rate']:g}%"),
                         ('失败率', f"{checks['failure_rate']:g}%")))
    return metadata


def _skill_rows(stats):
    yield '合计', [stats['checks'][field] for field, _ in CHECK_FIELDS], []
    for skill in stats['skills']:
        yield skill['name'], [skill[field] for field, _ in CHECK_FIELDS], skill['refs']


def _md_statistics(stats, available):
    rows = [SKILL_COLUMNS, ('---',) * len(SKILL_COLUMNS)]
    rows.extend((md_text(_single_line(skill)), *map(str, counts), _source_md(refs, available).strip())
                for skill, counts, refs in _skill_rows(stats))
    return '\n'.join('| ' + ' | '.join(row) + ' |' for row in rows)


def _html_statistics(stats, available):
    yield '<div class="table-wrap"><table><thead><tr>'
    yield ''.join(f'<th scope="col">{title}</th>' for title in SKILL_COLUMNS)
    yield '</tr></thead><tbody>'
    for skill, counts, refs in _skill_rows(stats):
        yield f'<tr><th scope="row">{_safe(skill)}</th>' + ''.join(f'<td>{count}</td>' for count in counts)
        yield f'<td>{_source_html(refs, available)}</td></tr>'
    yield '</tbody></table></div>'


def _md_person(person, session_id, available):
    yield f"### {md_text(_single_line(person['name']))}"
    for label, value, refs in _person_fields(person, session_id):
        yield f'**{label}**　{md_text(value)}{_source_md(refs, available)}'
    for card in _cards(person):
        yield '**人物卡**' + _source_md(card.get('refs', []), available)
        yield '\n'.join(f'- {md_text(_single_line(label))}　{md_text(_value_label(value))}'
                        for label, value in card['values'].items())


def dossier_md(session):
    available = _available_sources(session)
    stats = session_statistics(session)
    sections = _present_sections(session, stats)
    result = [f"# {md_text(_single_line(session['title']))}", '**守密人完整版 · 请勿公开**', '泡泡档案馆']
    if session.get('sample'):
        result.append('**虚构示例**')
    if session.get('review_note'):
        result.append('> ' + md_text(_single_line(session['review_note'])))
    metadata = _dossier_metadata(session, stats)
    if metadata:
        result.append('\n'.join(f'- **{label}**　{md_text(_single_line(value))}' for label, value in metadata))
    result.append(' · '.join(f'[{label}](#{key})' for key, label in sections))
    for key, label in sections:
        result.append(f'<a id="{key}"></a>\n\n## {label}')
        if key in GROUPS:
            entries = []
            for index, item in enumerate(session[key], 1):
                content = md_text(item['text']).replace('\n', '\n   ')
                prefix = f'{index}. ' if key == 'events' else '- '
                entries.append(prefix + content + _source_md(item.get('refs', []), available))
            result.append('\n'.join(entries))
        elif key == 'statistics':
            result.extend(('统计依据为日志中可识别的检定回执。', _md_statistics(stats, available)))
        elif key == 'investigators':
            for person in session[key]:
                result.extend(_md_person(person, session.get('id'), available))
        elif key == 'source-log':
            result.append(' · '.join(md_text(_single_line(part)) for part in _log_metadata(session)))
            for message in session['messages']:
                identifier = int(message['id'])
                speaker = md_text(_single_line(message.get('speaker') or '未识别发言人'))
                meta = ' · '.join(md_text(_single_line(part)) for part in _source_metadata(message))
                result.append(f'<a id="source-{identifier}"></a>\n\n**#{identifier} {speaker}**  \n{meta}')
                result.append(_md_fence(message['text']))
        else:
            result.append(md_text(session[key]) + _source_md(session.get('sources', {}).get(key, []), available))
    return '\n\n'.join(result) + '\n'


def _html_person(person, store, session_id, available):
    image = store.get_image(person['id'], 'portrait', session_id=session_id or None)
    has_portrait = bool(image and image['mime'] in IMAGE_TYPES)
    portrait_class = ' with-portrait' if has_portrait else ''
    yield f'<article class="profile{portrait_class}"><div class="profile-top">'
    if has_portrait:
        encoded = base64.b64encode(image['data']).decode('ascii')
        yield f'<img class="portrait" alt="{_safe(person["name"])}的画像" src="data:{image["mime"]};base64,{encoded}">'
    yield f'<div><h3>{_safe(person["name"])}</h3><div class="profile-notes">'
    if has_portrait and 'note' in image.keys() and image['note']:
        yield f'<p class="prose"><strong>画像备注</strong>　{_safe(image["note"])}</p>'
    for label, value, refs in _person_fields(person, session_id):
        yield f'<p class="prose"><strong>{label}</strong>　{_safe(value)}{_source_html(refs, available)}</p>'
    yield '</div></div></div>'
    for card in _cards(person):
        refs = _source_html(card.get('refs', []), available)
        yield f'<h4>人物卡{refs}</h4><dl class="card-values">'
        for label, value in card['values'].items():
            yield f'<div><dt>{_safe(label)}</dt><dd>{_safe(_value_label(value))}</dd></div>'
        yield '</dl>'
    yield '</article>'


def dossier_html(session, store):
    available = _available_sources(session)
    stats = session_statistics(session)
    sections = _present_sections(session, stats)
    title = _safe(session['title'])
    parts = ['<!doctype html>', '<html lang="zh-CN"><head><meta charset="utf-8">',
             '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
             'style-src \'unsafe-inline\'; img-src data:; base-uri \'none\'; form-action \'none\'">',
             '<meta name="viewport" content="width=device-width, initial-scale=1">',
             f'<title>{title}</title><style>{STYLE}</style></head><body><main id="top">',
             '<header class="dossier-header"><p class="collection">泡泡档案馆</p><strong>守密人完整版 · 请勿公开</strong>', f'<h1>{title}</h1>']
    if session.get('sample'):
        parts.append('<p class="sample">虚构示例</p>')
    if session.get('review_note'):
        parts.append(f'<p class="sample">{_safe(session["review_note"])}</p>')
    metadata = _dossier_metadata(session, stats)
    if metadata:
        parts.append('<dl class="header-meta">')
        parts.extend(f'<div><dt>{label}</dt><dd>{_safe(value)}</dd></div>' for label, value in metadata)
        parts.append('</dl>')
    parts.append('</header><nav class="section contents" aria-label="卷宗目录">')
    parts.extend(f'<a href="#{key}">{label}</a>' for key, label in sections)
    parts.append('</nav>')
    for key, label in sections:
        parts.append(f'<section class="section {key}" id="{key}"><h2>{label}</h2>')
        if key in GROUPS:
            list_type = 'ol' if key == 'events' else 'ul'
            parts.append(f'<{list_type} class="evidence">')
            for item in session[key]:
                refs = _source_html(item.get('refs', []), available)
                content = f'<p class="prose">{_safe(item["text"])}{refs}</p>'
                parts.append(f'<li><blockquote>{content}</blockquote></li>' if key == 'quotes' else f'<li>{content}</li>')
            parts.append(f'</{list_type}>')
        elif key == 'statistics':
            parts.append('<p class="prose">统计依据为日志中可识别的检定回执。</p>')
            parts.extend(_html_statistics(stats, available))
        elif key == 'investigators':
            for person in session[key]:
                parts.extend(_html_person(person, store, session.get('id'), available))
        elif key == 'source-log':
            parts.append('<p class="source-meta">' + ' · '.join(_safe(part) for part in _log_metadata(session)) + '</p>')
            for message in session['messages']:
                identifier = int(message['id'])
                speaker = _safe(message.get('speaker') or '未识别发言人')
                meta = ' · '.join(_safe(part) for part in _source_metadata(message))
                parts.append(f'<article class="log-entry" id="source-{identifier}"><header class="log-header">'
                             f'<a href="#source-{identifier}">#{identifier}</a><strong>{speaker}</strong><span>{meta}</span>'
                             f'</header><p class="prose">{_safe(message["text"])}</p></article>')
        else:
            refs = _source_html(session.get('sources', {}).get(key, []), available)
            parts.append(f'<p class="prose">{_safe(session[key])}{refs}</p>')
        parts.append('</section>')
    parts.append('<footer class="section footer"><span>泡泡档案馆</span><a href="#top">回到卷首</a></footer>'
                 '</main></body></html>')
    return '\n'.join(parts)
