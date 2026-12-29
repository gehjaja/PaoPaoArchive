from base64 import b64encode
import hashlib
import io
import json
from collections import Counter
import re
import sqlite3
import shutil
import tempfile
import unicodedata
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from uuid import uuid4

from .analysis import is_story_evidence, message_dates
from .appearance_changes import (
    ADOPTIONS, DISMISSALS, DISMISSAL_ACTIONS, START_ORDER_HINT, appearance_at, nearby_messages,
    observations as appearance_observations, sourced_description, start_hint, start_options,
    valid_adoptions, valid_dismissals,
)
from .parser import PARSER_VERSION, decode_log, parse_log
from .portrait_scope import SCHEMA as PORTRAIT_SCOPE_SCHEMA, effective, order_key, order_mode


from . import life_data

MODULE_FEATURE_SCHEMA = """
CREATE TABLE IF NOT EXISTS screenings (
    module TEXT PRIMARY KEY, revision INTEGER NOT NULL, edits TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS screening_progress (
    module TEXT, scope TEXT, frame TEXT NOT NULL, PRIMARY KEY(module, scope)
);
CREATE TABLE IF NOT EXISTS screening_assets (
    digest TEXT PRIMARY KEY, mime TEXT NOT NULL, data BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS module_features (
    module TEXT NOT NULL,
    feature TEXT NOT NULL CHECK (feature IN ('world', 'memoir', 'portrait')),
    metadata TEXT NOT NULL,
    mime TEXT,
    image BLOB,
    PRIMARY KEY (module, feature),
    CHECK ((image IS NULL AND mime IS NULL) OR
           (feature = 'portrait' AND image IS NOT NULL AND mime IS NOT NULL
            AND mime IN ('image/png', 'image/jpeg', 'image/webp')))
);
"""

PORTRAIT_SCHEMA = """
CREATE TABLE IF NOT EXISTS portrait_versions (
    id TEXT PRIMARY KEY, investigator_id TEXT NOT NULL REFERENCES investigators ON DELETE CASCADE,
    session_id TEXT REFERENCES sessions ON DELETE SET NULL,
    origin TEXT NOT NULL CHECK (origin IN ('legacy', 'uploaded', 'generated')),
    note TEXT NOT NULL, created TEXT NOT NULL, mime TEXT NOT NULL, data BLOB NOT NULL,
    is_current INTEGER NOT NULL CHECK (is_current IN (0, 1))
);
CREATE UNIQUE INDEX IF NOT EXISTS current_portrait_by_investigator
    ON portrait_versions (investigator_id) WHERE is_current=1;
CREATE INDEX IF NOT EXISTS portrait_history_by_investigator ON portrait_versions (investigator_id, created);
CREATE TABLE IF NOT EXISTS session_portraits (
    session_id TEXT NOT NULL REFERENCES sessions ON DELETE CASCADE,
    investigator_id TEXT NOT NULL REFERENCES investigators ON DELETE CASCADE,
    version_id TEXT REFERENCES portrait_versions ON DELETE SET NULL,
    PRIMARY KEY (session_id, investigator_id)
);
CREATE TABLE IF NOT EXISTS portrait_sources (
    version_id TEXT PRIMARY KEY REFERENCES portrait_versions ON DELETE CASCADE,
    title TEXT NOT NULL, date TEXT
);
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, digest TEXT UNIQUE NOT NULL, filename TEXT NOT NULL,
    raw BLOB NOT NULL, parsed TEXT NOT NULL, document TEXT NOT NULL,
    encoding TEXT NOT NULL, warnings TEXT NOT NULL, messages_count INTEGER NOT NULL,
    status TEXT NOT NULL, progress INTEGER NOT NULL, error TEXT NOT NULL,
    created TEXT NOT NULL, modified TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS investigators (id TEXT PRIMARY KEY, profile TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS appearances (
    session_id TEXT REFERENCES sessions ON DELETE CASCADE,
    investigator_id TEXT REFERENCES investigators ON DELETE CASCADE,
    record TEXT NOT NULL, PRIMARY KEY (session_id, investigator_id)
);
CREATE TABLE IF NOT EXISTS checkpoints (
    session_id TEXT REFERENCES sessions ON DELETE CASCADE,
    position INTEGER NOT NULL, result TEXT NOT NULL, PRIMARY KEY (session_id, position)
);
CREATE TABLE IF NOT EXISTS images (
    investigator_id TEXT REFERENCES investigators ON DELETE CASCADE,
    kind TEXT NOT NULL, mime TEXT NOT NULL, data BLOB NOT NULL,
    PRIMARY KEY (investigator_id, kind)
);
CREATE INDEX IF NOT EXISTS appearances_by_investigator ON appearances (investigator_id);
""" + MODULE_FEATURE_SCHEMA + PORTRAIT_SCHEMA + PORTRAIT_SCOPE_SCHEMA + life_data.SCHEMA
SESSION_COLUMNS = ('s.id, s.filename, s.document, s.encoding, s.warnings, s.messages_count, '
                   's.status, s.progress, s.error, s.created, s.modified')
SESSION_RECENCY = ("CASE WHEN json_extract(s.document, '$.date') GLOB "
                   "'[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]' "
                   "THEN json_extract(s.document, '$.date') ELSE substr(s.created, 1, 10) END DESC, s.created DESC, s.id DESC")
PROFILE_FIELDS = ('name', 'player', 'age', 'occupation', 'appearance', 'personality', 'bio', 'status')
HISTORY_FIELDS = ('age', 'occupation', 'appearance', 'personality', 'bio', 'status')
EVOLVING_FIELDS = ('status', 'bio', 'personality')
DOCUMENT_FIELDS = ('title', 'module', 'era', 'date', 'summary', 'recap', 'ending')
DOSSIER_REVIEWS = '_dossier_reviews'
DOSSIER_FRAGMENT_PATTERN = r'^[a-f0-9]{64}$'
KEEPER_PROFILES = '_keeper_profiles'
IMPORT_CONTINUATION = '_import_continuation'
EMPTY_DOCUMENT = dict.fromkeys(DOCUMENT_FIELDS, '')
ACTIVE = ('queued', 'running')
MAX_BACKUP = 4096 * 1024 * 1024


class Busy(ValueError):
    pass


class _LostSourceReference(Exception):
    pass


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def key(value):
    return ' '.join(unicodedata.normalize('NFKC', str(value or '')).casefold().split())


def known(value):
    return key(value) not in {'', '未知', '未提及', 'unknown', 'none', 'n/a'}


UNNAMED_PORTRAIT_MODULES = {'', '未知', '未命名', '未指定', '未提及', 'unknown', 'none', 'n/a'} | {
    label for status in ('未知', '未命名', '未指定') for subject in ('模组', '场景')
    for label in (status + subject, subject + status)
}
_DICE_CONTROL = re.compile(r'^\s*(?:由<+[^<>\n]+>+代骰[：:]|切换乐者[^\n]+[，,]\s*绑定成功)')
_GENERIC_ROSTER_NAMES = {'kp', 'gm', 'pl', 'pc', '守秘人', '守密人', '主持人', '玩家', '调查员'}
CONFIRMED_IDENTITIES = '_confirmed_identities'
MERGED_PROFILES = '_merged_profiles'


def portrait_module(value):
    name = key(value)
    return name if name.replace(' ', '') not in UNNAMED_PORTRAIT_MODULES else None


def keeper_only_names(messages):
    keepers, players = set(), set()
    for message in messages:
        role = message.get('role')
        if role == 'keeper':
            keepers.add(key(message.get('speaker')))
        elif role == 'player':
            players.update((key(message.get('speaker')), key(message.get('character'))))
    return keepers - players - {''}


def roster_evidence(messages):
    controls = Counter(key(m['speaker']) for m in messages if _DICE_CONTROL.match(m['text']))
    dice = {key(m['speaker']) for m in messages if m.get('role') == 'dice'}
    declared = {key(m['speaker']) for m in messages if m.get('role') == 'player' and m.get('character')}
    bots = ({speaker for speaker, count in controls.items() if count >= 2 or speaker in dice}
            | (dice - {key(m['speaker']) for m in messages if is_story_evidence(m)})) - declared - {''}
    actors, peers = {}, {}
    for message in messages:
        speaker = key(message.get('speaker'))
        if not speaker or speaker in bots or message.get('kind') != 'story':
            continue
        role, character = message.get('role'), key(message.get('character'))
        if role in ('keeper', 'player') and speaker not in _GENERIC_ROSTER_NAMES:
            peers.setdefault(speaker, role)
            if role == 'player':
                peers[speaker] = role
        if role == 'player' and character in ('', speaker):
            actors.setdefault(speaker, message)
    return actors, peers, bots


def same_roster(name, current, previous):
    sid, module, (actors, peers, _) = current
    other, other_module, (other_actors, other_peers, _) = previous
    if name not in actors or name not in other_actors:
        return False
    if sid == other:
        return True
    left, right = portrait_module(module), portrait_module(other_module)
    if left and right and left != right:
        return False
    return any('player' in (peers[peer], other_peers[peer]) for peer in (peers.keys() & other_peers.keys()) - {name})


def sourced_receipt_alias(name, nickname, refs, messages):
    if len(name) < 2 or name == nickname or not (nickname.startswith(name) or nickname.endswith(name)):
        return False
    refs = set(refs)
    short_name = re.compile(rf'(?<![a-z0-9_]){re.escape(name)}(?![a-z0-9_])')
    return (not any(key(message.get('speaker')) == name and is_story_evidence(message) for message in messages)
            and any(message['id'] in refs and is_story_evidence(message)
                    and short_name.search(key(message['text']).replace(nickname, ' ')) for message in messages))


def is_roleplay_speaker(message):
    return (message.get('kind') == 'story' and
            (message.get('role') == 'player' or (message.get('role') == 'unknown' and
             message['text'].lstrip().startswith(('#', '＃', '“', '「', '"', '＂')))))


def round_identity_pairs(record, profile, messages):
    if '_dossier_identities' in record:
        return record['_dossier_identities']
    explicit = {(key(m['character']), key(m['speaker'])): (m['character'], m['speaker'])
                for m in messages if m.get('character') and m.get('role') == 'player'}
    aliases = profile.get('_identity', [])
    pairs = [explicit[tuple(pair)] for pair in aliases if tuple(pair) in explicit]
    if pairs or not aliases:
        return pairs
    # Older records used their original alias only when it was mentioned in this round.
    first = aliases[0]
    return [first] if first[0] and any(first[0] in key(m['text']) or first[0] == key(m['speaker']) for m in messages) else []


def _normalized_log(raw):
    decoded, _, warnings = decode_log(raw)
    if warnings:
        return None
    lines = decoded.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    return '\n'.join(line.rstrip(' \t') for line in lines).rstrip('\n')


def _content_digest(raw, normalized):
    if normalized is None:
        return 'bytes:' + hashlib.sha256(raw).hexdigest()
    return 'text:' + hashlib.sha256(normalized.encode('utf-8')).hexdigest()


def content_digest(raw):
    return _content_digest(raw, _normalized_log(raw))


def _matching_exports(db, normalized):
    if not normalized or '\n' not in normalized:
        return []
    rows = db.execute('SELECT id,digest,json_extract(document, ?) AS predecessor FROM sessions '
                      "WHERE digest GLOB 'text:*' AND messages_count>0 ORDER BY created,id",
                      (f'$.{IMPORT_CONTINUATION}.from_session_id',)).fetchall()
    predecessors = {row['id']: row['predecessor'] for row in rows}
    covered = {}

    def has_archived_prefix(identifier):
        # A continuation covers the full export only while its earlier archive entries still exist.
        chain = set()
        while identifier in predecessors and identifier not in covered and identifier not in chain:
            chain.add(identifier)
            identifier = predecessors[identifier]
        complete = identifier is None or covered.get(identifier, False)
        covered.update(dict.fromkeys(chain, complete))
        return complete

    snapshots = {}
    for row in rows:
        if has_archived_prefix(row['id']):
            snapshots.setdefault(row['digest'].split(':', 2)[1], []).append(row['id'])
    if not snapshots:
        return []

    # Fingerprint each complete line prefix in one pass using the same normalization as exact deduplication.
    prefix = hashlib.sha256()
    lines = normalized.split('\n')
    matches = []
    physical_lines = 0
    for index, line in enumerate(lines[:-1], 1):
        if index > 1:
            prefix.update(b'\n')
        prefix.update(line.encode('utf-8'))
        # Count physical lines the same way as parse_log for Unicode separators too.
        physical_lines += len((line + '\n').splitlines())
        if line and (matched := snapshots.get(prefix.hexdigest())):
            matches.extend((identifier, physical_lines) for identifier in matched)
    return sorted(matches, key=lambda match: -match[1])


def _previous_export(db, normalized):
    return next(iter(_matching_exports(db, normalized)), (None, 0))


def _split_references(previous, upgraded):
    if previous.get('quality', {}).get('format') != upgraded.get('quality', {}).get('format'):
        return None

    def lines(text):
        return [line.strip() for line in text.splitlines() if line.strip()]

    before, after = previous['messages'], upgraded['messages']
    replacements = {}
    position = 0
    for index, original in enumerate(before):
        end = before[index + 1]['line'] if index + 1 < len(before) else None
        start = position
        while position < len(after) and (end is None or after[position]['line'] < end):
            position += 1
        parts = after[start:position]
        if (not parts or any(part['line'] < original['line'] or part['speaker'] != original['speaker']
                             or part['time'] != original['time'] for part in parts)
                or [line for part in parts for line in lines(part['text'])] != lines(original['text'])):
            return None
        replacements[original['id']] = parts
    return replacements if position == len(after) else None


def _merged_inline_references(previous, upgraded, raw):
    if any(result.get('quality', {}).get('format') != 'inline' for result in (previous, upgraded)):
        return None
    before, after = previous['messages'], upgraded['messages']
    if not after or len(after) >= len(before):
        return None
    raw_lines = decode_log(raw)[0].splitlines()
    original_at = {message['line']: message for message in before}
    bodies = []
    for part in after:
        lines = part['text'].split('\n')
        anchor = original_at.get(part['line'])
        if anchor and anchor['speaker'] and not anchor['text'].strip() and part['text']:
            lines.insert(0, '')
        bodies.append(lines)

    replacements = {}
    position = 0
    for original in before:
        line = original['line']
        while position + 1 < len(after) and after[position + 1]['line'] <= line:
            position += 1
        part = after[position]
        offset = line - part['line']
        if not 0 <= offset < len(bodies[position]) or not 1 <= line <= len(raw_lines):
            return None
        text = bodies[position][offset].strip()
        if offset == 0:
            if text != original['text'].strip():
                return None
            if original['speaker'] or original['time']:
                if (original['speaker'], original['time']) != (part['speaker'], part['time']):
                    return None
            elif text != raw_lines[line - 1].strip():
                return None
        elif text != raw_lines[line - 1].strip() or not text.endswith(original['text'].strip()):
            return None
        replacements[original['id']] = [part]
    return replacements


def _rebase_refs(refs, replacements, include=None):
    return sorted({part['id'] for ref in refs for part in replacements.get(ref, [])
                   if include is None or include(part)})


def _profile_evidence(message):
    return is_story_evidence(message) or message.get('setup') or message.get('character_card')


def combine_appearances(current, incoming):
    result = {**current, 'refs': sorted(set(current.get('refs', []) + incoming.get('refs', []))),
              'text': '\n'.join(dict.fromkeys(filter(None, (current.get('text'), incoming.get('text'))))),
              'status': incoming.get('status') or current.get('status', ''),
              'status_refs': incoming.get('status_refs', []) if incoming.get('status') else current.get('status_refs', []),
              'conflicts': current.get('conflicts', []) + incoming.get('conflicts', [])}
    identities = current.get('_dossier_identities', [])[:]
    identities.extend(pair for pair in incoming.get('_dossier_identities', []) if pair not in identities)
    if identities:
        result['_dossier_identities'] = identities
    observations = {**current.get('observations', {}), **incoming.get('observations', {})}
    if observations:
        result['observations'] = observations
    cards = {tuple(card['refs']): card for card in current.get('character_cards', []) + incoming.get('character_cards', [])}
    if cards:
        result['character_cards'] = [cards[refs] for refs in sorted(cards)]
    for field in ('san', 'hp'):
        if field not in incoming:
            continue
        if field not in result:
            result[field] = incoming[field]
            continue
        earlier, later = sorted((result[field], incoming[field]), key=lambda item: max(item.get('refs', [0])))
        earlier_refs, later_refs = set(earlier['refs']), set(later['refs'])
        delta = later['delta'] if later['delta'] is not None else earlier['delta']
        if not earlier_refs & later_refs and earlier['delta'] is not None and later['delta'] is not None:
            delta = earlier['delta'] + later['delta']
        value = later['value']
        if value is None and earlier['value'] is not None and min(later_refs) > max(earlier_refs):
            value = earlier['value'] + (later['delta'] or 0)
        result[field] = {'delta': delta, 'value': value, 'refs': sorted(earlier_refs | later_refs)}
        maximum = later.get('max', earlier.get('max'))
        if type(maximum) is int:
            result[field]['max'] = maximum
    return result


