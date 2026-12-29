import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from fastapi.testclient import TestClient

from archive.app import create_app
from archive.store import DOSSIER_REVIEWS, Store, encode


class PlayerDossierTest(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        app = create_app(Path(directory))
        self.store = app.state.store
        self.api = self.enterContext(TestClient(app, base_url='http://127.0.0.1'))
        self.module = '雾港'
        self.base = '/api/p3/dossiers'

    def add_round(self, number, body):
        roster = '小甲（饰演甲）：我扮演甲\n小乙（饰演乙）：我扮演乙\n'
        response = self.api.post('/api/import', files=[('files', (f'第{number}团.txt', (roster + body).encode()))])
        response.raise_for_status()
        session = response.json()['sessions'][0]['id']
        self.api.patch(f'/api/sessions/{session}', json={'module': self.module, 'date': f'2026-11-{number:02}'}).raise_for_status()
        return session

    def get(self, suffix='', **params):
        response = self.api.get(self.base + suffix, params={'module': self.module, **params})
        response.raise_for_status()
        return response

    def test_named_perception_and_group_narration_share_no_private_excerpt(self):
        for number, narration in enumerate((
            '守密人：甲，你认出了笔迹。\n守密人：你们听到钟响。',
            '守密人：你们听到钟响。甲，你认出了笔迹。',
            '守密人：甲，你认出了笔迹。纸上写着：“别走。你们听到了暗号。”你们听到钟响。',
        ), 1):
            with self.subTest(narration=narration):
                self.module = f'雾港对照{number}'
                session = self.add_round(number, '守密人：【在场：甲、乙】\n' + narration)
                people = {p['name']: p['id'] for p in self.get(through=session).json()['investigators']}
                with ZipFile(io.BytesIO(self.get('/export-all', through=session).content)) as bundle:
                    for name, identifier in people.items():
                        for result in (
                            self.get('/preview', through=session, investigator=identifier).text,
                            self.get('/export', through=session, investigator=identifier).text,
                            bundle.read(next(file for file in bundle.namelist() if name in file)).decode(),
                        ):
                            self.assertIn('听到钟响', result)
                            self.assertEqual('认出了笔迹' in result, name == '甲')
                            if name == '乙':
                                self.assertNotIn('暗号', result)

    def test_unscoped_narration_can_be_assigned_or_kept_private_after_reanalysis(self):
        session = self.add_round(1, '守密人：碑上写着三个人的名字。\n守密人：阁楼还有一间暗室。')
        initial = self.get(through=session).json()
        self.assertEqual(initial['coverage']['unscoped'], 2)
        self.assertEqual(self.get('/review', through=session).json()['total'], 0)
        queue = self.get('/review', through=session, scope='unscoped').json()
        self.assertEqual(queue['total'], 2)
        people = {p['name']: p['id'] for p in initial['investigators']}
        for item, audience in zip(queue['items'], ([people['乙']], [])):
            self.api.put(self.base + '/review', params={'module': self.module}, json={
                'session': session, 'item': item['id'], 'kind': 'clue',
                'excerpt': item['source']['text'], 'investigators': audience,
            }).raise_for_status()
        self.store.complete_analysis(session, {'summary': '重新整理'})
        self.assertEqual(self.get(through=session).json()['coverage']['unscoped'], 0)
        self.assertEqual(self.get('/review', through=session, scope='reviewed').json()['total'], 2)
        for name, identifier in people.items():
            html = self.get('/export', through=session, investigator=identifier).text
            self.assertEqual('三个人的名字' in html, name == '乙')
            self.assertNotIn('暗室', html)

    def test_newly_attributed_inline_continuation_requires_audience_review(self):
        private = '真正凶手是赵某。'
        raw = ('<小甲（饰演甲）>: 我扮演甲。\n<小乙（饰演乙）>: 我扮演乙。\n'
               '<<KP>>: @<甲> 你认出了铜钥匙。\n' + private + '\n<小乙>: 我走到门口。').encode()
        sid = self.store.import_log('无时间戳.txt', raw)['id']
        self.store.edit_session(sid, {'module': self.module})
        self.assertIn(private, self.store.get_session(sid)['messages'][2]['text'])
        people = {item['name']: item['id'] for item in self.get(through=sid).json()['investigators']}
        a = self.get('/preview', through=sid, investigator=people['甲']).text
        self.assertIn('认出了铜钥匙', a)
        self.assertNotIn(private, a)
        with ZipFile(io.BytesIO(self.get('/export-all', through=sid).content)) as bundle:
            for filename in bundle.namelist():
                self.assertNotIn(private, bundle.read(filename).decode())
        self.assertIn(private, self.get('/review', through=sid, scope='unscoped').text)
        self.assertIn(private, self.api.get(f'/api/sessions/{sid}/export?format=html').text)

    def test_session_cutoff_exports_private_clue_only_to_its_investigator(self):
        private = '认出了银钥匙上的纹章'
        first = self.add_round(1, f'守密人：【在场：甲、乙】\n守密人：甲，你{private}。\n守密人：你们听到钟响。')
        second = self.add_round(2, '守密人：【在场：甲、乙】\n守密人：你们听到第二团的汽笛。')
        ref = next(message['id'] for message in self.store.get_session(first)['messages'] if private in message['text'])
        self.store.complete_analysis(first, {'clues': [{'text': private, 'refs': [ref]}]})
        keeper = self.api.get(f'/api/sessions/{first}/export', params={'format': 'html'})
        keeper.raise_for_status()
        self.assertIn(private, keeper.text)
        self.assertIn('source-log', keeper.text)
        people = {person['name']: person['id'] for person in self.get(through=first).json()['investigators']}
        self.assertEqual(set(people), {'甲', '乙'})
        self.assertIn('第二团的汽笛', self.get('/preview', through=second, investigator=people['甲']).text)
        with ZipFile(io.BytesIO(self.get('/export-all', through=first).content)) as bundle:
            for name, identifier in people.items():
                individual = self.get('/export', through=first, investigator=identifier).text
                exported = bundle.read(f'玩家卷宗-{name}-第1团.html').decode()
                preview = self.get('/preview', through=first, investigator=identifier).text
                self.assertEqual(individual, exported)
                for result in (individual, preview):
                    self.assertEqual(private in result, name == '甲')
                    self.assertIn('听到钟响', result)
                    self.assertNotIn('第二团的汽笛', result)
                self.assertIn("default-src 'none'", individual)
                self.assertNotRegex(individual, r'(?:src|href)="(?:https?:|/api)')

    def test_manual_host_scope_restore_and_reanalysis(self):
        text='夜风（饰演管家）：我在门口。\n小甲（饰演甲）：我要找人。\n骰娘：<管家>的侦查检定：D100=35/60 成功'
        sid=self.store.import_log('客厅.txt',text.encode())['id']
        self.store.edit_session(sid,{'module':self.module})
        session=self.store.get_session(sid)
        pid=next(p['id'] for p in session['investigators'] if p['name']=='管家')
        url=f'/api/sessions/{sid}/host/{pid}'
        self.api.post(url).raise_for_status()
        self.assertNotIn(pid,{p['id'] for p in self.store.library()['investigators']})
        self.assertEqual(self.store.get_session(sid)['manual_hosts'][pid],'夜风')
        self.store.complete_analysis(sid,{'module':self.module,'investigators':[dict(name='管家',player='夜风',refs=[1])]})
        self.assertNotIn(pid,{p['id'] for p in self.store.library()['investigators']})
        rows=self.api.get('/api/screening/play',params={'module':self.module}).raise_for_status().json()['rows']
        self.assertTrue(any(f['host'] for f in rows))
        self.assertFalse(any(f['speaker'] in ('夜风','管家') for f in rows))
        self.store.restore(self.store.backup())
        self.api.post(url+'?undo=true').raise_for_status()
        self.assertEqual(self.store.get_session(sid)['messages'],session['messages'])
        self.assertIn(pid,{p['id'] for p in self.store.library()['investigators']})
        second=self.store.import_log('另一个团.txt',(text+'。').encode(),continuation=False)['id']
        self.api.post(url).raise_for_status()
        self.assertIn(pid,{p['id'] for p in self.store.get_session(second)['investigators']})
        self.assertNotIn(pid,{p['id'] for p in self.store.get_session(sid)['investigators']})

    def test_unlabelled_third_person_keeper_stays_out_of_player_archives(self):
        raw = (
            '20:00:00 <白榆>: 隆冬季节，校园里空荡荡。\n'
            '20:00:01 <白榆>: 调查员准时来到旧教室。\n'
            '20:00:02 <青木>: #我推开门\n'
            '20:00:03 <白榆>: 教授说“目前没什么人参与”。\n'
            '20:00:04 <白榆>: @<青木> 过侦查\n'
            '20:00:05 <白榆>: @青木 你在抽屉里找到了地图。\n'
            '20:00:06 <白榆>: 困难幸运\n'
            '20:00:07 <白榆>: .ra幸运\n'
            '20:00:08 <<骰娘>>: <白榆>的幸运检定：\nD100=25/50 成功\n'
            '20:00:09 <<骰娘>>: <青木>的侦查检定：\nD100=36/50 成功\n'
            '20:00:10 <<骰娘>>: <青木>的聆听检定：\nD100=35/50 成功\n'
            '20:00:11 <<骰娘>>: <白榆>的侦查检定：\nD100=32/50 成功\n'
        ).encode()
        session = self.store.import_log('第三人称.txt', raw)['id']
        self.api.patch(f'/api/sessions/{session}', json={'module': self.module}).raise_for_status()
        record = self.store.get_session(session)
        self.assertTrue(all(m['role'] == 'keeper' for m in record['messages'] if m['speaker'] == '白榆'))
        self.assertEqual([p['name'] for p in record['investigators']], ['青木'])
        stats = self.api.get(f'/api/sessions/{session}/statistics').json()
        self.assertEqual(stats['checks']['total'], 4)
        self.assertEqual(stats['keeper_checks'], 2)
        hosts=self.api.get('/api/library/hosts').raise_for_status().json()
        self.assertEqual([h['speaker'] for h in hosts if h['sid']==session],['白榆'])
        frames=self.api.get('/api/screening/play',params={'module':self.module,'only':session}).raise_for_status().json()['rows']
        host_rows=[f for f in frames if f['host']]
        self.assertEqual([f['check']['roll'] for f in host_rows if f['check']],[25,32])
        self.assertTrue(all(not f['speaker'] and not f.get('portrait') for f in host_rows))
        self.assertTrue(any(f['kind']=='旁白' for f in host_rows))
        self.assertTrue(any(f['speaker']=='青木' and not f['host'] for f in frames))
        self.assertEqual([p['name'] for p in stats['characters']], ['青木'])
        self.assertEqual(self.get('/review', through=session).json()['total'], 0)
        investigator = self.get(through=session).json()['investigators'][0]['id']
        exported = self.get('/export', through=session, investigator=investigator).text
        self.assertIn('找到了地图', exported)
        self.assertNotIn('隆冬季节', exported)

        # Recreate the old index and a saved grant to its wrongly attached profile.
        narration = next(item for item in self.get('/review', through=session, scope='all').json()['items']
                         if '隆冬季节' in item['source']['text'])
        with self.store.connect() as db:
            row = db.execute('SELECT parsed,document FROM sessions WHERE id=?', (session,)).fetchone()
            parsed, document = json.loads(row['parsed']), json.loads(row['document'])
            for message in parsed['messages']:
                if message['speaker'] == '白榆':
                    message['role'] = 'player'
            false = self.store._record_roster(db, session, self.module, [],
                                              [{'name': '白榆', 'refs': [1]}], parsed['messages'])[0]
            document[DOSSIER_REVIEWS] = {narration['id']: {'module': self.module, 'kind': 'event', 'topic': '',
                                                         'excerpt': narration['source']['text'],
                                                         'investigators': [false], 'names': {false: '白榆'}}}
            db.execute('UPDATE sessions SET parsed=?,document=? WHERE id=?', (encode(parsed), encode(document), session))
            db.execute('PRAGMA user_version=6')
        reopened = Store(self.store.directory)
        self.assertEqual(reopened.raw(session), raw)
        self.assertEqual([p['id'] for p in reopened.library()['investigators']], [investigator])
        self.assertEqual([p['id'] for p in self.get(through=session).json()['investigators']], [investigator])

    def test_untagged_sealdice_log_builds_private_recaps_from_known_speakers(self):
        raw = (
            '20:00:00 <甲>: “先去找教授吧。”\n'
            '20:00:01 <甲>: #翻开桌上的讲义\n'
            '20:00:02 <甲>: [看出了教授在搪塞，报名人数对不上]\n'
            '20:00:03 <乙>: “去哪找剩下的同学？”\n'
            '20:00:04 <乙>: #去找值班同学\n'
            '20:00:05 <<守密人>>: 还有三人躲在密室。\n'
            '20:00:06 <甲>: [悄悄记下不能告诉乙的名字]\n'
            '20:00:07 <<骰娘>>: <甲>的聆听检定：\nD100=25/50 成功\n'
            '20:00:08 <<骰娘>>: <乙>的聆听检定：\nD100=26/50 成功\n'
            '20:00:09 <<骰娘>>: <甲>的侦查检定：\nD100=35/50 成功\n'
            '20:00:10 <<骰娘>>: <乙>的侦查检定：\nD100=36/50 成功\n'
            '20:00:11 <<守密人>>: @<甲>\n你找到了一本记载地图的笔记本。\n'
            '20:00:12 <<骰娘>>: <丙>的侦查检定：\nD100=38/50 成功\n'
        ).encode()
        uploaded = self.api.post('/api/import', files={'files': ('未标注.txt', raw)})
        uploaded.raise_for_status()
        session = uploaded.json()['sessions'][0]['id']
        self.api.patch(f'/api/sessions/{session}', json={'module': self.module}).raise_for_status()
        index = self.get(through=session).json()
        self.assertGreater(index['coverage']['visible'], 0)
        a, b = ({p['name']: p['id'] for p in index['investigators']}[name] for name in ('甲', '乙'))
        first = self.get('/preview', through=session, investigator=a).json()
        second = self.get('/preview', through=session, investigator=b).json()
        self.assertTrue(first['sections'][0]['entries'])
        self.assertIn('人数对不上', str(first['sections'][1]['entries']))
        self.assertIn('去哪找剩下的同学', str(second['sections'][2]['entries']))
        self.assertNotIn('教授在搪塞', str(second))
        self.assertIn('记载地图的笔记本', str(first))
        self.assertNotIn('记载地图的笔记本', str(second))
        stats = self.api.get(f'/api/sessions/{session}/statistics').json()
        self.assertEqual(stats['unlinked_characters'], ['丙'])
        for investigator in (a, b):
            exported = self.get('/export', through=session, investigator=investigator).text
            self.assertNotIn('躲在密室', exported)
            self.assertNotIn('不能告诉乙的名字', exported)


    def test_key_disclosure_is_scoped_by_role_and_round_in_preview_and_exports(self):
        self.add_round(1, '守密人：【在场：甲、乙】\n守密人：你们抵达雾港。')
        second = self.add_round(2, '守密人：【在场：甲、乙】\n'
                                '守密人：【私聊：甲】【线索】你在窗台暗格找到一把黄铜钥匙。\n'
                                '守密人：【私聊：甲】【待查：铜钥】这把钥匙能开什么还不知道。\n'
                                '守密人：【私聊：甲】【图注】黄铜钥匙的齿形。\n'
                                '守密人：你们合上旅店的大门。')
        third = self.add_round(3, '守密人：【在场：甲、乙】\n甲：#我告诉乙：钥匙藏在窗台暗格。')
        people = {person['name']: person['id'] for person in self.get().json()['investigators']}
        a, b = people['甲'], people['乙']
        own = self.get('/preview', through=second, investigator=a).json()
        self.assertIn('找到一把黄铜钥匙', str(own['sections']))
        self.assertIn('能开什么还不知道', str(own['sections']))
        self.assertNotIn('钥匙', self.get('/preview', through=second, investigator=b).text)
        self.assertNotIn('钥匙', self.get('/export', through=second, investigator=b).text)
        with ZipFile(io.BytesIO(self.get('/export-all', through=second).content)) as bundle:
            self.assertEqual(len(bundle.namelist()), 2)
            b_file = next(name for name in bundle.namelist() if '乙' in name)
            self.assertNotIn('钥匙', bundle.read(b_file).decode())

        preview = self.get('/preview', through=third, investigator=b).json()
        clue = next(item for section in preview['sections'] for item in section['entries'] if '钥匙藏在' in item['text'])
        self.assertEqual(clue['source']['session_id'], third)
        self.assertEqual(clue['source']['round'], 3)
        self.assertIn('我告诉乙', clue['source']['text'])
        before = self.get('/export', through=third, investigator=b).content
        fourth = self.add_round(4, '守密人：【在场：甲、乙】\n'
                                 '守密人：【结案：铜钥】钥匙能打开地下祭坛的石门。')
        after = self.get('/export', through=third, investigator=b).content
        self.assertEqual(before, after)
        self.assertNotIn('地下祭坛', after.decode())
        self.assertIn('地下祭坛', self.get('/export', through=fourth, investigator=b).text)
        sections = {section['id']: section['entries'] for section in
                    self.get('/preview', through=fourth, investigator=a).json()['sections']}
        self.assertEqual(sections['open'], [])
        conclusion = next(clue for clue in sections['clues'] if '地下祭坛' in clue['text'])
        self.assertEqual(conclusion['source']['session_id'], fourth)
        self.assertEqual(conclusion['prior_source']['session_id'], second)
        self.assertEqual(conclusion['prior_source']['text'], '这把钥匙能开什么还不知道。')
        self.assertNotIn('原待查事项', self.get('/export', through=fourth, investigator=b).text)

    def test_candidate_selection_resolves_only_the_chosen_pending_fragment(self):
        left = '这把铜钥匙用途未知。'
        right = '那把铜钥匙用途未知。'
        answer = '你们发现铜钥匙能打开地下室的门。'
        first = self.add_round(1, f'守密人：【在场：甲、乙】\n守密人：{left}\n守密人：【私聊：甲】{right}')
        second = self.add_round(2, f'守密人：【在场：甲、乙】\n守密人：{answer}')
        third = self.add_round(3, '守密人：【在场：甲、乙】\n守密人：这把铁钥匙用途未知。')
        people = {p['name']: p['id'] for p in self.get().json()['investigators']}
        item, = self.get('/review', session=second, scope='all').json()['items']
        candidates = self.get('/review/candidates', session=second, item=item['id']).json()['candidates']
        self.assertEqual([candidate['source']['text'] for candidate in candidates], [left, right])
        self.assertEqual(set(candidates[0]['investigators']), set(people.values()))
        self.assertEqual(candidates[1]['investigators'], [people['甲']])
        choice = candidates[1]['reference']

        def sections(name, through):
            result = self.get('/preview', through=through, investigator=people[name]).json()
            return {section['id']: section['entries'] for section in result['sections']}

        def review(**changes):
            return self.api.put(self.base + '/review', params={'module': self.module}, json={
                'session': second, 'item': item['id'], 'investigators': list(people.values()),
                'kind': 'resolved', 'excerpt': answer, 'resolves': choice, **changes,
            })

        self.assertEqual([entry['text'] for entry in sections('甲', second)['open']], [left, right])
        future, = self.get('/review', session=third, scope='all').json()['items']
        self.assertEqual(review(resolves={'session': third, 'item': future['id']}).status_code, 400)
        self.assertEqual(review(investigators=[people['乙']]).status_code, 400)
        review().raise_for_status()
        self.store.complete_analysis(second, {'summary': '重新分析'})
        self.store.restore(self.store.backup())
        saved, = self.get('/review', session=second, scope='reviewed').json()['items']
        self.assertEqual(saved['resolves'], choice)

        own = sections('甲', second)
        self.assertEqual([entry['text'] for entry in own['open']], [left])
        conclusion, = own['clues']
        self.assertEqual(conclusion['source']['session_id'], second)
        self.assertEqual(conclusion['prior_source']['session_id'], first)
        self.assertEqual(conclusion['prior_source']['text'], right)
        other = sections('乙', second)
        self.assertNotIn(right, str(other))
        self.assertNotIn('prior_source', other['clues'][0])
        self.assertEqual([entry['text'] for entry in other['open']], [left])
        self.assertEqual([entry['text'] for entry in sections('甲', first)['open']], [left, right])

        with ZipFile(io.BytesIO(self.get('/export-all', through=second).content)) as bundle:
            for name, identifier in people.items():
                output = self.get('/export', through=second, investigator=identifier).content
                filename = next(path for path in bundle.namelist() if name in path)
                self.assertEqual(bundle.read(filename), output)
                self.assertEqual(right in output.decode(), name == '甲')
        review(reset=True).raise_for_status()
        self.assertEqual([entry['text'] for entry in sections('甲', second)['open']], [left, right])

    def test_legacy_topic_resolution_retains_the_first_visible_question(self):
        first_question = '井下是谁留下的字条？'
        first = self.add_round(1, f'守密人：【私聊：甲】【待查：字条】{first_question}')
        second = self.add_round(2, '守密人：【在场：甲、乙】\n守密人：【待查：字条】字条的作者尚未查明。')
        third = self.add_round(3, '守密人：【在场：甲、乙】\n守密人：【结案：字条】井下的字条是李教授留下的。')
        for person in self.get().json()['investigators']:
            preview = self.get('/preview', through=third, investigator=person['id']).json()
            sections = {section['id']: section['entries'] for section in preview['sections']}
            self.assertEqual(sections['open'], [])
            clue, = sections['clues']
            self.assertEqual(clue['prior_source']['session_id'], first if person['name'] == '甲' else second)
            self.assertEqual(first_question in str(preview), person['name'] == '甲')

    def test_choosing_a_fragment_leaves_other_fragments_with_the_same_topic_unresolved(self):
        left = '这把铜钥匙用途未知。'
        right = '那把铜钥匙用途未知。'
        self.add_round(1, f'守密人：【在场：甲】\n守密人：【待查：铜钥】{left}\n守密人：【待查：铜钥】{right}')
        answer = '铜钥匙对应地下室的门。'
        second = self.add_round(2, f'守密人：【在场：甲】\n守密人：{answer}')
        person = next(p['id'] for p in self.get().json()['investigators'] if p['name'] == '甲')
        item, = self.get('/review', session=second, scope='all').json()['items']
        candidates = self.get('/review/candidates', session=second, item=item['id']).json()['candidates']
        self.assertEqual([candidate['source']['text'] for candidate in candidates], [left, right])
        self.api.put(self.base + '/review', params={'module': self.module}, json={
            'session': second, 'item': item['id'], 'investigators': [person], 'kind': 'resolved',
            'excerpt': answer, 'resolves': candidates[1]['reference'],
        }).raise_for_status()
        sections = {section['id']: section['entries'] for section in
                    self.get('/preview', through=second, investigator=person).json()['sections']}
        self.assertEqual([entry['text'] for entry in sections['open']], [left])
        self.assertEqual(sections['clues'][0]['prior_source']['text'], right)

    def test_restore_rejects_malformed_resolution_reference(self):
        answer = '铜钥匙对应地下室的门。'
        session = self.add_round(1, f'守密人：【在场：甲】\n守密人：{answer}')
        item, = self.get('/review', session=session, scope='all').json()['items']
        person = next(p['id'] for p in self.get().json()['investigators'] if p['name'] == '甲')
        self.api.put(self.base + '/review', params={'module': self.module}, json={
            'session': session, 'item': item['id'], 'investigators': [person], 'kind': 'resolved', 'excerpt': answer,
        }).raise_for_status()
        with ZipFile(io.BytesIO(self.store.backup())) as backup:
            payload = backup.read('archive.sqlite3')
        snapshot = sqlite3.connect(':memory:')
        self.addCleanup(snapshot.close)
        snapshot.deserialize(payload)
        document = json.loads(snapshot.execute('SELECT document FROM sessions WHERE id=?', (session,)).fetchone()[0])
        for invalid in (True, 'bad', {'session': session}):
            with self.subTest(reference=invalid):
                document[DOSSIER_REVIEWS][item['id']]['resolves'] = invalid
                snapshot.execute('UPDATE sessions SET document=? WHERE id=?', (encode(document), session))
                snapshot.commit()
                output = io.BytesIO()
                with ZipFile(output, 'w') as backup:
                    backup.writestr('archive.sqlite3', snapshot.serialize())
                with self.assertRaisesRegex(ValueError, '结案引用'):
                    self.store.restore(output.getvalue())

    def test_plain_log_closes_a_lead_only_for_the_investigator_who_learns_the_answer(self):
        question = '这把钥匙用途未知。'
        answer = '你们发现这把钥匙能打开地下室的门。'
        first = self.add_round(1, f'守密人：【在场：甲、乙】\n守密人：{question}')
        second = self.add_round(2, f'守密人：【在场：甲】\n守密人：{answer}')
        people = {p['name']: p['id'] for p in self.get().json()['investigators']}

        def sections(name, through):
            result = self.get('/preview', through=through, investigator=people[name]).json()
            return {section['id']: section['entries'] for section in result['sections']}

        for name in people:
            early = sections(name, first)
            self.assertEqual([entry['text'] for entry in early['open']], [question])
            self.assertEqual(early['clues'], [])

        own = sections('甲', second)
        self.assertEqual(own['open'], [])
        clue, = own['clues']
        self.assertEqual(clue['source']['session_id'], second)
        self.assertEqual(clue['prior_source']['session_id'], first)
        self.assertEqual(clue['prior_source']['text'], question)
        self.assertEqual(clue['text'], answer)
        other = sections('乙', second)
        self.assertEqual([entry['text'] for entry in other['open']], [question])
        self.assertEqual(other['clues'], [])

        with ZipFile(io.BytesIO(self.get('/export-all', through=second).content)) as bundle:
            for name, identifier in people.items():
                page = self.get('/export', through=second, investigator=identifier).content
                self.assertEqual(bundle.read(next(path for path in bundle.namelist() if name in path)), page)
                clue_section, open_section = page.decode().split('<h2>未查事项</h2>')
                self.assertEqual(answer in clue_section, name == '甲')
                self.assertEqual('原待查事项 · 第 1 团' in clue_section, name == '甲')
                self.assertEqual(question in open_section, name == '乙')

    def test_automatic_links_require_clear_unambiguous_answers_and_the_same_subject(self):
        first = self.add_round(1, '守密人：【在场：甲、乙】\n'
                               '守密人：这把银钥匙用途未知。\n'
                               '守密人：这把铜钥匙用途未知。\n'
                               '守密人：那把铜钥匙用途未知。\n'
                               '守密人：保险箱的密码未知。\n'
                               '守密人：教授的位置未知。\n'
                               '守密人：地下室的位置未知。\n'
                               '守密人：地下室就在钟楼下面。')
        second = self.add_round(2, '守密人：【在场：甲、乙】\n'
                                '守密人：银钥匙能打开地下室吗？\n'
                                '守密人：这把银钥匙可能可以打开地下室。\n'
                                '守密人：那把银钥匙能打开地窖门。\n'
                                '守密人：银钥匙能打开的门暂不清楚。\n'
                                '守密人：铜钥匙能打开外门。\n'
                                '守密人：铁钥匙能打开地窖门。\n'
                                '守密人：保险箱的密码是 0237。\n'
                                '守密人：你们都发现教授就在镇图书馆。')
        person = self.get().json()['investigators'][0]['id']

        def entries(through):
            result = self.get('/preview', through=through, investigator=person).json()
            return {section['id']: section['entries'] for section in result['sections']}

        self.assertEqual(len(entries(first)['open']), 6)
        result = entries(second)
        self.assertEqual([entry['text'] for entry in result['open']], [
            '这把银钥匙用途未知。', '这把铜钥匙用途未知。', '那把铜钥匙用途未知。', '地下室的位置未知。',
        ])
        linked = {entry['text']: entry['prior_source']['text'] for entry in result['clues'] if 'prior_source' in entry}
        self.assertEqual(linked, {
            '保险箱的密码是 0237。': '保险箱的密码未知。',
            '你们都发现教授就在镇图书馆。': '教授的位置未知。',
        })

    def test_keeper_can_override_automatic_link_without_removing_the_clue(self):
        self.add_round(1, '守密人：【在场：甲、乙】\n守密人：这把钥匙用途未知。')
        second = self.add_round(2, '守密人：你们发现这把钥匙能打开地下室的门。')
        people = {p['name']: p['id'] for p in self.get().json()['investigators']}
        item, = self.get('/review', session=second, scope='unscoped').json()['items']
        payload = {'session': second, 'item': item['id'], 'investigators': [people['甲']],
                   'kind': 'clue', 'excerpt': item['source']['text']}

        def entries(name):
            result = self.get('/preview', through=second, investigator=people[name]).json()
            return {section['id']: section['entries'] for section in result['sections']}

        self.api.put(self.base + '/review', params={'module': self.module}, json=payload).raise_for_status()
        self.assertEqual(entries('甲')['open'], [])
        self.assertTrue(entries('乙')['open'])
        self.assertEqual(entries('乙')['clues'], [])

        self.api.put(self.base + '/review', params={'module': self.module}, json={
            **payload, 'auto_link': False,
        }).raise_for_status()
        self.store.complete_analysis(second, {'summary': '重新整理'})
        self.store.restore(self.store.backup())
        corrected = entries('甲')
        self.assertTrue(corrected['open'])
        clue, = corrected['clues']
        self.assertEqual(clue['text'], item['source']['text'])
        self.assertNotIn('prior_source', clue)
        reviewed, = self.get('/review', session=second, scope='reviewed').json()['items']
        self.assertIs(reviewed['auto_link'], False)

    def test_descriptions_alternatives_and_denials_do_not_close_a_lead(self):
        self.add_round(1, '守密人：【在场：甲】\n'
                           '守密人：这把钥匙用途未知。\n'
                           '守密人：保险箱的密码未知。\n'
                           '守密人：教授的位置未知。')
        second = self.add_round(2, '守密人：【在场：甲】\n'
                                '守密人：这把钥匙能打开地下室的门的说法是假的。\n'
                                '守密人：这把钥匙能打开的门还没确定。\n'
                                '守密人：这把钥匙能打开地下室的门并不成立。\n'
                                '守密人：保险箱的密码是四位数。\n'
                                '守密人：保险箱的密码是 TBD。\n'
                                '守密人：教授的位置在诊所的记录已作废。\n'
                                '守密人：教授就在镇图书馆或诊所。')
        third = self.add_round(3, '守密人：【在场：甲】\n'
                               '守密人：甲，你看见这把钥匙能打开钟楼门！')
        person = self.get().json()['investigators'][0]['id']

        def open_items(through):
            result = self.get('/preview', through=through, investigator=person).json()
            return next(section['entries'] for section in result['sections'] if section['id'] == 'open')

        self.assertEqual(len(open_items(second)), 3)
        self.assertEqual([entry['text'] for entry in open_items(third)], ['保险箱的密码未知。', '教授的位置未知。'])

    def test_review_survives_reanalysis_and_only_selected_excerpt_can_be_exported(self):
        session = self.add_round(1, '守密人：纸上写着明天集合。后半句是守密人秘密。')
        b = next(person['id'] for person in self.get().json()['investigators'] if person['name'] == '乙')
        queue = self.get('/review', session=session, scope='all').json()
        item = next(item for item in queue['items'] if '明天集合' in item['source']['text'])
        payload = {'session': session, 'item': item['id'], 'investigators': [b],
                   'kind': 'clue', 'excerpt': '纸上写着明天集合。'}
        self.api.put(self.base + '/review', params={'module': self.module}, json=payload).raise_for_status()
        self.store.complete_analysis(session, {'summary': '守密人秘密', 'clues': [{'text': '守密人秘密', 'refs': [3]}]})
        public = self.get('/preview', through=session, investigator=b).json()
        self.assertIn('纸上写着明天集合。', str(public['sections']))
        self.assertNotIn('守密人秘密', self.get('/export', through=session, investigator=b).text)
        kept = next(item for item in self.get('/review', session=session, scope='reviewed').json()['items']
                    if item['id'] == payload['item'])
        self.assertEqual(kept['investigators'], [b])
        self.store.restore(self.store.backup())
        self.assertEqual(public, self.get('/preview', through=session, investigator=b).json())

    def test_group_chat_uses_in_scene_roles_and_natural_solo_discovery(self):
        session = self.add_round(1, '守密人：甲在场。\n'
                                    '守密人：壁钟响了三次。\n'
                                    '乙：我找到了一张蓝色地图。\n'
                                    '守密人：甲独自找到银钥匙。\n'
                                    '守密人：你把它放进上衣口袋。\n'
                                    '守密人：【在场：甲、乙】两人走进前厅。\n'
                                    '守密人：【引文】今夜鸣钟三次。\n'
                                    '守密人：【在场：甲、乙】柜台上有一封信。\n'
                                    '守密人：伙计在甲耳边说了密道的位置。')
        a, b = [p['id'] for p in self.get().json()['investigators']]
        first = self.get('/export', through=session, investigator=a).text
        second = self.get('/export', through=session, investigator=b).text
        for content in (first, second):
            self.assertIn('两人走进前厅', content)
            self.assertIn('今夜鸣钟三次', content)
            self.assertNotIn('蓝色地图', content)
            self.assertNotIn('上衣口袋', content)
            self.assertNotIn('密道', content)
        self.assertIn('银钥匙', first)
        self.assertIn('壁钟响了三次', first)
        self.assertNotIn('银钥匙', second)
        self.assertNotIn('壁钟响了三次', second)
        queue = self.get('/review', through=session).json()['items']
        self.assertTrue(any('蓝色地图' in item['source']['text'] for item in queue))
