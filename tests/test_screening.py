import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from archive.app import create_app
from archive.store import Store


def png(color):
    buffer = io.BytesIO()
    Image.new('RGB', (20, 20), color).save(buffer, format='PNG')
    return buffer.getvalue()


class ScreeningTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app = create_app(self.directory)
        self.store = self.app.state.store
        self.client = self.enterContext(TestClient(self.app, base_url='http://127.0.0.1'))
        self.module = '潮声钟楼'
        self.base = '/api/screening'

    def get(self, path='/play', **params):
        response = self.client.get(self.base+path, params=dict(module=self.module, **params))
        response.raise_for_status()
        return response

    def save(self, data):
        result = self.client.put(self.base, params={'module': self.module}, json=data)
        result.raise_for_status()
        return result.json()

    def test_one_cast_member_across_aliases_and_rolls(self):
        log=('小雨（饰演阿秋）：我听见了。\n小雨（饰演沈知秋）：我去看看。\n'
             '骰娘：<小雨>的侦查检定：D100=23/60 困难成功')
        sid=self.store.import_log('别名.txt',log.encode())['id']
        self.store.edit_session(sid,dict(module=self.module))
        ids={p['name']:p['id'] for p in self.store.get_session(sid)['investigators']}
        pid=ids['沈知秋']
        self.store.merge_investigators(ids['阿秋'],pid)
        self.store.set_image(pid,'portrait','image/png',png('red'),session_id=sid)
        rows=self.get().json()['rows']
        self.assertTrue(any(r['check'] and r['check']['character']=='小雨' for r in rows))
        self.assertEqual({r['speaker'] for r in rows},{'沈知秋'})
        self.assertEqual(len({r['castKey'] for r in rows}),1)
        self.assertEqual(len({r['portrait'] for r in rows}),1)
        self.assertEqual(self.get('').json()['people'][0]['name'],'沈知秋')

    def test_demo_timeline_progress_images_edits_and_restore(self):
        self.store.demo()
        info = self.get('').json()
        person, = info['people']
        self.assertEqual(person['name'], '沈知秋')
        a, b = [s['id'] for s in info['sessions']]
        for sid, color in [(a, 'red'), (b, 'blue')]:
            self.store.set_image(person['id'], 'portrait', 'image/png', png(color), session_id=sid)
        movie = self.get().json()
        rows = movie['rows']
        self.assertEqual(len(rows), 11)
        self.assertEqual(rows[2]['check'], dict(character='沈知秋', skill='侦查', target=60, roll=23, result='困难成功', dice='D100'))
        self.assertEqual(rows[3]['clue'], rows[7]['clue'])
        self.assertIn('北栈 7', rows[3]['text'])
        self.assertEqual(rows[7]['place'], '地窖')
        self.assertEqual(rows[4]['text'], '沈知秋说：“这座钟记的不是时间，是潮水。”')
        self.assertNotEqual(rows[1]['portrait'], rows[7]['portrait'])
        self.assertEqual(len(movie['assets']), 2)
        self.assertEqual(len(self.get(through=a).json()['rows']), 6)
        self.assertEqual(len(self.get(mode='recap').json()['rows']), 5)
        self.assertEqual(len(self.get(mode='clip', start=rows[1]['id'], end=rows[3]['id']).json()['rows']), 3)
        frame = rows[3]['id']
        self.client.put(self.base+'/progress', params=dict(module=self.module, scope='demo', frame=frame)).raise_for_status()
        info['edits']['cuts'][frame] = dict(boundary='split', title='我的标题')
        self.save(info)
        expired = self.client.get(self.base+'/play',params=dict(module=self.module,download=True,preview=movie['preview']))
        self.assertEqual(expired.status_code,409)
        self.assertEqual(self.get(scope='demo').json()['resume'], frame)
        self.assertNotIn('"resume"', self.get(download=True).text)
        restored = Store(self.directory/'restored')
        restored.restore(self.store.backup())
        with TestClient(create_app(restored.directory), base_url='http://localhost') as client:
            after = client.get(self.base+'/play', params=dict(module=self.module, scope='demo')).json()
        self.assertEqual(after['resume'], frame)
        self.assertEqual(after['rows'][3]['title'], '我的标题')
        self.assertTrue(after['rows'][3]['split'])
        self.assertEqual(after['assets'], movie['assets'])

    def test_explicit_npc_cards_only_from_the_visible_excerpt(self):
        raw = ('小甲（饰演甲）：我扮演甲\n小乙（饰演乙）：我扮演乙\n'
               '守密人：【在场：甲、乙】\n守密人：NPC：老陈。地点：黑水港。\n'
               '守密人：【私聊：甲】你看见【NPC：小兰】带着银钥匙。\n'
               '守密人：【私聊：甲】【人物：待核】来自未知地址。\n'
               '守密人：【私聊：乙】NPC：老金。住在河畔。\n')
        sid = self.store.import_log('港口.txt', raw.encode())['id']
        self.store.edit_session(sid, {'module':self.module})
        actors = {p['name']:p['id'] for p in self.get('').json()['people']}
        # Stacked tags that require manual dossier review must remain restricted.
        for view, names in [('keeper',{'老陈','小兰','老金','待核'}),('public',{'老陈'}),
                            (actors['甲'],{'老陈','小兰'}),(actors['乙'],{'老陈','老金'})]:
            with self.subTest(view=view):
                rows = self.get(view=view).json()['rows']
                self.assertEqual({r['npc'] for r in rows if r['npc']},names)
                html = self.get(view=view,download=True).text
                for n in {'老陈','小兰','老金','待核'} - names:
                    self.assertNotIn(n, html)

    def test_filter_before_deriving_titles_clues_and_exports(self):
        self.module = '私聊'
        raw = ('小甲（饰演甲）：我扮演甲\n小乙（饰演乙）：我扮演乙\n'
               '守密人：【在场：甲、乙】\n守密人：你们听到钟响。\n'
               '守密人：【私聊：甲】地窖里藏着绝密铜牌。\n守密人：【私聊：乙】看见红宝石。\n'
               '守密人：幕后秘密</script><script>alert(1)</script>')
        sid = self.store.import_log('私聊.txt', raw.encode())['id']
        self.store.edit_session(sid, {'module':self.module})
        info = self.get('').json()
        actors = {p['name']:p['id'] for p in info['people']}
        self.assertEqual(set(actors), {'甲','乙'})
        public = self.get(view='public', download=True).text
        self.assertIn('你们听到钟响', public)
        self.assertNotIn('地窖里', public)
        self.assertNotIn('红宝石', public)
        self.assertNotIn('幕后秘密</script>', self.get(download=True).text)
        self.assertEqual(self.client.get(self.base+'/play', params=dict(module=self.module,view='unlocked')).status_code,400)
        with zipfile.ZipFile(io.BytesIO(self.get('/batch').content)) as archive:
            self.assertEqual(len(archive.namelist()), 2)
            for file in archive.namelist():
                name = Path(file).stem.split('-')[1]
                for html in [archive.read(file).decode(), self.get(view=actors[name],mode='recap',download=True).text]:
                    self.assertEqual('绝密铜牌' in html, name=='甲')
                    self.assertEqual('红宝石' in html, name=='乙')
                    self.assertNotIn('幕后秘密', html)
                    self.assertNotIn('image_key', html)
                    self.assertNotIn('text_url', html)

    def test_assets_reuse_consent_and_cleanup(self):
        self.store.demo()
        data = png('grey')
        upload = lambda: self.client.post(self.base+'/assets',files={'file':('bg.png',data)}).json()['digest']
        digest = upload()
        self.assertEqual(upload(),digest)
        info = self.get('').json()
        self.assertEqual(info['size'],len(data))
        frame = self.get().json()['rows'][0]['id']
        info['edits']['cuts'][frame] = dict(background=digest)
        self.save(info)
        self.assertEqual(self.client.delete(self.base+'/unused').json(),0)
        self.assertIn(digest, self.get(download=True).text)
        self.assertNotIn(digest, self.get(view='public',download=True).text)
        with patch.object(self.app.state.service,'configured',return_value=({},'secret')), \
                patch('archive.screening.generate_image',return_value=(data,'image/png',{'cost':.1})) as generate:
            url = self.base+'/illustrate'
            self.assertEqual(self.client.post(url,json={'prompt':'码头'}).status_code,422)
            generate.assert_not_called()
            self.assertEqual(self.client.post(url,json={'prompt':'码头','consent':True}).json()['usage'],{'cost':.1})
            generate.assert_called_once_with({},'secret','码头',None)

    def test_unnamed_import_then_analysis_and_incremental_round(self):
        raw = '守密人：晚上八点，抵达车站。\n阿蓝（饰演林）：#我检查车票\n阿蓝：.ra 侦查\n守密人：（场外：暂停）'
        sid = self.store.import_log('车站.txt',raw.encode())['id']
        self.module = '@session:'+sid
        first = self.get().json()['rows']
        self.assertTrue(first)
        self.assertFalse(any('.ra' in row['text'] for row in first))
        data = self.get('').json()
        data['edits']['cuts'][first[0]['id']] = dict(title='月台上的钟')
        self.save(data)
        self.module = '夜车'
        self.store.complete_analysis(sid,dict(module=self.module,date='2026-09-01'))
        self.store.complete_analysis(sid,dict(module=self.module,date='2026-09-01'))
        sid2 = self.store.import_log('第二夜.txt','守密人：次日，来到旅馆。'.encode())['id']
        self.store.edit_session(sid2,dict(module=self.module,date='2026-09-02'))
        after = self.get().json()['rows']
        self.assertEqual(after[0]['title'],'月台上的钟')
        self.assertEqual(after[-1]['sid'],sid2)
        self.assertEqual([r['id'] for r in first],[r['id'] for r in after if r['sid']==sid])