class Store:
    def __init__(self, directory: Path, *, upgraded=False):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / 'archive.sqlite3'
        self.lock = RLock()
        self._module_tasks = set()
        self._search_cache = {}
        self.upgrade_point = None
        if self.path.exists() and self.path.stat().st_size:
            folder=self.directory/'recovery'
            needs_first_point = not any(folder.glob('*-before140.zip'))
            if upgraded:
                # Take a fresh snapshot before any schema or content migration. A
                # daily point may predate the most recent session or manual edit.
                try:
                    self.upgrade_point = self.recovery_point('before140' if needs_first_point else 'upgrade')
                except (OSError, ValueError, sqlite3.Error, zipfile.LargeZipFile) as exc:
                    raise RuntimeError('未能保存升级前的档案，已暂停打开。请检查档案目录的空间和写入权限后重试。') from exc
            elif needs_first_point:
                self.recovery_point('before140')
            elif not any(folder.glob(datetime.now().strftime('%Y%m%d')+'-*-daily.zip')):
                self.recovery_point('daily')
        with self.connect() as db:
            old_portrait_schema = not db.execute("SELECT 1 FROM sqlite_schema WHERE name='portrait_sources'").fetchone()
            old_scope_schema = not db.execute("SELECT 1 FROM sqlite_schema WHERE name='portrait_manual_pins'").fetchone()
            db.executescript('BEGIN IMMEDIATE;\n' + SCHEMA)
            self._upgrade_portraits(db, repair_empty=old_portrait_schema)
            if old_scope_schema:
                self._upgrade_portrait_pins(db)
            db.execute("UPDATE sessions SET status='failed', error='应用已重启，可从已完成的分段继续。' "
                       "WHERE status IN ('queued','running')")
            self._upgrade_logs(db)
            for row in db.execute('SELECT * FROM investigators').fetchall():
                profile = json.loads(row['profile'])
                if profile.get('portrait_status') in ACTIVE:
                    profile.update(portrait_status='failed', portrait_error='应用已重启，可重新生成画像。')
                    self._put_profile(db, row['id'], profile)
            self._repair_split_investigators(db)
            from .screening import repair_audiences
            repair_audiences(db)
            # Pre-1.4 consent did not name the selected provider. Require a new grant.
            for pid,rev,raw in db.execute("SELECT * FROM life_profiles WHERE json_extract(data,'$.auto')=1 AND coalesce(json_extract(data,'$.grant'),'')=''").fetchall():
                data=life_data.Life.model_validate_json(raw)
                data.auto=False
                life_data.write(db,pid,rev,data)

    @contextmanager
    def connect(self):
        with self.lock:
            db = sqlite3.connect(self.path)
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            try:
                with db:
                    yield db
            finally:
                db.close()

    @staticmethod
    def _row(db, table, identifier):
        row = db.execute(f'SELECT * FROM {table} WHERE id=?', (identifier,)).fetchone()
        if row is None:
            raise KeyError(identifier)
        return row

    def import_log(self, filename, raw, *, continuation=True):
        normalized = _normalized_log(raw)
        digest = _content_digest(raw, normalized)
        with self.connect() as db:
            previous, after_line = _previous_export(db, normalized) if continuation else (None, 0)
            return self._write_import(db, filename, raw, digest, previous, after_line)

    @staticmethod
    def _existing_import(db, digest):
        row = db.execute('SELECT id FROM sessions WHERE digest=? OR digest GLOB ? ORDER BY created,id LIMIT 1',
                         (digest, digest + ':*')).fetchone()
        return row['id'] if row else None

    def _write_import(self, db, filename, raw, digest, previous=None, after_line=0, *, reviewed=False, module='',identities=None):
        if existing := self._existing_import(db, digest):
            return {'id': existing, 'duplicate': True}
        parsed = parse_log(raw, after_line=after_line)
        if identities:
            for message in parsed['messages']:
                name=message.get('character')
                if message['role']=='player' and name in identities:
                    message['character']=identities[name]
                    for detail in [message.get('character_card',{}),*message.get('changes',[])]:
                        if detail.get('character')==name:
                            detail['character']=identities[name]
        skipped = parsed.pop('skipped_messages', 0)
        if previous and not skipped:
            if reviewed:
                raise Busy('续导范围已变化，请重新核对后导入。')
            parsed['warnings'].append('文件开头与已导入日志一致，无法确认新增内容的发言边界，本次已归档整份日志。')
        filename = re.split(r'[\\/]', filename)[-1][:240]
        identifier = uuid4().hex
        document = {**EMPTY_DOCUMENT, 'title': Path(filename).stem or '未命名团次',
                    'module': '未知', 'era': '未知', 'ending': '未知', '_parse_quality': parsed['quality'],
                    'date': next(iter(message_dates(parsed['messages'])), '')}
        if portrait_module(module):
            document.update(module=module,_edited=['module'])
        result = {'id': identifier, 'duplicate': False}
        if skipped:
            result['continuation'] = {'from_session_id': previous, 'skipped_messages': skipped}
            document[IMPORT_CONTINUATION] = {**result['continuation'], 'after_line': after_line}
        timestamp = now()
        db.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   (identifier, digest, filename, raw, encode(parsed), encode(document), parsed['encoding'],
                    encode(parsed['warnings']), len(parsed['messages']), 'imported', 0, '', timestamp, timestamp))
        messages = parsed['messages']
        evidence = roster_evidence(messages)
        self._record_roster(db, identifier, document['module'], [], self._transcript_entries(db, messages, evidence),
                            messages, evidence=evidence)
        return result

    def _upgrade_logs(self, db):
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version >= PARSER_VERSION:
            return
        seen = set()
        identifiers = db.execute('SELECT id FROM sessions ORDER BY created,id').fetchall()
        for (identifier,) in identifiers:
            row = Store._row(db, 'sessions', identifier)
            digest = content_digest(row['raw'])
            stored_digest = digest + ':' + identifier if digest in seen else digest
            seen.add(digest)
            document = json.loads(row['document'])
            previous = json.loads(row['parsed'])
            if document.get('_manual_hosts'):
                # Preserve the message index used for reversible role corrections.
                continue
            if version == 7 and previous.get('quality', {}).get('format') != 'inline':
                continue
            after_line = document.get(IMPORT_CONTINUATION, {}).get('after_line', 0)
            upgraded = parse_log(row['raw'], after_line=after_line)
            skipped = upgraded.pop('skipped_messages', 0)
            if not skipped and after_line:
                upgraded = previous
            if not known(document.get('date')) and 'date' not in document.get('_edited', []):
                document['date'] = next(iter(message_dates(upgraded['messages'])), document.get('date', ''))
            same_index = [item['line'] for item in previous['messages']] == [item['line'] for item in upgraded['messages']]
            has_appearances = db.execute('SELECT 1 FROM appearances WHERE session_id=?', (identifier,)).fetchone()
            has_references = (has_appearances or any(document.get(field) for field in ('sources', 'events', 'clues', 'quotes'))
                              or db.execute("SELECT 1 FROM investigators, json_each(profile, '$.field_sources') "
                                            "WHERE json_extract(value, '$.session_id')=?", (identifier,)).fetchone())
            replacements = _split_references(previous, upgraded) if not same_index and has_references else None
            inline_changed = (previous.get('quality', {}).get('format') == 'inline'
                              and upgraded['messages'] != previous['messages'])
            inline_merge = inline_changed and len(upgraded['messages']) < len(previous['messages'])
            protected = inline_changed and self._protect_inline_decisions(db, identifier, document, upgraded['messages'])
            if inline_merge and not protected and has_references:
                replacements = _merged_inline_references(previous, upgraded, row['raw'])
                if replacements is not None:
                    rebased = self._try_inline_rebase(db, identifier, document, replacements)
                    if rebased is None:
                        replacements = None
                    else:
                        document = rebased
            if not protected and (same_index or not has_references or replacements is not None):
                if replacements is not None and not inline_merge:
                    self._rebase_session_refs(db, identifier, document, replacements)
                if skipped:
                    document[IMPORT_CONTINUATION]['skipped_messages'] = skipped
                if not same_index and row['status'] == 'complete':
                    document['review_note'] = '原始发言已按新版重新分段。可重新分析卷宗，让剧情提取采用新的发言分类。'
                if upgraded['messages'] != previous['messages']:
                    db.execute('DELETE FROM checkpoints WHERE session_id=?', (identifier,))
                    if row['status'] == 'failed':
                        db.execute("UPDATE sessions SET progress=0,error='原文已按新版解析，可重新运行分析。' WHERE id=?",
                                   (identifier,))
                document['_parse_quality'] = upgraded['quality']
                if has_appearances:
                    self._detach_keeper_profiles(db, identifier, document, upgraded['messages'])
                db.execute('UPDATE sessions SET digest=?,parsed=?,document=?,encoding=?,warnings=?,messages_count=? WHERE id=?',
                           (stored_digest, encode(upgraded), encode(document), upgraded['encoding'],
                            encode(upgraded['warnings']), len(upgraded['messages']), identifier))
                if has_appearances and upgraded['messages'] != previous['messages']:
                    self._refresh_parsed_observations(db, identifier, upgraded['messages'])
                if not has_appearances:
                    self._record_roster(db, identifier, document['module'], [], self._explicit_entries(upgraded['messages']),
                                        upgraded['messages'])
                else:
                    previous_people = db.execute(
                        'SELECT i.* FROM investigators i JOIN appearances a ON i.id=a.investigator_id WHERE a.session_id=?',
                        (identifier,),
                    ).fetchall()
                    known_names = {name for member in previous_people
                                   for name, _ in json.loads(member['profile']).get('_identity', [])}
                    inferred = self._receipt_entries(upgraded['messages'], known_names)
                    self._record_roster(db, identifier, document['module'], previous_people, inferred, upgraded['messages'])
            else:
                warnings = previous['warnings']
                message = ('此团次沿用已有原文编号，以保留玩家卷宗校对、结案关联或外貌决定。'
                           if protected else '新版解析会改变原文编号。此团次沿用已有编号以保留卷宗引用。')
                if message not in warnings:
                    warnings.append(message)
                db.execute('UPDATE sessions SET digest=?,parsed=?,document=?,warnings=? WHERE id=?',
                           (stored_digest, encode(previous), encode(document), encode(warnings), identifier))
        db.execute(f'PRAGMA user_version={PARSER_VERSION}')
        if version < 7:
            self._repair_demo_identity(db)

    @staticmethod
    def _protect_inline_decisions(db, identifier, document, messages):
        # Player review hashes include the original message boundary and speaker.
        if document.get(DOSSIER_REVIEWS) or db.execute(
                "SELECT 1 FROM sessions, json_each(document, ?) WHERE json_extract(value, '$.resolves.session')=? LIMIT 1",
                (f'$.{DOSSIER_REVIEWS}', identifier)).fetchone():
            return True
        texts = {message['line']: message['text'] for message in messages}
        for prop in (ADOPTIONS, DISMISSALS):
            for row in db.execute("SELECT value FROM investigators, json_each(profile, ?) "
                                  "WHERE json_extract(value, '$.source_session_id')=?", (f'$.{prop}', identifier)):
                evidence = json.loads(row['value'])
                if evidence['excerpt'] not in texts.get(evidence['line'], ''):
                    return True
        return False

    def _try_inline_rebase(self, db, session, document, replacements):
        updated = json.loads(encode(document))
        db.execute('SAVEPOINT inline_references')
        try:
            self._rebase_session_refs(db, session, updated, replacements, require_destination=True)
        except _LostSourceReference:
            db.execute('ROLLBACK TO inline_references')
            return None
        finally:
            db.execute('RELEASE inline_references')
        return updated

    def _repair_demo_identity(self, db):
        from .demo import SAMPLE

        digests = {content_digest(sample['raw'].encode()) for sample in SAMPLE}
        rows = db.execute("SELECT i.id, i.profile, s.digest FROM investigators i "
                          "JOIN appearances a ON i.id=a.investigator_id JOIN sessions s ON s.id=a.session_id "
                          "WHERE json_extract(s.document, '$.sample')=1")
        canonical, decorated = set(), set()
        for row in rows:
            if ':'.join(row['digest'].split(':')[:2]) not in digests:
                continue
            profile = json.loads(row['profile'])
            identities = profile.get('_identity', [])
            if ['沈知秋', '阿雾'] in identities and profile.get('portrait_status') not in ACTIVE:
                canonical.add(row['id'])
            elif (identities == [['报社记者沈知秋', '阿雾']] and not profile.get('_edited')
                  and profile.get('portrait_status') not in ACTIVE
                  and not db.execute('SELECT 1 FROM images WHERE investigator_id=? UNION ALL '
                                     'SELECT 1 FROM portrait_versions WHERE investigator_id=?', (row['id'], row['id'])).fetchone()):
                decorated.add(row['id'])
        if len(canonical) == 1 and len(decorated) == 1:
            source, target = next(iter(decorated)), next(iter(canonical))
            source_rounds = db.execute("SELECT a.session_id, a.record, s.digest FROM appearances a JOIN sessions s ON s.id=a.session_id "
                                       "WHERE a.investigator_id=?", (source,)).fetchall()
            if all(':'.join(row['digest'].split(':')[:2]) in digests for row in source_rounds):
                for row in source_rounds:
                    record = json.loads(row['record'])
                    former = record.get('_dossier_identities', [['报社记者沈知秋', '阿雾']])
                    record['_dossier_identities'] = [['沈知秋', '阿雾'], *former]
                    db.execute('UPDATE appearances SET record=? WHERE investigator_id=? AND session_id=?',
                               (encode(record), source, row['session_id']))
                self._merge_investigator_records(db, source, target)

    def _detach_keeper_profiles(self, db, session, document, messages):
        keepers = keeper_only_names(messages)
        if not keepers:
            return
        rows = db.execute('SELECT i.id, i.profile, a.record FROM investigators i JOIN appearances a '
                          'ON i.id=a.investigator_id WHERE a.session_id=?', (session,)).fetchall()
        excluded = set(document.get(KEEPER_PROFILES, []))
        for row in rows:
            profile = json.loads(row['profile'])
            pairs = json.loads(row['record']).get('_dossier_identities') or profile.get('_identity', [])
            if not pairs or not all(key(name) in keepers or key(player) in keepers for name, player in pairs):
                continue
            db.execute('DELETE FROM appearances WHERE session_id=? AND investigator_id=?', (session, row['id']))
            excluded.add(row['id'])
            if not db.execute('SELECT 1 FROM appearances WHERE investigator_id=?', (row['id'],)).fetchone():
                profile[KEEPER_PROFILES] = True
                self._put_profile(db, row['id'], profile)
        if excluded:
            document[KEEPER_PROFILES] = sorted(excluded)

    def _refresh_parsed_observations(self, db, session, messages):
        rows = db.execute('SELECT a.investigator_id, a.record, i.profile FROM appearances a '
                          'JOIN investigators i ON i.id=a.investigator_id WHERE a.session_id=?', (session,)).fetchall()
        identities = Counter(name for row in rows for name in {
            name for name, _ in json.loads(row['profile']).get('_identity', [])})
        for row in rows:
            profile = json.loads(row['profile'])
            aliases = profile.get('_identity', [])
            if not aliases:
                continue
            names = {name for name, _ in aliases}
            players = {player for name, player in aliases if identities[name] > 1}
            stats, cards = self._parsed_observations(messages, names, players)
            record = json.loads(row['record'])
            for field in ('san', 'hp', 'character_cards'):
                record.pop(field, None)
            record.update(stats)
            if cards:
                record['character_cards'] = cards
            db.execute('UPDATE appearances SET record=? WHERE session_id=? AND investigator_id=?',
                       (encode(record), session, row['investigator_id']))

    @staticmethod
    def _rebase_session_refs(db, session, document, replacements, *, require_destination=False):
        # Inline merges have already verified the exact source lines, including identity receipts.
        profile_evidence = None if require_destination else _profile_evidence

        def rebase(refs, include):
            mapped = _rebase_refs(refs, replacements, include)
            if require_destination and any(not _rebase_refs([ref], replacements, include) for ref in refs):
                raise _LostSourceReference
            return mapped

        for field, refs in document.get('sources', {}).items():
            include = None if field == 'date' else is_story_evidence
            document['sources'][field] = rebase(refs, include)
        for field in ('events', 'clues'):
            for entry in document.get(field, []):
                entry['refs'] = rebase(entry.get('refs', []), is_story_evidence)
        if 'quotes' in document:
            quotes = []
            for entry in document['quotes']:
                def contains_quote(part):
                    return is_story_evidence(part) and entry['text'] in part['text']

                refs = rebase(entry.get('refs', []), contains_quote)
                if refs:
                    quotes.append({**entry, 'refs': refs})
            document['quotes'] = quotes

        for row in db.execute('SELECT investigator_id, record FROM appearances WHERE session_id=?', (session,)).fetchall():
            record = json.loads(row['record'])
            record['refs'] = rebase(record.get('refs', []), is_story_evidence)
            record['status_refs'] = rebase(record.get('status_refs', []), profile_evidence)
            for entry in [*record.get('conflicts', []), *record.get('observations', {}).values()]:
                entry['refs'] = rebase(entry.get('refs', []), profile_evidence)
            for card in record.get('character_cards', []):
                card['refs'] = rebase(card.get('refs', []), lambda part: part.get('character_card'))
            for field in ('san', 'hp'):
                if field in record:
                    def has_change(part):
                        return any(change['type'] == field for change in part.get('changes', []))

                    refs = rebase(record[field]['refs'], has_change)
                    if refs:
                        record[field]['refs'] = refs
                    else:
                        del record[field]
            db.execute('UPDATE appearances SET record=? WHERE session_id=? AND investigator_id=?',
                       (encode(record), session, row['investigator_id']))

        people = db.execute("SELECT DISTINCT investigators.* FROM investigators, json_each(profile, '$.field_sources') "
                            "WHERE json_extract(value, '$.session_id')=?", (session,)).fetchall()
        for row in people:
            profile = json.loads(row['profile'])
            for source in profile['field_sources'].values():
                if source['session_id'] == session:
                    source['refs'] = rebase(source['refs'], profile_evidence)
            Store._put_profile(db, row['id'], profile)

    def _session_view(self, db, row, full=False):
        identifier = row['id']
        document = json.loads(row['document'])
        count = db.execute('SELECT count(*) FROM appearances WHERE session_id=?', (identifier,)).fetchone()[0]
        view = {'id': identifier, 'filename': row['filename'], 'encoding': row['encoding'],
                'status': row['status'], 'progress': row['progress'], 'error': row['error'],
                'created': row['created'], 'modified': row['modified'],
                'messages_count': row['messages_count'], 'investigator_count': count,
                'warnings': json.loads(row['warnings']), 'events': [], 'clues': [], 'quotes': [],
                **{field: value for field, value in document.items() if not field.startswith('_')}}
        if not portrait_module(view.get('module')):
            view['module']='未知'
        if '_parse_quality' in document:
            view['parse_quality'] = document['_parse_quality']
        if continuation := document.get(IMPORT_CONTINUATION):
            view['continuation'] = {field: continuation[field] for field in ('from_session_id', 'skipped_messages')}
        if document.get('review_note'):
            view['warnings'].append(document['review_note'])
        if full:
            members = db.execute('SELECT i.*, a.record, p.version_id FROM investigators i '
                                 'JOIN appearances a ON i.id=a.investigator_id '
                                 'LEFT JOIN session_portraits p ON p.investigator_id=i.id AND p.session_id=a.session_id '
                                 'WHERE a.session_id=? ORDER BY a.rowid',
                                 (identifier,)).fetchall()
            view['host_aliases'] = sorted({name for h in document.get('_manual_hosts',{}).values() for name in h['names']})
            view['manual_hosts'] = {k:v['speaker'] for k,v in document.get('_manual_hosts',{}).items()}
            view['messages'] = json.loads(row['parsed'])['messages']
            view['investigators'] = [{**self._profile_view(db, member),
                                      'session_portrait_id': self._portrait_assignments(db, member['id'], identifier).get(identifier),
                                      'appearance_record': json.loads(member['record'])} for member in members]
        return view

    def library(self):
        with self.connect() as db:
            sessions = db.execute(f'SELECT {SESSION_COLUMNS} FROM sessions s ORDER BY {SESSION_RECENCY}').fetchall()
            people = db.execute("SELECT i.*, coalesce(a.session_count, 0) AS session_count FROM investigators i "
                                "LEFT JOIN (SELECT investigator_id, count(*) AS session_count FROM appearances "
                                "GROUP BY investigator_id) a ON a.investigator_id=i.id "
                                "WHERE coalesce(json_extract(i.profile, '$._keeper_profiles'), 0)=0 ORDER BY i.rowid").fetchall()
            return {'sessions': [self._session_view(db, session) for session in sessions],
                    'investigators': [{**self._profile_view(db, person), 'session_count': person['session_count']}
                                      for person in people]}

    def set_host(self, sid, pid, undo=False):
        with self.connect() as db:
            row=self._row(db,'sessions',sid)
            doc=json.loads(row['document'])
            parsed=json.loads(row['parsed'])
            messages=parsed['messages']
            profile=json.loads(self._row(db,'investigators',pid)['profile'])
            if row['status'] in ACTIVE or profile.get('portrait_status') in ACTIVE:
                raise Busy('请等分析和画像任务结束后再校对身份。')
            manual=doc.setdefault('_manual_hosts',{})
            blocked=set(doc.get(KEEPER_PROFILES,[]))
            link=db.execute('SELECT record FROM appearances WHERE session_id=? AND investigator_id=?',(sid,pid)).fetchone()
            if undo:
                if pid not in manual or link:
                    raise ValueError('本团身份已变化，请刷新。')
                saved=manual.pop(pid)
                for m in messages:
                    if str(m['id']) in saved['roles']:
                        m['role']=saved['roles'][str(m['id'])]
                db.execute('INSERT INTO appearances(session_id,investigator_id,record) VALUES (?,?,?)',
                           (sid,pid,encode(saved['record'])))
                profile.pop(KEEPER_PROFILES,None)
                blocked.discard(pid)
            else:
                if not link or pid in manual:
                    raise ValueError('请刷新本团出场名单。')
                record=json.loads(link[0])
                pairs=round_identity_pairs(record,profile,messages)
                names={key(n) for n,_ in pairs if known(n)}
                accounts={key(p) for _,p in pairs if known(p)}
                speakers={m['speaker'] for m in messages if m['role']!='dice' and key(m['speaker']) in (accounts or names)}
                if len(speakers)!=1:
                    raise ValueError('没有唯一对应的发言账号，无法安全设为主持人。')
                speaker=speakers.pop()
                for other in db.execute('SELECT record FROM appearances WHERE session_id=? AND investigator_id<>?',(sid,pid)):
                    if any(key(p or n)==key(speaker) for n,p in json.loads(other[0]).get('_dossier_identities',[])):
                        raise ValueError('本团该账号对应多个角色，请先核对别名。')
                roles={}
                for m in messages:
                    if m['speaker']==speaker and m['role']!='dice':
                        roles[str(m['id'])]=m['role']
                        m['role']='keeper'
                manual[pid]=dict(speaker=speaker,roles=roles,record=record,names=sorted(names|{key(speaker)}))
                db.execute('DELETE FROM appearances WHERE session_id=? AND investigator_id=?',(sid,pid))
                if not db.execute('SELECT 1 FROM appearances WHERE investigator_id=?',(pid,)).fetchone():
                    profile[KEEPER_PROFILES]=True
                blocked.add(pid)
            self._put_profile(db,pid,profile)
            doc[KEEPER_PROFILES]=sorted(blocked)
            db.execute('DELETE FROM checkpoints WHERE session_id=?',(sid,))
            db.execute("""UPDATE sessions SET parsed=?,document=?,modified=?,
                       progress=CASE WHEN status='failed' THEN 0 ELSE progress END,
                       error=CASE WHEN status='failed' THEN '身份已校对，请重新生成卷宗。' ELSE error END WHERE id=?""",
                       (encode(parsed),encode(doc),now(),sid))
        return {'ok':True}

    def hosts(self):
        # A keeper in one session may play an investigator in another.
        with self.connect() as db:
            return [dict(row) for row in db.execute('''
                SELECT s.id AS sid, json_extract(m.value,'$.speaker') AS speaker,
                       count(*) AS total, min(json_extract(m.value,'$.id')) AS ref
                FROM sessions s, json_each(s.parsed,'$.messages') m
                WHERE json_extract(m.value,'$.role')='keeper'
                GROUP BY s.id, speaker ORDER BY s.created DESC, ref
            ''')]

    def search_raw(self, query, *, page, limit):
        query = query.strip()
        if not query:
            return {'hits': [], 'has_more': False}
        pattern = re.compile(re.escape(query), re.IGNORECASE)

        def matches(text, speaker, character):
            return any(pattern.search(value) for value in (text, speaker, character) if value)

        with self.connect() as db:
            # Page in archive order, stopping as soon as the next hit proves another page exists.
            rows=[]
            skip=(page-1)*limit
            for session in db.execute(f"SELECT id,filename,document,parsed,modified FROM sessions s ORDER BY {SESSION_RECENCY}"):
                sid=session['id']
                stamp=(sid,session['modified'])
                messages=self._search_cache.get(stamp)
                if messages is None:
                    messages=[{k:m.get(k) for k in ('id','line','time','speaker','character','text')}
                              for m in json.loads(session['parsed'])['messages']]
                    if len(self._search_cache)>=32:
                        self._search_cache.pop(next(iter(self._search_cache)))
                    if len(session['parsed'])<2_000_000:
                        self._search_cache[stamp]=messages
                doc=json.loads(session['document'])
                for message in messages:
                    if not matches(message['text'],message['speaker'],message['character']):
                        continue
                    if skip:
                        skip-=1
                        continue
                    rows.append(dict(session_id=sid,title=doc.get('title') or session['filename'],
                                     module=doc.get('module'),date=doc.get('date'),ref=message['id'],
                                     **{k:v for k,v in message.items() if k!='id'}))
                    if len(rows)>limit:
                        break
                if len(rows)>limit:
                    break
        hits = []
        for row in rows[:limit]:
            hit = dict(row)
            text = hit.pop('text') or ''
            if match := pattern.search(text):
                start = max(0, match.start() - 60)
                end = min(len(text), match.end() + 120)
                before = ('…' if start else '') + text[start:match.start()]
                after = text[match.end():end] + ('…' if end < len(text) else '')
                hit['excerpt'] = {'before': before, 'match': match[0], 'after': after}
            else:
                hit['excerpt'] = {'before': text[:180] + ('…' if len(text) > 180 else ''), 'match': '', 'after': ''}
            hits.append(hit)
        return {'hits': hits, 'has_more': len(rows) > limit}

    def get_module_feature(self, module, feature):
        with self.connect() as db:
            row = db.execute('SELECT metadata FROM module_features WHERE module=? AND feature=?', (module, feature)).fetchone()
            return json.loads(row['metadata']) if row else {}

    @contextmanager
    def module_task(self, module, feature):
        task = (module, feature)
        with self.lock:
            if task in self._module_tasks:
                raise Busy('这个模组的任务正在运行。')
            self._module_tasks.add(task)
        try:
            yield
        finally:
            with self.lock:
                self._module_tasks.remove(task)

    def get_module_feature_image(self, module, feature):
        with self.connect() as db:
            row = db.execute('SELECT mime,image FROM module_features WHERE module=? AND feature=? AND image IS NOT NULL',
                             (module, feature)).fetchone()
            return tuple(row) if row else None

    def put_module_feature(self, module, feature, data, image=None):
        if not portrait_module(module) or not isinstance(data, dict):
            raise ValueError('请给团次填写模组名称，再保存模组档案。')
        mime, content = image if image is not None else (None, None)
        with self.connect() as db:
            db.execute('INSERT INTO module_features VALUES (?,?,?,?,?) ON CONFLICT(module,feature) DO UPDATE SET '
                       'metadata=excluded.metadata,mime=coalesce(excluded.mime,module_features.mime),'
                       'image=coalesce(excluded.image,module_features.image)',
                       (module, feature, encode(data), mime, content))

    def get_session(self, identifier, *, full=True):
        with self.connect() as db:
            if full:
                row = self._row(db, 'sessions', identifier)
            else:
                row = db.execute(f'SELECT {SESSION_COLUMNS} FROM sessions s WHERE id=?', (identifier,)).fetchone()
                if row is None:
                    raise KeyError(identifier)
            return self._session_view(db, row, full=full)

    def raw(self, identifier):
        with self.connect() as db:
            return self._row(db, 'sessions', identifier)['raw']

    def preview_session_portrait_impact(self, identifier, changes):
        with self.connect() as db:
            db.execute('BEGIN')
            row = self._row(db, 'sessions', identifier)
            return self._session_portrait_impact(db, row, json.loads(row['document']), changes)

    def _session_portrait_impact(self, db, session, document, changes):
        fields = ('title', 'module', 'date')
        before = {field: document.get(field) for field in fields}
        after = {field: changes.get(field, before[field]) for field in fields}
        portraits = []
        retained_rules = []
        if before != after:
            people = db.execute('''SELECT i.id,json_extract(i.profile,'$.name') AS name
                                   FROM appearances a JOIN investigators i ON i.id=a.investigator_id
                                   WHERE a.session_id=? ORDER BY i.id''', (session['id'],)).fetchall()
            for person in people:
                row = self._portrait_rounds(db, person['id'], session['id'])[session['id']]
                updated = {**row, **after, 'title': after['title'] or session['filename'], 'group': portrait_module(after['module'])}
                rules = self._portrait_rules(db, person['id'])
                old = effective(row, rules.get(row['group'], ()))
                new = effective(updated, rules.get(updated['group'], ()))
                if old != new:
                    portraits.append({'investigator_id': person['id'], 'name': person['name'], 'before': old, 'after': new})
                for rule in rules.get(row['group'], ()):
                    mode = rule['mode']
                    if (rule['session_id'] == session['id'] and order_key(row, mode) == rule['start_key']
                            and (updated['group'] != row['group'] or order_key(updated, mode) != rule['start_key'])):
                        retained_rules.append({'investigator_id': person['id'], 'name': person['name'],
                                               **{field: rule[field] for field in ('module', 'mode', 'start_key', 'version_id')}})
        token = hashlib.sha256(encode([session['id'], before, after, portraits, retained_rules]).encode()).hexdigest()
        return {'token': token, 'portraits': portraits, 'retained_rules': retained_rules}

    @staticmethod
    def _move_scope(db, identifier, old, document):
        from .screening import move_round, attach_single
        target = document.get('module') or ''
        if old != target:
            move_round(db, identifier, old, target)
            for review in document.get(DOSSIER_REVIEWS, {}).values():
                review['module'] = target
        if portrait_module(target):
            attach_single(db, identifier, target)

    def edit_session(self, identifier, changes, *, portrait_impact_token=None):
        with self.connect() as db:
            if portrait_impact_token is not None:
                db.execute('BEGIN IMMEDIATE')
            row = self._row(db, 'sessions', identifier)
            document = json.loads(row['document'])
            if portrait_impact_token is not None:
                impact = self._session_portrait_impact(db, row, document, changes)
                if impact['token'] != portrait_impact_token:
                    raise Busy('团次画像影响已变化，请重新核对后保存。')
            changes = {field: value for field, value in changes.items() if document.get(field) != value}
            edited = set(document.get('_edited', []))
            edited.update(changes)
            for field in changes:
                document.get('sources', {}).pop(field, None)
            prior_module = document.get('module')
            document.update(changes, _edited=sorted(edited))
            if 'module' in changes:
                self._move_scope(db, identifier, prior_module, document)
            db.execute('UPDATE sessions SET document=?, modified=? WHERE id=?', (encode(document), now(), identifier))
        return self.get_session(identifier)

    def delete_session(self, identifier):
        with self.connect() as db:
            row = self._row(db, 'sessions', identifier)
            if row['status'] in ACTIVE:
                raise Busy('该团次正在分析，请等待任务结束。')
            self.recovery_point('session')
            self._search_cache.clear()
            from .screening import drop_round
            drop_round(db,self,identifier,json.loads(row['document']).get('module'))
            self._remember_portrait_sources(db, identifier)
            life_data.drop_session(db, identifier)
            db.execute('DELETE FROM sessions WHERE id=?', (identifier,))
            for item in db.execute("SELECT module, metadata FROM module_features WHERE feature='world'").fetchall():
                saved = json.loads(item['metadata'])
                if identifier in saved:
                    del saved[identifier]
                    db.execute("UPDATE module_features SET metadata=? WHERE module=? AND feature='world'",
                               (encode(saved), item['module']))

    def queue_analysis(self, identifier, reset=False):
        with self.connect() as db:
            row = self._row(db, 'sessions', identifier)
            if row['status'] in ACTIVE:
                return False
            if reset:
                db.execute('DELETE FROM checkpoints WHERE session_id=?', (identifier,))
            db.execute("UPDATE sessions SET status='queued',progress=?,error='' WHERE id=?",
                       (0 if reset else row['progress'], identifier))
            return True

    def analysis_wait(self, identifier, message):
        with self.connect() as db:
            db.execute("UPDATE sessions SET error=? WHERE id=? AND status='running'", (message, identifier))

    def analysis_progress(self, identifier, progress):
        with self.connect() as db:
            db.execute("UPDATE sessions SET status='running',progress=? WHERE id=?", (progress, identifier))

    def checkpoints(self, identifier):
        with self.connect() as db:
            return {row['position']: json.loads(row['result']) for row in
                    db.execute('SELECT * FROM checkpoints WHERE session_id=?', (identifier,))}

    def clear_checkpoints(self, identifier):
        with self.connect() as db:
            db.execute('DELETE FROM checkpoints WHERE session_id=?', (identifier,))

    def checkpoint(self, identifier, position, result):
        with self.connect() as db:
            db.execute('INSERT OR REPLACE INTO checkpoints VALUES (?,?,?)', (identifier, position, encode(result)))

    def fail_analysis(self, identifier, error):
        with self.connect() as db:
            db.execute("UPDATE sessions SET status='failed',error=? WHERE id=?", (error, identifier))

    def complete_analysis(self, identifier, result):
        with self.connect() as db:
            return self._complete_analysis(db, identifier, result)

    def _complete_analysis(self, db, identifier, result):
        row = self._row(db, 'sessions', identifier)
        existing = json.loads(row['document'])
        document = {field: value for field, value in result.items() if field != 'investigators'}
        if 'sources' in document:
            document['sources'] = document['sources'].copy()
        for field in DOCUMENT_FIELDS:
            if field in existing.get('_edited', []) or (field in ('title', 'date') and not known(document.get(field))):
                document[field] = existing[field]
                document.get('sources', {}).pop(field, None)
            else:
                document.setdefault(field, existing.get(field, ''))
        document['_edited'] = existing.get('_edited', [])
        if '_parse_quality' in existing:
            document['_parse_quality'] = existing['_parse_quality']
        for field in (DOSSIER_REVIEWS, KEEPER_PROFILES, IMPORT_CONTINUATION, '_manual_hosts', '_reports', '_cover'):
            if field in existing:
                document[field] = existing[field]
        # Resolve old frame IDs while the original roster and module still exist.
        self._move_scope(db, identifier, existing.get('module'), document)
        previous = db.execute('SELECT i.* FROM investigators i JOIN appearances a ON i.id=a.investigator_id '
                              'WHERE a.session_id=?', (identifier,)).fetchall()
        db.execute('DELETE FROM appearances WHERE session_id=?', (identifier,))
        messages = json.loads(row['parsed'])['messages']
        evidence = roster_evidence(messages)
        entries = self._session_entries(db, messages, result.get('investigators', []), evidence)
        excluded={n for host in document.get('_manual_hosts',{}).values() for n in host['names']}
        entries=[e for e in entries if key(e.get('name')) not in excluded and key(e.get('player')) not in excluded]
        people = self._record_roster(db, identifier, document['module'], previous, entries, messages, evidence=evidence)
        db.execute("UPDATE sessions SET document=?,status='complete',progress=100,error='',modified=? WHERE id=?",
                   (encode(document), now(), identifier))
        self._retire_reanalyzed_receipts(db, identifier, previous, entries)
        return people

    def _profile_view(self, db, row):
        identifier = row['id']
        reference = db.execute("SELECT 1 FROM images WHERE investigator_id=? AND kind='reference'", (identifier,)).fetchone()
        portrait = self._current_portrait(db, identifier)
        result = json.loads(row['profile'])
        evolving = set(EVOLVING_FIELDS).difference(result.get('_edited', []))
        if 'status' in evolving:
            result['status'] = ''
        if evolving:
            profiles = db.execute('SELECT a.session_id, a.record FROM appearances a '
                                  'JOIN sessions s ON a.session_id=s.id WHERE a.investigator_id=? '
                                  f'ORDER BY {SESSION_RECENCY}', (identifier,))
            for appearance in profiles:
                observations = self._observations(json.loads(appearance['record']))
                for field in evolving.intersection(observations):
                    item = observations[field]
                    result[field] = item['value']
                    if item['refs']:
                        result.setdefault('field_sources', {})[field] = {'session_id': appearance['session_id'],
                                                                           'refs': item['refs']}
                    else:
                        result.get('field_sources', {}).pop(field, None)
                evolving.difference_update(observations)
                if not evolving:
                    break
        sources = result.get('field_sources', {})
        if sources:
            source_ids = list({source['session_id'] for source in sources.values()})
            selected = ','.join('?' for _ in source_ids)
            existing = {session['id'] for session in db.execute(f'SELECT id FROM sessions WHERE id IN ({selected})', source_ids)}
            result['field_sources'] = {field: source for field, source in sources.items() if source['session_id'] in existing}
        result.pop('_edited', None)
        result.pop('_alias_exclusions', None)
        result.pop('_identity', None)
        result.pop(CONFIRMED_IDENTITIES, None)
        result.pop(MERGED_PROFILES, None)
        result.pop('_modules', None)
        result.pop(KEEPER_PROFILES, None)
        result.pop(ADOPTIONS, None)
        result.pop(DISMISSALS, None)
        return {'id': identifier, 'portrait': portrait is not None, 'portrait_version_id': portrait, 'reference': bool(reference),
                'portrait_status': '', 'portrait_error': '', 'creative_appearance': '', 'portrait_prompt': '',
                **result}

    @staticmethod
    def _put_profile(db, identifier, profile):
        db.execute('INSERT INTO investigators VALUES (?,?) ON CONFLICT(id) DO UPDATE SET profile=excluded.profile',
                   (identifier, encode(profile)))

    @staticmethod
    def _receipt_entries(messages, known_names):
        """A recurring receipt can corroborate a character who acts under the same nickname."""
        receipts = {}
        speakers = {}
        declared = set()
        for message in messages:
            speaker = key(message.get('speaker'))
            if message.get('character') and speaker:
                declared.add(speaker)
            if speaker and is_roleplay_speaker(message):
                speakers.setdefault(speaker, message['id'])
            for receipt in message.get('checks', []):
                name = receipt.get('character')
                if known(name):
                    entry = receipts.setdefault(key(name), {'name': name, 'refs': set()})
                    entry['refs'].add(message['id'])
        return [{'name': receipts[name]['name'], 'refs': sorted(receipts[name]['refs'] | {ref})}
                for name, ref in speakers.items()
                if name not in known_names and name not in declared and len(receipts.get(name, {}).get('refs', ())) >= 2]

    @staticmethod
    def _explicit_entries(messages):
        entries = {}
        cards = {}
        keepers = keeper_only_names(messages)
        for message in messages:
            character, speaker = message.get('character'), message.get('speaker')
            if message.get('role') == 'player' and known(character) and known(speaker):
                identity = (key(character), key(speaker))
                entries.setdefault(identity, {'name': character, 'player': speaker, 'refs': [message['id']]})
            card = message.get('character_card', {})
            if known(card.get('character')) and key(card['character']) not in keepers and card.get('values'):
                character = card['character']
                entry = cards.setdefault(key(character), {'name': character, 'refs': []})
                entry['refs'].append(message['id'])
        named = {identity[0] for identity in entries}
        for name, card in cards.items():
            if name not in named:
                entries[(name, '')] = card
        return [*entries.values(), *Store._receipt_entries(messages, {identity[0] for identity in entries})]

    def _transcript_entries(self, db, messages, evidence):
        explicit = self._explicit_entries(messages)
        actors = evidence[0].copy()
        for message in messages:
            speaker = key(message.get('speaker'))
            if speaker and speaker not in evidence[2] and is_roleplay_speaker(message):
                actors.setdefault(speaker, message)
        declared = {key(m.get('speaker')) for m in messages if m.get('role') == 'player' and known(m.get('character'))}
        for speaker in declared:
            actors.pop(speaker, None)
        if not actors:
            return explicit
        candidates = {}
        source_messages = {}
        for row in db.execute('SELECT * FROM investigators'):
            profile = json.loads(row['profile'])
            if not known(profile.get('name')) or profile.get(KEEPER_PROFILES):
                continue
            name = key(profile['name'])
            bindings = {(alias, player) for alias, player in profile.get('_identity', []) if player in actors}
            if name in actors:
                candidates.setdefault(name, {})[name] = {'name': profile['name'], 'refs': [actors[name]['id']],
                                                        '_inherited': True}
            if not bindings:
                continue
            for (sid,) in db.execute('SELECT session_id FROM appearances WHERE investigator_id=?', (row['id'],)):
                if sid not in source_messages:
                    parsed = json.loads(Store._row(db, 'sessions', sid)['parsed'])['messages']
                    source_messages[sid] = {(key(m.get('character')), key(m.get('speaker'))) for m in parsed
                                            if m.get('role') == 'player' and known(m.get('character'))}
                for _, player in bindings & source_messages[sid]:
                    actor = actors[player]
                    candidates.setdefault(player, {})[name] = {'name': profile['name'], 'player': actor['speaker'],
                                                                'refs': [actor['id']], '_inherited': True}
        inherited = [next(iter(options.values())) for options in candidates.values() if len(options) == 1]
        names = {key(entry['name']) for entry in explicit}
        return [*explicit, *(entry for entry in inherited if key(entry['name']) not in names)]

    def _session_entries(self, db, messages, extracted, evidence):
        explicit = self._transcript_entries(db, messages, evidence)
        keepers = keeper_only_names(messages)
        actors, _, bots = evidence
        by_name = {}
        source = {message['id']: message for message in messages if is_story_evidence(message)}
        current_roles = {}
        for item in extracted:
            name, player = key(item.get('name')), key(item.get('player'))
            refs = item.get('field_refs', {}).get('name', item.get('refs', []))
            if known(name) and player not in bots | keepers and any(
                    key(source[ref]['speaker']) == player and name in key(source[ref]['text'])
                    for ref in refs if ref in source):
                current_roles.setdefault(player, set()).add(name)
        explicit = [item for item in explicit if not item.get('_inherited') or
                    key(item['name']) in current_roles.get(key(item.get('player') or item['name']), {key(item['name'])})]
        for item in explicit:
            by_name.setdefault(key(item['name']), []).append(item)
        result = []
        matched = set()
        named_by_player = {}
        for item in extracted:
            if known(item.get('name')) and known(item.get('player')):
                named_by_player.setdefault(key(item['player']), set()).add(key(item['name']))
        for item in extracted:
            name, player = key(item.get('name')), key(item.get('player'))
            if name in bots:
                continue
            if player in bots:
                field_refs = {field: refs for field, refs in item.get('field_refs', {}).items() if field != 'player'}
                actor = actors.get(name)
                item = {**item, 'player': actor['speaker'] if actor else '', 'field_refs': field_refs}
                if actor:
                    field_refs['player'] = [actor['id']]
                player = key(item['player'])
            if name in keepers or player in keepers:
                continue
            options = by_name.get(name, [])
            occupation = key(item.get('occupation'))
            if not options and player and known(occupation):
                options = [entry for entry in by_name.get(occupation + name, [])
                           if key(entry.get('player')) == player]
            exact = next((entry for entry in options if key(entry.get('player')) == player), None)
            unspecified = len(options) == 1 and (not known(item.get('player')) or not options[0].get('player'))
            evidence = exact or (options[0] if unspecified else None)
            if evidence:
                matched.add((key(evidence['name']), key(evidence.get('player'))))
                if evidence.get('player'):
                    refs = evidence['refs']
                    item = {**item, 'player': evidence['player'], 'refs': sorted(set(item.get('refs', []) + refs)),
                            'field_refs': {**item.get('field_refs', {}), 'player': refs}}
                    if key(evidence['name']) != name:
                        item['_declared_name'] = evidence['name']
            elif any(not option.get('_inherited') for option in options):
                # The name alone cannot identify which player supplied these facts.
                continue
            receipts = by_name.get(player, [])
            if (len(receipts) == 1 and not receipts[0].get('player') and named_by_player.get(player) == {name}
                    and sourced_receipt_alias(name, player, item.get('field_refs', {}).get('name', item.get('refs', [])), messages)):
                item = {**item, '_receipt_alias': receipts[0]['name']}
                matched.add((player, ''))
            result.append(item)
        result.extend(entry for entry in explicit if (key(entry['name']), key(entry.get('player'))) not in matched)
        return result

    @staticmethod
    def _observations(record):
        observations = dict(record.get('observations', {}))
        if 'status' not in observations and known(record.get('status')):
            observations['status'] = {'value': record['status'], 'refs': record.get('status_refs', [])}
        return observations

    def _match_investigator(self, db, session, module, previous, entry, evidence):
        name = key(entry['name'])
        player = key(entry['player']) if known(entry.get('player')) else ''
        acting_name = name in evidence[0] and player in ('', name)
        occupation = key(entry.get('occupation'))
        receipt_alias = key(entry.get('_receipt_alias'))
        previous_ids = {row['id'] for row in previous}
        ranked = []
        for row in db.execute('SELECT * FROM investigators ORDER BY rowid'):
            profile = json.loads(row['profile'])
            if profile.get(KEEPER_PROFILES):
                continue
            if key(profile.get('name')) == name:
                return row['id'], profile
            aliases = profile.get('_identity', [])
            exact_name = any(alias[0] == name for alias in aliases)
            occupational_name = player and known(occupation) and [occupation + name, player] in aliases
            receipt_profile = (receipt_alias and row['id'] in previous_ids
                               and aliases == [[receipt_alias, '']] and not profile.get('_edited'))
            if not (exact_name or occupational_name or receipt_profile):
                continue
            players = {alias[1] for alias in aliases if alias[0] in {name, occupation + name} and alias[1]}
            if player and players and player not in players:
                continue
            confirmed = profile.get(CONFIRMED_IDENTITIES, [])
            if row['id'] in previous_ids:
                score = 4 if player and player in players else 2
            elif player and [name, player] in confirmed:
                score = 3
            elif player and player in players and not acting_name:
                score = 3
            elif portrait_module(module) and self._appears_in_module(db, row['id'], module):
                score = 1
            elif acting_name and not players - {name} and any(
                    same_roster(name, (session, module, evidence), past)
                    for _, past in self._identity_rounds(db, row['id'], {session: (module, evidence)})):
                score = 2 if player and player in players else 1
            else:
                continue
            ranked.append(((exact_name, score), row['id'], profile))
        ranked.sort(key=lambda item: item[0], reverse=True)
        if ranked and (len(ranked) == 1 or ranked[0][0] > ranked[1][0]):
            return ranked[0][1:]
        return uuid4().hex, {}

    @staticmethod
    def _appears_in_module(db, identifier, module):
        rows = db.execute("SELECT json_extract(s.document, '$.module') FROM appearances a "
                          'JOIN sessions s ON a.session_id=s.id WHERE a.investigator_id=?', (identifier,))
        expected = key(module)
        return any(key(value) == expected for (value,) in rows)

    def _record_roster(self, db, session, module, previous, entries, messages, *, evidence=None):
        if not entries:
            return []
        if evidence is None:
            evidence = roster_evidence(messages)
        players_by_name = {}
        for entry in entries:
            if known(entry.get('name')) and known(entry.get('player')):
                players_by_name.setdefault(key(entry['name']), set()).add(key(entry['player']))
        people = []
        for entry in entries:
            if known(entry.get('name')):
                ambiguous = len(players_by_name.get(key(entry['name']), ())) > 1
                if ambiguous and not known(entry.get('player')):
                    continue
                people.append(self._record_investigator(db, session, module, previous, entry, messages, ambiguous, evidence))
        return list(dict.fromkeys(people))

    @staticmethod
    def _parsed_observations(messages, names, allowed_players):
        stats, cards = {}, []
        for message in messages:
            speaker = key(message.get('speaker'))
            if allowed_players and (key(message.get('character')) not in names or speaker not in allowed_players
                                    or message.get('role') != 'player'):
                continue
            card = message.get('character_card', {})
            if key(card.get('character')) in names and card.get('values'):
                cards.append({'values': card['values'], 'refs': [message['id']]})
            for change in message.get('changes', []):
                character = key(change.get('character') or message.get('character'))
                if character not in names:
                    continue
                stat = stats.setdefault(change['type'], {'delta': None, 'value': None, 'refs': []})
                delta, value = change.get('delta'), change.get('value')
                if isinstance(delta, int):
                    stat['delta'] = (stat['delta'] or 0) + delta
                    if stat['value'] is not None and not isinstance(value, int):
                        stat['value'] += delta
                if isinstance(value, int):
                    stat['value'] = value
                if type(change.get('max')) is int:
                    stat['max'] = change['max']
                if not stat['refs'] or stat['refs'][-1] != message['id']:
                    stat['refs'].append(message['id'])
        return stats, cards

    def _record_investigator(self, db, session, module, previous, entry, messages, ambiguous, evidence):
        identifier, profile = self._match_investigator(db, session, module, previous, entry, evidence)
        profile.pop(KEEPER_PROFILES, None)
        refs = entry.get('refs', [])
        field_refs = entry.get('field_refs', {})
        edited = set(profile.get('_edited', []))
        conflicts = []
        previous_names = {key(entry.get('_declared_name')), key(entry.get('_receipt_alias'))}
        for field in PROFILE_FIELDS:
            value = entry.get(field, '')
            if not known(value):
                continue
            current = profile.get(field, '')
            if field in edited and key(value) != key(current):
                conflicts.append({'field': field, 'current': current, 'suggested': value,
                                  'session_id': session, 'refs': field_refs.get(field, refs)})
            elif field != 'status' and field not in edited and (
                not known(current) or (field == 'name' and key(current) in previous_names)
            ):
                profile[field] = str(value)
                evidence = field_refs.get(field, refs)
                if evidence:
                    profile.setdefault('field_sources', {})[field] = {'session_id': session, 'refs': evidence}
        identity = [key(entry['name']), key(entry.get('player')) if known(entry.get('player')) else '']
        aliases = profile.setdefault('_identity', [])
        if identity not in aliases:
            aliases.append(identity)
        names = {identity[0]}
        if alias := entry.get('_receipt_alias'):
            names.add(key(alias))
            alias_identity = [key(alias), identity[1]]
            if alias_identity not in aliases:
                aliases.append(alias_identity)
        stats, cards = self._parsed_observations(messages, names, {identity[1]} if ambiguous else set())
        self._put_profile(db, identifier, profile)
        status, experience = entry.get('status', ''), entry.get('experience', '')
        record = {'text': experience, 'refs': field_refs.get('experience', refs) if experience else [],
                  'conflicts': conflicts, 'status': status if known(status) else '',
                  'status_refs': field_refs.get('status', refs) if known(status) else [], **stats}
        record['_dossier_identities'] = [[entry['name'], entry.get('player', '')]]
        if entry.get('_declared_name'):
            record['_dossier_identities'].append([entry['_declared_name'], entry['player']])
        if alias:
            record['_dossier_identities'].append([alias, entry['player']])
        observations = {field: {'value': str(entry[field]), 'refs': field_refs.get(field, refs)} for field in HISTORY_FIELDS
                        if known(entry.get(field)) and field_refs.get(field, refs)}
        if observations:
            record['observations'] = observations
        if cards:
            record['character_cards'] = cards
        earlier = db.execute('SELECT record FROM appearances WHERE session_id=? AND investigator_id=?',
                             (session, identifier)).fetchone()
        if earlier:
            record = combine_appearances(json.loads(earlier['record']), record)
        db.execute('INSERT OR REPLACE INTO appearances VALUES (?,?,?)', (session, identifier, encode(record)))
        self._pin_session_portrait(db, session, identifier)
        return identifier

    def get_investigator(self, identifier):
        with self.connect() as db:
            person = self._row(db, 'investigators', identifier)
            view = self._profile_view(db, person)
            profile = json.loads(person['profile'])
            records = db.execute(f'SELECT {SESSION_COLUMNS}, a.record FROM sessions s '
                                 'JOIN appearances a ON s.id=a.session_id '
                                 f'WHERE a.investigator_id=? ORDER BY {SESSION_RECENCY}', (identifier,)).fetchall()
            view['sessions'] = [self._session_view(db, row) for row in records]
            for session in view['sessions']:
                session['portrait_scope_available'] = portrait_module(session.get('module')) is not None
            view['portrait_assignments'] = self._portrait_assignments(db, identifier)
            view['portrait_manual_sessions'] = [row['session_id'] for row in db.execute(
                'SELECT p.session_id FROM portrait_manual_pins p JOIN appearances a '
                'ON a.session_id=p.session_id AND a.investigator_id=p.investigator_id WHERE p.investigator_id=?',
                (identifier,))]
            in_use = set(view['portrait_assignments'].values()) | self._portrait_rule_versions(db, identifier)
            view['portrait_versions'] = [{**dict(version), 'is_assigned': int(version['id'] in in_use)} for version in db.execute('''
                SELECT v.id,v.session_id,v.origin,v.note,v.created,v.is_current,
                       coalesce(nullif(json_extract(s.document, '$.title'),''),s.filename,p.title) AS session_title,
                       coalesce(json_extract(s.document, '$.date'),p.date) AS session_date
                FROM portrait_versions v LEFT JOIN sessions s ON s.id=v.session_id
                LEFT JOIN portrait_sources p ON p.version_id=v.id
                WHERE v.investigator_id=? ORDER BY v.created DESC,v.rowid DESC
            ''', (identifier,))]
            view['experiences'] = []
            view['conflicts'] = []
            history = {field: [] for field in HISTORY_FIELDS}
            for row, session in zip(records, view['sessions']):
                record = json.loads(row['record'])
                for conflict in record.pop('conflicts', []):
                    current = view.get(conflict['field'], '')
                    if key(current) != key(conflict['suggested']):
                        view['conflicts'].append({**conflict, 'current': current})
                observations = self._observations(record)
                for field in HISTORY_FIELDS:
                    original = profile.get('field_sources', {}).get(field, {})
                    item = observations.get(field)
                    if not item and original.get('session_id') == session['id'] and known(profile.get(field)):
                        item = {'value': profile[field], 'refs': original['refs']}
                    if item and (not history[field] or key(item['value']) != key(history[field][-1]['value'])):
                        history[field].append({'session_id': session['id'], 'title': session['title'],
                                               'date': session.get('date'), **item})
                record.pop('observations', None)
                view['experiences'].append({'session_id': session['id'], 'title': session['title'], **record})
            view['profile_history'] = [{'field': field, 'observations': items} for field, items in history.items()
                                       if len(items) > 1 or (items and key(items[0]['value']) != key(view.get(field)))]
            rounds, _, changes, accepted = self._appearance_context(db, identifier, profile, include_context=True)
            dismissed = profile.get(DISMISSALS, {})
            def choices(item):
                source = item['source_session_id']
                return {'starts': [{'id': sid, 'title': rounds[sid]['title']} for sid in start_options(rounds, source)],
                        'start_hint': start_hint(rounds, source)}
            view['appearance_suggestions'] = [{**item, **choices(item)} for item in changes.values()
                                              if item['id'] not in accepted and item['id'] not in dismissed]
            view['adopted_appearance_changes'] = [{**item, **({'starts': []} if item['active'] else choices(item))}
                                                  for item in accepted.values()]
            view['dismissed_appearance_changes'] = self._dismissed_appearance_history(db, changes, dismissed)
            return view

    def _dismissed_appearance_history(self, db, candidates, dismissed):
        history = []
        logs = {}
        for identifier, evidence in dismissed.items():
            item = {'id': identifier, **evidence}
            item.pop('revision', None)
            item['restore_token'] = self._appearance_restore_token(identifier, evidence)
            current = candidates.get(identifier)
            item['can_restore'] = bool(current and current['excerpt'] == item['excerpt'])
            if item['can_restore']:
                item.update(ref=current['ref'], context=current['context'])
            else:
                sid = item['source_session_id']
                if sid not in logs:
                    row = db.execute('SELECT parsed FROM sessions WHERE id=?', (sid,)).fetchone()
                    messages = json.loads(row['parsed'])['messages'] if row else []
                    logs[sid] = messages, {message['line']: index for index, message in enumerate(messages)}
                messages, positions = logs[sid]
                index = positions.get(item['line'])
                if index is not None and item['excerpt'] in messages[index]['text']:
                    item.update(ref=messages[index]['id'], context=nearby_messages(messages, index, item['excerpt']))
            history.append(item)
        return history

    @staticmethod
    def _appearance_restore_token(suggestion, evidence):
        return hashlib.sha256(encode([suggestion, evidence['decision'], evidence.get('revision')]).encode()).hexdigest()

    def _appearance_context(self, db, identifier, profile, *, include_context=False):
        rounds = self._portrait_rounds(db, identifier)
        parties = {sid: {} for sid in rounds}
        for row in db.execute('''SELECT session_id,investigator_id,record FROM appearances
                                 WHERE session_id IN (SELECT session_id FROM appearances WHERE investigator_id=?)''', (identifier,)):
            identities = json.loads(row['record']).get('_dossier_identities', [])
            parties[row['session_id']][row['investigator_id']] = {(key(name), key(player)) for name, player in identities}
        recorded, changes, accepted = {}, {}, {}
        by_source = {}
        profile_source = profile.get('field_sources', {}).get('appearance', {})
        for change in profile.get(ADOPTIONS, {}).values():
            by_source.setdefault(change['source_session_id'], []).append(change)
        for row in db.execute(f'''SELECT s.id,s.parsed,a.record FROM appearances a JOIN sessions s ON s.id=a.session_id
                                  WHERE a.investigator_id=? ORDER BY {SESSION_RECENCY}''', (identifier,)):
            sid = row['id']
            party = parties[sid]
            other_names = {name for member, identities in party.items() if member != identifier for name, _ in identities}
            messages = json.loads(row['parsed'])['messages']
            traits, candidates = appearance_observations(messages, sid, party[identifier], other_names, len(party) == 1, key)
            if include_context or sid in by_source:
                positions = {message['line']: index for index, message in enumerate(messages)}
            if include_context:
                for item in candidates.values():
                    item['context'] = nearby_messages(messages, positions[item['line']], item['excerpt'])
            changes.update(candidates)
            record = self._observations(json.loads(row['record'])).get('appearance')
            description = sourced_description(record['value'], messages, record['refs']) if record and record['refs'] else ''
            recorded[sid] = {'traits': traits, 'description': description}
            if sid == profile_source.get('session_id'):
                recorded[sid]['profile_description'] = sourced_description(profile.get('appearance', ''), messages, profile_source['refs'])
            if sid in by_source:
                for change in by_source[sid]:
                    index = positions.get(change['line'])
                    if index is not None and change['excerpt'] in messages[index]['text']:
                        active = change['start_session_id'] in start_options(rounds, sid)
                        item = {**change, 'group': change.get('group'), 'ref': messages[index]['id'], 'active': active}
                        if include_context:
                            item['context'] = nearby_messages(messages, index, change['excerpt'])
                            item['ambiguous'] = candidates.get(change['id'], change).get('ambiguous', False)
                        accepted[change['id']] = item
        return rounds, recorded, changes, accepted

    def adopt_appearance_change(self, identifier, suggestion, session):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            profile = json.loads(self._row(db, 'investigators', identifier)['profile'])
            if suggestion in profile.get(DISMISSALS, {}):
                raise Busy('这条外貌变化已处理，请刷新调查员档案。')
            rounds, _, changes, accepted = self._appearance_context(db, identifier, profile)
            existing = accepted.get(suggestion)
            if existing and existing['active']:
                if existing['start_session_id'] != session:
                    raise Busy('这条外貌变化已采用，请刷新调查员档案。')
            else:
                change = changes.get(suggestion) or (profile[ADOPTIONS][suggestion] if existing else None)
                if change is None:
                    raise KeyError(suggestion)
                source = change['source_session_id']
                if session not in start_options(rounds, source):
                    hint = start_hint(rounds, source) or START_ORDER_HINT
                    raise ValueError('请选择原文所在团次，或同模组中顺序明确的后续团次。' + hint)
                profile.setdefault(ADOPTIONS, {})[suggestion] = {**change, 'start_session_id': session,
                                                                 'group': rounds[session]['group']}
                self._put_profile(db, identifier, profile)
        return self.get_investigator(identifier)

    def dismiss_appearance_change(self, identifier, suggestion, *, action):
        if action not in DISMISSAL_ACTIONS:
            raise ValueError('无效的外貌建议操作。')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            profile = json.loads(self._row(db, 'investigators', identifier)['profile'])
            dismissed = profile.setdefault(DISMISSALS, {})
            adopted = profile.get(ADOPTIONS, {})
            if previous := dismissed.get(suggestion):
                if previous['decision'] != action:
                    raise Busy('这条外貌变化已处理，请刷新调查员档案。')
            else:
                if action == 'ignored':
                    if suggestion in adopted:
                        raise Busy('这条外貌变化已采用，可撤销采用。')
                    _, _, changes, _ = self._appearance_context(db, identifier, profile)
                    change = changes.get(suggestion)
                else:
                    change = adopted.pop(suggestion, None)
                if change is None:
                    raise KeyError(suggestion)
                dismissed[suggestion] = {
                    'decision': action, 'ambiguous': change.get('ambiguous', False), 'revision': uuid4().hex,
                    **{field: change[field] for field in ('source_session_id', 'line', 'excerpt', 'summary')},
                }
                self._put_profile(db, identifier, profile)
        return self.get_investigator(identifier)

    def restore_appearance_suggestion(self, identifier, suggestion, restore_token):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            profile = json.loads(self._row(db, 'investigators', identifier)['profile'])
            dismissed = profile.get(DISMISSALS, {})
            evidence = dismissed.get(suggestion)
            if not evidence or restore_token != self._appearance_restore_token(suggestion, evidence):
                raise Busy('处理记录已变化，请刷新调查员档案后再试。')
            _, _, changes, _ = self._appearance_context(db, identifier, profile)
            current = changes.get(suggestion)
            if not current or current['excerpt'] != evidence['excerpt']:
                raise Busy('当前原文已无法识别为这位调查员的建议。')
            del dismissed[suggestion]
            self._put_profile(db, identifier, profile)
        return self.get_investigator(identifier)

    def portrait_appearance(self, identifier, session=None, *, all_rounds=False):
        with self.connect() as db:
            row = self._row(db, 'investigators', identifier)
            profile = json.loads(row['profile'])
            rounds, recorded, _, accepted = self._appearance_context(db, identifier, profile)
            source = profile.get('field_sources', {}).get('appearance', {}).get('session_id')
            manual = 'appearance' in profile.get('_edited', [])
            background = profile.get('appearance') if known(profile.get('appearance')) else ''
            if source is not None and not manual:
                background = recorded.get(source, {}).get('profile_description', '')
            if all_rounds:
                return {sid:appearance_at(rounds,sid,recorded,accepted.values(),background,source,manual) for sid in rounds}
            if session is None:
                return background
            if session not in rounds:
                raise ValueError('请选择这位调查员参加过的团次。')
            return appearance_at(rounds, session, recorded, accepted.values(), background, source, manual)

    def adopt_investigator_field(self, identifier, session, field):
        if field not in HISTORY_FIELDS:
            raise ValueError('这个字段不能从团次记录采用。')
        with self.connect() as db:
            profile = json.loads(self._row(db, 'investigators', identifier)['profile'])
            record = db.execute('SELECT record FROM appearances WHERE investigator_id=? AND session_id=?',
                                (identifier, session)).fetchone()
            if record is None:
                raise KeyError(session)
            item = self._observations(json.loads(record['record'])).get(field)
            if not item:
                original = profile.get('field_sources', {}).get(field, {})
                if original.get('session_id') == session and known(profile.get(field)):
                    item = {'value': profile[field], 'refs': original['refs']}
            if not item or not item['refs']:
                raise ValueError('该团次没有可引用的字段记录。')
            profile[field] = item['value']
            profile['_edited'] = sorted(set(profile.get('_edited', [])) | {field})
            profile.setdefault('field_sources', {})[field] = {'session_id': session, 'refs': item['refs']}
            self._put_profile(db, identifier, profile)
        return self.get_investigator(identifier)

    def edit_investigator(self, identifier, changes):
        with self.connect() as db:
            person = self._row(db, 'investigators', identifier)
            profile = json.loads(person['profile'])
            current = self._profile_view(db, person)
            changes = {field: value for field, value in changes.items() if key(current.get(field)) != key(value)}
            locked = set(profile.get('_edited', []))
            locked.update(changes)
            for field in changes:
                profile.get('field_sources', {}).pop(field, None)
            profile.update(changes, _edited=sorted(locked))
            alias = [key(profile.get('name')), key(profile.get('player'))]
            if alias[0] and alias not in profile.setdefault('_identity', []):
                profile['_identity'].append(alias)
            self._put_profile(db, identifier, profile)
            if 'name' in changes and known(profile.get('name')):
                for row in db.execute('SELECT * FROM investigators WHERE id<>? ORDER BY rowid', (identifier,)).fetchall():
                    other = json.loads(row['profile'])
                    if not other.get(KEEPER_PROFILES) and key(other.get('name')) == alias[0]:
                        self._merge_investigator_records(db, row['id'], identifier, preserve_profile=True)
        return self.get_investigator(identifier)

    def alias_suggestions(self):
        from .aliases import suggest
        with self.connect() as db:
            return suggest(db)

    def separate_alias(self, source, target, separate):
        if source == target:
            raise ValueError('请选择不同的调查员。')
        with self.connect() as db:
            for a,b in [(source,target),(target,source)]:
                profile=json.loads(self._row(db,'investigators',a)['profile'])
                excluded=set(profile.get('_alias_exclusions',[]))
                if separate:
                    excluded.add(b)
                else:
                    excluded.discard(b)
                profile['_alias_exclusions']=sorted(excluded)
                self._put_profile(db,a,profile)
        return {'ok':True}

    def merge_investigators(self, source, target):
        if source == target:
            raise ValueError('请选择另一位调查员。')
        with self.connect() as db:
            self.recovery_point('merge')
            self._merge_investigator_records(db, source, target, confirm_identity=True, preserve_profile=True)
        return self.get_investigator(target)

    @staticmethod
    def _identity_rounds(db, identifier, cache):
        for row in db.execute('SELECT session_id,record FROM appearances WHERE investigator_id=?', (identifier,)):
            sid = row['session_id']
            if sid not in cache:
                session = Store._row(db, 'sessions', sid)
                module = json.loads(session['document']).get('module')
                cache[sid] = module, roster_evidence(json.loads(session['parsed'])['messages'])
            yield row, (sid, *cache[sid])

    def _retire_reanalyzed_receipts(self, db, session, previous, entries):
        links = [(key(item['_receipt_alias']), (key(item['name']), key(item['player'])))
                 for item in entries if item.get('_receipt_alias')]
        if not links:
            return
        targets = {}
        for row in db.execute('SELECT investigator_id,record FROM appearances WHERE session_id=?', (session,)):
            pairs = {(key(name), key(player)) for name, player in json.loads(row['record']).get('_dossier_identities', [])}
            for nickname, identity in links:
                if identity in pairs:
                    targets.setdefault(nickname, set()).add(row['investigator_id'])
        for row in previous:
            source, profile = row['id'], json.loads(row['profile'])
            name = key(profile.get('name'))
            matches = targets.get(name, set())
            if len(matches) != 1 or source in matches or profile.get('_identity') != [[name, '']]:
                continue
            target, = matches
            if (not db.execute('SELECT 1 FROM appearances WHERE investigator_id=?', (source,)).fetchone()
                    and not self._manual_investigator_merge_needed(db, source, target, profile)):
                self._merge_investigator_records(db, source, target)

    def _repair_split_investigators(self, db):
        groups, cache = {}, {}
        for row in db.execute('SELECT * FROM investigators ORDER BY rowid'):
            profile = json.loads(row['profile'])
            if known(profile.get('name')) and not profile.get(KEEPER_PROFILES):
                groups.setdefault(key(profile['name']), []).append((row['id'], profile))
        for group in groups.values():
            if len(group) < 2:
                continue
            candidates = []
            for identifier, profile in group:
                rounds = list(self._identity_rounds(db, identifier, cache))
                bots = set.intersection(*(evidence[2].copy() for _, (_, _, evidence) in rounds)) if rounds else set()
                owner = key(profile.get('player'))
                candidates.append((identifier, profile, rounds, bots, known(owner) and owner not in bots))
            candidates.sort(key=lambda entry: (bool(entry[1].get('_edited')), entry[4]), reverse=True)
            target = candidates[0][0]
            for identifier, profile, rounds, bots, _ in candidates:
                self._repair_bot_owner(db, identifier, profile, rounds, bots)
                if identifier != target:
                    self._merge_investigator_records(db, identifier, target, preserve_profile=True)
        self._repair_receipt_aliases(db)

    def _repair_receipt_aliases(self, db):
        profiles = {row['id']: json.loads(row['profile']) for row in db.execute('SELECT * FROM investigators')}
        roles = {}
        for target, profile in profiles.items():
            nickname = key(profile.get('player'))
            name = key(profile.get('name'))
            if nickname and nickname != name and not profile.get(KEEPER_PROFILES):
                roles.setdefault(nickname, []).append(target)
        for source, profile in profiles.items():
            nickname = key(profile.get('name'))
            targets = roles.get(nickname, [])
            if len(targets) != 1 or known(profile.get('player')) or profile.get('_identity') != [[nickname, '']]:
                continue
            target = targets[0]
            if self._manual_investigator_merge_needed(db, source, target, profile):
                continue
            role = profiles[target]
            named_source = role.get('field_sources', {}).get('name', {})
            session_id = named_source.get('session_id')
            rounds = db.execute('SELECT session_id FROM appearances WHERE investigator_id=?', (source,)).fetchall()
            if len(rounds) != 1 or rounds[0]['session_id'] != session_id:
                continue
            if not db.execute('SELECT 1 FROM appearances WHERE investigator_id=? AND session_id=?', (target, session_id)).fetchone():
                continue
            messages = json.loads(self._row(db, 'sessions', session_id)['parsed'])['messages']
            if (sourced_receipt_alias(key(role['name']), nickname, named_source.get('refs', []), messages)
                    and any(key(entry['name']) == nickname and not entry.get('player') for entry in self._explicit_entries(messages))):
                self._merge_investigator_records(db, source, target)

    @staticmethod
    def _manual_investigator_merge_needed(db, source, target, profile):
        target_profile = json.loads(Store._row(db, 'investigators', target)['profile'])
        if (profile.get('portrait_status') in ACTIVE or target_profile.get('portrait_status') in ACTIVE
                or any(profile.get(field) for field in ('_edited', ADOPTIONS, DISMISSALS))):
            return True
        manual_portrait = db.execute('SELECT 1 FROM portrait_effects WHERE investigator_id=? UNION ALL '
                                     'SELECT 1 FROM portrait_manual_pins WHERE investigator_id=? LIMIT 1',
                                     (source, source)).fetchone()
        references = db.execute("SELECT count(*) FROM images WHERE investigator_id IN (?,?) AND kind='reference'",
                                (source, target)).fetchone()[0]
        return bool(manual_portrait) or references > 1

    def _repair_bot_owner(self, db, identifier, profile, rounds, bots):
        if not bots:
            return
        if key(profile.get('player')) in bots:
            profile.pop('player', None)
            profile.get('field_sources', {}).pop('player', None)
        profile['_identity'] = [[name, '' if player in bots else player] for name, player in profile.get('_identity', [])]
        self._put_profile(db, identifier, profile)
        for row, _ in rounds:
            record = json.loads(row['record'])
            pairs = record.get('_dossier_identities', [])
            if pairs:
                record['_dossier_identities'] = [[name, '' if key(player) in bots else player] for name, player in pairs]
                db.execute('UPDATE appearances SET record=? WHERE session_id=? AND investigator_id=?',
                           (encode(record), row['session_id'], identifier))

    def _merge_investigator_records(self, db, source, target, *, confirm_identity=False, preserve_profile=False):
        incoming = json.loads(self._row(db, 'investigators', source)['profile'])
        target_row = self._row(db, 'investigators', target)
        profile = json.loads(target_row['profile'])
        current = self._profile_view(db, target_row)
        if incoming.get('portrait_status') in ACTIVE or profile.get('portrait_status') in ACTIVE:
            raise Busy('请等待画像任务结束。')
        # Retain each round's evidence before adding aliases from another profile.
        for row in db.execute("SELECT a.*,s.parsed FROM appearances a JOIN sessions s ON s.id=a.session_id "
                              "WHERE a.investigator_id IN (?,?) AND json_type(a.record, '$._dossier_identities') IS NULL",
                              (source, target)).fetchall():
            record = json.loads(row['record'])
            original = incoming if row['investigator_id'] == source else profile
            record['_dossier_identities'] = round_identity_pairs(record, original, json.loads(row['parsed'])['messages'])
            db.execute('UPDATE appearances SET record=? WHERE session_id=? AND investigator_id=?',
                       (encode(record), row['session_id'], row['investigator_id']))
        source_rounds = self._portrait_rounds(db, source)
        target_rounds = self._portrait_rounds(db, target)
        source_rules = self._portrait_rules(db, source)
        target_rules = self._portrait_rules(db, target)
        if archives := incoming.pop(MERGED_PROFILES, []):
            profile.setdefault(MERGED_PROFILES, []).extend(archives)
        if preserve_profile:
            reference = None
            if current['reference']:
                reference = db.execute("SELECT mime,data FROM images WHERE investigator_id=? AND kind='reference'",
                                       (source,)).fetchone()
            if reference or incoming.get('_edited') or incoming.get(ADOPTIONS) or incoming.get(DISMISSALS):
                archived = {'id': source, 'profile': incoming}
                if reference:
                    archived['reference'] = {'mime': reference['mime'], 'data': b64encode(reference['data']).decode('ascii')}
                profile.setdefault(MERGED_PROFILES, []).append(archived)
        kept_edits = set(profile.get('_edited', []))
        for field in PROFILE_FIELDS:
            if field in incoming and field not in kept_edits and not known(current.get(field)):
                profile[field] = incoming[field]
                if field in incoming.get('field_sources', {}):
                    profile.setdefault('field_sources', {})[field] = incoming['field_sources'][field]
                if field in incoming.get('_edited', []):
                    kept_edits.add(field)
        aliases = profile.setdefault('_identity', [])
        aliases.extend(value for value in incoming.get('_identity', []) if value not in aliases)
        confirmed = profile.get(CONFIRMED_IDENTITIES, []) + incoming.get(CONFIRMED_IDENTITIES, [])
        excluded=set(incoming.get('_alias_exclusions',[])) | set(profile.get('_alias_exclusions',[]))
        if excluded:
            profile['_alias_exclusions']=sorted(excluded-{source,target})
        if confirm_identity:
            confirmed += aliases
        if confirmed:
            profile[CONFIRMED_IDENTITIES] = [list(pair) for pair in dict.fromkeys(map(tuple, confirmed))]
        profile['_edited'] = sorted(kept_edits)
        decided = profile.get(ADOPTIONS, {}).keys() | profile.get(DISMISSALS, {}).keys()
        for field in (ADOPTIONS, DISMISSALS):
            inherited = {identifier: item for identifier, item in incoming.get(field, {}).items()
                         if identifier not in decided}
            if inherited:
                profile.setdefault(field, {}).update(inherited)
        target_has_portrait = bool(current['portrait'])
        if not target_has_portrait and self._current_portrait(db, source):
            profile.update(portrait_status='complete', portrait_error='',
                           portrait_prompt=incoming.get('portrait_prompt', ''),
                           creative_appearance=incoming.get('creative_appearance', ''),
                           portrait_usage=incoming.get('portrait_usage', {}))
        self._put_profile(db, target, profile)
        for row in db.execute('SELECT * FROM appearances WHERE investigator_id=?', (source,)).fetchall():
            existing = db.execute('SELECT record FROM appearances WHERE session_id=? AND investigator_id=?',
                                  (row['session_id'], target)).fetchone()
            record = json.loads(row['record'])
            if existing:
                record = combine_appearances(record, json.loads(existing['record']))
            db.execute('INSERT OR REPLACE INTO appearances VALUES (?,?,?)',
                       (row['session_id'], target, encode(record)))
        db.execute('INSERT OR IGNORE INTO images SELECT ?,kind,mime,data FROM images WHERE investigator_id=?',
                   (target, source))
        if target_has_portrait:
            db.execute('UPDATE portrait_versions SET is_current=0 WHERE investigator_id=? AND is_current=1', (source,))
        db.execute('UPDATE portrait_versions SET investigator_id=? WHERE investigator_id=?', (target, source))
        db.execute('''INSERT INTO session_portraits SELECT session_id,?,version_id FROM session_portraits
                      WHERE investigator_id=? ON CONFLICT(session_id,investigator_id) DO UPDATE
                      SET version_id=coalesce(session_portraits.version_id,excluded.version_id)''', (target, source))
        for group in source_rules.keys() - target_rules.keys():
            db.execute('UPDATE portrait_effects SET investigator_id=? WHERE investigator_id=? AND module=?', (target, source, group))
        for sid, row in target_rounds.items():
            group = row['group']
            if group in target_rules or group not in source_rules or row['manual']:
                continue
            if sid in source_rounds and row['version_id'] is None:
                continue
            if effective(row, source_rules[group]) != row['version_id']:
                self._assign_portrait(db, target, sid, row['version_id'])
        for sid, row in source_rounds.items():
            if sid in target_rounds:
                if row['manual'] and not target_rounds[sid]['manual'] and target_rounds[sid]['version_id'] is None:
                    self._assign_portrait(db, target, sid, row['version_id'])
                continue
            # If both profiles have a timeline in this module, keep the source's archived round choices.
            group = row['group']
            if row['manual'] or group in target_rules:
                self._assign_portrait(db, target, sid, effective(row, source_rules.get(group, ())))
        query = "SELECT id, document FROM sessions WHERE json_type(document, '$._dossier_reviews') = 'object'"
        for row in db.execute(query).fetchall():
            document = json.loads(row['document'])
            changed = False
            for review in document[DOSSIER_REVIEWS].values():
                audience = review.get('investigators', [])
                if source in audience:
                    review['investigators'] = sorted(set(audience) - {source} | {target})
                    names = review.get('names', {})
                    if source in names:
                        names.setdefault(target, names.pop(source))
                    changed = True
            if changed:
                db.execute('UPDATE sessions SET document=? WHERE id=?', (encode(document), row['id']))
        from .screening import Edits
        for module, revision, raw in db.execute('SELECT module,revision,edits FROM screenings').fetchall():
            if source not in raw:
                continue
            edits = Edits.model_validate_json(raw)
            changed = False
            for cut in edits.cuts.values():
                for group in (cut.audience, cut.share):
                    if group and source in group:
                        group[:] = list(dict.fromkeys(target if pid == source else pid for pid in group))
                        changed = True
            if changed:
                db.execute('UPDATE screenings SET revision=?,edits=? WHERE module=?',
                           (revision+1, edits.model_dump_json(), module))
        life_data.merge(db,source,target)
        db.execute('DELETE FROM investigators WHERE id=?', (source,))

    @staticmethod
    def _current_portrait(db, identifier):
        row = db.execute('SELECT id FROM portrait_versions WHERE investigator_id=? AND is_current=1', (identifier,)).fetchone()
        return row['id'] if row else None

    @staticmethod
    def _check_portrait_session(db, session, identifier):
        if session is not None and not db.execute('SELECT 1 FROM appearances WHERE session_id=? AND investigator_id=?',
                                                  (session, identifier)).fetchone():
            raise ValueError('请选择这位调查员参加过的团次。')

    @staticmethod
    def _latest_unscoped_portrait(db, identifier):
        portrait = db.execute('''SELECT v.id FROM portrait_versions v LEFT JOIN portrait_sources p ON p.version_id=v.id
                                 WHERE v.investigator_id=? AND v.session_id IS NULL AND p.version_id IS NULL
                                 ORDER BY v.created DESC,v.rowid DESC LIMIT 1''', (identifier,)).fetchone()
        return portrait['id'] if portrait else None

    def _pin_session_portrait(self, db, session, identifier):
        db.execute('INSERT OR IGNORE INTO session_portraits VALUES (?,?,?)',
                   (session, identifier, self._latest_unscoped_portrait(db, identifier)))

    @staticmethod
    def _upgrade_portrait_pins(db):
        # Preserve old targeted images and bindings that differ from the image available at import.
        db.execute('''INSERT OR IGNORE INTO portrait_manual_pins
                      SELECT p.session_id,p.investigator_id FROM session_portraits p
                      JOIN sessions s ON s.id=p.session_id JOIN portrait_versions v ON v.id=p.version_id
                      WHERE v.session_id=p.session_id OR v.id <> coalesce(
                          (SELECT earlier.id FROM portrait_versions earlier WHERE earlier.investigator_id=p.investigator_id
                           AND earlier.created <= s.created ORDER BY earlier.created DESC,earlier.rowid DESC LIMIT 1),
                          (SELECT baseline.id FROM portrait_versions baseline WHERE baseline.investigator_id=p.investigator_id
                           AND baseline.session_id IS NULL ORDER BY baseline.created,baseline.rowid LIMIT 1),v.id)''')

    @staticmethod
    def _portrait_rounds(db, identifier, session=None):
        rows = db.execute('''SELECT s.id, s.created, coalesce(nullif(json_extract(s.document,'$.title'),''),s.filename) AS title,
                                    json_extract(s.document,'$.module') AS module,json_extract(s.document,'$.date') AS date,
                                    p.version_id, m.session_id IS NOT NULL AS manual
                             FROM appearances a JOIN sessions s ON s.id=a.session_id
                             LEFT JOIN session_portraits p ON p.session_id=s.id AND p.investigator_id=a.investigator_id
                             LEFT JOIN portrait_manual_pins m ON m.session_id=s.id AND m.investigator_id=a.investigator_id
                             WHERE a.investigator_id=? AND (? IS NULL OR s.id=?) ORDER BY s.id''',
                          (identifier, session, session)).fetchall()
        return {row['id']: {**dict(row), 'group': portrait_module(row['module'])} for row in rows}

    @staticmethod
    def _portrait_rules(db, identifier):
        grouped = {}
        for rule in db.execute('SELECT * FROM portrait_effects WHERE investigator_id=? ORDER BY module,start_key', (identifier,)):
            grouped.setdefault(rule['module'], []).append(dict(rule))
        return grouped

    @staticmethod
    def _portrait_rule_versions(db, identifier):
        return {version for row in db.execute('SELECT version_id,baseline_id FROM portrait_effects WHERE investigator_id=?',
                                              (identifier,)) for version in row if version is not None}

    def _portrait_assignments(self, db, identifier, session=None):
        rules = self._portrait_rules(db, identifier)
        return {sid: image for sid, row in self._portrait_rounds(db, identifier, session).items()
                if (image := effective(row, rules.get(row['group'], ()))) is not None}

    @staticmethod
    def _portrait_baseline(db, identifier, target, rows, mode, start):
        earlier = []
        target_was_used = any(not row['manual'] and row['version_id'] == target
                              and (rank := order_key(row, mode)) and rank < start
                              for row in rows.values())
        for version in db.execute('''SELECT v.id,v.session_id,p.version_id AS recorded_source
                                     FROM portrait_versions v LEFT JOIN portrait_sources p ON p.version_id=v.id
                                     WHERE v.investigator_id=? ORDER BY v.created,v.rowid''', (identifier,)):
            if version['id'] == target and not target_was_used:
                continue
            if version['session_id'] is None and version['recorded_source'] is None:
                return version['id']
            if (row := rows.get(version['session_id'])) and not row['manual'] and (rank := order_key(row, mode)) and rank < start:
                earlier.append((rank, version['id']))
        return min(earlier)[1] if earlier else None

    def _portrait_scope_plan(self, db, identifier, session, version):
        self._check_portrait_session(db, session, identifier)
        if version is not None and not db.execute('SELECT 1 FROM portrait_versions WHERE id=? AND investigator_id=?',
                                                 (version, identifier)).fetchone():
            raise KeyError(version)
        rows = self._portrait_rounds(db, identifier)
        anchor = rows.get(session)
        if anchor is None:
            raise ValueError('请选择这位调查员参加过的团次。')
        group = anchor['group']
        if group is None:
            raise ValueError('请先在起点团次的卷宗中填写模组名称，或选择「仅此团」。')
        unnamed = [row for row in rows.values() if row['group'] is None]
        rows = {sid: row for sid, row in rows.items() if row['group'] == group}
        rules = self._portrait_rules(db, identifier).get(group, [])
        if rules:
            mode = rules[0]['mode']
        else:
            mode = order_mode(anchor, rows.values())
        start = order_key(anchor, mode)
        if start is None:
            label = '团次编号（如「第三团」）' if mode == 'number' else '团次日期或标题中的团次编号'
            raise ValueError(f'请先填写{label}，以确定肖像生效顺序。')
        baseline = rules[0]['baseline_id'] if rules else self._portrait_baseline(db, identifier, version, rows, mode, start)
        proposal = {'module': group, 'mode': mode, 'start_key': start, 'session_id': session,
                    'activated_at': rules[0]['activated_at'] if rules else '',
                    'version_id': version or 'new-portrait', 'baseline_id': baseline}
        changed, preserved, unknown = [], [], []
        next_rules = sorted([rule for rule in rules if rule['start_key'] != start] + [proposal], key=lambda rule: rule['start_key'])
        for row in sorted(rows.values(), key=lambda row: (order_key(row, mode) or '', row['id'])):
            rank = order_key(row, mode)
            display = {field: row[field] for field in ('id', 'title', 'date')}
            if rank is None:
                unknown.append(display)
            elif row['manual'] and row['id'] != session:
                if rank >= start:
                    preserved.append(display)
            elif effective(row, rules) != effective({**row, 'manual': 0}, next_rules):
                changed.append(display)
        skipped = [{field: row[field] for field in ('id', 'title', 'date')}
                   for row in sorted(unnamed, key=lambda row: (order_key(row, mode) or '', row['id']))]
        token = hashlib.sha256(encode([identifier, proposal, list(rows.values()), rules, skipped]).encode()).hexdigest()
        return {'token': token, 'changed': changed, 'preserved': preserved, 'unknown': unknown,
                'unnamed': skipped, 'module': anchor['module'], 'mode': mode}, proposal

    def preview_portrait_scope(self, identifier, session, version=None):
        with self.connect() as db:
            db.execute('BEGIN')
            return self._portrait_scope_plan(db, identifier, session, version)[0]

    def _check_scope_plan(self, db, identifier, session, version, token):
        try:
            plan, proposal = self._portrait_scope_plan(db, identifier, session, version)
        except ValueError as error:
            if not token:
                raise
            raise Busy('画像生效范围已变化，请重新预览。') from error
        if not token or plan['token'] != token:
            raise Busy('画像生效范围已变化，请重新预览。')
        return proposal

    @staticmethod
    def _write_portrait_effect(db, identifier, version, proposal):
        db.execute('''INSERT INTO portrait_effects VALUES (?,?,?,?,?,?,?,?)
                      ON CONFLICT(investigator_id,module,start_key) DO UPDATE
                      SET session_id=excluded.session_id,version_id=excluded.version_id''',
                   (identifier, proposal['module'], proposal['mode'], proposal['start_key'],
                    proposal['session_id'], proposal['activated_at'] or now(), version, proposal['baseline_id']))
        db.execute('DELETE FROM portrait_manual_pins WHERE session_id=? AND investigator_id=?',
                   (proposal['session_id'], identifier))

    @staticmethod
    def _assign_portrait(db, identifier, session, version, *, manual=True):
        db.execute('''INSERT INTO session_portraits VALUES (?,?,?)
                      ON CONFLICT(session_id,investigator_id) DO UPDATE SET version_id=excluded.version_id''',
                   (session, identifier, version))
        if manual:
            db.execute('INSERT OR IGNORE INTO portrait_manual_pins VALUES (?,?)', (session, identifier))

    def assign_portrait(self, identifier, session, version, *, scope='single', scope_token=None):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._check_portrait_session(db, session, identifier)
            if not db.execute('SELECT 1 FROM portrait_versions WHERE id=? AND investigator_id=?', (version, identifier)).fetchone():
                raise KeyError(version)
            profile = json.loads(self._row(db, 'investigators', identifier)['profile'])
            if profile.get('portrait_status') in ACTIVE:
                raise Busy('请等待画像任务结束。')
            if scope == 'forward':
                self._write_portrait_effect(db, identifier, version,
                                            self._check_scope_plan(db, identifier, session, version, scope_token))
            else:
                self._assign_portrait(db, identifier, session, version)

    def delete_portrait_version(self, identifier, version):
        with self.connect() as db:
            self.recovery_point('portrait')
            db.execute('BEGIN IMMEDIATE')
            profile = json.loads(self._row(db, 'investigators', identifier)['profile'])
            if profile.get('portrait_status') in ACTIVE:
                raise Busy('请等待画像任务结束。')
            row = db.execute('SELECT is_current FROM portrait_versions WHERE id=? AND investigator_id=?',
                             (version, identifier)).fetchone()
            if row is None:
                raise KeyError(version)
            if row['is_current']:
                raise ValueError('请先更换当前画像，再删除此版本。')
            if (version in self._portrait_assignments(db, identifier).values()
                    or version in self._portrait_rule_versions(db, identifier)):
                raise ValueError('有团次正在采用此版本，请先为该团选用其他画像。')
            # Detached appearances can pin a new image if the investigator returns after this deletion.
            db.execute('DELETE FROM portrait_manual_pins WHERE investigator_id=? AND session_id IN '
                       '(SELECT session_id FROM session_portraits WHERE version_id=?)', (identifier, version))
            db.execute('DELETE FROM session_portraits WHERE version_id=?', (version,))
            db.execute('DELETE FROM portrait_versions WHERE id=?', (version,))

    @staticmethod
    def _remember_portrait_sources(db, session=None):
        db.execute('''INSERT INTO portrait_sources
                      SELECT v.id,coalesce(nullif(json_extract(s.document,'$.title'),''),s.filename),
                             json_extract(s.document,'$.date')
                      FROM portrait_versions v JOIN sessions s ON v.session_id=s.id
                      WHERE ? IS NULL OR s.id=?
                      ON CONFLICT(version_id) DO UPDATE SET title=excluded.title,date=excluded.date''', (session, session))

    @staticmethod
    def _fill_empty_portraits(db, identifier, version):
        db.execute('''INSERT INTO session_portraits SELECT session_id,investigator_id,? FROM appearances
                      WHERE investigator_id=? ON CONFLICT(session_id,investigator_id) DO UPDATE
                      SET version_id=excluded.version_id WHERE session_portraits.version_id IS NULL''',
                   (version, identifier))

    @staticmethod
    def _insert_portrait_version(db, identifier, mime, data, origin, session, note, is_current):
        version = uuid4().hex
        db.execute('INSERT INTO portrait_versions VALUES (?,?,?,?,?,?,?,?,?)',
                   (version, identifier, session, origin, note.strip(), now(), mime, data, is_current))
        return version

    def _save_portrait(self, db, identifier, mime, data, origin, session=None, note='', *, scope='single', scope_token=None):
        proposal = self._check_scope_plan(db, identifier, session, None, scope_token) if scope == 'forward' else None
        db.execute('UPDATE portrait_versions SET is_current=0 WHERE investigator_id=? AND is_current=1', (identifier,))
        version = self._insert_portrait_version(db, identifier, mime, data, origin, session, note, 1)
        if proposal:
            self._write_portrait_effect(db, identifier, version, proposal)
            self._remember_portrait_sources(db, session)
        elif session is not None:
            self._assign_portrait(db, identifier, session, version, manual=scope != 'auto')
            self._remember_portrait_sources(db, session)
        else:
            self._fill_empty_portraits(db, identifier, version)
            db.execute('UPDATE portrait_effects SET baseline_id=? WHERE investigator_id=? AND baseline_id IS NULL',
                       (version, identifier))

    def _upgrade_portraits(self, db, *, repair_empty):
        self._remember_portrait_sources(db)
        legacy = db.execute("SELECT investigator_id,mime,data FROM images WHERE kind='portrait'").fetchall()
        for row in legacy:
            self._save_portrait(db, row['investigator_id'], row['mime'], row['data'], 'legacy')
        db.execute("DELETE FROM images WHERE kind='portrait'")
        db.execute('''INSERT OR IGNORE INTO session_portraits
                      SELECT session_id,investigator_id,NULL FROM appearances''')
        self._retire_unnamed_portrait_effects(db)
        if not repair_empty:
            return
        # Earlier versions with no recorded source can repair empty P6 pins. Prefer the migrated legacy image.
        candidates = db.execute('''SELECT v.investigator_id,v.id FROM portrait_versions v
                                  WHERE v.session_id IS NULL AND NOT EXISTS
                                      (SELECT 1 FROM portrait_sources p WHERE p.version_id=v.id)
                                  AND EXISTS (SELECT 1 FROM session_portraits a
                                              WHERE a.investigator_id=v.investigator_id AND a.version_id IS NULL)
                                  ORDER BY v.origin='legacy' DESC,v.created,v.rowid''').fetchall()
        baselines = {}
        for row in candidates:
            baselines.setdefault(row['investigator_id'], row['id'])
        for identifier, version in baselines.items():
            self._fill_empty_portraits(db, identifier, version)

    def _retire_unnamed_portrait_effects(self, db):
        # Legacy unnamed rules span unrelated campaigns. Keep only the choice at a valid anchor.
        groups = [row['module'] for row in db.execute('SELECT DISTINCT module FROM portrait_effects')
                  if portrait_module(row['module']) is None]
        if not groups:
            return
        placeholders = ','.join('?' for _ in groups)
        anchors = db.execute(f'''SELECT e.investigator_id,e.session_id,e.version_id,e.mode,e.start_key,
                                        json_extract(s.document,'$.module') AS module,
                                        coalesce(nullif(json_extract(s.document,'$.title'),''),s.filename) AS title,
                                        json_extract(s.document,'$.date') AS date
                                 FROM portrait_effects e JOIN sessions s ON s.id=e.session_id
                                 JOIN appearances a ON a.session_id=e.session_id AND a.investigator_id=e.investigator_id
                                 LEFT JOIN portrait_manual_pins p ON p.session_id=e.session_id AND p.investigator_id=e.investigator_id
                                 WHERE e.module IN ({placeholders}) AND p.session_id IS NULL
                                 ORDER BY e.rowid DESC''', groups).fetchall()
        kept = {}
        for row in anchors:
            anchor = (row['investigator_id'], row['session_id'])
            if portrait_module(row['module']) is None and (anchor not in kept or order_key(row, row['mode']) == row['start_key']):
                kept[anchor] = row['version_id']
        for (identifier, session), version in kept.items():
            self._assign_portrait(db, identifier, session, version)
        db.execute(f'DELETE FROM portrait_effects WHERE module IN ({placeholders})', groups)

    def get_image(self, identifier, kind, *, session_id=None, version_id=None):
        if (session_id is not None and version_id is not None) or (kind != 'portrait' and (session_id or version_id)):
            raise ValueError('请选择团次画像或画像版本。')
        with self.connect() as db:
            if kind == 'portrait':
                if session_id is not None:
                    scoped = self._portrait_assignments(db, identifier, session_id).get(session_id)
                    return db.execute('SELECT mime,data,note FROM portrait_versions WHERE id=? AND investigator_id=?',
                                      (scoped, identifier)).fetchone()
                if version_id is not None:
                    return db.execute('SELECT mime,data FROM portrait_versions WHERE investigator_id=? AND id=?',
                                      (identifier, version_id)).fetchone()
                return db.execute('SELECT mime,data,note FROM portrait_versions WHERE investigator_id=? AND is_current=1',
                                  (identifier,)).fetchone()
            return db.execute('SELECT mime,data FROM images WHERE investigator_id=? AND kind=?',
                              (identifier, kind)).fetchone()

    def set_image(self, identifier, kind, mime, data, generated=False, *, session_id=None, note='', scope='single', scope_token=None):
        with self.connect() as db:
            if scope == 'forward':
                db.execute('BEGIN IMMEDIATE')
            profile = json.loads(self._row(db, 'investigators', identifier)['profile'])
            if kind == 'portrait' and not generated and profile.get('portrait_status') in ACTIVE:
                raise Busy('画像正在生成，请稍候再替换。')
            if kind == 'portrait':
                self._check_portrait_session(db, session_id, identifier)
                self._save_portrait(db, identifier, mime, data, 'generated' if generated else 'uploaded', session_id, note,
                                    scope=scope, scope_token=scope_token)
                profile.update(portrait_status='complete', portrait_error='')
                if not generated:
                    profile.update(creative_appearance='', portrait_prompt='', portrait_usage={})
                self._put_profile(db, identifier, profile)
            else:
                db.execute('INSERT OR REPLACE INTO images VALUES (?,?,?,?)', (identifier, kind, mime, data))

    def queue_portrait(self, identifier, regenerate=False, *, session_id=None, reuse_existing=False,
                       reuse_scoped=False, scope='single', scope_token=None):
        with self.connect() as db:
            profile = json.loads(self._row(db, 'investigators', identifier)['profile'])
            self._check_portrait_session(db, session_id, identifier)
            if scope == 'forward':
                self._check_scope_plan(db, identifier, session_id, None, scope_token)
            if (current := self._current_portrait(db, identifier)) and not regenerate:
                if reuse_existing and session_id is not None and not self._portrait_assignments(db, identifier, session_id):
                    version = current if reuse_scoped else self._latest_unscoped_portrait(db, identifier)
                    if version:
                        db.execute('UPDATE session_portraits SET version_id=? WHERE session_id=? AND investigator_id=? '
                                   'AND version_id IS NULL', (version, session_id, identifier))
                return False
            if profile.get('portrait_status') in ACTIVE:
                return False
            profile.update(portrait_status='queued', portrait_error='')
            self._put_profile(db, identifier, profile)
            return True

    def portrait_progress(self, identifier, **changes):
        with self.connect() as db:
            profile = json.loads(self._row(db, 'investigators', identifier)['profile'])
            profile.update(changes)
            self._put_profile(db, identifier, profile)

    def complete_portrait(self, identifier, mime, data, *, session_id=None, note='', scope='single', scope_token=None, **details):
        with self.connect() as db:
            if scope == 'forward':
                db.execute('BEGIN IMMEDIATE')
            profile = json.loads(self._row(db, 'investigators', identifier)['profile'])
            self._check_portrait_session(db, session_id, identifier)
            try:
                self._save_portrait(db, identifier, mime, data, 'generated', session_id, note, scope=scope, scope_token=scope_token)
            except Busy:
                self._insert_portrait_version(db, identifier, mime, data, 'generated', session_id, note, 0)
                self._remember_portrait_sources(db, session_id)
                profile.update(portrait_status='failed', portrait_error='生成期间生效范围已变化。新图已保存在历次画像，请重新核对范围。')
            else:
                profile.update(portrait_status='complete', portrait_error='', **details)
            self._put_profile(db, identifier, profile)

    def backup_to(self, output):
        with tempfile.TemporaryDirectory(dir=self.directory) as directory:
            compact = Path(directory) / 'archive.sqlite3'
            with self.connect() as db:
                if shutil.disk_usage(directory).free < self.path.stat().st_size * 2:
                    raise ValueError('可用磁盘空间不足，请腾出两倍数据库空间。')
                db.execute('VACUUM INTO ?', (str(compact),))
            if compact.stat().st_size > MAX_BACKUP:
                raise ValueError('档案超过恢复上限，无法生成可恢复的 ZIP 备份。')
            with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED, compresslevel=3) as archived:
                archived.write(compact, 'archive.sqlite3')

    def backup(self):
        output = io.BytesIO()
        self.backup_to(output)
        return output.getvalue()

    def recovery_point(self, reason):
        folder=self.directory/'recovery'
        folder.mkdir(exist_ok=True)
        target=folder/(datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'-'+reason+'.zip')
        pending=target.with_suffix('.part')
        try:
            self.backup_to(pending)
            pending.replace(target)
        finally:
            pending.unlink(missing_ok=True)
        if reason in ('daily','auto'):
            for old in sorted(folder.glob('*-'+reason+'.zip'))[:-7]:
                old.unlink(missing_ok=True)
        return target.name

    @staticmethod
    def _validate_backup(source):
        for row in source.execute('SELECT parsed,document,encoding,warnings,messages_count,status FROM sessions'):
            parsed, document, warnings = (json.loads(row[field]) for field in ('parsed', 'document', 'warnings'))
            if not isinstance(parsed, dict) or not isinstance(document, dict) or not isinstance(warnings, list):
                raise ValueError('备份的团次记录格式错误。')
            messages = parsed.get('messages')
            if (not isinstance(messages, list) or parsed.get('encoding') != row['encoding']
                    or len(messages) != row['messages_count'] or parsed.get('warnings') != warnings
                    or row['status'] not in (*ACTIVE, 'imported', 'complete', 'failed')):
                raise ValueError('备份的原文索引格式错误。')
            for identifier, message in enumerate(messages, 1):
                if (not isinstance(message, dict) or message.get('id') != identifier
                        or type(message.get('line')) is not int
                        or not all(isinstance(message.get(field), str)
                                   for field in ('speaker', 'kind', 'role', 'text', 'time'))):
                    raise ValueError('备份包含无法读取的原文。')
            if not all(isinstance(document.get(field), str) for field in DOCUMENT_FIELDS):
                raise ValueError('备份包含无法读取的卷宗。')
            if IMPORT_CONTINUATION in document:
                continuation = document[IMPORT_CONTINUATION]
                if (not isinstance(continuation, dict) or not isinstance(continuation.get('from_session_id'), str)
                        or not continuation['from_session_id']
                        or type(continuation.get('after_line')) is not int or continuation['after_line'] <= 0
                        or type(continuation.get('skipped_messages')) is not int or continuation['skipped_messages'] <= 0
                        or not messages or any(message['line'] <= continuation['after_line'] for message in messages)):
                    raise ValueError('备份包含无效的续导范围。')
            reports=document.get('_reports',{})
            if not isinstance(reports,dict):
                raise ValueError('团报版本记录损坏。')
            from .timecapsule import Draft,PALETTES
            for view,versions in reports.items():
                if not isinstance(versions,list):
                    raise ValueError('团报版本格式错误。')
                for entry in versions:
                    if not isinstance(entry,dict) or not isinstance(entry.get('date'),str) or not isinstance(entry.get('scope'),str):
                        raise ValueError('团报版本记录损坏。')
                    draft=Draft.model_validate(entry.get('draft'))
                    if draft.view!=view or draft.template not in PALETTES:
                        raise ValueError('团报视角或模板无效。')
            if '_cover' in document and not source.execute("SELECT 1 FROM screening_assets WHERE digest=? AND mime LIKE 'image/%'",(document['_cover'],)).fetchone():
                raise ValueError('模组封面缺失。')
            manual=document.get('_manual_hosts',{})
            if not isinstance(manual,dict):
                raise ValueError('主持人校对记录格式错误。')
            for saved in manual.values():
                if (not isinstance(saved,dict) or not isinstance(saved.get('speaker'),str)
                        or not isinstance(saved.get('record'),dict) or not isinstance(saved.get('roles'),dict)
                        or not isinstance(saved.get('names'),list) or not all(isinstance(n,str) for n in saved['names'])
                        or any(v not in ('unknown','player','keeper') for v in saved['roles'].values())):
                    raise ValueError('主持人校对记录不完整。')
            excluded = document.get(KEEPER_PROFILES, [])
            if not isinstance(excluded, list) or not all(isinstance(person, str) for person in excluded):
                raise ValueError('备份包含无法读取的守密人关联。')
            reviews = document.get(DOSSIER_REVIEWS, {})
            if not isinstance(reviews, dict):
                raise ValueError('备份包含无法读取的玩家卷宗校对。')
            for review in reviews.values():
                if (not isinstance(review, dict)
                        or not all(isinstance(review.get(field), str) for field in ('module', 'excerpt', 'kind', 'topic'))
                        or review['kind'] not in ('event', 'clue', 'open', 'resolved', 'quote', 'caption')
                        or not isinstance(review.get('investigators'), list)
                        or not all(isinstance(person, str) for person in review['investigators'])
                        or not isinstance(review.get('names', {}), dict)
                        or not all(person in review['investigators'] and isinstance(name, str)
                                   for person, name in review.get('names', {}).items())):
                    raise ValueError('备份包含无法读取的玩家卷宗校对。')
                if 'resolves' in review:
                    target = review['resolves']
                    if (review['kind'] != 'resolved' or not isinstance(target, dict)
                            or not isinstance(target.get('session'), str) or not 1 <= len(target['session']) <= 80
                            or not isinstance(target.get('item'), str)
                            or not re.fullmatch(DOSSIER_FRAGMENT_PATTERN, target['item'])):
                        raise ValueError('备份包含无效的玩家卷宗结案引用。')
            for field in ('events', 'clues', 'quotes'):
                entries = document.get(field, [])
                if not isinstance(entries, list) or any(
                    not isinstance(entry, dict) or not isinstance(entry.get('text'), str)
                    or not isinstance(entry.get('refs'), list)
                    or any(type(ref) is not int or not 1 <= ref <= len(messages) for ref in entry['refs'])
                    for entry in entries
                ):
                    raise ValueError('备份包含无效的原文引用。')
        for table, field in (('investigators', 'profile'), ('appearances', 'record'), ('checkpoints', 'result')):
            for row in source.execute(f'SELECT {field} FROM {table}'):
                record = json.loads(row[0])
                if not isinstance(record, dict):
                    raise ValueError('备份记录损坏。')
                if table == 'investigators':
                    adoptions, dismissals = record.get(ADOPTIONS, {}), record.get(DISMISSALS, {})
                    if (not valid_adoptions(adoptions) or not valid_dismissals(dismissals)
                            or adoptions.keys() & dismissals.keys()):
                        raise ValueError('备份包含无法读取的外貌变化。')
        if source.execute("SELECT 1 FROM images WHERE kind NOT IN ('portrait','reference') OR "
                          "mime NOT IN ('image/png','image/jpeg','image/webp')").fetchone():
            raise ValueError('备份包含未知图片格式。')
        if source.execute("SELECT 1 FROM portrait_versions WHERE mime NOT IN ('image/png','image/jpeg','image/webp') OR "
                          "typeof(data) <> 'blob' OR length(data)=0").fetchone():
            raise ValueError('备份包含无法读取的画像版本。')
        if source.execute('SELECT 1 FROM session_portraits p JOIN portrait_versions v ON p.version_id=v.id '
                          'WHERE p.investigator_id<>v.investigator_id').fetchone():
            raise ValueError('备份包含不匹配的团次画像版本。')
        if source.execute('''SELECT 1 FROM portrait_effects e JOIN portrait_versions v ON e.version_id=v.id
                             LEFT JOIN portrait_versions b ON e.baseline_id=b.id
                             WHERE e.investigator_id<>v.investigator_id OR e.investigator_id<>b.investigator_id''').fetchone():
            raise ValueError('备份包含不匹配的画像生效版本。')

    @staticmethod
    def _validate_module_backup(source):
        for row in source.execute('SELECT feature, metadata FROM module_features'):
            data = json.loads(row['metadata'])
            if not isinstance(data, dict):
                raise ValueError('模组档案备份格式不正确。')
            if row['feature'] == 'memoir' and not all(isinstance(data.get(field, ''), str) for field in ('title', 'intro')):
                raise ValueError('回忆录备份格式不正确。')
            if row['feature'] != 'world':
                continue
            for record in data.values():
                if not isinstance(record, dict):
                    raise ValueError('世界观备份格式不正确。')
                for group, fields in (('entities', ('kind', 'name')), ('relationships', ('from', 'to', 'label'))):
                    entries = record.get(group)
                    if not isinstance(entries, list) or any(
                        not isinstance(item, dict) or type(item.get('line')) is not int
                        or any(not isinstance(item.get(field), str) for field in (*fields, 'quote'))
                        for item in entries
                    ):
                        raise ValueError('世界观备份格式不正确。')

    def restore(self, data, preview=False, *, guard=None):
        digest = hashlib.sha256() if preview or guard is not None else None
        with tempfile.TemporaryDirectory(dir=self.directory) as directory:
            compact=Path(directory)/'archive.sqlite3'
            try:
                with zipfile.ZipFile(io.BytesIO(data) if isinstance(data,bytes) else data) as archived:
                    if archived.namelist()!=['archive.sqlite3']:
                        raise ValueError('备份格式不正确。')
                    size=archived.getinfo('archive.sqlite3').file_size
                    if size>MAX_BACKUP or not size:
                        raise ValueError('备份解压后超过大小限制或为空。')
                    if shutil.disk_usage(directory).free < size*2:
                        raise ValueError('磁盘空间不足，无法安全恢复。')
                    with archived.open('archive.sqlite3') as src, compact.open('wb') as dst:
                        while block := src.read(1024 * 1024):
                            if digest is not None:
                                digest.update(block)
                            dst.write(block)
            except (zipfile.BadZipFile,RuntimeError,EOFError) as error:
                raise ValueError('备份无法读取。') from error
            return self._restore_file(compact, preview, guard, digest)

    def _restore_file(self, compact, preview, guard, digest):
        from .restore_review import compare, restore_guard
        source = sqlite3.connect(compact)
        source.row_factory = sqlite3.Row
        reference = sqlite3.connect(':memory:')
        try:
            source.execute('PRAGMA foreign_keys=ON')
            source.execute('PRAGMA trusted_schema=OFF')
            reference.executescript(SCHEMA)
            schema_query = "SELECT type,name,tbl_name,sql FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%' ORDER BY name"
            expected = [tuple(row) for row in reference.execute(schema_query)]
            actual = [tuple(row) for row in source.execute(schema_query)]
            portrait_groups = (set(), {'portrait_sources'}, {'portrait_versions', 'session_portraits', 'portrait_sources'})
            scope_tables = {'portrait_effects', 'portrait_manual_pins'}
            optional_groups = [portrait | features | scope for portrait in portrait_groups
                               for features in (set(), {'module_features'})
                               for scope in ((scope_tables,) if portrait else (set(), scope_tables))]
            supported = [[row for row in expected if row[2] not in absent | playback]
                         for absent in optional_groups for playback in (set(), {'screenings', 'screening_assets', 'screening_progress'})]
            supported.extend([[r for r in schema if r[2] not in ('life_profiles','life_assets')] for schema in list(supported)])
            if actual not in supported or source.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise ValueError('备份数据库与当前档案格式不匹配。')
            source.executescript(MODULE_FEATURE_SCHEMA + PORTRAIT_SCHEMA + PORTRAIT_SCOPE_SCHEMA + life_data.SCHEMA)
            life_data.validate(source)
            self._validate_module_backup(source)
            from .screening import validate_archive
            validate_archive(source)
            if source.execute('PRAGMA foreign_key_check').fetchone():
                raise ValueError('备份引用损坏。')
            self._validate_backup(source)
            self._upgrade_portraits(source, repair_empty=not any(row[1] == 'portrait_sources' for row in actual))
            if not any(row[1] == 'portrait_manual_pins' for row in actual):
                self._upgrade_portrait_pins(source)
            source.execute("UPDATE sessions SET status='failed',error='从备份恢复，可继续分析。' "
                           "WHERE status IN ('queued','running')")
            self._upgrade_logs(source)
            for row in source.execute('SELECT * FROM investigators').fetchall():
                profile = json.loads(row['profile'])
                if profile.get('portrait_status') in ACTIVE:
                    profile.update(portrait_status='failed', portrait_error='从备份恢复，可重新生成画像。')
                    self._put_profile(source, row['id'], profile)
            self._repair_split_investigators(source)
            from .screening import repair_audiences
            repair_audiences(source)
            life_data.revoke_auto(source)
            source.commit()
            with self.connect() as destination:
                if preview or guard is not None:
                    current = restore_guard(self.path, digest.digest())
                    if guard is not None and current != guard:
                        raise Busy('当前档案或选中的备份已变化，请重新预览后再恢复。')
                if preview:
                    return compare(destination, source, current)
                if self._module_tasks:
                    raise Busy('请等待模组任务结束后再恢复档案。')
                if destination.execute("SELECT 1 FROM sessions WHERE status IN ('queued','running')").fetchone():
                    raise Busy('请等待分析任务结束后再恢复档案。')
                if any(json.loads(row[0]).get('portrait_status') in ACTIVE
                       for row in destination.execute('SELECT profile FROM investigators')):
                    raise Busy('请等待画像任务结束后再恢复档案。')
                self.recovery_point('restore')
                source.backup(destination)
                self._search_cache.clear()
        except (sqlite3.Error, UnicodeError, TypeError, json.JSONDecodeError) as error:
            raise ValueError('备份数据库无法读取。') from error
        finally:
            reference.close()
            source.close()

    def demo(self):
        from .demo import SAMPLE
        results = []
        with self.lock:
            for sample in SAMPLE:
                item = self.import_log(sample['file'], sample['raw'].encode('utf-8'))
                if not item['duplicate']:
                    self.complete_analysis(item['id'], sample['result'])
                results.append(item)
        return results

