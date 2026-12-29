"""Build player-facing dossiers from scoped transcript excerpts."""

import html
import io
import json
import re
from collections import defaultdict
from hashlib import sha256
from typing import Annotated, Literal
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .analysis import is_story_evidence
from .exports import STYLE, attachment
from .memoir import _calendar_date,_order
from .store import portrait_module
from .store import DOSSIER_FRAGMENT_PATTERN, DOSSIER_REVIEWS, KEEPER_PROFILES, encode, keeper_only_names, key, known, round_identity_pairs


Kind = Literal['event', 'clue', 'open', 'resolved', 'quote', 'caption']
Scope = Literal['pending', 'unscoped', 'reviewed', 'all']
Id = Annotated[str, Field(min_length=1, max_length=80)]
FragmentId = Annotated[str, Field(pattern=DOSSIER_FRAGMENT_PATTERN)]
KINDS = {'事件': 'event', '线索': 'clue', '待查': 'open', '结案': 'resolved', '引文': 'quote', '图注': 'caption'}
TAG = re.compile(r'^\s*[【\[]\s*([^】\]:：]{1,10})(?:[:：]\s*([^】\]]{1,180}))?\s*[】\]]\s*')
PRESENT = re.compile(r'^(?:本幕|当前)?在场(?:角色)?\s*[:：]\s*(.+?)\s*[。.]?$')
PRESENT_NAMES = re.compile(r'^([^，,。；;！？!?]{1,180}?)(?:都|同|仍)?在场[。.]?$')
SETUP = re.compile(r'^(?:我(?:来|改为)?(?:扮演|饰演)|我的角色(?:是|叫))[^。！？!?；;：:\n]{1,50}[。.]?$')
RETELL = re.compile(r'^[#＃]?\s*(.+?)\s*(?:当面)?(?:告诉|转述给|转告)\s*(.+?)\s*[:：，,]\s*(\S.*)$')
SOLO = re.compile(r'^[#＃]?\s*(.{1,50}?)(?:独自|单独)(?:走进|进入|找到|发现|查看|看到|调查|拿到|听见|翻到)')
PERCEPTION = (r'(?:眼前|看[到见]|听[到见]|闻到|注意到|发现|感觉到|感到|意识到|'
              r'认[出得识]|辨认出|察觉|觉得|记得|想起|回想起|此时)')
ADDRESSED = re.compile(rf'^(?P<names>[^，,：:。；;！？!?]{{1,80}})[，,：:]\s*你(?:们)?{PERCEPTION}')
GROUP_ADDRESS = re.compile(rf'^你们(?:都|一起|同时|隐约)?{PERCEPTION}')
SCOPING_TOKEN = re.compile(r'“[^”]*(?:”|$)|「[^」]*(?:」|$)|『[^』]*(?:』|$)|"[^"]*(?:"|$)|'
                           r'(?P<boundary>(?<=[。！？!?；;])\s*)(?=\S)')
ENTER_LEAVE = re.compile(r'(分头|分开行动|离开|走开|退出|加入|会合|汇合|进入|走进|镜头|转场|另一边|与此同时|场景切换)')
SENSITIVE = re.compile(
    r'私聊|私信|私下|密聊|悄悄|耳语|耳边|低声|暗中|暗骰|独自|单独|只(?:有|给|对|告知|告诉)|仅|'
    r'其他人|其余人|守密人(?:笔记|注|秘密)|(?:KP|GM)\s*(?:注|only)|未公开|不公开|别告诉|不要告诉|没告诉|'
    r'告诉|转告|转述|密语|不在场|未在场|场外|剧透|幕后|私发|\b(?:whisper|private|spoiler|OOC)\b', re.I
)
OPEN = re.compile(r'待查|尚未查|还没查|不知道(?:该|能|怎|去|有|是不是|谁|哪)|'
                  r'不知道[^，。！？!?]{1,20}(?:能不能|能否)|还不知道|用途未知|尚未解开|有待调查|未确认|'
                  r'(?:没|未)(?:查到|找到|弄清)|'
                  r'(?:去哪(?:儿|里)?|去哪边)(?:能|可以|才能)?(?:找|查|问|打听|拉人)|'
                  r'(?:还得|还要|得先|需要先|要不要(?:先)?)(?:查|找|问|打听|核对)|(?:怎么|如何)(?:找到|进去|打开|查到)|'
                  r'(?:下次|下一步|接下来)(?:得|要|先|再)?(?:去)?(?:调查|打听|核对|查清|查明)')
