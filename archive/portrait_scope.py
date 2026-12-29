"""Resolve round-effective portrait rules independently of import order."""

import re
from datetime import date


SCHEMA = """
CREATE TABLE IF NOT EXISTS portrait_manual_pins (
    session_id TEXT NOT NULL REFERENCES sessions ON DELETE CASCADE,
    investigator_id TEXT NOT NULL REFERENCES investigators ON DELETE CASCADE,
    PRIMARY KEY(session_id,investigator_id)
);
CREATE TABLE IF NOT EXISTS portrait_effects (
    investigator_id TEXT NOT NULL REFERENCES investigators ON DELETE CASCADE,
    module TEXT NOT NULL, mode TEXT NOT NULL CHECK(mode IN ('number','date')),
    start_key TEXT NOT NULL, session_id TEXT REFERENCES sessions ON DELETE SET NULL,
    activated_at TEXT NOT NULL,
    version_id TEXT NOT NULL REFERENCES portrait_versions ON DELETE RESTRICT,
    baseline_id TEXT REFERENCES portrait_versions ON DELETE RESTRICT,
    PRIMARY KEY(investigator_id,module,start_key)
);
"""

_ROUND = re.compile(r'第\s*([0-9零〇一二两三四五六七八九十百千]+)\s*(?:团|回|场|次)')
_DIGITS = {digit: number for number, digit in enumerate('零一二三四五六七八九')}
_DIGITS.update({'〇': 0, '两': 2})
_UNITS = {'十': 10, '百': 100, '千': 1000}


def round_number(title):
    if not (match := _ROUND.search(title or '')):
        return None
    text = match[1]
    if text.isascii():
        value = int(text) if len(text) <= 9 else 0
    elif all(character in _DIGITS for character in text):
        value = int(''.join(str(_DIGITS[character]) for character in text)) if len(text) <= 9 else 0
    elif all(character in _DIGITS or character in _UNITS for character in text):
        value, digit = 0, None
        for character in text:
            if character in _UNITS:
                value += (1 if digit is None else digit) * _UNITS[character]
                digit = None
            else:
                digit = _DIGITS[character]
        value += digit or 0
    else:
        value = 0
    return value if 0 < value < 10**9 else None


def order_key(row, mode):
    if mode == 'number':
        number = round_number(row['title'])
        return f'{number:09d}' if number is not None else None
    try:
        return date.fromisoformat(row['date'] or '').isoformat()
    except ValueError:
        return None


def order_mode(anchor, rounds):
    if order_key(anchor, 'number') and (not order_key(anchor, 'date') or all(order_key(row, 'number') for row in rounds)):
        return 'number'
    return 'date'


def effective(row, rules):
    if row['manual'] or not rules:
        return row['version_id']
    rank = order_key(row, rules[0]['mode'])
    if rank is None:
        return row['version_id']
    if active := next((rule for rule in reversed(rules) if rule['start_key'] <= rank), None):
        return active['version_id']
    if not rules[0]['activated_at'] or row['created'] <= rules[0]['activated_at']:
        return row['version_id']
    return rules[0]['baseline_id']
