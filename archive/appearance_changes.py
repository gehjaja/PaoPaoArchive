"""Find conservative, source-linked portrait traits in local session logs."""

import hashlib
import re

from .analysis import is_story_evidence
from .portrait_scope import order_key, order_mode


ADOPTIONS = '_appearance_adoptions'
DISMISSALS = '_appearance_dismissals'
DISMISSAL_ACTIONS = ('ignored', 'revoked')
START_ORDER_HINT = '日期缺失时可补填日期。同一天开多团时，请在同模组各团标题中填写不同的团次编号（如「第一团」「第二团」）。'
_SENTENCE = re.compile(r'[^。！？!?；;\n]+[。！？!?；;]?')
_TRAIT_WORD = re.compile(r'发|辫|马尾|寸头|眼镜|眼罩|外套|风衣|大衣|夹克|披风')
_UNREALIZED = re.compile(r'想(?:要)?(?:剪|换|戴|摘)|想要|打算|计划|希望|如果|假如|准备|将要|考虑|假装|梦见|曾经|未能|没有|并未|没能|暂时|擦拭')
_OTHER_OBJECT = re.compile(r'(?:原来|才发现|才知道)?(?:是|不是自己的而是)(?:别人的|对方的|假发)')
_PARTS = re.compile(r'[，,、；;。\n]')
_AFTER_TRAIT = re.compile(r'^(?:了)?\s*(?:$|[，,。.!?！？、；;]|并|便|然后|随后|接着)')
_STATE_SEPARATOR = re.compile(r'[，,、]\s*')
_COLORS = r'(?:深|浅)?(?:黑|白|灰|棕|红|蓝|绿|紫|褐|米|卡其)色?'
_HAIR = r'长辫(?:子)?|长马尾|长发|短发|寸头'
_FRAME_STYLE = rf'(?:{_COLORS}|金丝|银丝|金色?|银色?|金属|玳瑁|琥珀|透明)'
_FRAME_SHAPE = r'(?:方|圆|细|粗|无|半|全)'
_FRAME = rf'(?:(?:{_FRAME_STYLE})?{_FRAME_SHAPE}|{_FRAME_STYLE})框'
_GLASSES = rf'(?:{_FRAME_STYLE}边)?(?:{_FRAME}|{_FRAME_STYLE})?眼镜'
_EYE_SIDE = r'[左右双]眼'
_EYE_SIDE_PREFIX = rf'(?:(?P<eye_side>{_EYE_SIDE})\s*)?'
_EYE_PATCH = rf'(?:{_EYE_SIDE}的?(?:{_COLORS})?|{_COLORS}(?:{_EYE_SIDE}的?)?)?眼罩'
_COAT = rf'{_COLORS}(?:长|短)?(?:外套|风衣|大衣|夹克|披风)'
_WEARING = r'(?:没有|没|不|未)?戴(?:着)?'
_PART_START = r'(?<![^，,、；;。\s])'
_CHANGE = (
    ('hair', re.compile(r'(?:剪下|剪掉|剪断|剪去|剪了)(?:了)?(?:她的|他的|自己的|原来的|那条|一条|一头)?(?:长辫(?:子)?|长发|长马尾)'), '短发', '长发变短'),
    ('hair', re.compile(r'(?:剪成(?:了)?短发|(?:把|将)(?:原来的|自己的|她的|他的)?(?:头发|长发)剪(?:成(?:了)?短发|短了|短))'), '短发', '长发变短'),
    ('glasses', re.compile(rf'(?:戴上|戴起)(?:了)?\s*(?:(?:一副|自己的)\s*)?(?P<worn>{_GLASSES})'), '', '戴上眼镜'),
    ('glasses', re.compile(rf'(?:摘下|取下|脱下)(?:了)?\s*(?:(?:那副|自己的)\s*)?{_GLASSES}'), '不戴眼镜', '摘下眼镜'),
    ('eye_patch', re.compile(rf'{_EYE_SIDE_PREFIX}(?:戴上|系上|蒙上)(?:了)?(?:一只|自己的)?(?P<worn>{_EYE_PATCH})'), '', '戴上眼罩'),
    ('eye_patch', re.compile(rf'(?:摘下|取下|解下)(?:了)?(?:那只|自己的)?{_EYE_PATCH}'), '不戴眼罩', '摘下眼罩'),
    ('coat', re.compile(rf'(?:换上|披上|穿上)(?:了)?(?:一件)?(?P<coat>{_COAT})'), '', ''),
)
_STATE = (
    ('hair', re.compile(rf'(?:还|仍然|依旧)?(?:留着|留有|留了|留|是|有)(?:一头)?(?P<trait>{_HAIR})'), ''),
    ('glasses', re.compile(rf'戴着\s*(?:一副\s*)?(?P<trait>{_GLASSES})'), '戴'),
    ('eye_patch', re.compile(rf'{_EYE_SIDE_PREFIX}戴着\s*(?:一只\s*)?(?P<trait>{_EYE_PATCH})'), '戴'),
    ('coat', re.compile(rf'(?:穿着|披着)(?:一件)?(?P<trait>{_COAT})'), ''),
)
_REPLACE = {
    'hair': re.compile(_HAIR),
    'glasses': re.compile(rf'(?:{_WEARING}\s*|{_PART_START})(?:一副\s*)?{_GLASSES}'),
    'eye_patch': re.compile(rf'(?:{_EYE_SIDE_PREFIX}{_WEARING}\s*|{_PART_START})(?:一只\s*)?{_EYE_PATCH}'),
    'coat': re.compile(_COAT),
}


