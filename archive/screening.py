"""Build a projection from original messages and the dossier's reviewed excerpts."""
import base64
import hashlib
import io
import json
import re
import unicodedata
import zipfile
from collections import defaultdict
from pathlib import Path
from typing import Literal

from fastapi import UploadFile, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .exports import attachment
from .player_dossier import _index, _through, _module_data, _round_roster, _load_rounds, _lead_signal, SENSITIVE
from .providers import generate_image, validate_image, MAX_IMAGE_BYTES
from .parser import _CHECK_REPORT
from .npc import declarations as npc_declarations
from .store import keeper_only_names, key as normalized_name


class Cut(BaseModel):
    boundary: Literal['auto', 'split', 'merge'] = 'auto'
    title: str = ''
    adaptation: str = ''
    clue: str | None = None
    npc: str = ''
    audience: list[str] | None = None
    background: str = ''
    music: str = ''
    ambience: str = ''
    share: list[str] = Field(default_factory=list)


class Clip(BaseModel):
    start: str
    end: str
    title: str
    tags: str = ''
    note: str = ''


class Edits(BaseModel):
    unresolved_limits: list[str] = Field(default_factory=list)
    cuts: dict[str, Cut] = Field(default_factory=dict)
    clips: list[Clip] = Field(default_factory=list)
    recaps: dict[str, str] = Field(default_factory=dict)
    style: str = '写实水彩，低饱和色彩，电影光影'
    unlocked: list[str] = Field(default_factory=list)


class Save(BaseModel):
    revision: int
    edits: Edits
    guard: str | None = None
    audience_changes: list[str] | None = None


class Illustration(BaseModel):
    image_epoch: int | None = None
    prompt: str = Field(min_length=1, max_length=5000)
    consent: Literal[True]


def references(edits):
    for cut in edits.cuts.values():
        for digest in (cut.background, cut.music, cut.ambience):
            if digest:
                yield digest


def validate_archive(db):
    assets = set()
    for digest, mime, data in db.execute('SELECT * FROM screening_assets'):
        if hashlib.sha256(data).hexdigest() != digest or mime not in (
                'image/png', 'image/jpeg', 'image/webp', 'audio/mpeg', 'audio/ogg', 'audio/wav'):
            raise ValueError('放映室素材损坏。')
        assets.add(digest)
    for row in db.execute('SELECT edits FROM screenings'):
        if not set(references(Edits.model_validate_json(row[0]))) <= assets:
            raise ValueError('放映室素材缺失。')


def read_edits(db, module):
    row = db.execute('SELECT revision, edits FROM screenings WHERE module=?', (module,)).fetchone()
    return (row[0], Edits.model_validate_json(row[1])) if row else (0, Edits())


