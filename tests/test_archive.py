import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from archive.appearance_changes import observations
from archive.store import DOSSIER_REVIEWS, Store, encode, key


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name))

    def test_raw_search_reads_saved_messages_after_continuation_restore_and_delete(self):
        original = '20:01:00 <<守密人>>: 门口找到一把铜钥匙。\n'
        first = self.store.import_log('第一团.txt', original.encode())['id']
        cumulative = original + '20:02:00 <安澜>: 铜钥匙打开了铁门。\n'
        continued = self.store.import_log('第二团.txt', cumulative.encode())
        second = continued['id']
        self.assertEqual(continued['continuation']['skipped_messages'], 1)
        self.store.edit_session(first, {'module': '雾港', 'date': '2026-11-30', 'summary': '标题摘要专用词'})
        self.store.edit_session(second, {'module': '雾港', 'date': '2026-12-01'})
        restored = Store(Path(self.tmp.name) / 'restored')
        restored.restore(self.store.backup())
        for store in (self.store, restored):
            result = store.search_raw(' 铜钥匙 ', page=1, limit=1)
            hit, = result['hits']
            self.assertTrue(result['has_more'])
            self.assertEqual((hit['session_id'], hit['ref'], hit['line']), (second, 1, 2))
            self.assertEqual(hit['excerpt'], {'before': '', 'match': '铜钥匙', 'after': '打开了铁门。'})
            result = store.search_raw('铜钥匙', page=2, limit=1)
            hit, = result['hits']
            self.assertFalse(result['has_more'])
            self.assertEqual((hit['session_id'], hit['title'], hit['speaker']), (first, '第一团', '守密人'))
            self.assertEqual(store.search_raw('标题摘要专用词', page=1, limit=1)['hits'], [])
            store.delete_session(first)
            result = store.search_raw('铜钥匙', page=1, limit=1)
            self.assertEqual([hit['session_id'] for hit in result['hits']], [second])
            self.assertFalse(result['has_more'])

    def test_p9_inline_upgrade_rebases_evidence_and_protects_reviewed_threads(self):
        raw = ('<<KP>>: 雨声越来越近。\n屋里有一把铜钥匙。\n提示：门没有上锁。\n'
               '<小甲（饰 甲）>: 我推开房门。').encode()
        previous = [
            {'id': 1, 'line': 1, 'speaker': 'KP', 'role': 'keeper', 'kind': 'story', 'text': '雨声越来越近。', 'time': ''},
            {'id': 2, 'line': 2, 'speaker': '', 'role': 'unknown', 'kind': 'unknown', 'text': '屋里有一把铜钥匙。', 'time': ''},
            {'id': 3, 'line': 3, 'speaker': '提示', 'role': 'unknown', 'kind': 'story', 'text': '门没有上锁。', 'time': ''},
            {'id': 4, 'line': 4, 'speaker': '小甲', 'role': 'player', 'kind': 'story',
             'text': '我推开房门。', 'time': '', 'character': '甲'},
        ]
        safe = self.store.import_log('第一团.txt', raw)['id']
        protected_raw = raw.replace('铜钥匙'.encode(), '银钥匙'.encode())
        protected = self.store.import_log('第二团.txt', protected_raw)['id']
        with self.store.connect() as db:
            db.execute('PRAGMA user_version=7')
            for sid, token in ((safe, '铜钥匙'), (protected, '银钥匙')):
                row = db.execute('SELECT parsed,document FROM sessions WHERE id=?', (sid,)).fetchone()
                parsed, document = json.loads(row['parsed']), json.loads(row['document'])
                parsed['messages'] = [{**m, 'text': m['text'].replace('铜钥匙', token)} for m in previous]
                parsed['quality'].update(messages=4, speakers=3, unmatched=1)
                document['_parse_quality'] = parsed['quality']
                document.update(module='雾港', sources={'summary': [2, 3, 4]},
                                events=[{'text': '推开房门', 'refs': [4]}],
                                quotes=[{'text': f'屋里有一把{token}。', 'refs': [2]}])
                if sid == protected:
                    document[DOSSIER_REVIEWS] = {'a' * 64: {'module': '雾港', 'kind': 'clue', 'topic': '',
                                                           'excerpt': '', 'investigators': []}}
                db.execute("UPDATE sessions SET parsed=?, document=?, messages_count=4, status='complete' WHERE id=?",
                           (encode(parsed), encode(document), sid))
        backup = self.store.backup()
        restored = Store(Path(self.tmp.name) / 'restored')
        restored.restore(backup)
        reopened = Store(Path(self.tmp.name))
        for store in (reopened, restored):
            grouped = store.get_session(safe)
            self.assertEqual([message['line'] for message in grouped['messages']], [1, 4])
            self.assertEqual(grouped['sources']['summary'], [1, 2])
            self.assertEqual(grouped['events'][0]['refs'], [2])
            self.assertEqual(grouped['quotes'][0]['refs'], [1])
            self.assertEqual(store.raw(safe), raw)
            self.assertEqual(store.import_log('重复.txt', raw), {'id': safe, 'duplicate': True})
            self.assertEqual(store.search_raw('铜钥匙', page=1, limit=30)['hits'][0]['speaker'], 'KP')
            self.assertEqual(store.get_session(protected)['messages'][1]['text'], '屋里有一把银钥匙。')
            self.assertIn('玩家卷宗校对', ' '.join(store.get_session(protected)['warnings']))

    def test_p9_inline_upgrade_preserves_quote_when_target_is_no_longer_story(self):
        raw = ('<<KP>>: 开始吧。\n<甲>的侦查检定: D100=30/50 成功\n'
               '赵大: 我抓住门闩。\n<乙>: 我跟上。').encode()
        sid = self.store.import_log('混合表头.txt', raw)['id']
        before = [
            {'speaker': 'KP', 'role': 'keeper', 'kind': 'story', 'text': '开始吧。'},
            {'speaker': '', 'role': 'dice', 'kind': 'dice', 'text': '<甲>的侦查检定: D100=30/50 成功'},
            {'speaker': '赵大', 'role': 'unknown', 'kind': 'story', 'text': '我抓住门闩。'},
            {'speaker': '乙', 'role': 'player', 'kind': 'story', 'text': '我跟上。'},
        ]
        before = [{**m, 'id': i, 'line': i, 'time': ''} for i, m in enumerate(before, 1)]
        with self.store.connect() as db:
            row = db.execute('SELECT parsed,document FROM sessions WHERE id=?', (sid,)).fetchone()
            parsed, document = json.loads(row['parsed']), json.loads(row['document'])
            parsed['messages'] = before
            document['quotes'] = [{'text': '我抓住门闩。', 'refs': [3]}]
            db.execute('UPDATE sessions SET parsed=?, document=?, messages_count=4 WHERE id=?',
                       (encode(parsed), encode(document), sid))
            db.execute('PRAGMA user_version=7')
        reopened = Store(Path(self.tmp.name))
        session = reopened.get_session(sid)
        self.assertEqual(session['messages'], before)
        self.assertEqual(session['quotes'], document['quotes'])
        self.assertIn('以保留卷宗引用', ' '.join(session['warnings']))

    def test_demo_links_occupational_display_name_to_the_same_character(self):
        first, _ = self.store.demo()
        people = self.store.library()['investigators']
        self.assertEqual([p['name'] for p in people], ['沈知秋'])
        canonical = people[0]['id']
        self.assertEqual(len(self.store.get_investigator(canonical)['sessions']), 2)
        with self.store.connect() as db:
            original = db.execute('SELECT record FROM appearances WHERE session_id=? AND investigator_id=?',
                                  (first['id'], canonical)).fetchone()[0]
            record = json.loads(original)
            record['_dossier_identities'] = [['报社记者沈知秋', '阿雾']]
            old = {'name': '报社记者沈知秋', 'player': '阿雾', '_identity': [['报社记者沈知秋', '阿雾']]}
            self.store._put_profile(db, 'legacy-demo', old)
            db.execute('UPDATE appearances SET investigator_id=?,record=? WHERE session_id=? AND investigator_id=?',
                       ('legacy-demo', encode(record), first['id'], canonical))
            db.execute('PRAGMA user_version=6')
        restarted = Store(Path(self.tmp.name))
        self.assertEqual([p['id'] for p in restarted.library()['investigators']], [canonical])
        self.assertEqual(len(restarted.get_investigator(canonical)['sessions']), 2)

    def test_duplicate_keeps_first_filename_and_stable_original(self):
        raw = 'KP: 你们进入钟楼。'.encode()
        first = self.store.import_log('第一幕.txt', raw)
        duplicate = self.store.import_log('副本.txt', raw)
        self.assertEqual(duplicate, {'id': first['id'], 'duplicate': True})
        self.assertEqual(self.store.get_session(first['id'])['filename'], '第一幕.txt')
        self.assertEqual(self.store.raw(first['id']), raw)

    def test_encodings_and_line_endings_share_one_archive_but_original_is_exact(self):
        original = '20:01:00 <<守密人>>: 门外传来铃声。\r\n20:02:00 <安澜>: 推开门。\r\n'.encode('utf-8-sig')
        first = self.store.import_log('第一幕.txt', original)
        for encoding in ('utf-8', 'utf-16'):
            variant = '20:01:00 <<守密人>>: 门外传来铃声。  \n20:02:00 <安澜>: 推开门。\n\n'.encode(encoding)
            self.assertEqual(self.store.import_log('副本.txt', variant), {'id': first['id'], 'duplicate': True})
        self.assertEqual(len(self.store.library()['sessions']), 1)
        self.assertEqual(self.store.raw(first['id']), original)

    def test_portrait_effective_round_matches_archive_order_and_backup(self):
        from archive.exports import dossier_html
        import base64

        for order in ((1, 3, 4, 2, 5), (4, 3, 1, 5, 2), (5, 2, 3, 4, 1)):
            with self.subTest(order=order), tempfile.TemporaryDirectory() as directory:
                store = Store(Path(directory))
                rounds = {}
                for position, number in enumerate(order):
                    raw = f'20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <安澜>: 记录第 {number} 团。'.encode()
                    sid = store.import_log(f'第{number}团.txt', raw)['id']
                    rounds[number] = sid
                    store.edit_session(sid, {'module': '雾港'})
                    person = store.get_session(sid)['investigators'][0]['id']
                    if position == 0:
                        store.set_image(person, 'portrait', 'image/png', b'glasses')
                    if position == 2:
                        plan = store.preview_portrait_scope(person, rounds[3])
                        self.assertIn(rounds[3], [item['id'] for item in plan['changed']])
                        store.set_image(person, 'portrait', 'image/png', b'eye patch', session_id=rounds[3],
                                        scope='forward', scope_token=plan['token'])
                backup = store.backup()
                restored = Store(Path(directory) / 'restored')
                restored.restore(backup)
                for archive in (store, restored):
                    view = archive.get_investigator(person)
                    for number, sid in rounds.items():
                        expected = b'glasses' if number < 3 else b'eye patch'
                        session = archive.get_session(sid)
                        self.assertEqual(session['investigators'][0]['session_portrait_id'], view['portrait_assignments'][sid])
                        self.assertEqual(archive.get_image(person, 'portrait', session_id=sid)['data'], expected)
                        self.assertIn(base64.b64encode(expected).decode(), dossier_html(session, archive))

    def test_log_appearance_suggestion_is_grounded_and_applies_from_the_selected_round(self):
        rounds = []
        for number, sentence in enumerate(('她留着长发。', '等事情结束，我想剪短发。', '她剪下长辫，收进盒里。'), 1):
            raw = ('20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <KP>: ' + sentence).encode()
            rounds.append(self.store.import_log(f'第{number}团.txt', raw)['id'])
        first, second, third = rounds
        person = self.store.get_session(first)['investigators'][0]['id']
        suggestion, = self.store.get_investigator(person)['appearance_suggestions']
        self.assertEqual((suggestion['source_session_id'], suggestion['summary'], suggestion['excerpt']),
                         (third, '长发变短', '她剪下长辫，收进盒里。'))
        self.assertEqual(self.store.get_session(third)['messages'][suggestion['ref'] - 1]['text'], suggestion['excerpt'])
        self.assertEqual(self.store.portrait_appearance(person, first), '长发')
        for sid in (second, third):
            self.store.complete_analysis(sid, {'investigators': [{'name': '乔岚', 'player': '安澜', 'appearance': '短发',
                                                                  'refs': [1, 2], 'field_refs': {'appearance': [2]}}]})
            self.assertNotIn('短发', self.store.portrait_appearance(person, sid))
        self.store.adopt_appearance_change(person, suggestion['id'], third)
        self.assertEqual(self.store.portrait_appearance(person, third), '短发')
        self.assertEqual(self.store.portrait_appearance(person, first), '长发')
        self.assertNotIn('短发', self.store.portrait_appearance(person))
        self.assertNotIn('短发', self.store.portrait_appearance(person, second))
        self.store.complete_analysis(third, {'investigators': [{'name': '乔岚', 'player': '安澜', 'refs': [1]}]})
        self.store.adopt_appearance_change(person, suggestion['id'], third)
        profile = self.store.get_investigator(person)
        self.assertEqual(profile['appearance_suggestions'], [])
        self.assertEqual([row['id'] for row in profile['adopted_appearance_changes']], [suggestion['id']])
        restored = Store(Path(self.tmp.name) / 'restored')
        restored.restore(self.store.backup())
        self.assertEqual(restored.portrait_appearance(person, first), '长发')
        self.assertEqual(restored.portrait_appearance(person, third), '短发')
        self.assertEqual(restored.get_investigator(person)['appearance_suggestions'], [])

    def test_log_appearance_start_excludes_other_campaigns_and_keeps_other_traits(self):
        raw = '20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <KP>: '
        rounds = []
        for name, module, body in (
            ('第一团', '雾港', '乔岚留着长发。'), ('第二团', '雾港', '乔岚剪下长辫。'),
            ('第三团', '雾港', '乔岚来到旅店。'), ('第四团', '雾港', '乔岚回家。'),
            ('第五团', '远山', '乔岚还留着长发。'),
        ):
            sid = self.store.import_log(name + '.txt', (raw + body).encode())['id']
            self.store.edit_session(sid, {'module': module})
            rounds.append(sid)
        first, second, third, fourth, other = rounds
        person = self.store.get_session(first)['investigators'][0]['id']
        self.store.edit_investigator(person, {'appearance': '棕色长发，灰色长外套'})
        suggestion, = self.store.get_investigator(person)['appearance_suggestions']
        self.assertEqual([item['id'] for item in suggestion['starts']], [second, third, fourth])
        for sid in (first, other):
            with self.assertRaises(ValueError):
                self.store.adopt_appearance_change(person, suggestion['id'], sid)
        self.store.adopt_appearance_change(person, suggestion['id'], third)
        for sid in (first, second, other):
            self.assertIn('长发', self.store.portrait_appearance(person, sid))
        for sid in (third, fourth):
            appearance = self.store.portrait_appearance(person, sid)
            self.assertIn('棕色短发', appearance)
            self.assertIn('灰色长外套', appearance)
            self.assertNotIn('长发', appearance)
        self.store.edit_session(second, {'module': '远山'})
        self.assertIn('长发', self.store.portrait_appearance(person, third))
        profile = self.store.get_investigator(person)
        self.assertEqual(profile['appearance_suggestions'], [])
        self.assertFalse(profile['adopted_appearance_changes'][0]['active'])
        self.store.adopt_appearance_change(person, suggestion['id'], second)
        self.assertTrue(self.store.get_investigator(person)['adopted_appearance_changes'][0]['active'])
        self.assertIn('棕色短发', self.store.portrait_appearance(person, second))

    def test_log_appearance_checks_action_target_and_rejects_partial_object_matches(self):
        raw = '''20:00:00 <安澜>: 我扮演乔岚。
20:00:10 <白露>: 我扮演艾舟。
20:01:00 <KP>: 乔岚剪下长辫上的丝带。
20:01:10 <KP>: 如果艾舟戴上眼罩，就看不见了。
20:01:20 <KP>: 她戴上眼镜。
20:01:30 <KP>: 艾舟戴上眼罩。
20:02:00 <安澜>: 我换上灰色长外套。
20:02:10 <KP>: 乔岚剪下长辫，并没有收进盒里。
20:02:20 <KP>: 乔岚剪下长辫，才发现是别人的。'''.encode()
        session = self.store.import_log('第一团.txt', raw)['id']
        people = {row['name']: row['id'] for row in self.store.get_session(session)['investigators']}
        for name, expected in (('乔岚', ['换上灰色长外套', '长发变短']), ('艾舟', ['戴上眼罩'])):
            suggestions = self.store.get_investigator(people[name])['appearance_suggestions']
            self.assertEqual([item['summary'] for item in suggestions], expected)
            self.assertTrue(all('别人的' not in item['excerpt'] for item in suggestions))

    def test_same_start_appearance_changes_apply_in_source_order(self):
        rounds = []
        for number, body in enumerate(('她留着长发。\n20:02:00 <KP>: 她摘下眼镜。', '她戴上眼镜。', '她来到旅店。'), 1):
            raw = ('20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <KP>: ' + body).encode()
            sid = self.store.import_log(f'第{number}团.txt', raw)['id']
            self.store.edit_session(sid, {'module': '雾港'})
            rounds.append(sid)
        person = self.store.get_session(rounds[0])['investigators'][0]['id']
        self.store.edit_investigator(person, {'appearance': '短发'})
        self.assertEqual(self.store.portrait_appearance(person, rounds[0]), '短发')
        for change in self.store.get_investigator(person)['appearance_suggestions']:
            self.store.adopt_appearance_change(person, change['id'], rounds[2])
        self.assertEqual(self.store.portrait_appearance(person, rounds[2]), '短发；戴眼镜')

    def test_adopted_traits_preserve_manual_appearance_and_punctuation(self):
        rounds = []
        for number, body in enumerate(('乔岚剪下长辫。', '乔岚摘下眼镜。', '乔岚换上卡其色外套。'), 1):
            raw = ('20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <KP>: ' + body).encode()
            sid = self.store.import_log(f'第{number}团.txt', raw)['id']
            self.store.edit_session(sid, {'module': '雾港'})
            rounds.append(sid)
        person = self.store.get_session(rounds[0])['investigators'][0]['id']
        suggestions = {row['slot']: row for row in self.store.get_investigator(person)['appearance_suggestions']}
        for slot, sid in zip(('hair', 'glasses', 'coat'), rounds):
            self.store.adopt_appearance_change(person, suggestions[slot]['id'], sid)
        for separator in ('、', '，'):
            for hair in ('短发', '棕色长发'):
                with self.subTest(separator=separator, hair=hair):
                    base = f'一位{hair}{separator}戴着眼镜的年轻女性，左眼下方有泪痣。'
                    self.store.edit_investigator(person, {'appearance': base})
                    shortened = base.replace('长发', '短发')
                    without_glasses = shortened.replace('戴着眼镜', '不戴眼镜')
                    self.assertEqual(self.store.portrait_appearance(person, rounds[0]), shortened)
                    self.assertEqual(self.store.portrait_appearance(person, rounds[1]), without_glasses)
                    self.assertEqual(self.store.portrait_appearance(person, rounds[2]),
                                     without_glasses.rstrip('。') + '；卡其色外套')
                    self.assertEqual(self.store.get_investigator(person)['appearance'], base)
        base = '一位短发、戴着眼镜的年轻女性，左眼下方有泪痣，穿灰色长风衣。'
        self.store.edit_investigator(person, {'appearance': base})
        self.assertEqual(self.store.portrait_appearance(person, rounds[2]),
                         base.replace('戴着眼镜', '不戴眼镜').replace('灰色长风衣', '卡其色外套'))

    def test_appearance_start_explains_same_day_and_missing_order(self):
        rounds = []
        for title, body in (('开场', '乔岚剪下长辫。'), ('后续', '乔岚走进旅店。')):
            raw = ('20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <KP>: ' + body).encode()
            sid = self.store.import_log(title + '.txt', raw)['id']
            self.store.edit_session(sid, {'title': title, 'module': '雾港', 'date': '2026-11-30'})
            rounds.append(sid)
        first, second = rounds
        person = self.store.get_session(first)['investigators'][0]['id']
        def suggestion():
            item, = self.store.get_investigator(person)['appearance_suggestions']
            return item
        item = suggestion()
        self.assertEqual([start['id'] for start in item['starts']], [first])
        self.assertIn('团次编号', item['start_hint'])
        with self.assertRaisesRegex(ValueError, '团次编号'):
            self.store.adopt_appearance_change(person, item['id'], second)
        for sid in rounds:
            self.store.edit_session(sid, {'date': ''})
        self.assertIn('团次编号', suggestion()['start_hint'])
        for sid, title in zip(rounds, ('第一团', '第二团')):
            self.store.edit_session(sid, {'title': title, 'date': '2026-11-30'})
        item = suggestion()
        self.assertEqual([start['id'] for start in item['starts']], rounds)
        self.assertFalse(item.get('start_hint'))
        self.store.adopt_appearance_change(person, item['id'], second)

    def test_log_appearance_recognizes_buzz_cut_and_modified_glasses(self):
        raw = '''20:00:00 <安澜>: 我扮演乔岚。
20:01:00 <KP>: 乔岚留着寸头，戴着黑色方框眼镜。
20:02:00 <KP>: 乔岚计划戴上红色圆框眼镜。
20:03:00 <KP>: 乔岚戴上白色方框眼镜的挂饰。
20:04:00 <KP>: 乔岚戴上红色圆框眼镜，才发现是别人的。
20:05:00 <KP>: 乔岚摘下黑色方框眼镜了。'''.encode()
        sid = self.store.import_log('第一团.txt', raw)['id']
        person = self.store.get_session(sid)['investigators'][0]['id']
        self.assertEqual(self.store.portrait_appearance(person, sid), '寸头；戴黑色方框眼镜')
        item, = self.store.get_investigator(person)['appearance_suggestions']
        self.assertEqual(item['summary'], '摘下眼镜')
        self.store.adopt_appearance_change(person, item['id'], sid)
        self.assertEqual(self.store.portrait_appearance(person, sid), '寸头；不戴眼镜')

    def test_colored_eye_patch_adoption_replaces_manual_trait_in_place(self):
        rounds = []
        for number, body in enumerate((
            '乔岚戴着一只白色眼罩。\n20:02:00 <KP>: 乔岚计划摘下白色眼罩。',
            '乔岚摘下眼罩。',
            '乔岚戴上一只深蓝色眼罩。\n20:02:00 <KP>: 乔岚摘下深蓝色眼罩上的别针。',
            '乔岚摘下深蓝色眼罩。',
        ), 1):
            raw = ('20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <KP>: ' + body).encode()
            sid = self.store.import_log(f'第{number}团.txt', raw)['id']
            self.store.edit_session(sid, {'module': '雾港'})
            rounds.append(sid)
        first, second, third, fourth = rounds
        person = self.store.get_session(first)['investigators'][0]['id']
        facts = self.store.portrait_appearance(person, first)
        base = '左眼戴着白色眼罩，左脸有疤。'
        self.store.edit_investigator(person, {'appearance': base})
        for item in self.store.get_investigator(person)['appearance_suggestions']:
            self.store.adopt_appearance_change(person, item['id'], item['source_session_id'])
        self.assertEqual(self.store.portrait_appearance(person, second), '左眼不戴眼罩，左脸有疤。')
        self.assertEqual(facts, '戴白色眼罩')
        self.assertEqual(self.store.portrait_appearance(person, first), base)
        self.assertEqual(self.store.portrait_appearance(person, third), '左眼戴深蓝色眼罩，左脸有疤。')
        self.assertEqual(self.store.portrait_appearance(person, fourth), '左眼不戴眼罩，左脸有疤。')
        adopted = self.store.get_investigator(person)['adopted_appearance_changes']
        self.assertCountEqual([item['source_session_id'] for item in adopted], rounds[1:])
        self.assertEqual(self.store.get_investigator(person)['appearance'], base)

    def test_log_glasses_recognize_frame_colors_and_materials(self):
        for frame in ('黑框', '金丝框', '金丝边圆框', '银边方框', '玳瑁框', '琥珀框', '透明框', '黑色方框'):
            with self.subTest(frame=frame):
                glasses = frame + '眼镜'
                messages = [{'line': i, 'id': i, 'role': 'keeper', 'text': '乔岚' + text}
                            for i, text in enumerate((
                                f'留着寸头，戴着一副{glasses}。',
                                f'戴上{glasses}的挂饰。',
                                f'打算戴上{glasses}。',
                                f'戴上{glasses}，才发现是别人的。',
                                f'戴上{glasses}。',
                                f'摘下{glasses}。',
                            ), 1)]
                facts, changes = observations(messages, 'round', {('乔岚', '安澜')}, set(), True, key)
                self.assertEqual(facts, {'hair': '寸头', 'glasses': '戴' + glasses})
                self.assertEqual([(item['ref'], item['value']) for item in changes.values()],
                                 [(5, '戴' + glasses), (6, '不戴眼镜')])

    def test_adopted_eyewear_preserves_other_words_and_applies_eye_side(self):
        rounds = []
        for number, body in enumerate((
            '乔岚留着寸头，左眼戴着白色眼罩。',
            '乔岚摘下眼镜。\n20:02:00 <KP>: 乔岚摘下左眼眼罩。',
            '乔岚右眼戴上一只深蓝色眼罩。',
        ), 1):
            raw = ('20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <KP>: ' + body).encode()
            sid = self.store.import_log(f'第{number}团.txt', raw)['id']
            self.store.edit_session(sid, {'module': '雾港'})
            rounds.append(sid)
        first, second, third = rounds
        person = self.store.get_session(first)['investigators'][0]['id']
        facts = self.store.portrait_appearance(person, first)
        suggestions = self.store.get_investigator(person)['appearance_suggestions']
        for item in suggestions:
            self.store.adopt_appearance_change(person, item['id'], item['source_session_id'])
        base = '一位短发，戴着黑框眼镜的年轻女性，戴着左眼眼罩，左脸有疤。'
        self.store.edit_investigator(person, {'appearance': base})
        self.assertEqual(self.store.portrait_appearance(person, second),
                         '一位短发，不戴眼镜的年轻女性，不戴眼罩，左脸有疤。')
        self.assertEqual(facts, '寸头；左眼戴白色眼罩')
        self.assertEqual(len(suggestions), 3)
        self.assertEqual(self.store.get_investigator(person)['appearance'], base)
        self.assertEqual(self.store.portrait_appearance(person, first), base)
        self.store.edit_investigator(person, {'appearance': '左眼戴着白色眼罩，左脸有疤，短发。'})
        self.assertEqual(self.store.portrait_appearance(person, third), '右眼戴深蓝色眼罩，左脸有疤，短发；不戴眼镜')

    def test_adopted_hair_is_appended_as_a_phrase_in_manual_appearance(self):
        raw = '20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <KP>: 乔岚剪下长辫。'.encode()
        sid = self.store.import_log('第一团.txt', raw)['id']
        person = self.store.get_session(sid)['investigators'][0]['id']
        self.store.edit_investigator(person, {'appearance': '左脸有疤，穿灰色长风衣。'})
        item, = self.store.get_investigator(person)['appearance_suggestions']
        self.store.adopt_appearance_change(person, item['id'], sid)
        self.assertEqual(self.store.portrait_appearance(person, sid), '左脸有疤，穿灰色长风衣；留短发')

    def test_portrait_forward_scope_preserves_manual_only_rounds_and_rejects_stale_plan(self):
        rounds = []
        for number in range(1, 6):
            raw = f'20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <安澜>: 片段 {number}。'.encode()
            rounds.append(self.store.import_log(f'第{number}团.txt', raw)['id'])
            self.store.edit_session(rounds[-1], {'module': '雾港'})
        person = self.store.get_session(rounds[0])['investigators'][0]['id']
        self.store.set_image(person, 'portrait', 'image/png', b'glasses')
        self.store.set_image(person, 'portrait', 'image/png', b'manual', session_id=rounds[3])
        plan = self.store.preview_portrait_scope(person, rounds[2])
        self.assertEqual([item['id'] for item in plan['changed']], [rounds[2], rounds[4]])
        self.assertEqual([item['id'] for item in plan['preserved']], [rounds[3]])
        self.store.edit_session(rounds[4], {'title': '第六团'})
        from archive.store import Busy
        with self.assertRaises(Busy):
            self.store.set_image(person, 'portrait', 'image/png', b'stale', session_id=rounds[2], scope='forward', scope_token=plan['token'])
        plan = self.store.preview_portrait_scope(person, rounds[2])
        self.store.set_image(person, 'portrait', 'image/png', b'patch', session_id=rounds[2], scope='forward', scope_token=plan['token'])
        self.assertEqual(self.store.get_image(person, 'portrait', session_id=rounds[3])['data'], b'manual')
        self.assertEqual(self.store.get_image(person, 'portrait', session_id=rounds[4])['data'], b'patch')

    def test_portrait_scope_does_not_rewrite_earlier_rounds_or_leak_single_round_images(self):
        def add(number):
            raw = f'20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <安澜>: 事件 {number}。'.encode()
            sid = self.store.import_log(f'第{number}团.txt', raw)['id']
            self.store.edit_session(sid, {'module': '雾港'})
            return sid

        first = add(1)
        person = self.store.get_session(first)['investigators'][0]['id']
        self.store.set_image(person, 'portrait', 'image/png', b'only first', session_id=first)
        second = add(2)
        self.assertIsNone(self.store.get_image(person, 'portrait', session_id=second))
        self.store.set_image(person, 'portrait', 'image/png', b'general')
        self.store.set_image(person, 'portrait', 'image/png', b'updated general')
        third = add(3)
        fourth = add(4)
        plan = self.store.preview_portrait_scope(person, fourth)
        self.assertEqual([item['id'] for item in plan['changed']], [fourth])
        self.store.set_image(person, 'portrait', 'image/png', b'patch', session_id=fourth,
                             scope='forward', scope_token=plan['token'])
        self.assertEqual(self.store.get_image(person, 'portrait', session_id=third)['data'], b'updated general')

    def test_portrait_scope_does_not_inherit_a_single_round_image_during_backfill(self):
        def add(number):
            raw = f'20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <安澜>: 事件 {number}。'.encode()
            sid = self.store.import_log(f'第{number}团.txt', raw)['id']
            self.store.edit_session(sid, {'module': '雾港'})
            return sid

        first, third = add(1), add(3)
        person = self.store.get_session(first)['investigators'][0]['id']
        self.store.set_image(person, 'portrait', 'image/png', b'only first', session_id=first)
        plan = self.store.preview_portrait_scope(person, third)
        self.store.set_image(person, 'portrait', 'image/png', b'patch', session_id=third,
                             scope='forward', scope_token=plan['token'])
        self.assertIsNone(self.store.get_image(person, 'portrait', session_id=add(2)))

    def test_merging_a_portrait_scope_keeps_the_target_archived_portrait(self):
        source_round = self.store.import_log('第三团.txt', '20:00:00 <安澜>: 我扮演乔岚。'.encode())['id']
        target_round = self.store.import_log('第四团.txt', '20:00:00 <艾澜>: 我扮演小艾。'.encode())['id']
        for sid in (source_round, target_round):
            self.store.edit_session(sid, {'module': '雾港'})
        source = self.store.get_session(source_round)['investigators'][0]['id']
        target = self.store.get_session(target_round)['investigators'][0]['id']
        self.store.set_image(target, 'portrait', 'image/png', b'target')
        plan = self.store.preview_portrait_scope(source, source_round)
        self.store.set_image(source, 'portrait', 'image/png', b'source', session_id=source_round,
                             scope='forward', scope_token=plan['token'])
        self.store.merge_investigators(source, target)
        self.assertEqual(self.store.get_image(target, 'portrait', session_id=target_round)['data'], b'target')
        self.assertEqual(self.store.get_image(target, 'portrait', session_id=source_round)['data'], b'source')

    def test_portrait_forward_rejects_unknown_modules_and_excludes_other_campaigns(self):
        from archive.store import Busy

        rounds = {}
        for title, date in (('甲一', '2026-01-10'), ('甲二', '2026-02-10'), ('乙', '2026-05-10')):
            raw = f'20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <安澜>: {title}。'.encode()
            rounds[title] = self.store.import_log(title + '.txt', raw)['id']
            self.store.edit_session(rounds[title], {'date': date})
        first, second, other = rounds.values()
        person = self.store.get_session(first)['investigators'][0]['id']
        self.store.set_image(person, 'portrait', 'image/png', b'white')
        with self.assertRaisesRegex(ValueError, '模组名称'):
            self.store.preview_portrait_scope(person, first)
        for placeholder in ('未知模组', '未知场景', '未命名', '未指定', '模组未知', '未知 模组', '未  命名模组'):
            with self.subTest(placeholder=placeholder):
                self.store.edit_session(first, {'module': placeholder})
                with self.assertRaisesRegex(ValueError, '模组名称'):
                    self.store.preview_portrait_scope(person, first)
        with self.assertRaisesRegex(ValueError, '模组名称'):
            self.store.set_image(person, 'portrait', 'image/png', b'black', session_id=first, scope='forward')
        for sid in (first, second):
            self.store.edit_session(sid, {'module': '雾港'})
        plan = self.store.preview_portrait_scope(person, first)
        self.assertEqual([item['id'] for item in plan['changed']], [first, second])
        self.assertEqual([item['id'] for item in plan['unnamed']], [other])
        self.store.edit_session(first, {'module': ' ＵＮＫＮＯＷＮ '})
        with self.assertRaises(Busy):
            self.store.set_image(person, 'portrait', 'image/png', b'black', session_id=first,
                                 scope='forward', scope_token=plan['token'])
        self.store.edit_session(first, {'module': '雾港'})
        self.store.edit_session(other, {'module': '远山'})
        plan = self.store.preview_portrait_scope(person, first)
        self.assertEqual(plan['unnamed'], [])
        self.store.set_image(person, 'portrait', 'image/png', b'black', session_id=first,
                             scope='forward', scope_token=plan['token'])
        self.assertEqual([self.store.get_image(person, 'portrait', session_id=sid)['data'] for sid in rounds.values()],
                         [b'black', b'black', b'white'])

    def test_edit_session_previews_portrait_changes_and_rechecks_confirmation(self):
        from archive.store import Busy

        raw = '20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <安澜>: '.encode()
        first, second = (self.store.import_log(f'第{number}团.txt', raw + str(number).encode())['id'] for number in (1, 2))
        person = self.store.get_session(first)['investigators'][0]['id']
        for sid in (first, second):
            self.store.edit_session(sid, {'module': '雾港'})
        self.store.set_image(person, 'portrait', 'image/png', b'white')
        white = self.store.get_investigator(person)['portrait_version_id']
        plan = self.store.preview_portrait_scope(person, first)
        self.store.set_image(person, 'portrait', 'image/png', b'black', session_id=first,
                             scope='forward', scope_token=plan['token'])
        black = self.store.get_investigator(person)['portrait_version_id']

        changes = {'module': '未知'}
        impact = self.store.preview_session_portrait_impact(second, changes)
        self.assertEqual([(p['investigator_id'], p['before'], p['after']) for p in impact['portraits']], [(person, black, white)])
        self.assertEqual(self.store.preview_session_portrait_impact(second, {'title': '补录'})['portraits'], impact['portraits'])
        self.assertEqual(self.store.get_image(person, 'portrait', session_id=second)['data'], b'black')
        self.store.assign_portrait(person, second, black)
        with self.assertRaises(Busy):
            self.store.edit_session(second, changes, portrait_impact_token=impact['token'])
        self.assertEqual(self.store.get_session(second)['module'], '雾港')
        self.assertEqual(self.store.preview_session_portrait_impact(second, changes)['portraits'], [])

        self.store.edit_session(first, changes, portrait_impact_token=self.store.preview_session_portrait_impact(first, changes)['token'])
        self.assertEqual(self.store.get_image(person, 'portrait', session_id=first)['data'], b'white')
        self.assertEqual(self.store.get_image(person, 'portrait', session_id=second)['data'], b'black')

    def test_renaming_a_portrait_anchor_with_the_same_fallback_keeps_its_rule(self):
        raw = '20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <安澜>: '.encode()
        first, second, third = (self.store.import_log(f'第{number}团.txt', raw + str(number).encode())['id']
                                for number in (1, 2, 3))
        person = self.store.get_session(first)['investigators'][0]['id']
        for sid in (first, second, third):
            self.store.edit_session(sid, {'module': '雾港'})
        self.store.set_image(person, 'portrait', 'image/png', b'red')
        self.store.complete_portrait(person, 'image/png', b'black', session_id=first, scope='auto')
        black = self.store.get_investigator(person)['portrait_version_id']
        plan = self.store.preview_portrait_scope(person, first, black)
        self.store.assign_portrait(person, first, black, scope='forward', scope_token=plan['token'])
        self.store.set_image(person, 'portrait', 'image/png', b'green', session_id=second)
        self.assertEqual(self.store.preview_session_portrait_impact(second, {'module': '远山'})['portraits'], [])
        changes = {'module': '远山'}
        impact = self.store.preview_session_portrait_impact(first, changes)
        self.assertEqual(impact['portraits'], [])
        self.assertEqual([(rule['investigator_id'], rule['module'], rule['mode'], rule['start_key'])
                          for rule in impact['retained_rules']], [(person, '雾港', 'number', '000000001')])
        self.assertEqual(self.store.preview_session_portrait_impact(first, {'title': '第一团（补记）'})['retained_rules'], [])
        self.assertEqual(self.store.preview_session_portrait_impact(first, {'title': '第四团'})['retained_rules'],
                         impact['retained_rules'])
        self.store.edit_session(first, changes, portrait_impact_token=impact['token'])
        for sid, expected in ((first, b'black'), (second, b'green'), (third, b'black')):
            self.assertEqual(self.store.get_image(person, 'portrait', session_id=sid)['data'], expected)
        self.store.delete_session(first)
        self.assertEqual(self.store.get_image(person, 'portrait', session_id=third)['data'], b'black')

    def test_upgrade_discards_unnamed_portrait_rules_without_losing_manual_pins(self):
        rounds = []
        for number in range(1, 7):
            raw = f'20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <安澜>: 事件 {number}。'.encode()
            rounds.append(self.store.import_log(f'第{number}团.txt', raw)['id'])
        first, second, manual, named, other, placeholder = rounds
        person = self.store.get_session(first)['investigators'][0]['id']
        self.store.edit_session(named, {'module': '雾港'})
        self.store.edit_session(placeholder, {'module': '未  命名模组'})
        self.store.set_image(person, 'portrait', 'image/png', b'white')
        baseline = self.store.get_investigator(person)['portrait_version_id']
        self.store.set_image(person, 'portrait', 'image/png', b'black', session_id=first)
        with self.store.connect() as db:
            version = db.execute('SELECT id FROM portrait_versions WHERE is_current=1').fetchone()[0]
            db.execute('UPDATE session_portraits SET version_id=? WHERE session_id=?', (baseline, first))
            db.execute('DELETE FROM portrait_manual_pins WHERE session_id=?', (first,))
            db.executemany('INSERT INTO portrait_effects VALUES (?,?,?,?,?,?,?,?)', [
                (person, '', 'number', '000000001', first, '2026-12-03', version, baseline),
                (person, '', 'number', '000000002', first, '2026-12-03', baseline, baseline),
                (person, '', 'number', '000000003', manual, '2026-12-03', version, baseline),
                (person, '', 'number', '000000004', named, '2026-12-03', version, baseline),
                (person, '', 'number', '000000005', None, '2026-12-03', version, baseline),
                (person, '未 命名模组', 'number', '000000006', placeholder, '2026-12-03', version, baseline),
                (person, '雾港', 'number', '000000004', named, '2026-12-03', version, baseline),
            ])
        self.store.set_image(person, 'portrait', 'image/png', b'gray', session_id=manual)
        restored = Store(Path(self.tmp.name) / 'restored')
        restored.restore(self.store.backup())
        reopened = Store(Path(self.tmp.name))
        for archive in (restored, reopened):
            with archive.connect() as db:
                self.assertEqual([r['module'] for r in db.execute('SELECT module FROM portrait_effects')], ['雾港'])
            self.assertEqual([archive.get_image(person, 'portrait', session_id=sid)['data'] for sid in rounds],
                             [b'black', b'white', b'gray', b'black', b'white', b'black'])

    def test_automatic_portrait_reuse_respects_scoped_current_version(self):
        raw = '20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <安澜>: '.encode()
        start = self.store.import_log('第一团.txt', raw + b'1')['id']
        person = self.store.get_session(start)['investigators'][0]['id']
        self.store.edit_session(start, {'module': '雾港'})
        plan = self.store.preview_portrait_scope(person, start)
        self.store.set_image(person, 'portrait', 'image/png', b'black', session_id=start,
                             scope='forward', scope_token=plan['token'])
        later = self.store.import_log('第二团.txt', raw + b'2')['id']
        self.store.edit_session(later, {'module': '雾港'})
        other = self.store.import_log('无关团次.txt', raw + b'3')['id']
        for sid in (later, other):
            self.assertFalse(self.store.queue_portrait(person, session_id=sid, scope='auto', reuse_existing=True))
        self.assertEqual(self.store.get_image(person, 'portrait', session_id=later)['data'], b'black')
        self.assertIsNone(self.store.get_image(person, 'portrait', session_id=other))
        self.assertFalse(self.store.queue_portrait(person, session_id=other, scope='auto', reuse_existing=True, reuse_scoped=True))
        self.assertEqual(self.store.get_image(person, 'portrait', session_id=other)['data'], b'black')

    def test_default_portrait_fills_empty_round_once_and_repairs_existing_p6_pins(self):
        raw = '20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <安澜>: 你们看到了钟楼。'.encode()
        session = self.store.import_log('旧团.txt', raw)['id']
        person = self.store.get_session(session)['investigators'][0]['id']
        self.store.set_image(person, 'portrait', 'image/png', b'first portrait')
        first = self.store.get_investigator(person)['portrait_version_id']
        self.assertEqual(self.store.get_image(person, 'portrait', session_id=session)['data'], b'first portrait')
        self.store.complete_portrait(person, 'image/png', b'new current')
        self.assertEqual(self.store.get_image(person, 'portrait', session_id=session)['data'], b'first portrait')
        with self.store.connect() as db:
            db.execute('UPDATE session_portraits SET version_id=NULL')
            db.execute('DROP TABLE portrait_sources')
        reopened = Store(Path(self.tmp.name))
        self.assertEqual(reopened.get_investigator(person)['portrait_assignments'][session], first)
        self.assertEqual(reopened.get_image(person, 'portrait')['data'], b'new current')
        with self.assertRaisesRegex(ValueError, '参加过'):
            reopened.complete_portrait(person, 'image/png', b'invalid', session_id='missing')
        self.assertEqual(len(reopened.get_investigator(person)['portrait_versions']), 2)

    def test_legacy_portraits_keep_their_baseline_on_restore_and_reanalysis(self):
        raw = '20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <安澜>: 你们看到了钟楼。'.encode()
        session = self.store.import_log('旧团.txt', raw)['id']
        person = self.store.get_session(session)['investigators'][0]['id']
        old = self.store.backup()
        output = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(old)) as archive, sqlite3.connect(':memory:') as legacy:
            legacy.deserialize(archive.read('archive.sqlite3'))
            legacy.execute('DROP TABLE portrait_manual_pins')
            legacy.execute('DROP TABLE portrait_effects')
            legacy.execute('DROP TABLE portrait_sources')
            legacy.execute('DROP TABLE session_portraits')
            legacy.execute('DROP TABLE portrait_versions')
            legacy.execute('INSERT INTO images VALUES (?,?,?,?)', (person, 'portrait', 'image/png', b'legacy portrait'))
            legacy.commit()
            with zipfile.ZipFile(output, 'w') as backup:
                backup.writestr('archive.sqlite3', legacy.serialize())
        self.store.restore(output.getvalue())
        baseline, = self.store.get_investigator(person)['portrait_versions']
        self.assertEqual(baseline['origin'], 'legacy')
        self.assertIsNone(baseline['session_id'])
        self.store.set_image(person, 'portrait', 'image/png', b'new portrait')
        self.store.complete_analysis(session, {'summary': '重跑后的整理'})
        self.store = Store(Path(self.tmp.name))
        self.assertEqual(self.store.get_image(person, 'portrait')['data'], b'new portrait')
        self.assertEqual(self.store.get_image(person, 'portrait', session_id=session)['data'], b'legacy portrait')

    def test_deleted_source_portrait_can_be_reused_and_unreferenced_versions_can_be_removed(self):
        raw = '20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <安澜>: '.encode()
        first = self.store.import_log('第一团.txt', raw + '出城。'.encode())['id']
        second = self.store.import_log('第二团.txt', raw + '到达钟楼。'.encode())['id']
        person = self.store.get_session(first)['investigators'][0]['id']
        self.store.set_image(person, 'portrait', 'image/png', b'first portrait', session_id=first)
        original = self.store.get_investigator(person)['portrait_version_id']
        self.store.set_image(person, 'portrait', 'image/png', b'unused portrait', session_id=second)
        unused = self.store.get_investigator(person)['portrait_version_id']
        self.store.delete_session(first)
        self.store.assign_portrait(person, second, original)
        self.assertEqual(self.store.get_image(person, 'portrait', session_id=second)['data'], b'first portrait')
        old = next(item for item in self.store.get_investigator(person)['portrait_versions'] if item['id'] == original)
        self.assertIsNone(old['session_id'])
        self.assertEqual(old['session_title'], '第一团')
        with self.assertRaisesRegex(ValueError, '采用'):
            self.store.delete_portrait_version(person, original)
        with self.assertRaisesRegex(ValueError, '当前画像'):
            self.store.delete_portrait_version(person, unused)
        self.store.complete_portrait(person, 'image/png', b'new current')
        self.store.delete_portrait_version(person, unused)
        self.assertIsNone(self.store.get_image(person, 'portrait', version_id=unused))

    def test_merging_investigators_preserves_their_round_portraits_and_current_metadata(self):
        def create(name, speaker):
            raw = f'20:00:00 <{speaker}>: 我扮演{name}。\n20:01:00 <{speaker}>: 进入了旅馆。'.encode()
            session = self.store.import_log(name + '.txt', raw)['id']
            return session, self.store.get_session(session)['investigators'][0]['id']

        old_round, source = create('乔岚', '小乔')
        new_round, target = create('艾澜', '小艾')
        vacant = self.store.import_log('未配图.txt', '20:00:00 <小乔>: 我扮演乔岚。\n20:01:00 <小乔>: 走入钟楼。'.encode())['id']
        self.store.complete_portrait(source, 'image/png', b'old', session_id=old_round,
                                     portrait_prompt='旧画像提示', creative_appearance='旧画像风格')
        self.store.set_image(target, 'portrait', 'image/png', b'new')
        merged = self.store.merge_investigators(source, target)
        self.assertEqual(len(merged['portrait_versions']), 2)
        self.assertEqual(merged['portrait_prompt'], '')
        self.assertEqual(self.store.get_image(target, 'portrait')['data'], b'new')
        self.assertEqual(self.store.get_image(target, 'portrait', session_id=old_round)['data'], b'old')
        self.assertEqual(self.store.get_image(target, 'portrait', session_id=new_round)['data'], b'new')
        archive = self.store.backup()
        self.store.restore(archive)
        self.store = Store(Path(self.tmp.name))
        self.assertIsNone(self.store.get_image(target, 'portrait', session_id=vacant))

    def test_version_is_removable_after_reanalysis_detaches_the_investigator(self):
        raw = 'KP: 乔岚走进旅馆。'.encode()
        session = self.store.import_log('待整理.txt', raw)['id']
        person, = self.store.complete_analysis(session, {'investigators': [{'name': '乔岚', 'player': '青木', 'refs': [1]}]})
        self.store.set_image(person, 'portrait', 'image/png', b'previous', session_id=session)
        previous = self.store.get_investigator(person)['portrait_version_id']
        self.store.set_image(person, 'portrait', 'image/png', b'current')
        self.store.complete_analysis(session, {'investigators': []})
        self.assertEqual(self.store.get_investigator(person)['portrait_assignments'], {})
        old = next(version for version in self.store.get_investigator(person)['portrait_versions'] if version['id'] == previous)
        self.assertFalse(old['is_assigned'])
        self.store.delete_portrait_version(person, previous)
        reappeared, = self.store.complete_analysis(session, {
            'investigators': [{'name': '乔岚', 'player': '青木', 'refs': [1]}],
        })
        self.assertEqual(reappeared, person)
        self.assertEqual(self.store.get_image(person, 'portrait', session_id=session)['data'], b'current')

    def test_backup_rejects_an_archive_over_the_restore_limit(self):
        with patch('archive.store.MAX_BACKUP', 1):
            with self.assertRaisesRegex(ValueError, '无法生成可恢复的 ZIP'):
                self.store.backup()

    def test_backup_compacts_free_pages_after_deleting_unused_portrait(self):
        log = '20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <安澜>: 进入钟楼。'.encode()
        session = self.store.import_log('整理档案.txt', log)['id']
        person = self.store.get_session(session)['investigators'][0]['id']
        self.store.set_image(person, 'portrait', 'image/png', b'round portrait')
        self.store.set_image(person, 'portrait', 'image/png', b'x' * (300 * 1024))
        unused = self.store.get_investigator(person)['portrait_version_id']
        self.store.set_image(person, 'portrait', 'image/png', b'current portrait')
        self.store.delete_portrait_version(person, unused)
        original_bytes = self.store.path.stat().st_size
        self.assertGreater(original_bytes, 200 * 1024)
        with patch('archive.store.MAX_BACKUP', 200 * 1024):
            backup = self.store.backup()
            self.assertEqual(self.store.path.stat().st_size, original_bytes)
            self.store.restore(backup)
        self.assertEqual(self.store.get_image(person, 'portrait', session_id=session)['data'], b'round portrait')
        self.assertEqual(self.store.get_image(person, 'portrait')['data'], b'current portrait')

    def test_cumulative_import_uses_longest_snapshot_after_upgrade_and_restore(self):
        original = 'KP: 钟楼的灯亮了。\nKP: 门开了。\n'
        second = original + 'KP: 从地下室传来铃声。\n'
        third = second + 'KP: 窗外开始下雨。\n'
        self.store.import_log('同团.txt', original.encode())
        continued = self.store.import_log('同团.txt', second.encode())['id']
        self.store.complete_analysis(continued, {'events': [{'text': '听到铃声', 'refs': [1]}]})
        with self.store.connect() as db:
            db.execute('PRAGMA user_version=6')
        self.store = Store(Path(self.tmp.name))
        before = self.store.get_session(continued)
        self.assertEqual([message['text'] for message in before['messages']], ['从地下室传来铃声。'])
        self.assertEqual(before['events'][0]['refs'], [1])
        self.assertEqual(self.store.raw(continued), second.encode())
        restored = Store(Path(self.tmp.name) / 'restored')
        restored.restore(self.store.backup())
        self.assertEqual(restored.get_session(continued)['continuation'], before['continuation'])
        last = restored.import_log('改名的累计日志.txt', third.encode())
        self.assertEqual(last['continuation'], {'from_session_id': continued, 'skipped_messages': 3})
        self.assertEqual([message['text'] for message in restored.get_session(last['id'])['messages']], ['窗外开始下雨。'])

    def test_cumulative_import_keeps_files_with_changes_to_existing_messages(self):
        original = '守密人(QQ:10000) 2026-11-30 20:00:00\n门边有一盏灯。'
        self.store.import_log('同团.txt', original.encode())
        for added in ('\n你们听到门外有人。', '是坏的。'):
            with self.subTest(added=added):
                full = original + added + '\n\n守密人(QQ:10000) 2026-11-30 20:01:00\n你们决定继续。'
                new = self.store.import_log('同团.txt', full.encode())
                self.assertNotIn('continuation', new)
                archived = self.store.get_session(new['id'])
                texts = [message['text'] for message in archived['messages']]
                self.assertEqual(texts, ['门边有一盏灯。' + added, '你们决定继续。'])
                self.assertEqual(any('无法确认新增内容' in warning for warning in archived['warnings']), added.startswith('\n'))

    def test_cumulative_import_does_not_skip_a_deleted_prefix(self):
        original = 'KP: 旧日志的第一句。\n'
        second = original + 'KP: 续导的第一句。\n'
        first = self.store.import_log('累计.txt', original.encode())['id']
        self.store.import_log('累计.txt', second.encode())
        self.store.delete_session(first)
        self.store.restore(self.store.backup())
        newest = second + 'KP: 又一次续导。\n'
        added = self.store.import_log('累计.txt', newest.encode())
        self.assertNotIn('continuation', added)
        archived = self.store.get_session(added['id'])
        self.assertEqual([message['text'] for message in archived['messages']],
                         ['旧日志的第一句。', '续导的第一句。', '又一次续导。'])

    def test_cumulative_import_resumes_at_a_qq_header_after_blank_lines(self):
        original = '守密人(QQ:10000) 2026-11-30 20:00:00\r\n钟楼的灯亮了。\r\n外面传来脚步。\r\n\r\n'
        first = self.store.import_log('累计.txt', original.encode('gb18030'))['id']
        cumulative = original + '守密人(QQ:10000) 2026-12-01 20:01:00\r\n门开了。\r\n里面没有人。'
        result = self.store.import_log('累计新文件.txt', cumulative.encode('utf-16'))
        self.assertEqual(result['continuation'], {'from_session_id': first, 'skipped_messages': 1})
        archived = self.store.get_session(result['id'])
        message, = archived['messages']
        self.assertEqual((message['id'], message['line'], message['text']), (1, 5, '门开了。\n里面没有人。'))
        self.assertEqual(archived['date'], '2026-12-01')

    def test_legacy_import_upgrades_its_index_and_digest_while_preserving_existing_references(self):
        raw = '20:01:00 <<守密人>>: 门外传来铃声。\n续行。'.encode()
        protected_raw = raw.replace('铃'.encode(), '风'.encode())
        safe = self.store.import_log('未分析.txt', raw)['id']
        protected = self.store.import_log('已分析.txt', protected_raw)['id']
        self.store.complete_analysis(protected, {'events': [{'text': '有引用的卷宗', 'refs': [2]}]})
        for identifier, content in ((safe, raw), (protected, protected_raw)):
            old = {'encoding': 'utf-8', 'warnings': [], 'messages': [
                {'id': 1, 'line': 1, 'text': '旧表头', 'speaker': '20', 'kind': 'story', 'role': 'unknown', 'time': ''},
                {'id': 2, 'line': 2, 'text': '续行。', 'speaker': '', 'kind': 'unknown', 'role': 'unknown', 'time': ''},
            ]}
            with self.store.connect() as db:
                db.execute('PRAGMA user_version=0')
                db.execute('UPDATE sessions SET digest=?,parsed=?,messages_count=2 WHERE id=?',
                           (hashlib.sha256(content).hexdigest(), json.dumps(old), identifier))
        restarted = Store(Path(self.tmp.name))
        self.assertEqual(restarted.get_session(safe)['messages'][0]['speaker'], '守密人')
        self.assertEqual(restarted.get_session(safe)['parse_quality']['speakers'], 1)
        self.assertEqual(restarted.raw(safe), raw)
        self.assertEqual(restarted.import_log('转码.txt', raw.decode().encode('utf-16'))['id'], safe)
        self.assertEqual(restarted.get_session(protected)['messages'][1]['text'], '续行。')
        self.assertEqual(restarted.get_session(protected)['events'][0]['refs'], [2])

    def test_upgrade_split_remaps_story_references_and_removes_old_ooc_quote(self):
        raw = ('20:01:00 <青木>: 我扮演渡舟。\n（我去接电话）\n我回到车站。\n'
               '20:02:00 <<守密人>>: 站台上的灯亮了。').encode()
        sid = self.store.import_log('分段.txt', raw)['id']
        old = self.store.get_session(sid)
        before = [
            {'id': 1, 'line': 1, 'speaker': '青木', 'time': '20:01:00', 'role': 'player', 'kind': 'story',
             'text': '我扮演渡舟。\n（我去接电话）\n我回到车站。'},
            {'id': 2, 'line': 4, 'speaker': '守密人', 'time': '20:02:00', 'role': 'keeper', 'kind': 'story',
             'text': '站台上的灯亮了。'},
        ]
        with self.store.connect() as db:
            db.execute('PRAGMA user_version=3')
            db.execute('UPDATE sessions SET parsed=?,messages_count=2 WHERE id=?', (json.dumps({
                'messages': before, 'encoding': old['encoding'], 'warnings': [], 'quality': {'format': 'angle'},
            }), sid))
        character, = self.store.complete_analysis(sid, {
            'events': [{'text': '灯亮了', 'refs': [2]}],
            'quotes': [{'text': '我去接电话', 'refs': [1]}, {'text': '我回到车站。', 'refs': [1]}],
            'investigators': [{'name': '渡舟', 'player': '青木', 'occupation': '记者', 'refs': [2]}],
        })
        restarted = Store(Path(self.tmp.name))
        session = restarted.get_session(sid)
        self.assertEqual([item['line'] for item in session['messages']], [1, 2, 3, 4])
        self.assertEqual(session['events'][0]['refs'], [4])
        self.assertEqual(session['quotes'], [{'text': '我回到车站。', 'refs': [3]}])
        self.assertEqual(restarted.get_investigator(character)['field_sources']['occupation']['refs'], [4])
        self.assertTrue(session['review_note'])
        self.assertEqual(restarted.raw(sid), raw)

    def test_explicit_card_links_to_investigator_without_model_and_survives_analysis(self):
        raw = ('20:01:00 <长灯>: <渡舟>的个人属性为:\n'
               '力量:50 敏捷:70 体质:60 体型:60\n'
               '外貌:50 智力:70 意志:60 教育:60\n'
               '理智:58/99 生命:12/12 侦查:74').encode()
        session = self.store.import_log('人物卡片.txt', raw)['id']
        view = self.store.get_session(session)
        self.assertEqual(view['investigators'][0]['name'], '渡舟')
        identifier = view['investigators'][0]['id']
        cards = view['investigators'][0]['appearance_record']['character_cards']
        self.assertEqual(cards[0]['values']['理智'], {'value': 58, 'max': 99})
        self.assertEqual(cards[0]['refs'], [1])
        ids = self.store.complete_analysis(session, {'investigators': [{'name': '渡舟', 'player': '青木', 'refs': [1]}]})
        self.assertEqual(ids, [identifier])
        detail = self.store.get_investigator(identifier)
        self.assertEqual(detail['experiences'][0]['character_cards'][0]['values']['侦查'], 74)

    def test_upgrade_split_keeps_a_profile_name_sourced_from_a_dice_card(self):
        raw = ('20:01:00 <<守密人>>: 门打开了。\n（请稍等）\n接下来听见钟声。\n'
               '20:02:00 <骰娘>: <渡舟>的个人属性为:\n'
               '力量:50 敏捷:70 体质:60 体型:60').encode()
        identifier = self.store.import_log('人物卡引用.txt', raw)['id']
        current = self.store.get_session(identifier)
        first, note, tail, card = current['messages']
        person, = current['investigators']
        previous = {'messages': [{**first, 'text': '\n'.join(x['text'] for x in (first, note, tail))},
                                 {**card, 'id': 2, 'kind': 'dice'}],
                    'encoding': current['encoding'], 'warnings': [], 'quality': {'format': 'angle'}}
        with self.store.connect() as db:
            db.execute('PRAGMA user_version=3')
            db.execute('UPDATE sessions SET parsed=?,messages_count=2 WHERE id=?', (json.dumps(previous), identifier))
            db.execute("UPDATE investigators SET profile=json_set(profile, '$.field_sources.name.refs', json('[2]')) WHERE id=?",
                       (person['id'],))
        restarted = Store(Path(self.tmp.name))
        self.assertEqual(restarted.get_investigator(person['id'])['field_sources']['name']['refs'], [4])

    def test_edited_profile_survives_new_dossier_and_backup_restore(self):
        one = self.store.demo()[0]['id']
        character = self.store.get_session(one)['investigators'][0]
        self.store.edit_investigator(character['id'], {'occupation': '档案员'})
        backup = self.store.backup()
        with zipfile.ZipFile(io.BytesIO(backup)) as archive:
            self.assertEqual(archive.namelist(), ['archive.sqlite3'])
        self.store.delete_session(one)
        self.store.restore(backup)
        restored = self.store.get_investigator(character['id'])
        self.assertEqual(restored['occupation'], '档案员')
        self.assertEqual(len(restored['experiences']), 2)
        self.assertTrue(self.store.get_session(one)['events'][0]['refs'])

    def test_retry_preserves_successful_chunks_and_reset_clears_them(self):
        session = self.store.import_log('团次.txt', b'KP: Good evening.')['id']
        self.store.queue_analysis(session)
        self.store.checkpoint(session, 0, {'usage': {'total_tokens': 10}})
        self.store.fail_analysis(session, '模型暂不可用')
        self.store.queue_analysis(session)
        self.assertEqual(self.store.checkpoints(session)[0]['usage']['total_tokens'], 10)
        self.store.fail_analysis(session, '模型暂不可用')
        self.store.queue_analysis(session, reset=True)
        self.assertEqual(self.store.checkpoints(session), {})

    def test_current_status_and_experience_order_use_session_dates(self):
        newer = self.store.import_log('new.txt', '甲: 晚场。'.encode())['id']
        older = self.store.import_log('old.txt', '甲: 早场。'.encode())['id']
        person = {'name': '甲', 'player': '玩家', 'refs': [1]}
        ids = self.store.complete_analysis(newer, {'date': '2026-11-27', 'investigators': [{**person, 'status': '死亡'}]})
        self.store.complete_analysis(older, {'date': '2026-11-20', 'investigators': [{**person, 'status': '存活'}]})
        detail = self.store.get_investigator(ids[0])
        self.assertEqual(detail['status'], '死亡')
        self.assertEqual([run['session_id'] for run in detail['experiences']], [newer, older])

    def test_manual_summary_has_no_unrelated_sources_after_reanalysis(self):
        identifier = self.store.import_log('卷宗.txt', 'KP: 原文。'.encode())['id']
        analysis = {'summary': '原文摘要', 'sources': {'summary': [1]}}
        self.store.complete_analysis(identifier, analysis)
        saved = self.store.edit_session(identifier, {'summary': '手动摘要'})
        self.assertNotIn('summary', saved['sources'])
        self.store.complete_analysis(identifier, analysis)
        current = self.store.get_session(identifier)
        self.assertEqual(current['summary'], '手动摘要')
        self.assertNotIn('summary', current['sources'])
        self.assertEqual(analysis['sources'], {'summary': [1]})

    def test_restore_rejects_readable_sqlite_with_malformed_records(self):
        identifier = self.store.import_log('卷宗.txt', 'KP: 原文。'.encode())['id']
        with zipfile.ZipFile(io.BytesIO(self.store.backup())) as backup:
            database = backup.read('archive.sqlite3')
        candidate = sqlite3.connect(':memory:')
        self.addCleanup(candidate.close)
        candidate.deserialize(database)
        candidate.execute("UPDATE sessions SET parsed='{}'")
        candidate.commit()
        tampered = io.BytesIO()
        with zipfile.ZipFile(tampered, 'w') as backup:
            backup.writestr('archive.sqlite3', candidate.serialize())
        with self.assertRaises(ValueError):
            self.store.restore(tampered.getvalue())
        self.assertEqual(self.store.get_session(identifier)['messages_count'], 1)


if __name__ == '__main__':
    unittest.main()