CLUE = re.compile(r'线索|钥匙|证据|日记|字条|告示|信封|地图|密码|笔记本|漏洞|'
                  r'(?<![想能试])(?:发现了?|看出了?|听出了?|认出了?|读出了?|注意到|找到了)|'
                  r'对不上|说漏嘴|(?:上|里|内)(?:写着|刻着|记着|记载着|标着)')
LEAD_DISCOVERY = re.compile(r'^(?:你们?|我们?)(?:都|一起|同时|终于|已经)?'
                            r'(?:发现|确认|证实|查明|得知|看[到见]|注意到)(?:了|，|：)?\s*')
LEAD_SUBJECT = r'(?:(?P<demonstrative>[这那])[把张份本封块个扇只枚条组串])?(?P<subject>[\w·-]{1,30}?)'
LEAD_VALUE = r'[^。！？!?；;，,：:…“”「」『』"\n]{1,80}'
LEAD_PASSWORD = r'(?:[0-9A-Za-z][0-9A-Za-z_-]{0,31}|[零〇一二三四五六七八九]{2,16})'
LEAD_PATTERNS = tuple(
    (aspect, re.compile(LEAD_SUBJECT + question), re.compile(LEAD_SUBJECT + answer + rf'\s*(?P<value>{value})'))
    for aspect, question, answer, value in (
        ('use', r'的?用途(?:未知|不明|尚不明确)', r'(?:(?:能|可以)打开|(?:是)?用来)(?!\s*的)', LEAD_VALUE),
        ('password', r'的?密码(?:未知|不明)', r'的?密码(?:是|为)', LEAD_PASSWORD),
        ('location', r'的?(?:位置|下落)(?:未知|不明)', r'(?:就在|位于|的位置(?:是|在))', LEAD_VALUE),
    )
)
LEAD_UNCERTAIN = re.compile(r'可能|也许|或许|大概|说不定|似乎|好像|应该|猜测|未必|不一定|不能|不可以|'
                            r'如果|假如|假设|除非|试试|或|还是|未知|不明|不(?:知|清楚)|'
                            r'(?:没|未)确定|的说法|传言|传闻|谣言|是假的|不属实|不成立|作废|'
                            r'怀疑|认为|估计|能否|是不是|并非|[吗么呢吧]$')
LEAD_PLACEHOLDERS = {'tbd', 'tbc', '待定', '未定', '不详'}
NARRATION = re.compile(r'^\s*(?:你们(?:看到|听到|发现|来到|眼前|可以|面前)|调查员(?:们)?(?:看到|来到|准时|发现|听到))')
ROLEPLAY_CUE = ('#', '＃', '“', '「', '"', '＂', '[', '［')
NARRATOR_TARGET = re.compile(r'^[@＠](?:<{1,3}([^<>]+)>{1,3}|([^\s@<>]{1,80}))(?=\s|$)\s*')
PLACEHOLDER = re.compile(r'^\s*[【\[]?(?:图片|表情|语音|视频|文件|贴图|CQ:).*?[】\]]?\s*$', re.I)
PAGE_SIZE = 35


class FragmentReference(BaseModel):
    session: Id
    item: FragmentId


class Review(FragmentReference):
    guard: str | None = None
    investigators: list[Id] = Field(default_factory=list, max_length=200)
    kind: Kind = 'event'
    excerpt: Annotated[str, Field(max_length=12000)] = ''
    topic: Annotated[str, Field(max_length=180)] = ''
    auto_link: bool = True
    resolves: FragmentReference | None = None
    reset: bool = False


