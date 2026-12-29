"""Keeper edits are sparse overlays. Evidence stays in its original session."""
import json
from typing import Literal
from pydantic import BaseModel, Field

SCHEMA = """
CREATE TABLE IF NOT EXISTS life_profiles (
 investigator TEXT PRIMARY KEY REFERENCES investigators(id) ON DELETE CASCADE,
 revision INTEGER NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS life_assets (
 digest TEXT PRIMARY KEY, mime TEXT NOT NULL, data BLOB NOT NULL
);
"""

class Entry(BaseModel):
    sid: str = ''
    title: str = ''
    text: str = ''
    notes: str = ''
    kind: str = ''
    date: str = ''
    refs: list[int] = Field(default_factory=list)
    locked: bool = False
    hidden: bool = False
    favorite: bool = False
    turn: bool = False
    origin: str = ''
    analysis: str = ''
    summary: str = ''
    usage: dict[str, float] = Field(default_factory=dict)
    start: str = ''
    end: str = ''
    asset: str = ''
    before: int | None = None
    after: int | None = None

class Life(BaseModel):
    gender: str = ''
    belief: str = ''
    style: str = '纪实传记'
    prompt: str = ''
    auto: bool = False
    grant: str = ''
    cover: str = ''
    motto: str = ''
    ending: Entry | None = None
    chapters: dict[str,Entry] = Field(default_factory=dict)
    history: dict[str,list[Entry]] = Field(default_factory=dict)
    order: list[str] = Field(default_factory=list)
    events: dict[str,Entry] = Field(default_factory=dict)
    photos: dict[str,Entry] = Field(default_factory=dict)
    quotes: dict[str,Entry] = Field(default_factory=dict)
    clips: list[Entry] = Field(default_factory=list)
    skills: dict[str,Entry] = Field(default_factory=dict)
    hidden_analysis: list[str] = Field(default_factory=list)
    periods: dict[str,str] = Field(default_factory=dict)
    conditions: list[Literal['存活','受伤','疯狂']] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)

def read(db, pid):
    row = db.execute('SELECT revision,data FROM life_profiles WHERE investigator=?',(pid,)).fetchone()
    return (row[0], Life.model_validate_json(row[1])) if row else (0, Life())

def write(db, pid, revision, data):
    if not db.execute('SELECT 1 FROM investigators WHERE id=?',(pid,)).fetchone():
        raise KeyError(pid)
    if read(db,pid)[0] != revision:
        raise ValueError('人生档案已更新，请刷新后再保存。')
    db.execute('INSERT OR REPLACE INTO life_profiles VALUES(?,?,?)',(pid,revision+1,data.model_dump_json()))
    return revision+1

def collect(db):
    used = {e.asset for data, in db.execute('SELECT data FROM life_profiles')
            for e in Life.model_validate_json(data).photos.values() if e.asset}
    for digest, in db.execute('SELECT digest FROM life_assets').fetchall():
        if digest not in used:
            db.execute('DELETE FROM life_assets WHERE digest=?',(digest,))

def revoke_auto(db):
    for pid,rev,raw in db.execute("SELECT * FROM life_profiles WHERE json_extract(data,'$.auto')=1").fetchall():
        data=Life.model_validate_json(raw)
        data.auto=False
        data.grant=''
        write(db,pid,rev,data)

def merge(db, source, target):
    import uuid
    other_rev, old = read(db,source)
    rev, data = read(db,target)
    if not other_rev:
        if data.auto:
            data.auto=False
            write(db,target,rev,data)
        return
    for field in ('gender','belief','cover','motto','ending'):
        incoming = getattr(old,field)
        if not getattr(data,field):
            setattr(data,field,incoming)
        elif incoming and incoming != getattr(data,field):
            data.issues.append('合并前的另一份设定待核对 · '+str(incoming))
    for field in ('events','photos','quotes','skills','chapters','periods'):
        current = getattr(data,field)
        for k,v in getattr(old,field).items():
            if k not in current:
                current[k] = v
            elif v != current[k]:
                if field == 'chapters':
                    data.history.setdefault(k,[]).append(v)
                    data.issues.append('同团另有一份章节，已收入历史版本。')
                elif field in ('events','skills','photos'):
                    current[uuid.uuid4().hex] = v
                else:
                    data.issues.append('合并前记录待核对 · '+str(v))
    for k,v in old.history.items():
        data.history.setdefault(k,[]).extend(v)
    data.order.extend(k for k in old.order if k not in data.order)
    data.clips.extend(old.clips)
    data.issues.extend(old.issues)
    data.hidden_analysis=list(dict.fromkeys(data.hidden_analysis+old.hidden_analysis))
    data.conditions=list(dict.fromkeys(data.conditions+old.conditions))
    # Consent to send one person's data never extends to another person.
    data.auto=False
    write(db,target,rev,data)

def drop_session(db,sid):
    for pid,rev,raw in db.execute('SELECT * FROM life_profiles').fetchall():
        data=Life.model_validate_json(raw)
        for field in ('chapters','history','periods'):
            getattr(data,field).pop(sid,None)
        for field in ('events','photos','quotes','skills'):
            items=getattr(data,field)
            for k,e in list(items.items()):
                if e.sid==sid or k.startswith(sid+':'):
                    del items[k]
        data.clips=[c for c in data.clips if c.sid!=sid]
        data.order=[k for k in data.order if k!=sid]
        data.hidden_analysis=[k for k in data.hidden_analysis if k!=sid]
        if data.ending and data.ending.sid==sid:
            data.ending=None
        if data.model_dump_json()!=raw:
            write(db,pid,rev,data)
    collect(db)

def validate(db):
    from .providers import validate_image
    import hashlib
    for digest,mime,blob in db.execute('SELECT * FROM life_assets'):
        if hashlib.sha256(blob).hexdigest()!=digest or validate_image(blob)!=mime:
            raise ValueError('人生相册图片校验失败。')
    for raw, in db.execute('SELECT data FROM life_profiles'):
        data=Life.model_validate_json(raw)
        for e in data.photos.values():
            if e.asset and not db.execute('SELECT 1 FROM life_assets WHERE digest=?',(e.asset,)).fetchone():
                raise ValueError('相册图片缺失。')