def _action(text, message, names, identities, solo, normalize):
    # Named subjects are safe even when the speaker is describing another character.
    for name in names:
        if text.startswith(name):
            return text[len(name):].lstrip(' ，,：:'), False
    if solo and text.startswith(('她', '他')):
        return text[1:].lstrip(' ，,：:'), True
    owner = (normalize(message.get('character')), normalize(message.get('speaker')))
    if message.get('role') == 'player' and owner in identities:
        return text.removeprefix('我').lstrip(' ，,：:'), False
    return '', False


def _record_states(action, facts):
    while action:
        for slot, pattern, prefix in _STATE:
            if (match := pattern.match(action)) and _AFTER_TRAIT.match(action[match.end():]):
                side = match.groupdict().get('eye_side') or ''
                facts.setdefault(slot, side + prefix + match['trait'])
                separator = _STATE_SEPARATOR.match(action, match.end())
                action = action[separator.end():] if separator else ''
                break
        else:
            return


def observations(messages, round_id, identities, other_names, solo, normalize):
    names = sorted({name for name, _ in identities if name and name not in other_names}, key=lambda name: (-len(name), name))
    facts, changes = {}, {}
    for message in messages:
        if not is_story_evidence(message) or not _TRAIT_WORD.search(message['text']):
            continue
        for index, sentence in enumerate(_SENTENCE.finditer(message['text'])):
            excerpt = sentence[0].strip()
            initial = _PARTS.split(excerpt, maxsplit=1)[0]
            if not excerpt or excerpt.endswith(('？', '?')) or _UNREALIZED.search(initial) or _OTHER_OBJECT.search(excerpt):
                continue
            action, ambiguous = _action(normalize(excerpt).lstrip('#“" '), message, names, identities, solo, normalize)
            if not action:
                continue
            if not ambiguous or index == 0:
                _record_states(action, facts)
            for slot, pattern, value, summary in _CHANGE:
                if (match := pattern.match(action)) and _AFTER_TRAIT.match(action[match.end():]):
                    if slot == 'coat':
                        value = match['coat']
                        summary = '换上' + value
                    elif 'worn' in match.groupdict():
                        side = match.groupdict().get('eye_side') or ''
                        value = side + '戴' + match['worn']
                    stable_key = f"{round_id}/{message['line']}/{slot}/{value}"
                    identifier = hashlib.sha256(stable_key.encode()).hexdigest()
                    changes.setdefault(identifier, {
                        'id': identifier, 'source_session_id': round_id, 'ref': message['id'], 'line': message['line'],
                        'excerpt': excerpt, 'slot': slot, 'value': value, 'summary': summary, 'ambiguous': ambiguous,
                    })
    return facts, changes


def nearby_messages(messages, index, excerpt):
    context = []
    for position in range(max(0, index - 1), min(index + 2, len(messages))):
        message = messages[position]
        text = message['text']
        if len(text) > 440:
            if position < index:
                text = '…' + text[-440:]
            elif position > index:
                text = text[:440] + '…'
            else:
                match = max(text.find(excerpt), 0)
                start = max(0, match - 160)
                end = min(len(text), max(start + 440, match + len(excerpt) + 160))
                text = ('…' if start else '') + text[start:end] + ('…' if end < len(text) else '')
        context.append({'ref': message['id'], 'speaker': message.get('speaker') or '', 'text': text})
    return context