def _index(db, module):
    rows = db.execute(
        "SELECT id,filename,created,document FROM sessions WHERE json_extract(document, '$.module')=?",
        (module,),
    ).fetchall()
    if not rows or not portrait_module(module):
        raise KeyError(module)
    sessions = []
    for row in rows:
        document = json.loads(row['document'])
        sessions.append({'id': row['id'], 'title': document.get('title') or row['filename'],
                         'date': _calendar_date(document.get('date')), 'created': row['created']})
    sessions.sort(key=_order)
    return [dict(session, round=number) for number, session in enumerate(sessions, 1)]


def _through(sessions, identifier):
    if not identifier:
        return sessions
    for position, session in enumerate(sessions):
        if session['id'] == identifier:
            return sessions[:position + 1]
    raise KeyError(identifier)


def _round_roster(db, session, messages):
    rows = db.execute(
        'SELECT a.investigator_id, a.record, i.profile FROM appearances a '
        'JOIN investigators i ON i.id=a.investigator_id WHERE a.session_id=? ORDER BY a.rowid',
        (session,),
    )
    for row in rows:
        record = json.loads(row['record'])
        profile = json.loads(row['profile'])
        pairs = round_identity_pairs(record, profile, messages)
        yield row['investigator_id'], [(name, player) for name, player in pairs if known(name)]


def _load_rounds(db, module, sessions):
    people = {}
    rounds = []
    for session in sessions:
        sid = session['id']
        row = db.execute('SELECT parsed,document FROM sessions WHERE id=?', (sid,)).fetchone()
        document = json.loads(row['document'])
        messages = json.loads(row['parsed'])['messages']
        blocked_ids = set(document.get(KEEPER_PROFILES, []))
        keepers = keeper_only_names(messages)
        reviews = {}
        for identifier, review in document.get(DOSSIER_REVIEWS, {}).items():
            # Reviews belong to this session's document. RC3 reanalysis could
            # leave an obsolete module label; it must never revoke a restriction.
            labels = review.get('names', {})
            audience = [person for person in review['investigators']
                        if person not in blocked_ids and key(labels.get(person)) not in keepers]
            reviews[identifier] = {**review, 'investigators': audience,
                                   'names': {person: labels[person] for person in audience if person in labels}}
        roster = list(_round_roster(db, sid, messages))
        for identifier, pairs in roster:
            if identifier not in people:
                name, player = pairs[0] if pairs else (f'调查员 {len(people) + 1}', '')
                people[identifier] = {'id': identifier, 'first_round': session['round'], 'name': name, 'player': player}
        # A keeper's saved disclosure remains available if a new model run omits this appearance.
        for review in reviews.values():
            for identifier, name in review.get('names', {}).items():
                people.setdefault(identifier, {'id': identifier, 'first_round': session['round'], 'name': name, 'player': ''})
        rounds.append((session, messages, roster, reviews, document))
    return list(people.values()), rounds


def _resolve(value, names):
    direct = names.get(key(value.strip('「」“”<> ')), ())
    if len(direct) == 1:
        return set(direct)
    matched = set()
    for name in re.split(r'[、，,/／和与]', value.strip()):
        options = names.get(key(name.strip('「」“”<> ')), ())
        if len(options) != 1:
            return set()
        matched.update(options)
    return matched


def _actor(message, names, pairs, speakers):
    character = key(message.get('character'))
    speaker = key(message['speaker'])
    if message.get('role') == 'player' and character:
        options = pairs.get((character, speaker), set())
    elif message.get('role') in ('player', 'unknown') and speaker:
        options = names.get(speaker, set()) | speakers.get(speaker, set())
    else:
        return None
    return next(iter(options)) if len(options) == 1 else None


def _tags(text):
    tags = {}
    while (match := TAG.match(text)):
        label, value = match.groups()
        label = label.strip()
        if label in tags or label not in {*KINDS, '在场', '私聊', '场景'}:
            break
        tags[label] = (value or '').strip()
        text = text[match.end():]
    return tags, text.strip()


def _kind(tags, text):
    labels = [label for label in tags if label in KINDS]
    if len(labels) == 1:
        return KINDS[labels[0]], key(tags[labels[0]])
    if OPEN.search(text):
        return 'open', ''
    if signal := _lead_signal(text):
        return signal[0], ''
    return ('clue' if CLUE.search(text) else 'event'), ''


