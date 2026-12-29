"""Read-only import plans and transactional confirmation of the chosen cuts."""

from hashlib import sha256
from itertools import zip_longest
from typing import Annotated

from pydantic import BaseModel, Field, TypeAdapter

from .parser import parse_log
from .player_dossier import _index
from .store import portrait_module, IMPORT_CONTINUATION, Busy, _content_digest, _matching_exports, _normalized_log, encode, key, known


SourceId = Annotated[str, Field(min_length=1, max_length=80)]
Sources = Annotated[list[SourceId | None], Field(max_length=20)]
source_list = TypeAdapter(Sources)


class ImportPlan(BaseModel):
    token: Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]
    choices: Sources
    sources: Sources = Field(default_factory=list)


def _excerpt(message):
    if message is None:
        return None
    return {field: message[field] for field in ('speaker', 'text', 'line', 'time')}


def _signature(message):
    if message is None:
        return None
    return message['speaker'], message['time'], '\n'.join(line.rstrip(' \t') for line in message['text'].split('\n'))


def _raw_difference(old, new):
    if old is None or new is None:
        return None
    for number, (before, after) in enumerate(zip(old.splitlines(), new.splitlines()), 1):
        if before != after:
            return {'number': number, 'unit': 'line',
                    'old': {'text': before, 'line': number, 'speaker': '', 'time': ''},
                    'new': {'text': after, 'line': number, 'speaker': '', 'time': ''}}
    return None


def _ancestry(rows, continuations):
    hidden = set()
    for identifier in continuations:
        ancestor = rows[identifier]['predecessor']
        while ancestor in rows and ancestor not in hidden:
            hidden.add(ancestor)
            ancestor = rows[ancestor]['predecessor']
    return hidden


def _archived_openings(rows):
    openings = {}
    for identifier in rows:
        current = identifier
        chain = set()
        while current not in openings and current not in chain:
            chain.add(current)
            predecessor = rows[current]['predecessor']
            if predecessor not in rows:
                break
            current = predecessor
        opening = openings.get(current, (rows[current]['speaker'], key(rows[current]['opening'])))
        openings.update(dict.fromkeys(chain, opening))
    return openings


def _clear_transcript(parsed):
    """A few unsigned lines in a long chat are a reading note, not an import decision."""
    q = parsed['quality']
    return (q['format'] in ('angle', 'qq', 'inline') and q['speakers'] >= 2
            and q['messages'] >= 30 and q['unmatched'] * 10 <= q['messages']
            and len(parsed['warnings']) == int(q['unmatched'] > 0))


def _body_index(messages):
    # Ignore timestamp and speaker changes when checking for a revised export.
    words = [body for item in messages if (body := key(item['text']))]
    return set(words), {tuple(words[i:i+5]) for i in range(len(words)-4)}


def _distinct_stories(current, prior):
    # Common filenames and a short bot greeting are weak evidence. Keep a
    # review for sparse/repetitive logs, shared passages or material overlap.
    texts, runs = current
    old_texts, old_runs = prior
    smaller = min(len(texts), len(old_texts))
    return (smaller >= 30 and len(texts & old_texts) * 10 < smaller
            and runs.isdisjoint(old_runs))


def _candidates(db, rows, openings, round_numbers, normalized, filename, raw, messages, selected,
                *, compare_stories=False):
    exact = dict(_matching_exports(db, normalized))
    valid = {}
    for identifier, after_line in exact.items():
        if selected is not None and identifier != selected:
            continue
        tail = parse_log(raw, after_line=after_line)
        if skipped := tail.get('skipped_messages'):
            valid[identifier] = skipped, after_line

    hidden = _ancestry(rows, valid)
    first = messages[0] if messages else None
    candidates = []
    distinct = 0
    current = None
    for identifier, row in rows.items():
        if selected is not None:
            if identifier != selected:
                continue
        else:
            opening_matches = first and first['speaker'] and (first['speaker'], key(first['text'])) == openings[identifier]
            if identifier in hidden or (identifier not in exact and not opening_matches and key(filename) != key(row['filename'])):
                continue
        module = row['module']
        if portrait_module(module) and module not in round_numbers:
            round_numbers[module] = {entry['id']: entry['round'] for entry in _index(db, module)}
        entry = {'id': identifier, 'title': row['title'] or row['filename'], 'module': module,
                 'round': round_numbers.get(module, {}).get(identifier), 'can_continue': identifier in valid}
        if identifier in valid:
            common, _ = valid[identifier]
            entry.update(common_messages=common, new_messages=len(messages) - common,
                         matching=_excerpt(messages[common - 1]), first_new=_excerpt(messages[common]))
        else:
            old_raw = db.execute('SELECT raw FROM sessions WHERE id=?', (identifier,)).fetchone()[0]
            prior = parse_log(old_raw)
            old_messages = prior['messages']
            if compare_stories and _clear_transcript(prior):
                if current is None:
                    current = _body_index(messages)
                if _distinct_stories(current, _body_index(old_messages)):
                    distinct += 1
            common = 0
            for old, new in zip_longest(old_messages, messages):
                if old is None:
                    break
                if _signature(old) != _signature(new):
                    entry['difference'] = {'number': common + 1, 'old': _excerpt(old), 'new': _excerpt(new)}
                    break
                common += 1
            if 'difference' not in entry and (difference := _raw_difference(_normalized_log(old_raw), normalized)):
                entry['difference'] = difference
            entry.update(common_messages=common, matching=_excerpt(messages[common - 1]) if common else None)
        candidates.append(entry)
    candidates.sort(key=lambda entry: (entry['id'] != selected, not entry['can_continue'], -entry['common_messages']))
    return candidates, valid, distinct


