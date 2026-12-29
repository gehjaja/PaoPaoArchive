"""Compute session statistics from parser evidence and linked appearances."""

from collections.abc import Mapping

from .store import keeper_only_names, key


SUCCESS = {'大成功', '极难成功', '困难成功', '普通成功', '成功'}
FAILURE = {'失败', '大失败'}
VITALS = ('san', 'hp')
MESSAGE_KINDS = ('story', 'ooc', 'dice', 'system')


def _check_counts():
    return dict.fromkeys(('total', 'success', 'failure', 'critical', 'fumble'), 0)


def _message_counts():
    return dict.fromkeys(('total', *MESSAGE_KINDS), 0)


def _record_message(counts, kind):
    counts['total'] += 1
    if kind in ('dice_command', 'dice_reply'):
        kind = 'dice'
    if kind in MESSAGE_KINDS:
        counts[kind] += 1


def _record_check(counts, outcome):
    counts['total'] += 1
    counts['success' if outcome in SUCCESS else 'failure'] += 1
    if outcome == '大成功':
        counts['critical'] += 1
    elif outcome == '大失败':
        counts['fumble'] += 1


def _with_rates(counts):
    total = counts['total']
    return {**counts, 'success_rate': round(counts['success'] * 100 / total, 1) if total else None,
            'failure_rate': round(counts['failure'] * 100 / total, 1) if total else None}


def _count_skill(skills, name, outcome, reference):
    normalized = key(name)
    if not normalized:
        return
    skill = skills.setdefault(normalized, {'name': name, **_check_counts(), 'refs': []})
    _record_check(skill, outcome)
    if not skill['refs'] or skill['refs'][-1] != reference:
        skill['refs'].append(reference)


def _skill_rows(skills):
    return [_with_rates(skill) for skill in sorted(skills.values(), key=lambda skill: (-skill['total'], key(skill['name'])))]


def _character(characters, name, player=''):
    normalized = (key(name), key(player))
    if normalized not in characters:
        characters[normalized] = {'name': name, 'player': player, **_message_counts(), 'checks': _check_counts(), 'skills': {},
                                  'trends': {vital: [] for vital in VITALS}, 'receipts': []}
    return characters[normalized]


def _integer(value):
    return value if type(value) is int else None


def _record_vital(points, change, message):
    previous = points[-1] if points else {}
    value, delta, maximum = (_integer(change.get(field)) for field in ('value', 'delta', 'max'))
    if value is None and delta is None and maximum is None:
        return
    derived = value is None and delta is not None and previous.get('value') is not None
    if derived:
        value = previous['value'] + delta
    points.append({'ref': message['id'], 'time': message.get('time') or '', 'value': value, 'delta': delta,
                   'max': maximum if maximum is not None else previous.get('max'), 'derived': derived})


def _actor_evidence(messages):
    actors, declarations = {}, {}
    for message in messages:
        name, speaker = message.get('character'), message.get('speaker')
        if name and speaker and message.get('role') == 'player':
            declarations.setdefault(key(name), set()).add(key(speaker))
        for receipt in message.get('checks', []):
            name = receipt.get('character')
            if name:
                actors.setdefault(key(name), name)
    return actors, declarations