def _lead_signal(text):
    """Extract an explicit question or answer about a named subject from one excerpt."""
    if retell := RETELL.fullmatch(text):
        text = retell[3]
    if address := ADDRESSED.match(text):
        text = text[len(address['names']):].lstrip('，,：: ')
    text = LEAD_DISCOVERY.sub('', text).strip().rstrip('。.!！').rstrip()
    clear_answer = not (OPEN.search(text) or LEAD_UNCERTAIN.search(text))
    for aspect, question, answer in LEAD_PATTERNS:
        if match := question.fullmatch(text):
            return 'open', (aspect, key(match['subject'])), match['demonstrative']
        if clear_answer and (match := answer.fullmatch(text)):
            value = key(match['value'])
            if known(value) and value not in LEAD_PLACEHOLDERS:
                return 'clue', (aspect, key(match['subject'])), match['demonstrative']
    return None


def _scoped_lines(message, lines, reviews, narrator):
    for position, line in enumerate(lines):
        legacy = sha256(encode([message['line'], position, message['speaker'], line]).encode()).hexdigest()
        tags, body = _tags(line)
        if not narrator or legacy in reviews or '私聊' in tags or NARRATOR_TARGET.match(body):
            yield position, legacy, line
            continue
        endings = []
        for token in SCOPING_TOKEN.finditer(line):
            if token['boundary'] is not None:
                endings.append(token.end())
            elif token[0][-2:-1] in {'。', '！', '？', '!', '?', '；', ';'}:
                endings.append(len(line) - len(line[token.end():].lstrip()))
        named = {end for end in endings if ADDRESSED.match(line[end:])}
        if not named and not ADDRESSED.match(body):
            yield position, legacy, line
            continue
        boundaries = [end for end in endings if end in named or GROUP_ADDRESS.match(line[end:])]
        if not boundaries:
            yield position, legacy, line
            continue
        # Keep continuations with the last addressee while attaching only the scoped text as evidence.
        points = [0, *boundaries, len(line)]
        for start, end in zip(points, points[1:]):
            fragment = line[start:end].strip()
            if fragment:
                identifier = sha256(encode([legacy, start]).encode()).hexdigest()
                yield position, identifier, fragment


