"""Explicit NPC declarations shared by the world index and visible replay cards."""
import re


_DECLARATION = re.compile(
    r'【(?:NPC|人物|非玩家角色)[：:]([^【】\r\n]{1,80})】'
    r'|(?:^|(?<=[。！？；\n】]))[ \t]*(?:NPC|非玩家角色)[：:][ \t]*'
    r'([^。！？；【】\r\n]{1,80})(?=[。！？；【\r\n]|$)', re.I)


def declarations(text):
    """Yield each name once per message, with the first literal source fragment."""
    seen = set()
    for match in _DECLARATION.finditer(text):
        name = (match[1] or match[2]).strip(' \t《》「」“”')
        if name and name not in seen:
            seen.add(name)
            yield name, match[0].strip()
