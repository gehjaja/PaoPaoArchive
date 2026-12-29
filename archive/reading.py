"""Local reading bookmarks, independent of the desktop server port and model."""
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from pydantic import BaseModel, Field


class ReadingPosition(BaseModel):
    position: int = Field(ge=1, strict=True)


def positions(directory):
    """A corrupted, stale or oversized preference must not block the archive."""
    path = Path(directory) / 'reading.json'
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 256 * 1024:
            return {}
        items = json.loads(path.read_text(encoding='utf8'))
    except (ValueError, OSError, RecursionError):
        return {}
    if not isinstance(items, dict):
        return {}
    return {sid: index for sid,index in list(items.items())[-1000:]
            if re.fullmatch(r'[a-zA-Z0-9_-]{1,80}',sid) and type(index) is int and 0 < index < 2**31}


def last_read(directory, sessions):
    marks = positions(directory)
    if not marks:
        return None
    counts = {entry['id']:entry['messages_count'] for entry in sessions}
    for sid in reversed(marks):
        if marks[sid] <= counts.get(sid,0):
            return {'session_id':sid, 'position':marks[sid]}
    return None


def save_position(store, sid, position):
    with store.connect() as db:
        row = db.execute('SELECT messages_count FROM sessions WHERE id=?', (sid,)).fetchone()
        if not row:
            raise KeyError(sid)
        if not 1 <= position <= row[0]:
            raise ValueError('这条发言已不存在，请重新打开本团。')
        items = positions(store.directory)
        if next(reversed(items),None) == sid and items[sid] == position:
            return
        items.pop(sid,None)
        items[sid] = position
        tmp = None
        try:
            with NamedTemporaryFile(mode='w', encoding='utf8', dir=store.directory,
                                    prefix='reading-', suffix='.part', delete=False) as output:
                tmp = Path(output.name)
                json.dump(dict(list(items.items())[-1000:]), output)
            tmp.replace(store.directory/'reading.json')
        except OSError as exc:
            raise ValueError('这次没能保存阅读位置。请检查档案目录和可用空间。') from exc
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)