def _items(session, messages, names, pairs, speakers, current_people, reviews):
    present = set()
    for message in messages:
        if not is_story_evidence(message):
            continue
        role = message.get('role')
        actor = _actor(message, names, pairs, speakers)
        narrator = role == 'keeper'
        own_speech = (actor in current_people and message['kind'] == 'story' and not SENSITIVE.search(message['text'])
                      and (role == 'player' or actor in speakers.get(key(message['speaker']), set())
                           or message['text'].lstrip().startswith(ROLEPLAY_CUE)))
        lines = [line.strip() for line in message['text'].splitlines() if line.strip()]
        header_lines = len(lines) if 'inline_header_lines' not in message else int(message['inline_header_lines'] == 1)
        addressed = None
        for position, identifier, original in _scoped_lines(message, lines, reviews, narrator):
            if SETUP.fullmatch(original) or PLACEHOLDER.fullmatch(original):
                continue
            tags, text = _tags(original)
            wrapped = position >= header_lines
            mention = NARRATOR_TARGET.match(text) if narrator and not wrapped else None
            if mention:
                addressed = _resolve(mention[1] or mention[2], names)
                present = set()
                text = text[mention.end():]
            if role == 'keeper' and '场景' in tags:
                present = set()
            marker = (PRESENT.fullmatch(text) or PRESENT_NAMES.fullmatch(text)) if role == 'keeper' else None
            if role == 'keeper' and not wrapped and ('在场' in tags or marker):
                present = _resolve(tags['在场'] if '在场' in tags else marker[1], names)
                if marker:
                    continue
            if not text:
                continue

            audience = set()
            evidence = original
            sensitive = SENSITIVE.search(text)
            retell = RETELL.fullmatch(text)
            solo = SOLO.match(text) if role == 'keeper' else None
            address = ADDRESSED.match(text) if role == 'keeper' else None
            named = _resolve(address['names'], names) if address else set()
            if wrapped:
                # A newly attributed physical continuation does not establish an audience.
                addressed = None
                if sensitive or ENTER_LEAVE.search(text) or tags.keys() & {'在场', '场景', '私聊'}:
                    present = set()
            elif '私聊' in tags:
                present = set()
                targets = _resolve(tags['私聊'], names)
                if targets and (role == 'keeper' or actor) and not sensitive and not TAG.match(text):
                    audience = targets | ({actor} if actor else set())
                    if address:
                        audience &= named
                    evidence = text
            elif addressed is not None:
                if sensitive:
                    addressed = set()
                elif not TAG.match(text) and not text.startswith(('@', '＠')):
                    audience = addressed.copy()
                    if address:
                        audience &= named
                    evidence = text
            elif address:
                if not sensitive:
                    audience = named
                    evidence = text
                if not named or not named <= present or sensitive:
                    present = set()
            elif retell and not SENSITIVE.search(retell[3]) and not TAG.match(retell[3]):
                sender = {actor} if actor and key(retell[1]) in {'我', key(message['speaker']), key(message.get('character'))} else set()
                if role == 'keeper':
                    sender = _resolve(retell[1], names)
                targets = _resolve(retell[2], names)
                if len(sender) == 1 and targets and (not present or sender | targets <= present):
                    audience = sender | targets
            elif solo and not SENSITIVE.search(text[solo.end():]):
                present = set()
                audience = _resolve(solo[1], names)
            elif sensitive:
                present = set()
            elif '在场' not in tags and ENTER_LEAVE.search(text) and (present or not own_speech):
                present = set()
            elif (present and (header_lines == 1 or narrator and GROUP_ADDRESS.match(text))
                  and (role == 'keeper' or actor in present)
                  and not TAG.match(text) and ('在场' in tags or '场景' not in tags)):
                audience = present.copy()
                evidence = text
            elif (not present and own_speech and not tags and not NARRATION.match(text)
                  and (not TAG.match(text) or text.startswith(ROLEPLAY_CUE))):
                # With no scene roster, a speaker's own words establish only their own knowledge.
                audience = {actor}
                evidence = text

            kind, topic = _kind(tags, text)
            source = {'session_id': session['id'], 'round': session['round'], 'ref': message['id'],
                      'line': message['line'], 'text': original}
            status = 'auto' if audience else 'unscoped' if narrator else 'pending'
            item = {'id': identifier, 'kind': kind, 'topic': topic, 'investigators': sorted(audience),
                    'excerpt': evidence, 'source': source, 'status': status}
            review = reviews.get(identifier)
            if review and (not review['investigators'] or review['excerpt'] in original):
                item.update(review, status='reviewed')
            yield item


def _module_data(db, module, sessions):
    people, rounds = _load_rounds(db, module, sessions)
    names, pairs, speakers = defaultdict(set), defaultdict(set), defaultdict(set)
    for session, messages, roster, reviews, document in rounds:
        for identifier, identities in roster:
            for name, player in identities:
                name_key = key(name)
                names[name_key].add(identifier)
                if known(player):
                    pairs[(name_key, key(player))].add(identifier)
                    speakers[key(player)].add(identifier)
        current_people = {identifier for identifier, _ in roster}
        yield people, session, _items(session, messages, names, pairs, speakers, current_people, reviews), document


def _scoped_items(items, edits):
    from .screening import frame_id, limited_audience
    # Frame positions are assigned before filtering by person, status or page.
    positions = defaultdict(int)
    for item in items:
        src = item['source']
        ref = src['ref']
        token = frame_id(src['session_id'], src['line'], positions[ref], src['text'])
        positions[ref] += 1
        cut = edits.cuts.get(token)
        visible = sorted(limited_audience(item['investigators'], cut))
        yield item, visible, token, cut.audience if cut else None


def _shareable_rounds(db, module, sessions):
    from .screening import visibility_edits
    edits = visibility_edits(db, module)
    for people, session, items, _ in _module_data(db, module, sessions):
        scoped = [dict(item, investigators=visible) for item, visible, _, _ in _scoped_items(items, edits)]
        yield people, session, scoped


