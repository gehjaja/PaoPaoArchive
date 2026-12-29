from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase
from fastapi.testclient import TestClient
from archive.app import create_app
from archive.automation import Watch,Folder
from archive.demo import SAMPLE


class TimeTests(TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.app=create_app(self.root/'archive')
        self.store=self.app.state.store
        self.c=TestClient(self.app,base_url='http://localhost')
        self.addCleanup(self.c.close)
        self.addCleanup(self.app.state.service.close)

    def test_rc2_draft_permissions(self):
        raw='小甲（饰演甲）：我扮演甲\n小乙（饰演乙）：我扮演乙\n守密人：【在场：甲、乙】\n守密人：你们听到钟响。'
        sid=self.store.import_log('钟楼.txt',raw.encode())['id']
        self.store.edit_session(sid,{'module':'学园'})
        url='/api/paper/'+sid
        scope=self.c.get(url).raise_for_status().json()['scope']
        draft=dict(scope=scope,edits={'剧情摘要':'第一幕钟响'})
        token=self.c.post(url+'/preview',json=draft).raise_for_status().json()['token']
        review='/api/p3/dossiers/review'
        items=self.c.get(review,params=dict(module='学园',session=sid,scope='all')).json()['items']
        item=next(i for i in items if '钟响' in i['source']['text'])
        self.c.put(review,params={'module':'学园'},json=dict(session=sid,item=item['id'],investigators=[])).raise_for_status()
        for lock in ([],['剧情摘要']):
            for action in ('preview','save','html','pdf','png'):
                res=self.c.post(url+'/'+action,json=dict(draft,locked=lock,token=token))
                self.assertEqual(res.status_code,400,res.text[:100])
        self.assertEqual(self.c.post(url+'/preview',json={'edits':draft['edits']}).status_code,400)
        for name in ('','未知','未命名模组','学园'):
            self.store.edit_session(sid,{'module':name})
            self.assertNotIn('钟响',self.c.get(url).raise_for_status().text)
            self.assertIn('钟响',self.c.get(url,params={'view':'keeper'}).raise_for_status().text)

    def test_rc2_confirm_identity_restore_ignore_and_rollback(self):
        from archive.automation import Decision,Intake
        q=self.app.state.intake
        q.configure(Watch(enabled=True,folders=[Folder(path=str(self.root),auto=True,module='潮声钟楼')],ignore=['skip*']))
        def scan():
            for _ in range(3):q.scan()
        (self.root/'开场.txt').write_bytes('阿雾（饰演沈知秋）：我扮演沈知秋。'.encode())
        scan()
        backup=self.store.backup()
        path=self.root/'后续.txt'
        path.write_bytes(SAMPLE[0]['raw'].encode())
        scan()
        t=q.tasks[-1]
        self.assertEqual(t['status'],'待确认')
        for a in ('忽略','恢复'):
            q.action(t['id'],Decision(action=a))
        self.assertEqual(q.config.ignore,['skip*'])
        with self.assertRaises(ValueError):
            q.action(t['id'],Decision(action='确认',token=t['token']))
        q.action(t['id'],Decision(action='确认',token=t['token'],module='潮声钟楼',identities={'报社记者沈知秋':'沈知秋'}))
        self.assertEqual(t['status'],'完成')
        self.assertEqual([i['name'] for i in self.store.library()['investigators']],['沈知秋'])
        self.assertEqual(path.read_bytes(),SAMPLE[0]['raw'].encode())
        self.store.restore(backup)
        q=Intake(self.store,self.app.state.service)
        scan()
        self.assertEqual(len(q.tasks),2)
        self.assertEqual(q.tasks[-1]['status'],'已回退')
        self.assertNotIn('sid',q.tasks[-1])

    def test_scene_limits_dossier_exports(self):
        import io,zipfile
        raw=('小甲（饰演甲）：我扮演甲\n小乙（饰演乙）：我扮演乙\n'
             '守密人：【在场：甲、乙】\n守密人：你们听到钟响。\n守密人：你们看到天台有脚印。')
        sid=self.store.import_log('学园.txt',raw.encode())['id']
        self.store.edit_session(sid,{'module':'学园'})
        ids={p['name']:p['id'] for p in self.store.library()['investigators']}
        base='/api/p3/dossiers'
        sc='/api/screening'
        p=dict(module='学园',through=sid)
        def get(url,**params):
            return self.c.get(url,params=params).raise_for_status()
        rows=get(sc+'/play',module='学园',view='keeper').json()['rows']
        token=next(r['id'] for r in rows if '天台' in r['text'])
        def restrict(audience):
            lib=get(sc,module='学园').json()
            lib['edits']['cuts'][token]=dict(boundary='split',audience=audience)
            self.c.put(sc,params={'module':'学园'},json=dict(revision=lib['revision'],edits=lib['edits'])).raise_for_status()
        def verify(allowed):
            batch=get(base+'/export-all',**p,review=True).json()
            pages={v['name']:v['html'] for v in batch['pages']}
            with zipfile.ZipFile(io.BytesIO(get(base+'/export-all',**p,token=batch['token']).content)) as z:
                self.assertEqual(set(z.namelist()),set(pages))
                for name,who in ids.items():
                    filename=next(n for n in pages if '-'+name+'-' in n)
                    html=get(base+'/export',**p,investigator=who).text
                    self.assertEqual(html,pages[filename])
                    self.assertEqual(html,z.read(filename).decode())
                    for route,body in [('html',html),('preview',get(base+'/preview',**p,investigator=who).text),
                                       ('play',get(sc+'/play',**p,view=who).text),
                                       ('paper',get('/api/paper/'+sid,view=who).text)]:
                        self.assertIn('钟响',body)
                        self.assertEqual('天台' in body,name in allowed,(route,name,allowed))
            return batch['token']
        old=verify('甲乙')
        restrict([ids['甲']])
        verify('甲')
        self.assertEqual(self.c.get(base+'/export-all',params=dict(p,token=old)).status_code,400)
        restrict([])
        verify('')
        self.assertEqual(get(base,**p).json()['coverage']['visible'],1)
        restrict(None)
        verify('甲乙')
        items=get(base+'/review',module='学园',session=sid,scope='all').json()['items']
        item=next(i for i in items if '天台' in i['source']['text'])
        self.c.put(base+'/review',params={'module':'学园'},json=dict(session=sid,item=item['id'],
                   excerpt='你们看到天台有脚印。',investigators=[ids['甲']])).raise_for_status()
        restrict([ids['甲']])
        verify('甲')
        restrict([ids['乙']])
        verify('')
        restrict(None)
        verify('甲')

    def test_scene_later_fragment_keeps_its_position(self):
        raw=('小甲(QQ:10001) 2026-11-14 19:30:00\n我扮演甲。\n'
             '小乙(QQ:10002) 2026-11-14 19:31:00\n我扮演乙。\n'
             'KP(QQ:10003) 2026-11-14 19:32:00\n你们听见钟声。\n你们看到脚印。')
        sid=self.store.import_log('续行.txt',raw.encode())['id']
        self.store.edit_session(sid,{'module':'学园'})
        ids={p['name']:p['id'] for p in self.store.library()['investigators']}
        sc='/api/screening'
        base='/api/p3/dossiers'
        module=dict(module='学园')
        items=self.c.get(base+'/review',params=dict(module,session=sid,scope='all')).json()['items']
        first,second=[i for i in items if '钟声' in i['source']['text'] or '脚印' in i['source']['text']]
        self.assertEqual(first['source']['ref'],second['source']['ref'])
        for item,people in ((first,[]),(second,list(ids.values()))):
            self.c.put(base+'/review',params=module,json=dict(session=sid,item=item['id'],
                excerpt=item['source']['text'],investigators=people)).raise_for_status()
        rows=self.c.get(sc+'/play',params=dict(module,view='keeper')).json()['rows']
        token=next(r['id'] for r in rows if '脚印' in r['text'])
        lib=self.c.get(sc,params=module).json()
        lib['edits']['cuts'][token]=dict(audience=[ids['甲']])
        self.c.put(sc,params=module,json=dict(revision=lib['revision'],edits=lib['edits'])).raise_for_status()
        for name,pid in ids.items():
            text=self.c.get(base+'/export',params=dict(module,through=sid,investigator=pid)).raise_for_status().text
            self.assertEqual('脚印' in text,name=='甲')
            self.assertNotIn('钟声',text)

    def test_rc4_reanalysis_restrictions_and_old_backup(self):
        raw=('小甲（饰演甲）：我扮演甲。\n小乙（饰演乙）：我扮演乙。\n守密人：【在场：甲、乙】\n'
             '守密人：你们听到钟响。\n守密人：你们看到红灯。\n守密人：你们看到天台。')
        sid=self.store.import_log('重析.txt',raw.encode())['id']
        st=self.store
        st.complete_analysis(sid,dict(module='雾港'))
        ids={p['name']:p['id'] for p in st.library()['investigators']}
        sc='/api/screening'
        base='/api/p3/dossiers'
        params=dict(module='雾港')
        items=self.c.get(base+'/review',params=dict(params,session=sid,scope='all')).json()['items']
        item=next(x for x in items if '红灯' in x['source']['text'])
        self.c.put(base+'/review',params=params,json=dict(session=sid,item=item['id'],investigators=[])).raise_for_status()
        movie=self.c.get(sc+'/play',params=dict(params,view='keeper')).json()
        token=next(r['id'] for r in movie['rows'] if '天台' in r['text'])
        lib=self.c.get(sc,params=params).json()
        lib['edits']['cuts'][token]=dict(boundary='split',audience=[ids['甲']])
        self.c.put(sc,params=params,json=dict(revision=lib['revision'],edits=lib['edits'])).raise_for_status()
        url='/api/paper/'+sid
        old=self.c.post(url+'/preview',json={}).json()['token']
        def verify():
            for view in ('public',*ids.values()):
                content=self.c.get(url,params=dict(view=view)).raise_for_status().text
                self.assertIn('钟响',content)
                self.assertNotIn('红灯',content)
                self.assertEqual('天台' in content,view==ids['甲'])
        for mod in ('雾港','潮汐','','未知','雾港'):
            st.complete_analysis(sid,dict(module=mod))
            verify()
            if mod=='潮汐':
                self.assertEqual(self.c.post(url+'/html',json=dict(token=old)).status_code,400)
        with st.connect() as db:
            db.execute("UPDATE sessions SET document=json_set(document,'$.module','旧版重析') WHERE id=?",(sid,))
        st.restore(st.backup())
        verify()

    def _rc5_legacy(self, conflict=False):
        from archive.screening import Edits,project
        frames={}
        for module,word in [('雾港','码头'),('潮汐','天台')]:
            raw='小甲（饰演甲）：我扮演甲。\n小乙（饰演乙）：我扮演乙。\n守密人：【在场：甲、乙】\n守密人：你们看到'+word+'。'
            sid=self.store.import_log(module+'.txt',raw.encode())['id']
            self.store.edit_session(sid,dict(module=module))
            with self.store.connect() as db:
                frames[module]=project(db,self.store,module)['rows'][-1]['id']
        ids={p['name']:p['id'] for p in self.store.library()['investigators']}
        a,b=frames['雾港'],frames['潮汐']
        with self.store.connect() as db:
            for module,token in frames.items():
                cuts=({a:dict(title='本地'),b:dict(audience=[ids['甲']],share=[ids['甲']])}
                      if module=='雾港' else {b:dict(title='保留',audience=[ids['乙']] if conflict else None)})
                edits=Edits(cuts=cuts,unlocked=[sid] if module=='雾港' else [],
                            clips=[dict(start=token,end=token,title=module)])
                db.execute('INSERT INTO screenings VALUES(?,1,?)',(module,edits.model_dump_json()))
                db.execute('INSERT INTO screening_progress VALUES(?,?,?)',(module,'keeper',token))
        return b,ids

    def test_rc5_upgrade_conflict_and_idempotence(self):
        from archive.screening import read_edits
        from archive.store import Store
        token,_=self._rc5_legacy(True)
        for _ in range(2):
            reopened=Store(self.store.directory)
            with reopened.connect() as db:
                revision,edits=read_edits(db,'潮汐')
                self.assertEqual(revision,2)
                self.assertEqual(edits.cuts[token].audience,[])
                self.assertEqual(edits.cuts[token].title,'保留')
                self.assertFalse(edits.cuts[token].share or edits.unlocked)
                self.assertIsNone(read_edits(db,'雾港')[1].cuts[token].audience)

    def test_rc5_reset_repairs_before_delete(self):
        from archive.screening import read_edits
        token,ids=self._rc5_legacy()
        self.c.delete('/api/screening',params=dict(module='雾港',revision=1)).raise_for_status()
        self.store.restore(self.store.backup())
        with self.store.connect() as db:
            self.assertEqual(read_edits(db,'雾港')[0],0)
            rev,edits=read_edits(db,'潮汐')
            self.assertEqual(edits.cuts[token].audience,[ids['甲']])
            self.assertFalse(edits.cuts[token].share or edits.unlocked)
            self.assertEqual([c.title for c in edits.clips],['潮汐'])
            self.assertEqual([tuple(r) for r in db.execute('SELECT module,frame FROM screening_progress')],[('潮汐',token)])
        self.assertEqual(self.c.put('/api/screening',params=dict(module='潮汐'),json=dict(revision=1,edits={})).status_code,409)
        for pid in ['public',*ids.values()]:
            text=self.c.get('/api/screening/play',params=dict(module='潮汐',view=pid)).raise_for_status().text
            self.assertEqual('天台' in text,pid==ids['甲'])

    def test_rc5_unowned_limit_blocks_sharing(self):
        from archive.screening import read_edits,Cut
        self._rc5_legacy()
        with self.store.connect() as db:
            edits=read_edits(db,'雾港')[1]
            edits.cuts['0'*24]=Cut(audience=[])
            db.execute('UPDATE screenings SET edits=? WHERE module=?',(edits.model_dump_json(),'雾港'))
        self.store.restore(self.store.backup())
        reply=self.c.get('/api/screening/play',params=dict(module='潮汐',view='public'))
        self.assertEqual(reply.status_code,400)
        self.assertIn('校对',reply.text)
        self.assertEqual(self.c.delete('/api/screening',params=dict(module='雾港',revision=2)).status_code,400)

    def test_rc4_automatic_identity(self):
        q=self.app.state.intake
        q.configure(Watch(enabled=True,folders=[Folder(path=str(self.root),auto=True,module='潮声钟楼')]))
        for i in (1,0):
            (self.root/f'{i}.txt').write_bytes(SAMPLE[i]['raw'].encode())
            for _ in range(3):q.scan()
        self.assertEqual([t['status'] for t in q.tasks],['完成','完成'])
        self.assertEqual([p['name'] for p in self.store.library()['investigators']],['沈知秋'])
        self.assertEqual([self.store.get_session(t['sid'])['investigator_count'] for t in q.tasks],[1,1])

    def test_rc4_warnings(self):
        from urllib.parse import unquote
        self.store.demo()
        sid=self.store.library()['sessions'][0]['id']
        for fmt in ('html','md'):
            r=self.c.get('/api/sessions/'+sid+'/export',params=dict(format=fmt)).raise_for_status()
            self.assertIn('守密人完整版',unquote(r.headers['content-disposition']))
            self.assertIn('请勿公开',r.text)
        for view in ('keeper','public'):
            r=self.c.get('/api/screening/play',params=dict(module='潮声钟楼',view=view,download=True)).raise_for_status()
            for value in (unquote(r.headers['content-disposition']),r.text):
                self.assertEqual('守密人完整版' in value,view=='keeper')

    def test_rc4_private_answer(self):
        for day,text in enumerate(('【待查：字条】井下是谁留下的字条？',
                                  '【私聊：甲】【结案：字条】是李教授留下的。'),1):
            raw='小甲（饰演甲）：我扮演甲。\n小乙（饰演乙）：我扮演乙。\n守密人：【在场：甲、乙】\n守密人：'+text
            sid=self.store.import_log(str(day)+'.txt',raw.encode())['id']
            self.store.edit_session(sid,dict(module='雾港',date=f'2026-01-0{day}'))
        ids={p['name']:p['id'] for p in self.store.library()['investigators']}
        for view in ['public',ids['乙'],ids['甲'],'keeper']:
            result=self.c.get('/api/time/'+sid,params=dict(view=view)).raise_for_status().json()
            values=[v['value'] for v in result['fields'].values()]
            knows=view in (ids['甲'],'keeper')
            self.assertEqual('待解' in values,not knows)
            self.assertEqual('已解决' in values,knows)
            self.assertEqual('李教授' in result['play'],knows)

    def test_auto(self):
        queue=self.app.state.intake
        queue.configure(Watch(enabled=True,folders=[Folder(path=str(self.root),auto=True,module='潮声钟楼')]))
        first=SAMPLE[0]['raw']
        (self.root/'a.txt').write_text(first+'\n'+SAMPLE[1]['raw'],encoding='utf8')
        (self.root/'b.txt').write_text(first,encoding='utf8')
        queue.scan()
        queue.scan()
        self.assertFalse(self.store.library()['sessions'])
        queue.scan()
        self.assertEqual([t['status'] for t in queue.tasks],['完成','完成'],queue.tasks)
        self.assertEqual(queue.tasks[1]['source'],queue.tasks[0]['sid'])
        (self.root/'c.txt').write_text(first,encoding='utf8')
        for i in range(3):
            queue.scan()
        self.assertEqual(len(self.store.library()['sessions']),2)
        self.assertEqual(queue.tasks[-1]['status'],'已跳过')

    def test_vault(self):
        self.store.demo()
        sid=self.store.library()['sessions'][0]['id']
        self.store.delete_session(sid)
        point=self.c.get('/api/vault').raise_for_status().json()['points'][0]['name']
        url='/api/vault/'+point
        self.assertEqual(self.c.post(url+'/preview').raise_for_status().json()['sessions']['added'],1)
        self.assertEqual(len(self.store.library()['sessions']),1)
        self.c.post(url+'/restore').raise_for_status()
        self.assertEqual(len(self.store.library()['sessions']),2)

    def test_current_archive_location_and_counts_do_not_include_configuration(self):
        self.store.demo()
        (self.store.directory/'settings.json').write_text('{"text_model":"private-test"}','utf8')
        info=self.c.get('/api/vault').raise_for_status()
        self.assertEqual(info.json()['current'],dict(directory=str(self.store.directory.resolve()),
                                                    sessions=2,investigators=1))
        self.assertNotIn('private-test',info.text)
        sid=self.store.library()['sessions'][0]['id']
        self.store.delete_session(sid)
        self.assertEqual(self.c.get('/api/vault').json()['current']['sessions'],1)

    def test_paper(self):
        self.store.demo()
        sid=sorted(self.store.library()['sessions'],key=lambda x:x['date'])[0]['id']
        for view in ('keeper','public',self.store.library()['investigators'][0]['id']):
            state=self.c.get('/api/time/'+sid,params={'view':view}).raise_for_status().json()
            self.assertNotIn('空白的名字',str(state))
            url='/api/paper/'+sid
            form={'view':view}
            preview=self.c.post(url+'/preview',json=form).raise_for_status().json()
            self.assertNotIn('空白的名字',preview['html'])
            if view=='keeper':
                self.assertIn('北栈',preview['html'])
                self.assertIn('23/60',preview['html'])
            form['token']=preview['token']
            self.c.post(url+'/save',json=form).raise_for_status()
            self.assertEqual(len(self.c.get(url,params={'view':view}).json()['versions']),1)
            self.assertEqual(self.c.post(url+'/html',json=form).raise_for_status().text,preview['html'])
            self.assertEqual(self.c.post(url+'/html',json={**form,'signature':'changed'}).status_code,400)
        for fmt,magic in [('png',b'\x89PNG'),('pdf',b'%PDF')]:
            content=self.c.post(url+'/'+fmt,json=form).raise_for_status().content
            self.assertTrue(content.startswith(magic))

    def test_scope_and_zip(self):
        import io,zipfile
        raw=('小甲（饰演甲）：我扮演甲\n小乙（饰演乙）：我扮演乙\n'
             '守密人：【在场：甲、乙】\n守密人：你们听到钟响。\n'
             '守密人：【私聊：甲】地窖里藏着绝密铜牌。\n守密人：【私聊：乙】看见红宝石。\n'
             '守密人：幕后秘密。')
        sid=self.store.import_log('测试.txt',raw.encode())['id']
        self.store.edit_session(sid,{'module':'雾港'})
        people={p['name']:p['id'] for p in self.store.library()['investigators']}
        for who,view in [('公共','public'),*people.items()]:
            for url in ('/api/time/','/api/paper/'):
                body=self.c.get(url+sid,params={'view':view}).raise_for_status().text
                self.assertIn('钟响',body)
                self.assertNotIn('幕后秘密',body)
                self.assertEqual('绝密铜牌' in body,who=='甲')
                self.assertEqual('红宝石' in body,who=='乙')
            url='/api/paper/'+sid
            draft=dict(view=view)
            prev=self.c.post(url+'/preview',json=draft).raise_for_status().json()
            output=self.c.post(url+'/html',json={**draft,'token':prev['token']}).raise_for_status()
            self.assertEqual(output.text,prev['html'])
        for url in ('/api/screening/batch','/api/p3/dossiers/export-all'):
            params={'module':'雾港','through':sid}
            preview=self.c.get(url,params={**params,'review':True}).raise_for_status().json()
            self.assertEqual(len(preview['pages']),2)
            self.assertEqual(self.c.get(url,params={**params,'token':'changed'}).status_code,400)
            data=self.c.get(url,params={**params,'token':preview['token']}).raise_for_status().content
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for page in preview['pages']:
                    self.assertEqual(archive.read(page['name']).decode(),page['html'])
                    self.assertNotIn('幕后秘密',page['html'])
                    self.assertNotEqual('绝密铜牌' in page['html'],'红宝石' in page['html'])

    def test_intake_restart_and_review(self):
        from archive.automation import Intake,Decision
        queue=self.app.state.intake
        self.assertFalse(queue.config.enabled)
        folder=Folder(path=str(self.root))
        log=self.root/'old.txt'
        log.write_text('KP：旧记录。',encoding='utf8')
        queue.configure(Watch(enabled=True,folders=[folder],ignore=['忽略*.txt']))
        (self.root/'忽略1.txt').write_text('KP：忽略。',encoding='utf8')
        for name,txt in [('a',SAMPLE[0]['raw']),('b',SAMPLE[0]['raw']+'\n'+SAMPLE[1]['raw'])]:
            (self.root/(name+'.txt')).write_text(txt,encoding='utf8')
        for i in range(3):queue.scan()
        self.assertEqual(len(queue.tasks),2)
        a,b=queue.tasks
        self.assertEqual(a['module'],'潮声钟楼')
        queue.action(a['id'],Decision(action='确认',token=a['token'],module=a['module']))
        self.assertEqual(b['source'],a['sid'])
        queue.action(b['id'],Decision(action='确认',token=b['token'],source=b['source'],module=b['module']))
        restarted=Intake(self.store,self.app.state.service)
        for i in range(3):restarted.scan()
        self.assertEqual(len(restarted.tasks),2)
        self.assertEqual(len(self.store.library()['sessions']),2)
        self.assertFalse(self.app.state.service.calls)
        copy=type(self.store)(self.root/'clone')
        copy.restore(self.store.backup())
        from archive.timecapsule import edition
        self.assertEqual(len(edition(copy,b['sid'],'keeper')['versions']),1)

    def test_model_change_and_merge_revoke(self):
        from archive.life_data import read
        from unittest.mock import patch
        from archive.life import generate
        self.store.demo()
        sid=self.store.library()['sessions'][0]['id']
        pid=self.store.library()['investigators'][0]['id']
        service=self.app.state.service
        service.update_settings(dict(text_url='https://example.org',text_model='a'))
        def grant():
            with self.store.connect() as db:rev=read(db,pid)[0]
            self.c.put('/api/investigators/'+pid+'/life',json={'revision':rev,'data':{'auto':True},'consent':True}).raise_for_status()
        grant()
        with patch('archive.life.make_request') as make:
            service.update_settings(dict(text_model='b'))
            generate(self.store,service,pid,sid,True)
            self.assertFalse(make.called)
            grant()
            self.store.import_log('别名.txt','甲（饰演小秋）：我扮演小秋。'.encode())
            old=next(p['id'] for p in self.store.library()['investigators'] if p['name']=='小秋')
            self.store.merge_investigators(old,pid)
            generate(self.store,service,pid,sid,True)
            self.assertFalse(make.called)

    def test_move_and_delete(self):
        from archive import screening
        self.store.demo()
        sid=sorted(self.store.library()['sessions'],key=lambda s:s['date'])[0]['id']
        with self.store.connect() as db:
            movie=screening.project(db,self.store,'潮声钟楼',only=sid)
            a,b=movie['rows'][0]['id'],movie['rows'][-1]['id']
            edits=screening.Edits(cuts={a:dict(title='手工分幕')},recaps={sid:'保留回顾'},
                clips=[dict(start=a,end=b,title='名场面')],unlocked=[sid])
            db.execute('INSERT INTO screenings VALUES(?,?,?)',('潮声钟楼',1,edits.model_dump_json()))
        self.store.edit_session(sid,dict(module='新钟楼'))
        with self.store.connect() as db:
            moved=screening.read_edits(db,'新钟楼')[1]
            self.assertEqual(moved.clips[0].title,'名场面')
            self.assertEqual(moved.cuts[a].title,'手工分幕')
            self.assertEqual(moved.recaps[sid],'保留回顾')
            self.assertNotIn(sid,moved.unlocked)
        self.store.delete_session(sid)
        with self.store.connect() as db:
            removed=screening.read_edits(db,'新钟楼')[1]
            self.assertFalse(removed.clips or removed.cuts or removed.recaps)

    def test_history_images_and_archive_storage(self):
        from archive import screening
        from archive.timecapsule import historical,edition
        from archive.group_portrait import _portrait_roster
        from archive.life_data import read,write,Entry
        from archive.store import Store
        from PIL import Image
        import io
        self.store.demo()
        sid,second=[x['id'] for x in sorted(self.store.library()['sessions'],key=lambda s:s['date'])]
        pid=self.store.library()['investigators'][0]['id']
        def data(col):
            out=io.BytesIO()
            Image.new('RGB',(700,850),col).save(out,'PNG')
            return out.getvalue()
        for k,color in [(sid,'red'),(second,'blue')]:
            self.store.set_image(pid,'portrait','image/png',data(color),session_id=k)
        photo=self.c.get('/api/investigators/'+pid+'/image?thumb=true').raise_for_status()
        self.assertLessEqual(Image.open(io.BytesIO(photo.content)).width,360)
        scene=screening.add_asset(self.store,'image/png',data('green'))
        screening.add_asset(self.store,'image/png',data('yellow'))
        with self.store.connect() as db:
            rev,life=read(db,pid)
            life.chapters[sid]=Entry(sid=sid,text='初遇钟塔',refs=[2])
            life.periods={sid:'1930-01-01',second:'1920-01-01'}
            write(db,pid,rev,life)
            token=screening.project(db,self.store,'潮声钟楼',through=sid)['rows'][0]['id']
            edits=screening.Edits(cuts={token:dict(background=scene)})
            db.execute('INSERT INTO screenings VALUES(?,?,?)',('潮声钟楼',1,edits.model_dump_json()))
        a=historical(self.store,sid,'keeper')
        b=historical(self.store,second,'keeper')
        self.assertEqual(a['history'][0]['story'],'1930-01-01')
        self.assertNotIn('地窖',str(a))
        self.assertIn('地窖',str(b))
        self.assertIn('初遇钟塔',str(a['fields']))
        self.assertIn('报社记者',str(a['fields']))
        self.assertIn('黑发',str(a['fields']))
        self.assertIn('铜牌',str(a['fields']))
        self.assertEqual(b['fields']['疑问 · 讣告']['value'],'待解')
        self.assertNotIn('疑问 · 讣告',a['fields'])
        self.assertNotEqual(a['photos']['沈知秋'],b['photos']['沈知秋'])
        self.assertEqual(_portrait_roster(self.store,'潮声钟楼')[0]['appearance'],self.store.portrait_appearance(pid,second))
        paper=edition(self.store,sid,'keeper')
        self.assertEqual(paper['images'][0],screening.data_uri('image/png',data('green')))
        self.assertIn(a['photos']['沈知秋'],paper['images'])
        self.assertNotIn(b['photos']['沈知秋'],paper['images'])
        self.assertFalse(edition(self.store,sid,'public')['images'])
        for section in ('标题','剧情摘要','出场调查员','关键事件','新线索','精彩检定','经典语录','名场面','散团时刻'):
            self.assertTrue(paper['lines'][section],section)
        stats=self.c.get('/api/vault').json()['sizes']
        for key in ('数据库','日志','画像','插画和相册','可清理素材'):
            self.assertGreater(stats[key],0)
        self.assertEqual(self.c.post('/api/vault/clean').json()['count'],1)
        self.assertEqual(self.c.get('/api/vault').json()['sizes']['可清理素材'],0)
        new=Store(self.store.directory)
        new=Store(self.store.directory)
        names=[p.name for p in (new.directory/'recovery').glob('*.zip')]
        for tag in ('daily','before140','clean'):
            self.assertTrue(any(tag in name for name in names))
        copy=Store(self.root/'roundtrip')
        copy.restore(new.backup())
        self.assertEqual(a,historical(copy,sid,'keeper'))

    def test_folder_changes_and_ambiguity(self):
        queue=self.app.state.intake
        dirs=[self.root/n for n in ['a','b']]
        for folder in dirs:folder.mkdir()
        cfg=Watch(enabled=False,folders=[Folder(path=str(p),module='潮声钟楼',auto=True) for p in dirs])
        queue.configure(cfg)
        first=dirs[0]/'log.txt'
        first.write_text(SAMPLE[0]['raw'],encoding='utf8')
        (dirs[1]/'test.txt').write_text('小雨（饰演甲）：我去。\n小雨（饰演乙）：再见。',encoding='utf8')
        def scan():
            for i in range(3):queue.scan()
        scan()
        self.assertFalse(queue.tasks)
        cfg.enabled=True
        queue.configure(cfg)
        scan()
        self.assertEqual(len(queue.tasks),2)
        self.assertTrue(any(t.get('ambiguous') and t['status']=='待确认' for t in queue.tasks))
        first.write_text(SAMPLE[0]['raw']+'\n'+SAMPLE[1]['raw'],encoding='utf8')
        scan()
        self.assertEqual(len(self.store.library()['sessions']),2)
        self.assertTrue(queue.tasks[-1]['source'])
        self.assertGreater(queue.tasks[-1]['quality']['messages'],0)
        self.assertIn('KP',queue.tasks[-1]['hosts'])
        self.assertTrue(queue.tasks[-1]['stats']['原始发言'])
        self.assertTrue(self.app.state.service.intake_notice)

    def test_clock_state_and_growth(self):
        from archive.timecapsule import historical,edition
        raw=('20:00:00 <小雨>: 我扮演星砂。\n'
             '20:00:01 <骰娘>: <<星砂>>的理智检定:\nd100=74/65 <失败>\n理智变化: 65 ➯ 64 (扣除1=1点)\n'
             '20:00:02 <骰娘>: <<星砂>>的“生命值”变化: 12 ➯ 8\n'
             '20:00:03 <骰娘>: <星砂>侦查成长 45→52\n'
             '20:00:04 <守密人>: 星砂受伤，线索用途未知。')
        sid=self.store.import_log('变化.txt',raw.encode())['id']
        state=historical(self.store,sid,'keeper')['fields']
        self.assertEqual(state['星砂 · SAN']['value'],'64')
        self.assertEqual(state['星砂 · HP']['value'],'8')
        self.assertEqual(state['星砂 · 侦查']['value'],'52')
        lines=edition(self.store,sid,'keeper')['lines']
        self.assertTrue(lines['状态变化'])
        self.assertTrue(lines['未解疑问'])
