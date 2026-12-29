"""Opt-in local TXT intake. Files stay in place and no model is called by the watcher."""
from pathlib import Path
from datetime import datetime
from threading import RLock, Event, Thread
from typing import Literal
import json
import fnmatch
import re
import sqlite3
from uuid import uuid4
from pydantic import BaseModel, Field
from .store import Busy, content_digest, portrait_module, encode, _normalized_log
from .parser import parse_log, OCCUPATIONS
from .import_review import preview_imports, confirm_imports, ImportPlan
from . import screening

LIMIT=8*1024*1024

class Folder(BaseModel):
    path:str
    module:str=''
    auto:bool=False

class Watch(BaseModel):
    enabled:bool=False
    folders:list[Folder]=Field(default_factory=list,max_length=30)
    ignore:list[str]=Field(default_factory=list)
    existing:bool=False

class Decision(BaseModel):
    identities:dict[str,str]=Field(default_factory=dict)
    action:Literal['暂停','恢复','取消','忽略','重试','确认','分析']
    token:str=''
    module:str=''
    source:str|None=None
    consent:bool=False
    retry_only:bool=False


def summary(store,sid):
    session=store.get_session(sid)
    module=session['module'] if portrait_module(session['module']) else '@session:'+sid
    with store.connect() as db:
        movie=screening.project(db,store,module,through=sid)
        frames=[f for f in movie['rows'] if f['sid']==sid]
    return {'原始发言':session['messages_count'],'调查员':session['investigator_count'],
            '剧情事件':len(session['events']) or sum(f['split'] for f in frames),
            '发现线索':len(session['clues']) or len({f['clue'] for f in frames if f['clue']}),
            '已解决':sum(bool(f['resolved']) for f in frames),
            '状态变化':sum(bool(f['status']) for f in frames),
            '语录':len(session['quotes']) or sum(f['highlight']=='经典台词' for f in frames),
            '名场面':sum(bool(f['highlight']) for f in frames),
            '外貌建议':sum(change['source_session_id']==sid for p in session['investigators']
                         for change in store.get_investigator(p['id'])['appearance_suggestions'])}