def _review_guard(item, limit):
    return sha256(json.dumps([item, limit], ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _preview_guard(module, through, investigator, dossier):
    return sha256(encode([module, through, investigator, dossier]).encode()).hexdigest()


def _bundle_data(db, module, sessions):
    result = []
    for people, _, items in _shareable_rounds(db, module, sessions):
        result.extend(item for item in items if item['investigators'])
    return people, result


def _item_ref(item):
    return item['source']['session_id'], item['id']


def _excerpt_source(item):
    return dict(item['source'], text=item['excerpt'])


def _track_leads(selected):
    leads = {}
    candidates = defaultdict(list)
    prior = {}
    for item in selected:
        kind = item['kind']
        topic = item['topic']
        reference = _item_ref(item)
        lead_id = ('topic', topic) if topic else reference
        if kind == 'open':
            leads.setdefault(lead_id, []).append(item)
        elif kind == 'resolved':
            if target := item.get('resolves'):
                selected_ref = target['session'], target['item']
                match = next(((identifier, question) for identifier, questions in leads.items()
                              for question in questions if _item_ref(question) == selected_ref), None)
                if match:
                    identifier, question = match
                    prior[reference] = question
                    questions = leads[identifier]
                    questions.remove(question)
                    if not questions:
                        leads.pop(identifier)
            elif topic and (questions := leads.pop(lead_id, None)):
                prior[reference] = questions[0]
            continue
        if kind not in ('open', 'clue') or topic or not item.get('auto_link', True):
            continue
        signal = _lead_signal(item['excerpt'])
        if not signal or signal[0] != kind:
            continue
        _, subject, demonstrative = signal
        if kind == 'open':
            candidates[subject].append((item, demonstrative))
        elif len(matches := [(q, marker) for q, marker in candidates.get(subject, ()) if _item_ref(q) in leads]) == 1:
            question, earlier_demonstrative = matches[0]
            if demonstrative and earlier_demonstrative and demonstrative != earlier_demonstrative:
                continue
            if question['source']['round'] < item['source']['round']:
                prior[reference] = leads.pop(_item_ref(question))[0]
                candidates.pop(subject)
    return leads, prior


def _review_context(db, module, reference, with_history=False):
    from .screening import visibility_edits
    previous = []
    sessions = _through(_index(db, module), reference.session)
    edits = visibility_edits(db, module)
    for people, session, items, document in _module_data(db, module, sessions):
        if session['id'] != reference.session and not with_history:
            continue
        for item, visible, _, limit in _scoped_items(items, edits):
            if _item_ref(item) == (reference.session, reference.item):
                if isinstance(reference, Review) and reference.guard is not None and reference.guard != _review_guard(item, limit):
                    raise HTTPException(409, '这段原文的校对或限阅已更新，请重新载入后再修改。')
                return people, item, document, previous
            if with_history and visible:
                previous.append(dict(item, investigators=visible))
    raise KeyError(reference.item)


def _candidate_audiences(previous, investigators):
    audiences = defaultdict(list)
    for person in sorted(investigators):
        leads, _ = _track_leads(item for item in previous if person in item['investigators'])
        for questions in leads.values():
            for question in questions:
                audiences[_item_ref(question)].append(person)
    return audiences


def _dossier(person, sessions, visible):
    selected = [item for item in visible if person['id'] in item['investigators']]
    leads, prior = _track_leads(selected)
    last_round = max((item['source']['round'] for item in selected if item['kind'] in ('event', 'clue', 'resolved')),
                     default=sessions[-1]['round'])

    def entry(item, section):
        result = {'text': item['excerpt'], 'source': _excerpt_source(item)}
        if section == 'clues' and (previous := prior.get(_item_ref(item))):
            result['prior_source'] = _excerpt_source(previous)
        return result

    groups = [
        ('events', '上次经历', [i for i in selected if i['kind'] in ('event', 'clue', 'resolved') and i['source']['round'] == last_round]),
        ('clues', '已知线索', [i for i in selected if i['kind'] in ('clue', 'resolved')]),
        ('open', '未查事项', [questions[-1] for questions in leads.values()]),
        ('extras', '引文与图片说明', [i for i in selected if i['kind'] in ('quote', 'caption')]),
    ]
    return {'name': person['name'], 'through': sessions[-1]['round'], 'last_round': last_round,
            'sections': [{'id': code, 'label': label, 'entries': [entry(item, code) for item in items]}
                         for code, label, items in groups if items or code != 'extras']}


def _render(dossier):
    esc = html.escape
    title = esc(dossier['name'] + ' · 玩家卷宗')
    parts = ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width,initial-scale=1">',
             """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">""",
             f'<style>{STYLE}</style><title>{title}</title></head><body><main>',
             f'<header class="dossier-header"><h1>{title}</h1><p>截至第 {dossier["through"]} 团</p></header>']
    for section in dossier['sections']:
        label = section['label']
        if section['id'] == 'events' and section['entries']:
            label += f' · 第 {dossier["last_round"]} 团'
        parts.append(f'<section class="section"><h2>{esc(label)}</h2>')
        if not section['entries']:
            parts.append('<p>暂无记录。</p>')
        for item in section['entries']:
            source = item['source']
            parts.append(f'<article><p class="prose">{esc(item["text"])}</p><details>'
                         f'<summary>得知于第 {source["round"]} 团 · 原文 #{source["ref"]}</summary>'
                         f'<blockquote class="prose">{esc(source["text"])}</blockquote></details>')
            if previous := item.get('prior_source'):
                parts.append(f'<details><summary>原待查事项 · 第 {previous["round"]} 团 · 原文 #{previous["ref"]}</summary>'
                             f'<blockquote class="prose">{esc(previous["text"])}</blockquote></details>')
            parts.append('</article>')
        parts.append('</section>')
    return '\n'.join([*parts, '</main></body></html>'])


def _filename(name, number):
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(' .')[:65] or '调查员'
    return f'玩家卷宗-{safe}-第{number}团.html'


def register_player_dossiers(app, store):
    base = '/api/p3/dossiers'

    @app.get(base)
    def index(module: str, through: str = ''):
        with store.connect() as db:
            sessions = _index(db, module)
            coverage = {'visible': 0, 'pending': 0, 'unscoped': 0}
            for people, session, items in _shareable_rounds(db, module, _through(sessions, through)):
                unresolved = 0
                for item in items:
                    coverage['visible'] += bool(item['investigators'])
                    coverage['pending'] += item['status'] == 'pending'
                    unresolved += item['status'] == 'unscoped'
                coverage['unscoped'] += unresolved
                session['unscoped'] = unresolved
                session['coverage'] = coverage.copy()
        return {'sessions': sessions, 'investigators': people, 'coverage': coverage}

    @app.get(base + '/review')
    def read_review(module: str, session: str = '', through: str = '', scope: Scope = 'pending',
                    page: Annotated[int, Query(ge=1)] = 1):
        from .screening import visibility_edits
        matching = []
        start = (page - 1) * PAGE_SIZE
        total = 0
        with store.connect() as db:
            sessions = _through(_index(db, module), session or through)
            edits = visibility_edits(db, module)
            for people, current, items, _ in _module_data(db, module, sessions):
                if session and current['id'] != session:
                    continue
                for item, visible, frame, limit in _scoped_items(items, edits):
                    if scope == 'all' or item['status'] == scope:
                        if start <= total < start + PAGE_SIZE:
                            matching.append(dict(item, visible_to=visible, frame=frame, limit=limit,
                                                 guard=_review_guard(item, limit)))
                        total += 1
        return {'items': matching, 'total': total, 'page_size': PAGE_SIZE, 'investigators': people}

    @app.get(base + '/review/candidates')
    def read_candidates(module: str, session: Id, item: FragmentId):
        with store.connect() as db:
            reference = FragmentReference(session=session, item=item)
            people, conclusion, _, previous = _review_context(db, module, reference, with_history=True)
        audiences = _candidate_audiences(previous, (person['id'] for person in people))
        answer = _lead_signal(conclusion['excerpt'] or conclusion['source']['text'])
        candidates = []
        for question in previous:
            source_session, source_item = _item_ref(question)
            if not (investigators := audiences.get((source_session, source_item))):
                continue
            signal = _lead_signal(question['excerpt'])
            suggested = bool(answer and answer[0] == 'clue' and signal and signal[0] == 'open'
                             and answer[1] == signal[1] and (not answer[2] or not signal[2] or answer[2] == signal[2]))
            candidates.append({'reference': {'session': source_session, 'item': source_item},
                               'source': _excerpt_source(question), 'investigators': investigators, 'suggested': suggested})
        return {'candidates': sorted(candidates, key=lambda candidate: not candidate['suggested'])}

    @app.put(base + '/review', status_code=204)
    def save_review(module: str, review: Review):
        with store.connect() as db:
            people, item, document, previous = _review_context(db, module, review,
                                                              with_history=bool(review.resolves and not review.reset))
            saved = document.setdefault(DOSSIER_REVIEWS, {})
            if review.reset:
                saved.pop(review.item, None)
            else:
                audience = set(review.investigators)
                if audience.difference(person['id'] for person in people):
                    raise ValueError('请选择该团次或此前已归档的调查员。')
                excerpt = review.excerpt.strip()
                if audience and (not excerpt or excerpt not in item['source']['text']):
                    raise ValueError('请选择或粘贴一段连续原文作为玩家可见摘录。')
                if review.resolves:
                    selected_ref = review.resolves.session, review.resolves.item
                    if review.kind != 'resolved' or selected_ref not in _candidate_audiences(previous, audience):
                        raise ValueError('请选择至少一位知情调查员仍在待查的原事项。')
                labels = {person['id']: person['name'] for person in people if person['id'] in audience}
                saved[review.item] = {'module': module, 'investigators': sorted(audience), 'names': labels,
                                      'excerpt': excerpt if audience else '', 'kind': review.kind,
                                      'topic': key(review.topic), 'auto_link': review.auto_link}
                if review.resolves:
                    saved[review.item]['resolves'] = review.resolves.model_dump()
            db.execute('UPDATE sessions SET document=? WHERE id=?', (encode(document), review.session))
        return Response(status_code=204)

    def collect(module, through):
        with store.connect() as db:
            sessions = _through(_index(db, module), through)
            people, visible = _bundle_data(db, module, sessions)
        return sessions, people, visible

    def individual(module, through, investigator):
        sessions, people, visible = collect(module, through)
        person = next((person for person in people if person['id'] == investigator), None)
        if not person:
            raise KeyError(investigator)
        return _dossier(person, sessions, visible)

    @app.get(base + '/preview')
    def preview(module: str, through: str, investigator: str):
        dossier = individual(module, through, investigator)
        return dict(dossier, preview=_preview_guard(module, through, investigator, dossier))

    @app.get(base + '/export')
    def export(module: str, through: str, investigator: str, preview: str | None = None):
        dossier = individual(module, through, investigator)
        if preview is not None and preview != _preview_guard(module, through, investigator, dossier):
            raise HTTPException(409, '卷宗内容或知情范围已更新，请重新预览后再下载。')
        return Response(_render(dossier), media_type='text/html',
                        headers={'Content-Disposition': attachment(_filename(dossier['name'], dossier['through']))})

    @app.get(base + '/export-all')
    def export_all(module: str, through: str, review:bool=False, token:str=''):
        from .sharing import collection
        sessions, people, visible = collect(module, through)
        if not people:
            raise ValueError('截止团次内还没有归档的调查员。')
        def members():
            used = set()
            for person in people:
                dossier = _dossier(person, sessions, visible)
                filename = _filename(dossier['name'], dossier['through'])
                stem = filename[:-5]
                counter = 2
                while key(filename) in used:
                    filename = f'{stem}-{counter}.html'
                    counter += 1
                used.add(key(filename))
                yield filename, _render(dossier)
        filename = f'玩家卷宗-第{sessions[-1]["round"]}团.zip'
        return collection(members(),filename,review,token)