def _prepare(store, db, payloads, sources, *, quick=False):
    if sources and len(sources) != len(payloads):
        raise ValueError('文件与核对来源数量不一致。')
    rows = {row['id']: row for row in db.execute('''
        SELECT id, filename, json_extract(document, '$.title') AS title,
               json_extract(document, '$.module') AS module,
               json_extract(document, ?) AS predecessor,
               json_extract(parsed, '$.messages[0].speaker') AS speaker,
               json_extract(parsed, '$.messages[0].text') AS opening
        FROM sessions WHERE messages_count > 0 ORDER BY created DESC, id DESC
    ''', (f'$.{IMPORT_CONTINUATION}.from_session_id',))}
    entries, prepared, fingerprints = [], [], []
    seen, round_numbers = set(), {}
    openings = _archived_openings(rows)
    normalized_uploads = []
    warning = None
    for (filename, raw), selected in zip(payloads, sources or [None] * len(payloads)):
        if selected is not None and selected not in rows:
            raise Busy('所选来源已变化，请重新核对。')
        normalized = _normalized_log(raw)
        digest = _content_digest(raw, normalized)
        duplicate = store._existing_import(db, digest)
        entry = {'filename': filename, 'kind': 'duplicate', 'proposed_source': None, 'candidates': []}
        cuts = {}
        if duplicate or digest in seen:
            entry['duplicate_id'] = duplicate
            normalized_uploads.append(None)
        else:
            parsed = parse_log(raw)
            messages = parsed['messages']
            clear = quick and normalized is not None and _clear_transcript(parsed)
            if quick:
                quality = parsed['quality']
                # A plain "标题：内容" note also looks like a one-speaker transcript.
                doubtful = (quality['format']=='inline' and quality['speakers']==1
                            and all(m['role']=='unknown' for m in messages) and not quality['dice'])
                if not messages or (parsed['warnings'] and not clear) or not quality['speakers'] or doubtful:
                    warning = '还不能确定这是跑团日志。请核对文件，再决定是否保存在本机。'
            candidates, valid, distinct = _candidates(db, rows, openings, round_numbers, normalized, filename,
                                                       raw, messages, selected, compare_stories=clear)
            cuts = {item['id']: valid[item['id']][1] for item in candidates if item['can_continue']}
            # Preserve every candidate in manual review and its confirmation token.
            # Only a verified, full raw prefix may skip messages.
            possible = len(candidates) - distinct
            entry.update(total_messages=len(messages), candidates=candidates, kind='review' if possible else 'new')
            if selected in cuts or (selected is None and possible == 1 and cuts):
                entry.update(kind='continue', proposed_source=selected or next(iter(cuts)))
            normalized_uploads.append(normalized)
        seen.add(digest)
        entries.append(entry)
        prepared.append((digest, cuts))
        fingerprints.append(sha256(raw).hexdigest())
    for index, parent in enumerate(normalized_uploads):
        if not parent:
            continue
        for other, child in enumerate(normalized_uploads):
            if child and len(child) > len(parent) and child.startswith(parent) and child[len(parent)] == '\n':
                for entry in (entries[index], entries[other]):
                    entry.update(kind='review', proposed_source=None,
                                 warning='同批文件包含重叠的累计历史。逐份确认范围；按顺序续导可拆开提交。')
    token = sha256(encode([entries, fingerprints, sources]).encode()).hexdigest()
    preview = {'token': token, 'files': entries}
    if warning:
        preview['warning'] = warning
    return preview, prepared


def open_local_log(store, payload):
    """One clear TXT can be opened directly. Never enqueue inference here."""
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        preview, prepared = _prepare(store, db, [payload], [], quick=True)
        entry = preview['files'][0]
        if entry['kind'] == 'review' or 'warning' in preview:
            return {'review': preview, 'warning': preview.get('warning', '')}
        if entry['kind'] == 'duplicate':
            return {'opened': {'id': entry['duplicate_id'], 'duplicate': True}}
        digest, cuts = prepared[0]
        previous = entry['proposed_source']
        return {'opened': store._write_import(db, *payload, digest, previous,
                                              cuts.get(previous, 0), reviewed=True)}


def preview_imports(store, payloads, sources):
    with store.connect() as db:
        db.execute('BEGIN')
        preview, _ = _prepare(store, db, payloads, sources)
        return preview


def confirm_imports(store, payloads, plan, *, module='',identities=None):
    if len(plan.choices) != len(payloads):
        raise ValueError('请为每份日志确认导入方式。')
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        preview, prepared = _prepare(store, db, payloads, plan.sources)
        if preview['token'] != plan.token:
            raise Busy('档案或文件已变化，请重新核对后导入。')
        if any(choice is not None and choice not in cuts for choice, (_, cuts) in zip(plan.choices, prepared)):
            raise ValueError('所选来源无法接续，可按独立团次导入。')
        return [store._write_import(db, name, raw, digest, choice, cuts.get(choice, 0), reviewed=True,module=module,identities=identities)
                for (name, raw), (digest, cuts), choice in zip(payloads, prepared, plan.choices)]