def session_statistics(session):
    """Count parsed evidence from a session mapping or a sequence of messages."""
    totals, skills, speakers, characters = _check_counts(), {}, {}, {}
    messages = session.get('messages', []) if isinstance(session, Mapping) else session
    actor_names, declarations = _actor_evidence(messages)
    keeper_names = keeper_only_names(messages)
    if isinstance(session,Mapping):
        keeper_names.update(session.get('host_aliases',[]))
    ambiguous = {name for name, players in declarations.items() if len(players) > 1}
    unassigned_changes, unassigned_checks = 0, 0
    keeper_checks = 0
    for message in messages:
        reference = message['id']
        kind = message.get('kind')
        speaker = message.get('speaker') or ''
        role = message.get('role') or 'unknown'
        character = message.get('character') or ''
        if speaker:
            # A nickname may appear in different roles. Keep those counts distinguishable.
            speaker_row = speakers.setdefault((key(speaker), role), {'name': speaker, 'role': role, **_message_counts()})
            _record_message(speaker_row, kind)
        if role == 'player':
            if character:
                actor = _character(characters, character, speaker if key(character) in ambiguous else '')
                _record_message(actor, kind)
            elif key(speaker) in actor_names and declarations.get(key(speaker), {key(speaker)}) == {key(speaker)}:
                _record_message(_character(characters, actor_names[key(speaker)]), kind)
        for receipt in message.get('checks', []):
            outcome = receipt.get('result')
            if outcome not in SUCCESS and outcome not in FAILURE:
                continue
            name = receipt.get('character') or ''
            skill = receipt.get('skill') or ''
            _record_check(totals, outcome)
            _count_skill(skills, skill, outcome, reference)
            if key(name) in keeper_names:
                keeper_checks += 1
            elif name and key(name) not in ambiguous:
                participant = _character(characters, name)
                _record_check(participant['checks'], outcome)
                _count_skill(participant['skills'], skill, outcome, reference)
                participant['receipts'].append({'ref': reference, 'skill': skill, 'result': outcome,
                                                'roll': _integer(receipt.get('roll')), 'target': _integer(receipt.get('target'))})
            else:
                unassigned_checks += 1
        for change in message.get('changes', []):
            vital = change.get('type')
            if vital not in VITALS:
                continue
            name = change.get('character') or character
            if name in {'我', '我自己', '本人'}:
                name = character if role == 'player' else ''
            elif name in {'他', '她', '它', '你', '其', '对方'}:
                name = ''
            if key(name) in keeper_names:
                continue
            player = ''
            if key(name) in ambiguous and key(name) == key(character) and role == 'player':
                player = speaker
            if not name or (key(name) in ambiguous and not player):
                unassigned_changes += 1
                continue
            _record_vital(_character(characters, name, player)['trends'][vital], change, message)
    rows = sorted(characters.values(), key=lambda item: (-item['checks']['total'], -item['total'], key(item['name']), key(item['player'])))
    speaker_rows = sorted(speakers.values(), key=lambda item: (-item['total'], key(item['name']), item['role']))
    return {'checks': _with_rates(totals), 'skills': _skill_rows(skills), 'speakers': speaker_rows,
            'characters': [{**row, 'skills': _skill_rows(row['skills']), 'checks': _with_rates(row['checks'])} for row in rows],
            'unassigned_changes': unassigned_changes, 'unassigned_checks': unassigned_checks, 'keeper_checks': keeper_checks}


def investigator_statistics(person):
    """List stored observations chronologically, leaving sessions without an absolute reading blank."""
    experiences = {experience['session_id']: experience for experience in person.get('experiences', [])}
    timeline = []
    for session in reversed(person.get('sessions', [])):
        identifier = session['id']
        experience = experiences.get(identifier, {})
        point = {'session_id': identifier, 'title': session['title'], 'date': session.get('date') or ''}
        for vital in VITALS:
            stat = experience.get(vital) or {}
            point[vital] = {'value': _integer(stat.get('value')), 'delta': _integer(stat.get('delta')),
                            'max': _integer(stat.get('max')), 'refs': stat.get('refs', [])}
        timeline.append(point)
    return {'sessions': timeline}


def register_statistics(app, store):
    @app.get('/api/sessions/{identifier}/statistics')
    def read_session_statistics(identifier: str):
        session = store.get_session(identifier)
        report = session_statistics(session)
        archived = set()
        for person in session['investigators']:
            identities = person.get('appearance_record', {}).get('_dossier_identities') or [
                (person.get('name'), person.get('player')),
            ]
            for name, player in identities:
                archived.add((key(name), key(player)))
        names = {name for name, _ in archived}
        report['unlinked_characters'] = [
            ' · '.join(filter(None, (person['name'], person['player'])))
            for person in report['characters']
            if (key(person['name']), key(person['player'])) not in archived
            and (person['player'] or key(person['name']) not in names)
        ]
        return report

    @app.get('/api/investigators/{identifier}/statistics')
    def read_investigator_statistics(identifier: str):
        return investigator_statistics(store.get_investigator(identifier))