class Intake:
    def __init__(self,store,service):
        self.store,self.service=store,service
        self.path=store.directory/'intake.json'
        self.lock=RLock()
        self.stop=Event()
        self.stable={}
        self.error=''
        self.last_day=datetime.now().date()
        self.worker=Thread(target=self.loop,daemon=True,name='archive-intake')
        try:
            obj=json.loads(self.path.read_text('utf8')) if self.path.exists() else {}
            self.config=Watch.model_validate(obj.get('config',{}))
        except (OSError,ValueError,AttributeError):
            obj={}
            self.config=Watch()
            self.error='监控配置不可读，已暂停监控。请重新核对目录。'
        self.tasks=obj.get('tasks',[])
        self.seen=obj.get('seen',{})
        for task in self.tasks:
            if task['status'] in ('执行中','分析中'):
                task.update(status='失败',error='程序中断，请核对已保存的结果后重试。')
        self.reconcile()

    def reconcile(self):
        # The queue lives outside the SQLite backup. Keep seen stamps so a
        # deliberate rollback cannot silently re-import the same file.
        with self.lock:
            with self.store.connect() as db:
                current=dict(db.execute('SELECT id,status FROM sessions'))
            changed=False
            for task in self.tasks:
                if task.get('sid') and task['sid'] not in current:
                    for field in ('sid','stats','usage','usage_reports','usage_unknown','progress','calls','source','candidates','token'):
                        task.pop(field,None)
                    task.update(status='已回退',error='原团次已移除。要重新归档，请重试并核对日志。')
                    changed=True
            if changed:
                self.persist()
            return current

    def persist(self):
        tmp=self.path.with_suffix('.tmp')
        tmp.write_text(encode(dict(config=self.config.model_dump(),tasks=self.tasks,seen=self.seen)),'utf8')
        tmp.replace(self.path)

    def state(self):
        with self.lock:
            current=self.reconcile()
            with self.store.connect() as db:
                active=[dict(row) for row in db.execute("""SELECT id,filename,status,progress,error
                    FROM sessions WHERE status IN ('queued','running','failed') ORDER BY created DESC""")]
            progress={row['id']:row['progress'] for row in active}
            recorded={}
            tasks=[]
            for item in reversed(self.tasks):
                task=dict(item)
                sid=task.get('sid')
                if task['status']=='分析中':
                    task.update(progress=progress.get(sid,100 if current.get(sid)=='complete' else 0),
                                **self.service.analysis_usage(sid))
                elif task['status']=='失败' and current.get(sid)=='complete':
                    # In older versions a successful retry could leave the previous
                    # failure on disk. Offer a local refresh without sending the log.
                    task['report_outdated']=True
                if sid in progress and task['status']!='已跳过':
                    recorded.setdefault(sid,task)
                tasks.append(task)
            for row in active:
                sid=row['id']
                if sid in self.service.calls:
                    row.update(self.service.analysis_usage(sid))
                elif sid in recorded:
                    row.update({k:recorded[sid][k] for k in ('calls','usage','usage_reports','usage_unknown')
                                if k in recorded[sid]})
                else:
                    row.update(calls=0,usage_unknown=row['status']=='failed')
            return dict(config=self.config.model_dump(),tasks=tasks,error=self.error,active=active)

    def files(self,config):
        for folder in config.folders:
            try:
                for p in Path(folder.path).iterdir():
                    if p.suffix.lower()!='.txt' or p.is_symlink() or not p.is_file():
                        continue
                    if any(fnmatch.fnmatch(p.name,pattern) for pattern in config.ignore):
                        continue
                    st=p.stat()
                    yield p,folder,[st.st_size,st.st_mtime_ns]
            except OSError:
                self.error='目录暂时不可用，恢复后自动重试。'

    def configure(self,config):
        with self.lock:
            old={f.path for f in self.config.folders}
            for f in config.folders:
                path=Path(f.path.strip())
                if not path.is_absolute() or str(path).startswith('\\\\') or not path.is_dir():
                    raise ValueError('请选择存在的本机日志文件夹。')
                f.path=str(path.resolve())
                f.module=f.module.strip()
                if f.auto and not portrait_module(f.module):
                    raise ValueError('自动入库需要明确指定模组。')
            if not config.existing:
                for p,f,stamp in self.files(config):
                    if f.path not in old:
                        self.seen[str(p)]=stamp
            self.config=config
            self.stable.clear()
            self.persist()
            return self.state()

    def scan(self):
        with self.lock:
            if not self.config.enabled:
                return
            self.error=''
            ready=[]
            for p,f,stamp in self.files(self.config):
                if self.seen.get(str(p))==stamp:
                    continue
                last,n=self.stable.get(p,(None,0))
                n=n+1 if last==stamp else 1
                self.stable[p]=(stamp,n)
                if n>=3:
                    ready.append((p,f,stamp))
            # Prefix ordering must use the same decoded representation as import.
            def length(entry):
                p,_,stamp=entry
                if len(ready)==1:
                    return 0
                try:
                    text=_normalized_log(self.read(p))
                    return len(text) if text is not None else stamp[0]
                except (ValueError,OSError):
                    return stamp[0]
            for p,f,stamp in sorted(ready,key=length)[:10]:
                if self.stop.is_set():
                    return
                task=dict(id=uuid4().hex,path=str(p),name=p.name,module=f.module,status='待确认',
                          created=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
                try:
                    raw=self.read(p)
                    st=p.stat()
                    if [st.st_size,st.st_mtime_ns]!=stamp:
                        continue
                    task['digest']=content_digest(raw)
                    self.prepare(task,raw)
                    for old in self.tasks:
                        if old['path']==str(p) and old['status']=='待确认':
                            old.update(status='已被新版替代',error='文件已更新，请核对最新任务。')
                    if task['status']=='待确认' and f.auto and task['safe']:
                        self.commit(task,raw,task['source'])
                except (ValueError,OSError,KeyError) as exc:
                    task.update(status='失败',error=str(exc))
                self.seen[str(p)]=stamp
                self.stable.pop(p,None)
                self.tasks.append(task)
                self.persist()
                if task.get('sid') and task['status']=='完成':
                    self.refresh_candidates()

    def refresh_candidates(self):
        # Confirming an earlier log can change the proposed cut for every later file.
        for task in self.tasks:
            if task['status']!='待确认':
                continue
            try:
                raw=self.read(Path(task['path']))
                if content_digest(raw)==task.get('digest'):
                    self.prepare(task,raw)
            except (OSError,ValueError,KeyError) as exc:
                task.update(status='失败',error=str(exc))
        self.persist()

    def read(self,p):
        if p.is_symlink() or p.suffix.lower()!='.txt' or not any(p.parent==Path(f.path) for f in self.config.folders):
            raise ValueError('文件已移出监控范围。')
        with p.open('rb') as stream:
            raw=stream.read(LIMIT+1)
        if not raw or len(raw)>LIMIT:
            raise ValueError('空文件或超过单文件 8 MiB 限制。')
        return raw

    def prepare(self,t,raw):
        t['normalized']={}
        t['inferred']={}
        result=preview_imports(self.store,[(t['name'],raw)],[])
        entry=result['files'][0]
        data=parse_log(raw)
        q=data['quality']
        t.update(token=result['token'],source=entry['proposed_source'],quality=q,encoding=data['encoding'],
                 candidates=entry['candidates'],kind=entry['kind'],status='待确认',error='')
        if entry['kind']=='duplicate':
            t.update(status='已跳过',sid=entry['duplicate_id'])
            return
        parent=next((c for c in entry['candidates'] if c['id']==t['source']),{})
        suggested=parent.get('module')
        titles={name.strip() for m in data['messages'][:30] for name in re.findall(r'模组[：: ]*《([^》]{1,100})》',m['text'])}
        if not t['module']:
            t['module']=suggested if portrait_module(suggested) else next(iter(titles)) if len(titles)==1 else ''
        t['hosts']=sorted({m['speaker'] for m in data['messages'] if m['role']=='keeper'})
        cast={}
        for m in data['messages']:
            if m['role']!='dice' and m.get('character'):
                cast.setdefault(m['speaker'],set()).add(m['character'])
        t['roles']=sorted({n for v in cast.values() for n in v})
        with self.store.connect() as db:
            names={row[0] for row in db.execute("SELECT json_extract(profile,'$.name') FROM investigators")}
        t['matches']={}
        rolls={check['character'] for m in data['messages'] for check in m.get('checks',[])}
        for m in data['messages']:
            n=m.get('character')
            if n and any(('扮演'+job+n) in m['text'] for job in OCCUPATIONS):
                t['inferred'][n]=m['speaker']
        for name in t['roles']:
            if name in names:
                continue
            line=next(m for m in data['messages'] if m.get('character')==name)
            speaker=line['speaker']
            candidates={name[len(prefix):] for prefix in OCCUPATIONS if name.startswith(prefix) and len(name)>len(prefix)}
            if not candidates:
                continue
            signed={n for n in candidates if any(m['speaker']==speaker and m['text'].startswith(n+'说')
                                                for m in data['messages'])}
            evidence=candidates & (rolls | signed)
            options=sorted((names & candidates) | evidence)
            if len(options)==1 and evidence and name not in rolls and len(cast)==1:
                short=options[0]
                prior=any(old.get('sid') and old.get('module')==t['module'] and
                          old.get('inferred',{}).get(short)==speaker for old in self.tasks)
                if short not in names or prior:
                    t['inferred'][short]=speaker
                    t['normalized'][name]=short
                    continue
            if options:
                t['matches'][name]=dict(options=options,line=line['line'],text=line['text'][:150])
        conflict=any(len({t['normalized'].get(n,n) for n in v})>1 for v in cast.values())
        t['ambiguous']=bool(t['matches']) or len(t['hosts'])>1 or conflict or bool(titles-{t['module']})
        t['safe']=bool(not t['ambiguous'] and q['messages'] and not q['unmatched'] and not data['warnings']
                       and entry['kind'] in ('new','continue') and (not parent or suggested==t['module']))

    def commit(self,t,raw,source,identities=None):
        choices=identities or {}
        for name,match in t['matches'].items():
            if choices.get(name) not in [name,*match['options']]:
                raise ValueError('请先核对职业和调查员姓名。')
        confirmed={**t.get('normalized',{}),**{name:choices[name] for name in t['matches'] if name!=choices[name]}}
        result=confirm_imports(self.store,[(t['name'],raw)],ImportPlan(token=t['token'],choices=[source]),module=t['module'],identities=confirmed)[0]
        t['roles']=sorted({confirmed.get(name,name) for name in t['roles']})
        t.pop('matches',None)
        t['ambiguous']=False
        t['sid']=result['id']
        if result['duplicate']:
            t.update(status='已跳过')
            return
        self.finish(t)

    def finish(self,t,*,notify=True):
        sid=t['sid']
        from .timecapsule import edition,Draft
        t['stats']=summary(self.store,sid)
        with self.store.connect() as db:
            base=edition(self.store,sid,'keeper')
            doc=json.loads(self.store._row(db,'sessions',sid)['document'])
            if not base['versions']:
                doc.setdefault('_reports',{}).setdefault('keeper',[]).append(dict(
                    scope=base['scope'],date=t['created'],draft=Draft(view='keeper').model_dump()))
                db.execute('UPDATE sessions SET document=? WHERE id=?',(encode(doc),sid))
        if sid in self.service.calls:
            t.update(self.service.analysis_usage(sid))
            t.pop('usage_unknown',None)
        elif not t.get('usage_unknown'):
            t.setdefault('calls',0)
            t.setdefault('usage',{})
        self.store.recovery_point('auto')
        t.update(status='完成',error='')
        if notify:
            self.service.intake_notice='本团已归档，可查看变化报告。'

    def queue_analysis(self,sid,*,reset=False,config=None,retry_only=False,start_only=False):
        """Bind every analysis entry point to the original intake, never a duplicate scan."""
        with self.lock:
            if start_only and (sid in self.service.analyzing or
                               self.store.get_session(sid,full=False)['status']!='imported'):
                raise Busy('这份日志已经提交过分析，请刷新查看进度。')
            if retry_only and reset:
                raise ValueError('从断点继续时不能清除已有分析结果。')
            if retry_only and (sid in self.service.analyzing or
                               self.store.get_session(sid,full=False)['status']!='failed'):
                raise Busy('该团次已完成或正在处理，请刷新任务列表。没有重复提交。')
            if sid in self.service.analyzing:
                return self.store.get_session(sid)
            task=next((t for t in reversed(self.tasks) if t.get('sid')==sid and
                       t['status'] not in ('已跳过','已被新版替代','忽略','已回退')),None)
            result=self.service.queue_analysis(sid,reset=reset,config=config,
                                                finished=self.analysis_finished if task else None)
            if task:
                task.pop('usage_unknown',None)
                task.update(status='分析中',error='',progress=result['progress'],calls=0,usage={},usage_reports=0)
                self.persist()
            return result

    def settle_analysis(self,task):
        sid=task['sid']
        if sid in self.service.analyzing:
            return
        session=self.store.get_session(sid,full=False)
        if session['status'] not in ('complete','failed'):
            return
        task.update(progress=session['progress'],**self.service.analysis_usage(sid))
        if session['status']=='failed':
            task.update(status='失败',error=session['error'])
        else:
            try:
                self.finish(task)
            except (OSError,sqlite3.Error,ValueError,KeyError) as exc:
                task.update(status='失败',error='卷宗已完成，写入变化报告或恢复点失败。'+str(exc))
        self.persist()

    def analysis_finished(self,sid):
        with self.lock:
            try:
                for task in self.tasks:
                    if task.get('sid')==sid and task['status']=='分析中':
                        self.settle_analysis(task)
            except (OSError,sqlite3.Error,ValueError,KeyError) as exc:
                self.error='分析结果已返回，变化报告待更新。'+str(exc)

    def action(self,tid,decision):
        with self.lock:
            self.reconcile()
            t=next((x for x in self.tasks if x['id']==tid),None)
            if not t:
                raise KeyError(tid)
            a=decision.action
            if t['status']=='已跳过' and t.get('sid'):
                raise Busy('重复日志已跳过，请从原团次继续。')
            if a=='恢复' and t['status']=='忽略' and t.get('added_ignore',True):
                self.config.ignore=[pattern for pattern in self.config.ignore if pattern!=t['name']]
                t.pop('added_ignore',None)
            if t['status']=='分析中' and a in ('暂停','取消'):
                self.service.interruptions[t['sid']]=a
                t['status']=a
                self.persist()
                return self.state()
            if t['status']=='分析中':
                raise ValueError('分析已经提交，请等待本次请求完成。')
            if a=='分析':
                if not decision.consent or not t.get('sid'):
                    raise ValueError('需要先确认向当前模型发送该团日志。')
                if t['status']=='失败' and self.store.get_session(t['sid'],full=False)['status']=='complete':
                    raise Busy('卷宗已完成，请先更新变化报告。没有重复提交。')
                self.queue_analysis(t['sid'],retry_only=decision.retry_only)
                return self.state()
            elif a in ('暂停','取消','忽略'):
                if a=='忽略':
                    t['added_ignore']=t['name'] not in self.config.ignore
                    if t['added_ignore']:
                        self.config.ignore.append(t['name'])
                t['status']=a
            elif t.get('sid'):
                sid=t['sid']
                session=self.store.get_session(sid,full=False)
                if sid in self.service.analyzing or session['status'] in ('queued','running'):
                    raise Busy('正在分析，请完成后再更新变化报告。')
                if session['status']=='failed':
                    t.update(stats=summary(self.store,sid),status='失败',error=session['error'],progress=session['progress'])
                else:
                    if t['status']=='失败' and session['status']=='complete' and sid not in self.service.calls:
                        # A legacy task may still contain figures from the previous failed
                        # attempt. They do not describe the later successful session.
                        for field in ('calls','usage','usage_reports'):
                            t.pop(field,None)
                        t['usage_unknown']=True
                    t['progress']=session['progress']
                    self.finish(t,notify=False)
            else:
                raw=self.read(Path(t['path']))
                self.prepare(t,raw)
                if a=='确认' and t['status']=='待确认':
                    if decision.token!=t['token']:
                        self.persist()
                        raise ValueError('文件或续导来源已变化，请刷新核对。')
                    t['module']=decision.module.strip()
                    self.commit(t,raw,decision.source,decision.identities)
                    self.refresh_candidates()
                elif t['status']=='待确认':
                    t['digest']=content_digest(raw)
            self.persist()
            return self.state()

    def loop(self):
        while not self.stop.wait(2):
            try:
                today=datetime.now().date()
                if today!=self.last_day:
                    self.store.recovery_point('daily')
                    self.last_day=today
                self.scan()
                with self.lock:
                    for task in self.tasks:
                        if task['status']=='分析中':
                            self.settle_analysis(task)
            except Exception as exc:
                self.error='归档暂停，稍后重试。'+str(exc)


def register_intake(app,store,service):
    intake=Intake(store,service)
    app.state.intake=intake
    app.get('/api/intake')(intake.state)

    @app.post('/api/jobs/{sid}')
    def control(sid:str,decision:Decision):
        if decision.action in ('暂停','取消'):
            service.interruptions[sid]=decision.action
        elif decision.action=='分析' and decision.consent:
            intake.queue_analysis(sid,retry_only=True)
        else:
            raise ValueError('需要确认按当前模型继续分析。')
        return {'ok':True}

    @app.put('/api/intake')
    def configure(config:Watch):
        return intake.configure(config)

    @app.post('/api/intake/{tid}')
    def process(tid:str,decision:Decision):
        return intake.action(tid,decision)
