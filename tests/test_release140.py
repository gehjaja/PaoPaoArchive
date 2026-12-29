import tempfile
from pathlib import Path
from archive.store import Store
from archive.life import build,minutes,save
from archive.life_data import read
from archive.life_export import Selection,bundle
from archive import screening
from archive.app import create_app
from fastapi.testclient import TestClient
from archive.life_data import Entry
import unittest

class ReleaseRegression(unittest.TestCase):
 def test_clock(self):
  assert minutes([{'time':'23:55:00'},{'time':'00:15:00'}])==20
  assert minutes([{'time':'13:55:00'},{'time':'13:15:00'}]) is None
 def test_cutoff(self):
  with tempfile.TemporaryDirectory() as d:
   st=Store(Path(d));st.demo()
   pid=st.library()['investigators'][0]['id']
   a,b=[r['sid'] for r in build(st,pid)['rounds']]
   with st.connect() as db:
    rev,data=read(db,pid);data.periods={a:'1930-01-01',b:'1920-01-01'};save(db,pid,rev,data)
   title,lines,images,play=bundle(st,pid,Selection(view='keeper',through=a,parts=['传记','语录','回放']))
   assert '空白的名字' not in str(lines) and '空白的名字' not in play
 def test_alias(self):
  with tempfile.TemporaryDirectory() as d:
   st=Store(Path(d))
   for i,n in enumerate(['小秋','沈知秋']):
    sid=st.import_log(str(i)+'.txt',f'玩家甲（饰演{n}）：我扮演{n}。\n玩家甲（饰演{n}）：“第{i}团口令。”'.encode())['id']
    st.edit_session(sid,dict(module='夜潮',date=f'2026-01-0{i+1}'))
   people={p['name']:p['id'] for p in st.library()['investigators']}

   pid=people['沈知秋'];st.merge_investigators(people['小秋'],pid)

   title,lines,images,play=bundle(st,pid,Selection(view='personal',hide=False,parts=['传记','语录','回放']))
   assert all(f'第{i}团口令' in str(lines) and f'第{i}团口令' in play for i in range(2))
 def test_review_and_host(self):
  with tempfile.TemporaryDirectory() as d:
   app=create_app(Path(d));st=app.state.store
   with TestClient(app,base_url='http://localhost') as c:
    sid=st.import_log('一.txt','小甲（饰演甲）：我扮演甲\n小乙（饰演乙）：我扮演乙\n守密人：阁楼还有一间暗室。'.encode())['id']
    st.edit_session(sid,dict(module='雾港'))
    base='/api/p3/dossiers'
    pid=c.get(base,params=dict(module='雾港',through=sid)).raise_for_status().json()['investigators'][0]['id']
    item=c.get(base+'/review',params=dict(module='雾港',through=sid,scope='unscoped')).raise_for_status().json()['items'][0]
    c.put(base+'/review',params=dict(module='雾港'),json=dict(session=sid,item=item['id'],kind='clue',excerpt=item['source']['text'],investigators=[pid])).raise_for_status()
    for mod in ['雾港','新雾港']:
     st.edit_session(sid,dict(module=mod))
     with self.subTest(mod=mod): self.assertEqual(c.get(base+'/review',params=dict(module=mod,through=sid,scope='reviewed')).raise_for_status().json()['total'],1)
    second=st.import_log('二.txt','小甲（饰演甲）：我扮演甲\n小乙（饰演乙）：我扮演乙\n守密人：走进旧宅。'.encode())['id']
    with st.connect() as db:
     rev,data=read(db,pid);data.chapters[sid]=Entry(sid=sid,text='第一章',refs=[1]);data.auto=True;save(db,pid,rev,data)
    app.state.service.update_settings({'text_model':'test-new'})
    with self.subTest(consent=True), st.connect() as db: self.assertFalse(read(db,pid)[1].auto)
    st.set_host(sid,pid)
    with self.subTest(host=True):
     with st.connect() as db:
      rev,data=read(db,pid);data.belief='修改';save(db,pid,rev,data)

    st.set_host(sid,pid,True)
    with st.connect() as db:self.assertEqual(read(db,pid)[1].chapters[sid].text,'第一章')
