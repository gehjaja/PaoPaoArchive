import io, json, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from archive.app import create_app
from archive.store import Store
from archive.demo import SAMPLE
from archive.life import generate, build, GROWTH
from test_screening import png

class LifeTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app = create_app(self.path)
        self.store = self.app.state.store
        self.service = self.app.state.service
        self.c = self.enterContext(TestClient(self.app,base_url='http://localhost'))
        self.store.demo()
        self.pid=self.store.library()['investigators'][0]['id']
        self.url='/api/investigators/'+self.pid+'/life'
        self.a,self.b=[r['sid'] for r in self.get()['rounds']]

    def get(self):
        return self.c.get(self.url).raise_for_status().json()

    def save(self,**patches):
        current=self.get()
        return self.c.put(self.url,json=dict(revision=current['revision'],data={**current['data'],**patches}))

    def test_timeline_and_versions(self):
        a,b=self.get()['rounds']
        self.assertEqual(a['checks'][0]['roll'],23)
        self.assertEqual((a['minutes'],b['minutes']),(20,18))
        self.assertFalse(a['skills'])
        self.assertIn('空白的名字',b['quotes'][-1]['text'])
        self.save(chapters={self.a:dict(text='手写',locked=True,refs=[2])}).raise_for_status()
        self.assertEqual(self.save(chapters={}).status_code,400)
        self.assertEqual(self.c.put(self.url,json={'revision':0,'data':{}}).status_code,400)
        self.store.complete_analysis(self.a,SAMPLE[0]['result'])
        self.assertEqual(self.get()['data']['chapters'][self.a]['text'],'手写')
        self.save(periods={self.a:'1930-01-01',self.b:'1920-01-01'}).raise_for_status()
        self.assertEqual(self.get()['rounds'][0]['sid'],self.b)
        self.assertNotIn('ending',self.get()['data'])
        self.save(ending=dict(kind='退役',sid=self.b)).raise_for_status()
        self.save(ending=None).raise_for_status()
        self.assertNotIn('ending',self.get()['data'])
        self.assertEqual(self.save(auto=True).status_code,400)

    def test_incremental_generation(self):
        self.service.update_settings(dict(text_url='https://example.org',text_model='test'))
        self.c.put(self.url,json={'revision':0,'data':{'auto':True},'consent':True}).raise_for_status()
        reply=dict(title='钟楼',body='正文',analysis='分析',refs=[2])
        with patch('archive.life.make_request') as make:
            make.return_value.return_value={'choices':[{'message':{'content':json.dumps(reply)}}]}
            generate(self.store,self.service,self.pid,self.a,True)
            generate(self.store,self.service,self.pid,self.a,True)
            generate(self.store,self.service,self.pid,self.b,True)
            self.assertEqual(make.return_value.call_count,2)
            reply['refs']=[9999]
            make.return_value.return_value={'choices':[{'message':{'content':json.dumps(reply)}}]}
            with self.assertRaises(ValueError):
                generate(self.store,self.service,self.pid,self.a)
        self.assertEqual(self.get()['data']['chapters'][self.a]['text'],'正文')
        self.save(chapters={self.a:dict(sid=self.a,text='更改')}).raise_for_status()
        self.assertEqual(self.get()['data']['history'][self.a][0]['text'],'正文')

    def test_share(self):
        text=('小甲（饰演甲）：我扮演甲\n小乙（饰演乙）：我扮演乙\n守密人：【在场：甲、乙】\n守密人：你们听到钟响。\n'
              '守密人：【私聊：甲】地窖里藏着绝密铜牌。\n守密人：【私聊：乙】看见红宝石。\n守密人：幕后秘密')
        sid=self.store.import_log('secret.txt',text.encode())['id']
        self.store.edit_session(sid,dict(module='钟'))
        pid=next(p['id'] for p in self.store.library()['investigators'] if p['name']=='甲')
        self.url='/api/investigators/'+pid+'/life'
        self.save(chapters={sid:dict(text='绝对私有')},prompt='提示词隐私').raise_for_status()
        self.c.post(self.url+'/photo',params=dict(revision=1,sid=sid),files={'file':('私密.png',png('red'))}).raise_for_status()
        for view in ('public','personal'):
            data=self.c.post(self.url+'/export/zip',json=dict(view=view,parts=['回放','传记','语录','统计','相册'])).raise_for_status().content
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                self.assertEqual(len(z.namelist()),3)
                for name in z.namelist():
                    doc=z.read(name).decode()
                    self.assertIn('你们听到钟响',doc)
                    self.assertEqual('绝密铜牌' in doc,view=='personal')
                    for forbidden in ('红宝石','幕后秘密','绝对私有','提示词隐私','私密.png','text_key','dsh_provider'):
                        self.assertNotIn(forbidden,doc)

    def test_album_and_restore(self):
        for sid,color in [(self.a,'red'),(self.b,'green')]:
            self.store.set_image(self.pid,'portrait','image/png',png(color),session_id=sid)
        a,b=self.get()['rounds']
        self.assertTrue(a['portrait'] and b['portrait'] and a['portrait']!=b['portrait'])
        for i in range(2):
            self.c.post(self.url+'/photo',params=dict(revision=i,sid=self.b),files={'file':('b.png',png('blue'))}).raise_for_status()
        self.save(events={'x':dict(sid=self.a,text='个人事件')},chapters={self.a:dict(text='手写')}).raise_for_status()
        copy=Store(self.path/'copy')
        copy.restore(self.store.backup())
        self.assertEqual(build(copy,self.pid)['data'],self.get()['data'])
        self.assertEqual(len(build(copy,self.pid)['photos']),3)
        self.store.delete_session(self.a)
        self.assertNotIn('events',self.get()['data'])
        self.assertNotIn('chapters',self.get()['data'])

    def test_export_formats(self):
        for fmt in ('html','md','movie','zip','png','pdf'):
            r=self.c.post(self.url+'/export/'+fmt,json=dict(view='keeper',through=self.a,parts=['传记','相册','回放']))
            r.raise_for_status()
            self.assertNotIn('空白的名字'.encode(),r.content)
            if fmt in ('html','movie','md'):
                self.assertIn('铜牌'.encode(),r.content)
            else:
                self.assertTrue(r.content.startswith({'zip':b'PK','pdf':b'%PDF','png':b'\x89PNG'}[fmt]))

    def test_preview_revision_and_ranges(self):
        opts=dict(view='keeper',parts=['传记'])
        r=self.c.post(self.url+'/export/html',json=opts).raise_for_status()
        opts['preview_hash']=r.headers['X-Preview-Hash']
        self.c.post(self.url+'/export/md',json=opts).raise_for_status()
        self.assertEqual(self.save(clips=[dict(sid=self.a,start='1',end='9999')]).status_code,400)
        self.assertEqual(self.save(chapters={self.a:dict(sid=self.b,text='错团')}).status_code,400)
        self.save(order=[self.b,self.a],chapters={self.a:dict(text='第一册'),self.b:dict(text='第二册')}).raise_for_status()
        self.assertEqual(self.c.post(self.url+'/export/md',json=opts).status_code,400)
        del opts['preview_hash']
        doc=self.c.post(self.url+'/export/md',json=opts).raise_for_status().text
        self.assertLess(doc.index('第二册'),doc.index('第一册'))

    def test_dsh_two_rounds_and_retry(self):
        config={'text_source':'dsh','dsh_provider':'demo-channel','dsh_model':'demo-model','text_model':'demo-model'}
        def respond(route,payload):
            self.assertEqual(route,'/infer')
            self.assertEqual(payload['model'],'demo-model')
            req=json.loads(payload['user'])
            self.assertEqual(req['name'],'沈知秋')
            ref,body=next(iter(req['sources'].items()))
            return {'text':json.dumps(dict(title='钟楼',summary='回顾',analysis='未知',body=body,refs=[int(ref)]))}
        with patch.object(self.service,'configured',return_value=(config,'')), patch('archive.life.dsh.call',side_effect=respond), patch('archive.life.make_request',side_effect=AssertionError):
            generate(self.store,self.service,self.pid,self.a)
            with patch('archive.life.dsh.call',side_effect=ValueError('断线')), self.assertRaises(ValueError):
                generate(self.store,self.service,self.pid,self.b)
            self.assertEqual(list(self.get()['data']['chapters']),[self.a])
            generate(self.store,self.service,self.pid,self.b)
            self.assertEqual(len(self.get()['data']['chapters']),2)

    def test_merge_and_duplicate(self):
        text='甲（饰演另一人）：我扮演另一人\n甲（饰演另一人）：我找到了钥匙。'.encode()
        sid=self.store.import_log('another.txt',text)['id']
        pid=next(p['id'] for p in self.store.library()['investigators'] if p['name']=='另一人')
        self.c.put('/api/investigators/'+pid+'/life',json={'revision':0,'data':{'chapters':{sid:{'text':'第三章'}}}}).raise_for_status()
        self.store.merge_investigators(pid,self.pid)
        self.assertEqual(self.get()['data']['chapters'][sid]['text'],'第三章')
        self.assertEqual(len(self.get()['rounds']),3)
        self.assertEqual(self.store.import_log('another.txt',text)['id'],sid)
        self.assertEqual(len(self.get()['rounds']),3)

    def test_skill_pattern(self):
        self.assertEqual(GROWTH.findall('侦查成长 45→52'),[('侦查','45','52')])
        self.assertFalse(GROWTH.findall('侦查 D100=23/60'))