def sourced_description(description, messages, refs):
    """Keep a model summary from silently adopting a plan or an actionable change."""
    provisional = set()
    for ref in refs:
        if not isinstance(ref, int) or not 1 <= ref <= len(messages):
            continue
        text = messages[ref - 1]['text']
        for sentence in _SENTENCE.finditer(text):
            body = sentence[0]
            provisional.update(slot for slot, pattern, _, _ in _CHANGE if pattern.search(body))
            if _UNREALIZED.search(body) or body.endswith(('？', '?')):
                provisional.update(slot for slot, pattern in _REPLACE.items() if pattern.search(body))
    conflicts = [pattern for slot, pattern in _REPLACE.items() if slot in provisional and pattern.search(description)]
    if not conflicts:
        return description
    return '；'.join(part.strip() for part in _PARTS.split(description)
                    if part.strip() and not any(pattern.search(part) for pattern in conflicts))


def ordered_rounds(rounds, session):
    anchor = rounds[session]
    if anchor['group'] is None:
        return {}, None
    group = {sid: row for sid, row in rounds.items() if row['group'] == anchor['group']}
    mode = order_mode(anchor, group.values())
    origin = order_key(anchor, mode)
    if origin is None:
        return {}, None
    return {sid: rank for sid, row in group.items() if (rank := order_key(row, mode)) is not None}, origin


def start_options(rounds, source):
    ranks, origin = ordered_rounds(rounds, source)
    later = sorted((rank, sid) for sid, rank in ranks.items() if origin is not None and rank > origin)
    return [source, *(sid for _, sid in later)]


def start_hint(rounds, source):
    group = rounds[source]['group']
    if group is None:
        return '如需选择后续团次，请先在相关团次的卷宗中填写相同的模组名称。'
    ranks, origin = ordered_rounds(rounds, source)
    if any(sid != source and row['group'] == group and (sid not in ranks or ranks[sid] == origin)
           for sid, row in rounds.items()):
        return START_ORDER_HINT
    return ''


def _with_eye_side(match, value):
    side = match['eye_side']
    if side and not re.search(_EYE_SIDE, value):
        return side + value
    return value


def appearance_at(rounds, session, recorded, accepted, background, source, manual):
    ranks, target = ordered_rounds(rounds, session)
    previous = sorted((rank, sid) for sid, rank in ranks.items() if target is not None and rank < target)
    timeline = [*(sid for _, sid in previous), session]
    if source is not None and source not in timeline:
        background, manual = '', False
    if not background:
        background = next((recorded[sid]['description'] for sid in reversed(timeline) if recorded[sid]['description']), '')
    traits = {}
    for sid in timeline:
        traits.update(recorded[sid]['traits'])
    position = {sid: index for index, sid in enumerate(timeline)}
    overrides = {}
    for change in sorted(accepted, key=lambda item: (position.get(item['start_session_id'], -1),
                                                     position.get(item['source_session_id'], -1), item['line'], item['id'])):
        if change['active'] and (change['start_session_id'] == session
                or (change['start_session_id'] in position and change['group'] == rounds[session]['group'])):
            overrides[change['slot']] = change['value']
    traits.update(overrides)
    for slot, value in traits.items():
        pattern = _REPLACE[slot]
        if pattern.search(background):
            if manual and slot not in overrides:
                continue
            if slot == 'eye_patch':
                background = pattern.sub(lambda match: _with_eye_side(match, value), background)
            else:
                background = pattern.sub(lambda _: value, background)
        else:
            background = background.rstrip('，,、；;。.!?！？ \t\r\n')
            if background and manual and slot == 'hair' and overrides.get(slot) == '短发':
                value = '留短发'
            background = '；'.join(filter(None, (background, value)))
    return background


def valid_adoptions(value):
    if not isinstance(value, dict):
        return False
    fields = ('source_session_id', 'start_session_id', 'excerpt', 'value', 'summary')
    return all(isinstance(item, dict) and item.get('id') == identifier
               and re.fullmatch(r'[a-f0-9]{64}', identifier)
               and all(isinstance(item.get(field), str) and item[field] for field in fields)
               and type(item.get('line')) is int and item['line'] > 0
               and isinstance(item.get('slot'), str) and item['slot'] in _REPLACE
               and (item.get('group') is None or isinstance(item['group'], str))
               for identifier, item in value.items())


def valid_dismissals(value):
    return isinstance(value, dict) and all(
        re.fullmatch(r'[a-f0-9]{64}', identifier) and isinstance(item, dict)
        and item.get('decision') in DISMISSAL_ACTIONS
        and type(item.get('line')) is int and item['line'] > 0
        and isinstance(item.get('ambiguous', False), bool)
        and all(isinstance(item.get(field), str) and item[field]
                for field in ('source_session_id', 'excerpt', 'summary'))
        for identifier, item in value.items()
    )