def edit_guard(module, edits):
    # Restoring another copy of the archive can reuse a numeric revision.
    data = json.dumps([module, edits.model_dump()], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()


def check_revision(module, revision, edits, expected, guard):
    if revision != expected or (guard is not None and guard != edit_guard(module, edits)):
        raise HTTPException(409, '回放或限阅已变化，请重新载入后核对。')


LIMIT_WARNING = '旧档案存在无法确定所属团次的限阅片段。请先恢复完整备份并校对分幕，暂不能分享或清除相关限制。'


def repair_audiences(db):
    """Rehome legacy restrictions in the caller's transaction, without grants."""
    from .store import portrait_module
    records = {module: (rev, Edits.model_validate_json(raw))
               for module, rev, raw in db.execute('SELECT module,revision,edits FROM screenings')}
    restricted = [(module, token, cut) for module, (_, edits) in records.items()
                  for token, cut in edits.cuts.items() if cut.audience is not None]
    if not restricted:
        return
    wanted = {token for _, token, _ in restricted}
    owners = defaultdict(set)
    modules = {name if portrait_module(name) else '@session:'+sid
               for sid, name in db.execute("SELECT id,json_extract(document,'$.module') FROM sessions")}
    for module in modules:
        # Use the same unfiltered frame numbering as the editor, including
        # continuations and dice receipts. No images or player exports are built.
        for frame in frames(db, module, rounds(db, module), Edits(), 'keeper', ''):
            if frame['id'] in wanted:
                owners[frame['id']].add((module, frame['sid']))
    dirty = set()
    unknown = defaultdict(list)
    for source, token, cut in restricted:
        if len(owners[token]) != 1:
            unknown[source].append(token)
            continue
        target, sid = next(iter(owners[token]))
        if source == target:
            continue
        if target not in records:
            records[target] = (0, Edits())
        previous = records[source][1]
        dest = records[target][1]
        local = dest.cuts.setdefault(token, Cut(boundary=cut.boundary))
        local.audience = sorted(limited_audience(cut.audience, local))
        # Keep target edits intact. Do not copy any media, sharing grants,
        # unlocks or old module-wide settings to the destination.
        cut.audience = None
        if cut == Cut(boundary=cut.boundary):
            previous.cuts.pop(token)
        previous.unlocked = [s for s in previous.unlocked if s != sid]
        dirty.update((source, target))
    for module, (rev, edits) in records.items():
        unresolved = sorted(unknown[module])
        if module in dirty or edits.unresolved_limits != unresolved:
            edits.unresolved_limits = unresolved
            db.execute('INSERT OR REPLACE INTO screenings VALUES(?,?,?)',
                       (module, rev+1, edits.model_dump_json()))


def visibility_edits(db, module):
    """Fail closed for restrictions stranded under a former module by RC3.

    Frame IDs include the session ID. Only import audience limits, never
    another module's text, assets or decryption grants into the projection.
    """
    if db.execute("SELECT 1 FROM screenings WHERE json_array_length(edits,'$.unresolved_limits')>0 LIMIT 1").fetchone():
        raise ValueError(LIMIT_WARNING)
    _, edits = read_edits(db, module)
    for token, raw in db.execute("""
        SELECT c.key, json_extract(c.value,'$.audience')
        FROM screenings s, json_each(s.edits,'$.cuts') c
        WHERE s.module<>? AND json_type(c.value,'$.audience')='array'""", (module,)):
        cut = edits.cuts.setdefault(token, Cut())
        cut.audience = sorted(limited_audience(json.loads(raw), cut))
    return edits


def rounds(db, module):
    if not re.fullmatch(r'@session:[0-9a-f]{32}', module):
        return _index(db, module)
    sid = module.split(':')[1]
    row = db.execute('SELECT document,created FROM sessions WHERE id=?', (sid,)).fetchone()
    if not row:
        raise KeyError(sid)
    doc = json.loads(row['document'])
    from .store import portrait_module
    if portrait_module(doc.get('module')):
        raise ValueError('该团次已经归入模组，请从模组重新打开。')
    return [dict(id=sid, title=doc['title'], date=doc['date'], created=row['created'], round=1)]


def movie_title(module):
    return '单团回放' if module.startswith('@session:') else module


def attach_single(db, sid, module):
    """Keep manual work when a previously unnamed import gains a module."""
    source = '@session:' + sid
    if not module or module in ('未知', source):
        return
    rev, incoming = read_edits(db, source)
    if rev:
        revision, target = read_edits(db, module)
        target.cuts.update(incoming.cuts)
        target.clips.extend(incoming.clips)
        target.recaps.update(incoming.recaps)
        if not revision:
            target.style = incoming.style
        db.execute('INSERT OR REPLACE INTO screenings VALUES(?,?,?)',
                   (module, revision + 1, target.model_dump_json()))
        db.execute('DELETE FROM screenings WHERE module=?', (source,))
    db.execute('UPDATE OR REPLACE screening_progress SET module=? WHERE module=?', (module, source))


def move_round(db,sid,source,target):
    """Move only this session's edits. Never carry a module-wide unlock to the destination."""
    from .store import portrait_module
    if not portrait_module(source) or source==target:
        return
    target=target if portrait_module(target) else '@session:'+sid
    rev,edits=read_edits(db,source)
    if not rev:
        return
    ids={r['id'] for r in frames(db,source,rounds(db,source),edits,'keeper',sid)}
    revision,dest=read_edits(db,target)
    if not revision:
        dest.style=edits.style
    for token in ids.intersection(edits.cuts):
        dest.cuts[token]=edits.cuts.pop(token)
    if sid in edits.recaps:
        dest.recaps[sid]=edits.recaps.pop(sid)
    edits.unlocked=[k for k in edits.unlocked if k!=sid]
    moved=[c for c in edits.clips if c.start in ids and c.end in ids]
    edits.clips=[c for c in edits.clips if c not in moved]
    dest.clips.extend(moved)
    db.execute('UPDATE screenings SET revision=?,edits=? WHERE module=?',(rev+1,edits.model_dump_json(),source))
    db.execute('INSERT OR REPLACE INTO screenings VALUES(?,?,?)',(target,revision+1,dest.model_dump_json()))
    db.executemany('UPDATE OR REPLACE screening_progress SET module=? WHERE module=? AND frame=?',
                   [(target,source,k) for k in ids])


def drop_round(db,store,sid,module):
    from .store import portrait_module
    module=module if portrait_module(module) else '@session:'+sid
    rev,edits=read_edits(db,module)
    if not rev:
        return
    ids={r['id'] for r in frames(db,module,rounds(db,module),edits,'keeper',sid)}
    before=set(references(edits))
    edits.cuts={k:v for k,v in edits.cuts.items() if k not in ids}
    edits.clips=[c for c in edits.clips if c.start not in ids and c.end not in ids]
    edits.recaps.pop(sid,None)
    edits.unlocked=[x for x in edits.unlocked if x!=sid]
    db.execute('UPDATE screenings SET revision=?,edits=? WHERE module=?',(rev+1,edits.model_dump_json(),module))
    db.executemany('DELETE FROM screening_progress WHERE module=? AND frame=?',[(module,k) for k in ids])
    for raw, in db.execute('SELECT edits FROM screenings'):
        before.difference_update(references(Edits.model_validate_json(raw)))
    before.difference_update(k for k, in db.execute("SELECT json_extract(document,'$._cover') FROM sessions"))
    db.executemany('DELETE FROM screening_assets WHERE digest=?',[(k,) for k in before])


def data_uri(mime, data):
    return 'data:' + mime + ';base64,' + base64.b64encode(data).decode('ascii')


def add_asset(store, mime, data):
    digest = hashlib.sha256(data).hexdigest()
    with store.connect() as db:
        db.execute('INSERT OR IGNORE INTO screening_assets VALUES(?,?,?)', (digest, mime, data))
    return digest


PLACE = re.compile(r'【(?:地点|场景)[：:]([^】]+)】|(?:来到|抵达|走进|进入|转到|回到)([^，。！？、\s]{2,14})'
                   r'|(码头|钟楼|地窖|图书馆|旅馆|车站|医院|教堂|地下室|警局|酒馆|庄园|街道|码头仓库)')
TIME = re.compile(r'【时间[：:]([^】]+)】|(?:次日|翌日|第二天|清晨|凌晨|上午|中午|午后|下午|傍晚|晚上|深夜|午夜|黄昏|夜幕降临|几小时后)(?:[零一二三四五六七八九十两\d]+点半?)?')
STATUS = re.compile(r'临时疯狂|不定性疯狂|永久疯狂|陷入疯狂|重伤|死亡|牺牲|退场|撕卡|存活')
TURN = re.compile(r'突然|真相|原来|竟然|终于|结局|收团|本次到这里|牺牲|死亡|退场|撕卡')
OBJECT = re.compile(r'铜牌|钥匙|讣告|信封|信件|日记|照片|地图|录音|账本|怀表|手稿|徽章|证词|旧报|档案|密信')
NPC_INTRO = re.compile(r'(?:名叫|自称)([\u4e00-\u9fff]{2,5})(?:的|[，。])')


def match_label(pattern, text):
    match = pattern.search(text)
    return next((v for v in match.groups() if v), match[0]) if match else ''


def npc_label(text, keeper):
    # Only the already filtered excerpt may supply labels for player exports.
    for name, quote in npc_declarations(text):
        if keeper or quote.startswith('【'):
            return name
    return match_label(NPC_INTRO, text)


def display_names(db, sid):
    return dict(db.execute("""SELECT i.id,json_extract(i.profile,'$.name')
        FROM investigators i JOIN appearances a ON a.investigator_id=i.id
        WHERE a.session_id=?""",(sid,)))


def frame_id(sid, line, position, raw):
    return hashlib.sha256(f"{sid}/{line}/{position}/{raw}".encode()).hexdigest()[:24]


def limited_audience(audience, cut):
    if cut is None or cut.audience is None:
        return audience
    return set(audience).intersection(cut.audience)


def frames(db, module, sessions, edits, view, only, lead_items=None):
    full = view in ('keeper', 'unlocked')
    for people, session, items, doc in _module_data(db, module, sessions):
        sid = session['id']
        if only and only != sid:
            continue
        messages = json.loads(db.execute('SELECT parsed FROM sessions WHERE id=?', (sid,)).fetchone()[0])['messages']
        keeper_names = keeper_only_names(messages)
        for host_record in doc.get('_manual_hosts',{}).values():
            keeper_names.update(host_record['names'])
        aliases = defaultdict(set)
        # Public and player views must not learn names from later sessions.
        labels = display_names(db,sid)
        names = labels.copy() if view=='keeper' else {}
        for pid, pairs in _round_roster(db, sid, messages):
            for name, player in pairs:
                names.setdefault(pid, name)
                if name == labels.get(pid):
                    names[pid] = name
                for alias in (name, player):
                    if alias:
                        aliases[normalized_name(alias)].add(pid)
        def identity(value):
            matches = aliases.get(normalized_name(value), set())
            return next(iter(matches)) if len(matches) == 1 else ''
        parts = defaultdict(list)
        for item in items:
            parts[item['source']['ref']].append(item)
        quotes = {ref for entry in doc.get('quotes', []) for ref in entry.get('refs', [])}
        events = {ref: entry['text'] for entry in doc.get('events', []) for ref in entry.get('refs', [])}
        location = clock = ''
        first = True
        failures = 0
        for msg in messages:
            if msg['kind'] == 'ooc':
                continue
            ref = msg['id']
            rows = []
            if msg['kind'] == 'story':
                for item in parts[ref]:
                    rows.append((item['source']['text'], item['excerpt'], set(item['investigators']), item, None))
                if not rows and full and not re.fullmatch(r'【在场[：:][^】]+】|我(?:扮演|饰演)[^。！？]{1,40}[。]?', msg['text']):
                    rows.append((msg['text'], '', set(), {}, None))
            reports = list(_CHECK_REPORT.finditer(unicodedata.normalize('NFKC', msg['text']))) if msg.get('checks') else []
            for number, check in enumerate(msg.get('checks', [])):
                owner = identity(check['character'])
                receipt = reports[number][0].strip() if number < len(reports) else ''
                notation = re.search(r'(?i)(D100|[BP]\d{1,2})\s*=', receipt)
                check = dict(check, dice=notation[1] if notation else '')
                rows.append((msg['text'], receipt, {owner} if owner else set(), {}, check))
            if msg.get('changes') and not rows:
                rows.append((msg['text'], '', set(), {}, None))
            for pos, (raw, excerpt, audience, item, check) in enumerate(rows):
                token = frame_id(sid, msg['line'], pos, raw)
                cut = edits.cuts.get(token) or Cut()
                audience = limited_audience(audience, cut)
                if not full:
                    allowed = (cut.audience is None and bool(people) and not SENSITIVE.search(raw) and not check
                               and all(p['id'] in audience for p in people)
                               if view == 'public' else view in audience)
                    if not allowed or not excerpt:
                        continue
                text = raw if full else excerpt
                if lead_items is not None and item:
                    # Keep private review metadata server-side. Only visible frames
                    # participate in the same question matching used by dossiers.
                    lead_items[token] = dict(item, frame=token)
                actor = identity(check['character'] if check else msg.get('character')) or identity(msg['speaker'])
                host = (normalized_name(check['character']) in keeper_names if check
                        else msg['role'] == 'keeper')
                if host or (msg['role']=='dice' and not check):
                    actor = ''
                if not full and actor not in audience:
                    actor = ''
                speaker = names.get(actor, '') or (msg['speaker'] if full and msg['role'] not in ('keeper','dice') else '')
                if check and not speaker:
                    speaker = check['character']
                kind = '旁白' if msg['role'] == 'keeper' else '对话'
                if check:
                    kind = '检定'
                elif msg['kind'] != 'story':
                    kind = '状态'
                elif not host and re.match(r'[#＃*＊]|(?:我|他|她)(?:把|向|走|拿|推|跑|用|将|看|摸|打开|抬)', text):
                    kind = '动作'
                place = match_label(PLACE, re.sub('《[^》]*》', '', text)) if kind == '旁白' else ''
                time = match_label(TIME, text) if kind == '旁白' else ''
                if '离开' in text and '来到' not in text:
                    place = ''
                split = bool(place and place != location or time and time != clock or '【场景' in text)
                boundary = first or cut.boundary == 'split' or (cut.boundary == 'auto' and split)
                location, clock = place or location, time or clock
                first = False
                result = check['result'] if check else ''
                if check:
                    failures = failures + 1 if '失败' in result else 0
                status = STATUS.findall(text)
                if full:
                    for change in msg.get('changes', []):
                        detail = change['character'] + ' ' + change['type'].upper()
                        if change['delta'] is not None:
                            detail += f" {change['delta']:+d}"
                        if change['value'] is not None:
                            detail += f" → {change['value']}"
                        status.append(detail)
                clue = item.get('topic', '') if item.get('kind') in ('open', 'clue', 'closed', 'resolved') and text == raw else ''
                signal = _lead_signal(text)
                clue = clue or (signal[1][1] if signal else '') or match_label(OBJECT, text)
                if full and cut.clue is not None:
                    clue = cut.clue
                highlight = ('连续失败' if failures >= 2 else '') + (result if result in ('大成功', '大失败') else '')
                if not highlight:
                    highlight = ('经典台词' if (full and ref in quotes or '“' in text and kind == '对话')
                                 else '剧情转折' if TURN.search(text) or status else '')
                yield dict(id=token, sid=sid, round=session['round'], ref=ref, line=msg['line'],
                           source=msg['speaker'] if full else speaker, resolved=item.get('kind') == 'resolved' or bool(signal and signal[0]=='clue'),
                           text=text, speaker='' if host else speaker, actor=actor, kind=kind, check=check, host=host,
                           title=(cut.title if full else '') or location or (session['title'] if full else f"第 {session['round']} 团"),
                           intro=text[:80], place=location, time=clock or msg.get('time', ''), logged=msg['time'], split=boundary,
                           status=status, clue=clue, highlight=highlight, npc=(cut.npc if full else '') or npc_label(text, host),
                           adaptation=(cut.adaptation or (events.get(ref, '') if not doc.get('sample') else '')) if full else '',
                           adapted_by=('人工' if cut.adaptation else 'AI') if full else '',
                           pending=item.get('kind') == 'open' or '未知' in text)


def recap_summary(rows):
    clues, pending, states = {}, {}, {}
    for row in rows:
        clue = row['clue']
        if row['pending']:
            pending[clue or row['id']] = row['text'][:90]
        if row['resolved']:
            pending.pop(clue, None)
        if clue and not row['pending']:
            clues[clue] = None
        for state in row['status']:
            stat = re.search(r'(SAN|HP)', state)
            key = state[:stat.end()] if stat else row['speaker'] or state
            states[key] = state
    return [line for line in [
        '调查员 · ' + '，'.join(states.values()) if states else '',
        '已获线索 · ' + '、'.join(clues) if clues else '',
        '待查 · ' + ' / '.join(pending.values()) if pending else '',
        '上次停在 · ' + (rows[-1]['place'] or rows[-1]['time']) + '　' + rows[-1]['text'][:100]
    ] if line]


def project(db, store, module, view='keeper', through='', only='', mode='story', start='', end='', *, focus=None):
    sessions = _through(rounds(db, module), through)
    edits = visibility_edits(db, module) if view not in ('keeper','unlocked') else read_edits(db,module)[1]
    if view == 'unlocked' and any(s['id'] not in edits.unlocked for s in sessions):
        raise ValueError('请先授权截至所选团次的结团解密。')
    if mode == 'recap':
        only = only or sessions[-1]['id']
    lead_items = {}
    rows = list(frames(db, module, sessions, edits, view, only, lead_items))
    from .player_dossier import _track_leads, _item_ref
    _, prior = _track_leads(lead_items.values())
    by_id = {row['id']:row for row in rows}
    for token,item in lead_items.items():
        row = by_id[token]
        earlier = prior.get(_item_ref(item))
        if earlier:
            question = by_id[earlier['frame']]
            row['answered'] = question['id']
            row['clue'] = row['clue'] or question['clue'] or question['text']
            row['resolved'] = True
        elif item['kind'] != 'resolved' and row['resolved']:
            row['resolved'] = False
    if mode == 'clip':
        ids = [r['id'] for r in rows]
        if start not in ids or end not in ids or ids.index(start) > ids.index(end):
            raise ValueError('片段起止点不在当前视角或顺序有误。')
        rows = rows[ids.index(start):ids.index(end)+1]
        rows[0]['split'] = True
    if mode == 'recap' and rows:
        summary = recap_summary(rows)
        def weight(i):
            row = rows[i]
            return (i == len(rows)-1, bool(row['status'] or row['pending']), bool(row['check']),
                    bool(row['clue']), bool(row['highlight']), row['split'], i)
        selected = sorted(sorted(range(len(rows)), key=weight, reverse=True)[:10])
        rows = [rows[i] for i in selected]
        rows[0]['split'] = True
        rows[-1]['summary'] = summary
        if view == 'keeper' and edits.recaps.get(only):
            rows[0]['adaptation'] = edits.recaps[only]
            rows[0]['adapted_by'] = '人工'
    assets = {}
    portraits = {}
    cast_keys = {}
    for row in rows:
        pid, sid = row.pop('actor'), row['sid']
        if focus is not None:
            row['_focus'] = pid == focus
        if pid:
            # Use a projection-local key. Never serialize the internal investigator id.
            row['castKey'] = cast_keys.setdefault((sid,pid),str(len(cast_keys)+1))
        if pid and (view in ('keeper', 'unlocked', pid) or view in edits.cuts.get(row['id'], Cut()).share):
            pair = (sid, pid)
            if pair not in portraits:
                version = store._portrait_assignments(db, pid, sid).get(sid)
                portrait = db.execute('SELECT mime,data FROM portrait_versions WHERE id=? AND investigator_id=?',
                                      (version, pid)).fetchone()
                if portrait and version not in assets:
                    assets[version] = data_uri(*portrait)
                portraits[pair] = version if portrait else ''
            row['portrait'] = portraits[pair]
        cut = edits.cuts.get(row['id'])
        if cut and (view in ('keeper', 'unlocked') or view in cut.share):
            for field in ('background', 'music', 'ambience'):
                digest = getattr(cut, field)
                if digest:
                    row[field] = digest
                    if digest not in assets:
                        assets[digest] = data_uri(*db.execute('SELECT mime,data FROM screening_assets WHERE digest=?',
                                                              (digest,)).fetchone())
    return dict(module=movie_title(module), mode=mode, rows=rows, assets=assets)


def preview_digest(movie):
    digest = hashlib.sha256()
    for row in movie['rows']:
        digest.update(json.dumps(row, ensure_ascii=False, sort_keys=True).encode())
    return digest.hexdigest()


def playback_digest(movie, *selection):
    # Two players can currently see the same text. A preview still belongs to
    # one recipient and one selected time range, including the reviewed media.
    content = json.dumps([selection, movie['module'], preview_digest(movie)], ensure_ascii=False)
    digest = hashlib.sha256(content.encode())
    for key, asset in sorted(movie['assets'].items()):
        digest.update(key.encode())
        digest.update(hashlib.sha256(asset.encode()).digest())
    return digest.hexdigest()


def template_text():
    root = Path(__file__).resolve().parent.parent / 'frontend'
    template = root / 'public' / 'screening.html'
    if not template.exists():
        template = root / 'dist' / 'screening.html'
    return template.read_text('utf-8')


def render(movie):
    payload = json.dumps(movie, ensure_ascii=False, separators=(',', ':')).replace('<', r'\u003c')
    return template_text().replace('/*MOVIE*/null', payload)


def register_screening(app, store, service):
    base = '/api/screening'

    @app.get(base + '/template')
    def template():
        return template_text()

    @app.put(base + '/progress')
    def remember(module: str, scope: str, frame: str):
        with store.connect() as db:
            db.execute('INSERT OR REPLACE INTO screening_progress VALUES(?,?,?)', (module, scope, frame))

    @app.delete(base)
    def reset(module: str, revision: int, guard: str | None = None):
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            current, previous = read_edits(db, module)
            check_revision(module, current, previous, revision, guard)
            repair_audiences(db)
            current, edits = read_edits(db, module)
            if edits.unresolved_limits:
                db.commit()  # Preserve the sharing block even when reset is refused.
                raise ValueError(LIMIT_WARNING)
            if current != revision and any(c.audience is not None and
                    (k not in previous.cuts or previous.cuts[k].audience != c.audience)
                    for k,c in edits.cuts.items()):
                db.commit()
                raise HTTPException(409, '发现其他模组遗留的限阅记录，请重新打开档案核对后再重建。')
            db.execute('DELETE FROM screening_progress WHERE module=?', (module,))
            # Rebuilding scenes is not permission to publish their source lines.
            # Preserve both named audiences and explicit keeper-only [] limits.
            limits = {key: Cut(audience=cut.audience) for key, cut in edits.cuts.items()
                      if cut.audience is not None}
            if limits:
                db.execute('UPDATE screenings SET revision=?, edits=? WHERE module=?',
                           (current + 1, Edits(cuts=limits).model_dump_json(), module))
            else:
                db.execute('DELETE FROM screenings WHERE module=?', (module,))

    @app.get(base)
    def library(module: str):
        with store.connect() as db:
            sessions = rounds(db, module)
            people, _ = _load_rounds(db, module, sessions)
            labels={}
            for s in sessions:
                labels.update(display_names(db,s['id']))
            for person in people:
                person['name']=labels.get(person['id']) or person['name']
            revision, edits = read_edits(db, module)
            size = db.execute('SELECT coalesce(sum(length(data)),0) FROM screening_assets').fetchone()[0]
            return dict(sessions=sessions, people=people, revision=revision, edits=edits, size=size,
                        guard=edit_guard(module, edits))

    @app.put(base)
    def save(module: str, body: Save):
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            sessions = rounds(db, module)
            revision, prior = read_edits(db, module)
            check_revision(module, revision, prior, body.revision, body.guard)
            if prior.unresolved_limits:
                raise ValueError(LIMIT_WARNING)
            limits = {key for edits in (prior,body.edits) for key,cut in edits.cuts.items()
                      if cut.audience is not None}
            if body.audience_changes is not None:
                for key in limits.difference(body.audience_changes):
                    old = prior.cuts.get(key)
                    new = body.edits.cuts.get(key)
                    if (old and old.audience) != (new and new.audience):
                        raise HTTPException(409, '保存会改变未选中原句的限阅，请重新载入后校对。')
            if limits:
                limits.difference_update(r['id'] for r in frames(db,module,sessions,prior,'keeper',''))
                if limits:
                    repair_audiences(db)
                    db.commit()
                    raise HTTPException(409, '限阅片段与当前模组不一致，请刷新后重新校对。')
            body.edits.unresolved_limits = []
            for digest in set(references(body.edits)):
                if not db.execute('SELECT 1 FROM screening_assets WHERE digest=?', (digest,)).fetchone():
                    raise ValueError('素材已清理，请重新上传。')
            db.execute('INSERT OR REPLACE INTO screenings VALUES(?,?,?)',
                       (module, revision+1, body.edits.model_dump_json()))
        return revision+1

    @app.get(base + '/play')
    def playback(module: str, view: str = 'keeper', through: str = '', only: str = '',
                 mode: Literal['story', 'clip', 'recap'] = 'story', start: str = '', end: str = '',
                 download: bool = False, scope: str = '', preview: str = '', guard: str | None = None):
        with store.connect() as db:
            if guard is not None and guard != edit_guard(module, read_edits(db, module)[1]):
                raise HTTPException(409, '回放校对或限阅已变化，请重新载入。')
            movie = project(db, store, module, view, through, only, mode, start, end)
            fingerprint = playback_digest(movie, module, view, through, only, mode, start, end)
            if download and preview and preview != fingerprint:
                raise HTTPException(409, '回放内容已有变化，请重新预览后再导出。')
            if not download:
                movie['preview'] = fingerprint
                saved = db.execute('SELECT frame FROM screening_progress WHERE module=? AND scope=?',
                                   (module, scope)).fetchone()
                if saved and any(row['id'] == saved[0] for row in movie['rows']):
                    movie['resume'] = saved[0]
        if download:
            warning = '守密人完整版 · 请勿公开' if view=='keeper' else '结团解密版 · 含秘密' if view=='unlocked' else ''
            if warning:
                movie['module']=warning+' · '+movie['module']
            return Response(render(movie), media_type='text/html', headers={'Content-Disposition': attachment(movie['module']+'.html')})
        return movie

    @app.get(base + '/batch')
    def batch(module: str, through: str = '', only: str = '',review:bool=False,token:str=''):
        from .sharing import collection
        with store.connect() as db:
            sessions = _through(rounds(db, module), through)
            people, _ = _load_rounds(db, module, sessions)
            def members():
                for index, person in enumerate(people, 1):
                    movie = project(db, store, module, person['id'], through, only)
                    name = re.sub(r'[^\w.-]', '_', person['name'])
                    yield f'{index}-{name}.html', render(movie)
            return collection(members(),movie_title(module)+'-玩家回放.zip',review,token)

    @app.post(base + '/assets')
    def upload(file: UploadFile):
        data = file.file.read(MAX_IMAGE_BYTES+1)
        if not data or len(data) > MAX_IMAGE_BYTES:
            raise ValueError('素材为空或超过大小限制。')
        if data.startswith((b'ID3', b'\xff\xfb', b'\xff\xf3', b'\xff\xf2')):
            mime = 'audio/mpeg'
        elif data.startswith(b'OggS'):
            mime = 'audio/ogg'
        elif data.startswith(b'RIFF') and data[8:12] == b'WAVE':
            mime = 'audio/wav'
        else:
            mime = validate_image(data)
        return dict(digest=add_asset(store, mime, data), mime=mime)

    @app.post(base + '/illustrate')
    def illustrate(body: Illustration):
        settings, secret = service.configured('image')
        if body.image_epoch is not None:
            service.check_image(body.image_epoch)
        data, mime, usage = generate_image(settings, secret, body.prompt, None)
        return dict(digest=add_asset(store, mime, data), usage=usage)

    @app.delete(base + '/unused')
    def clean():
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            used = set()
            for entry in db.execute('SELECT edits FROM screenings'):
                used.update(references(Edits.model_validate_json(entry[0])))
            used.update(k for k, in db.execute("SELECT json_extract(document,'$._cover') FROM sessions"))
            unused = {r[0] for r in db.execute('SELECT digest FROM screening_assets')} - used
            db.executemany('DELETE FROM screening_assets WHERE digest=?', [(d,) for d in unused])
            return len(unused)

