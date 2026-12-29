from base64 import b64decode
import json
import tempfile
import unittest
from pathlib import Path

from archive.store import Store, encode


class ProgressionTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = Store(Path(self.directory.name))

    def add(self, title):
        text = f'20:10:00 <青木>: 我扮演渡舟。{title}'
        return self.store.import_log(title + '.txt', text.encode())['id']

    def draft(self, title, date, occupation, bio):
        return {'title': title, 'date': date, 'investigators': [{'name': '渡舟', 'player': '青木', 'refs': [1],
                 'occupation': occupation, 'bio': bio, 'experience': title}]}

    def test_explicit_recurrence_links_before_analysis_and_survives_missing_model_entries(self):
        first = self.add('旧车站')
        second = self.add('码头')
        first_id = self.store.get_session(first)['investigators'][0]['id']
        self.assertEqual(self.store.get_session(second)['investigators'][0]['id'], first_id)
        self.store.complete_analysis(second, {'title': '码头', 'date': '2026-11-11', 'investigators': []})
        self.assertEqual(self.store.get_session(second)['investigators'][0]['id'], first_id)
        self.assertEqual(len(self.store.get_investigator(first_id)['experiences']), 2)

    def test_observations_follow_session_dates_and_adoption_keeps_its_source(self):
        later = self.add('码头')
        earlier = self.add('旧车站')
        identifier = self.store.complete_analysis(later, self.draft('码头', '2026-11-11', '调查员', '开始调查码头。'))[0]
        self.store.complete_analysis(earlier, self.draft('旧车站', '2026-11-04', '记者', '在地方报社工作。'))
        before = self.store.get_investigator(identifier)
        self.assertEqual(before['bio'], '开始调查码头。')
        occupation = next(item for item in before['profile_history'] if item['field'] == 'occupation')
        self.assertEqual([(entry['session_id'], entry['value']) for entry in occupation['observations']],
                         [(later, '调查员'), (earlier, '记者')])
        edited = self.store.adopt_investigator_field(identifier, earlier, 'occupation')
        self.assertEqual(edited['occupation'], '记者')
        self.assertEqual(edited['field_sources']['occupation'], {'session_id': earlier, 'refs': [1]})
        self.store.complete_analysis(later, self.draft('码头', '2026-11-11', '侦探', '仍在调查码头。'))
        after = self.store.get_investigator(identifier)
        self.assertEqual(after['occupation'], '记者')
        self.assertEqual(after['bio'], '仍在调查码头。')
        changes = next(item for item in after['profile_history'] if item['field'] == 'occupation')
        self.assertEqual([item['value'] for item in changes['observations']], ['侦探', '记者'])
        self.assertEqual(len(after['experiences']), 2)

    def test_same_character_name_shares_an_archive_with_two_sourced_players(self):
        raw = ('20:10:00 <青木>: 我扮演渡舟。\n20:11:00 <长灯>: 我扮演渡舟。\n'
               '20:12:00 <青木>: HP从12降至10。\n'
               '20:13:00 <骰娘>: <渡舟>的属性变化：HP从10降至5。').encode()
        identifier = self.store.import_log('同名.txt', raw)['id']
        self.store.complete_analysis(identifier, {'investigators': [{'name': '渡舟', 'refs': [1, 2]}]})
        person, = self.store.get_session(identifier)['investigators']
        appearance = person['appearance_record']
        self.assertEqual(appearance['_dossier_identities'], [['渡舟', '青木'], ['渡舟', '长灯']])
        self.assertEqual(appearance['hp'], {'delta': -2, 'value': 10, 'refs': [3]})

    def test_same_character_name_reuses_the_archive_across_modules_without_player(self):
        def session(filename, module):
            file = self.store.import_log(filename + '.txt', f'KP: 渡舟在{filename}整理线索。'.encode())['id']
            person = self.store.complete_analysis(file, {'module': module, 'investigators': [{'name': '渡舟', 'refs': [1]}]})[0]
            return file, person

        first, person = session('车站', '旧名')
        self.store.edit_session(first, {'module': '新名'})
        self.assertEqual(session('树林', '旧名')[1], person)
        self.assertEqual(session('渡口', '新名')[1], person)

    def test_one_player_declaration_carries_over_to_their_later_log(self):
        first = self.add('旧车站')
        role, = self.store.get_session(first)['investigators']
        log = '<<青木>>: #在码头打开地图。\n<<KP>>: 你们找到了方向。'.encode()
        later = self.store.import_log('后续团.txt', log)['id']
        self.assertEqual([p['id'] for p in self.store.get_session(later)['investigators']], [role['id']])
        self.assertEqual(self.store.complete_analysis(later, {'investigators': []}), [role['id']])
        self.assertEqual(len(self.store.get_investigator(role['id'])['sessions']), 2)

    def test_prior_declaration_is_only_reused_when_the_player_has_one_role(self):
        self.add('旧车站')
        raw = '20:10:00 <青木>: 我扮演白榆。'.encode()
        self.store.import_log('另一个角色.txt', raw)
        new = self.store.import_log('没有声明.txt', '20:10:00 <青木>: #走进车站。'.encode())['id']
        self.assertEqual(self.store.get_session(new)['investigators'], [])

    def test_current_sourced_role_overrides_the_speakers_earlier_declaration(self):
        self.add('旧车站')
        raw = '<<青木>>: “白榆是我在这座城用的名字。”'.encode()
        new = self.store.import_log('城内.txt', raw)['id']
        self.store.complete_analysis(new, {'investigators': [{'name': '白榆', 'player': '青木', 'refs': [1]}]})
        self.assertEqual([p['name'] for p in self.store.get_session(new)['investigators']], ['白榆'])

    def test_editing_current_bio_back_to_its_first_value_locks_that_choice(self):
        first, second = self.add('树林'), self.add('渡口')
        identifier = self.store.complete_analysis(first, self.draft('树林', '2026-11-04', '记者', '最早的记载。'))[0]
        self.store.complete_analysis(second, self.draft('渡口', '2026-11-11', '记者', '最新的记载。'))
        profile = self.store.edit_investigator(identifier, {'bio': '最早的记载。'})
        self.assertEqual(profile['bio'], '最早的记载。')
        self.assertNotIn('bio', profile['field_sources'])

    def test_disagreeing_model_player_does_not_donate_facts_to_explicit_actor(self):
        session = self.add('树林')
        self.store.complete_analysis(session, {'investigators': [
            {'name': '渡舟', 'player': '另一玩家', 'occupation': '药剂师', 'refs': [1]},
        ]})
        roster = self.store.get_session(session)['investigators']
        self.assertEqual(len(roster), 1)
        self.assertEqual(roster[0]['player'], '青木')
        self.assertFalse(roster[0].get('occupation'))

    def test_unowned_hp_from_a_like_named_speaker_does_not_affect_role(self):
        raw = '20:10:00 <青木>: 我扮演渡舟。\n20:12:00 <渡舟>: HP损失4。'.encode()
        session = self.store.import_log('同昵称.txt', raw)['id']
        person = self.store.get_session(session)['investigators'][0]
        self.assertNotIn('hp', person['appearance_record'])

    def test_imported_transcript_date_orders_linked_sessions_without_a_model(self):
        for date in ('2026-11-21', '2026-11-04'):
            raw = f'青木(QQ:19) {date} 20:10:00\n我扮演渡舟。\n'.encode()
            session = self.store.import_log(date + '.txt', raw)['id']
        identifier = self.store.get_session(session)['investigators'][0]['id']
        sessions = self.store.get_investigator(identifier)['sessions']
        self.assertEqual([item['date'] for item in sessions], ['2026-11-21', '2026-11-04'])

    def test_merge_keeps_target_current_bio_when_source_locks_a_different_value(self):
        first, second = self.add('树林'), self.add('渡口')
        kept = self.store.complete_analysis(first, self.draft('树林', '2026-11-04', '记者', '旧记载。'))[0]
        self.store.complete_analysis(second, self.draft('渡口', '2026-11-11', '记者', '最新记载。'))
        third = self.store.import_log('其他化名.txt', '20:10:00 <青木>: 我扮演别名。'.encode())['id']
        source = self.store.get_session(third)['investigators'][0]['id']
        self.store.edit_investigator(source, {'bio': '来源档案手动设定。'})
        self.assertEqual(self.store.merge_investigators(source, kept)['bio'], '最新记载。')

    def test_renaming_to_the_same_name_joins_rounds_immediately(self):
        first = self.add('树林')
        second = self.store.import_log('渡口.txt', '20:10:00 <长灯>: 我扮演白榆。'.encode())['id']
        edited, = self.store.get_session(second)['investigators']
        result = self.store.edit_investigator(edited['id'], {'name': '渡舟'})
        self.assertEqual({round['id'] for round in result['sessions']}, {first, second})
        self.assertEqual(len(self.store.library()['investigators']), 1)

    def test_reanalysis_prefers_exact_player_over_its_previous_unowned_link(self):
        old = self.store.import_log('旧次.txt', 'KP: 渡舟在整理档案。'.encode())['id']
        self.store.complete_analysis(old, {'investigators': [{'name': '渡舟', 'refs': [1]}]})
        previous_id, = self.store.complete_analysis(old, {'investigators': [{'name': '渡舟', 'refs': [1]}]})
        newer = self.add('玩家已确认')
        known_id = self.store.get_session(newer)['investigators'][0]['id']
        self.assertEqual(known_id, previous_id)
        updated = self.store.complete_analysis(old, {'investigators': [{'name': '渡舟', 'player': '青木', 'refs': [1]}]})
        self.assertEqual(updated, [known_id])

    def unnamed_round(self, title, peer='青木'):
        raw = (f'20:10:00 <渡舟>: #在{title}查看门牌。\n'
               f'20:10:01 <{peer}>: #跟上渡舟。\n'
               '20:10:02 <乐手>: 由<渡舟>代骰:\n'
               '20:10:03 <乐手>: 切换乐者"青木"，绑定成功\n'
               '20:10:04 <渡舟>: #记下地址。\n'
               '20:10:05 <KP 青河>: 请继续。').encode()
        return self.store.import_log(title + '.txt', raw)['id']

    def test_bot_owner_does_not_split_same_role_within_an_analysis(self):
        sid = self.unnamed_round('旧站')
        ids = self.store.complete_analysis(sid, {'investigators': [
            {'name': '渡舟', 'player': '乐手', 'refs': [1, 3]},
            {'name': '渡舟', 'player': '渡舟', 'experience': '记下地址。', 'refs': [5]},
        ]})
        self.assertEqual(len(ids), 1)
        person, = self.store.get_session(sid)['investigators']
        self.assertEqual(person['player'], '渡舟')
        self.assertEqual(person['appearance_record']['_dossier_identities'], [['渡舟', '渡舟']])

    def test_recurring_acting_name_and_peer_link_unnamed_rounds(self):
        first = self.unnamed_round('旧站')
        person, = self.store.complete_analysis(first, {'investigators': [{'name': '渡舟', 'player': '渡舟', 'refs': [1]}]})
        second = self.unnamed_round('码头')
        self.assertEqual(self.store.complete_analysis(second, {'investigators': [{'name': '渡舟', 'refs': [1]}]}), [person])
        different_group = self.unnamed_round('树林', peer='长灯')
        self.assertEqual(self.store.complete_analysis(different_group, {'investigators': [{'name': '渡舟', 'player': '渡舟', 'refs': [1]}]}), [person])

    def legacy_split_profiles(self):
        first = self.unnamed_round('旧站')
        second = self.unnamed_round('码头')
        kept, = self.store.complete_analysis(first, {'investigators': [{'name': '渡舟', 'player': '渡舟', 'refs': [1]}]})
        # Recreate the records left by the previous release without calling the new matcher.
        with self.store.connect() as db:
            for sid, identifier, owner in [(first, 'wrong-bot', '乐手'), (second, 'unassigned', '')]:
                self.store._put_profile(db, identifier, {'name': '渡舟', 'player': owner, '_identity': [['渡舟', owner]]})
                db.execute('INSERT INTO appearances VALUES (?,?,?)', (sid, identifier, encode({
                    '_dossier_identities': [['渡舟', owner]], 'text': '旧版保存的经历', 'refs': [1],
                })))
        return first, second, kept

    def test_existing_split_profiles_repair_once_and_keep_rounds(self):
        first, second, kept = self.legacy_split_profiles()
        for _ in range(2):
            reopened = Store(Path(self.directory.name))
            self.assertEqual([p['id'] for p in reopened.library()['investigators']], [kept])
            self.assertEqual({r['id'] for r in reopened.get_investigator(kept)['sessions']}, {first, second})
            self.assertIn('旧版保存的经历', reopened.get_session(second)['investigators'][0]['appearance_record']['text'])
            self.assertNotIn('乐手', str(reopened.get_session(first)['investigators'][0]['appearance_record']['_dossier_identities']))

    def test_restoring_split_profiles_removes_all_stale_appearance_references(self):
        _, _, kept = self.legacy_split_profiles()
        backup = self.store.backup()
        with tempfile.TemporaryDirectory() as destination:
            restored = Store(Path(destination))
            restored.restore(backup)
            self.assertEqual([p['id'] for p in restored.library()['investigators']], [kept])
            with restored.connect() as db:
                self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_automatic_repair_preserves_conflicting_reference_images(self):
        _, _, kept = self.legacy_split_profiles()
        self.store.set_image(kept, 'reference', 'image/png', b'target')
        self.store.set_image('unassigned', 'reference', 'image/png', b'source')
        reopened = Store(Path(self.directory.name))
        self.assertEqual(reopened.get_image(kept, 'reference')['data'], b'target')
        self.assertEqual(len(reopened.library()['investigators']), 1)
        with reopened.connect() as db:
            profile = json.loads(db.execute('SELECT profile FROM investigators WHERE id=?', (kept,)).fetchone()[0])
            self.assertEqual(b64decode(profile['_merged_profiles'][0]['reference']['data']), b'source')

    def test_receipt_nickname_is_folded_into_sourced_character(self):
        session = self.nickname_round()
        original, = self.store.get_session(session)['investigators']
        self.assertEqual(original['name'], '渡舟plus')
        self.assertEqual(self.store.complete_analysis(session, {'investigators': [
            {'name': '渡舟', 'player': '渡舟plus', 'refs': [1, 4]},
        ]}), [original['id']])
        person, = self.store.library()['investigators']
        self.assertEqual(person['name'], '渡舟')
        self.assertEqual(self.store.get_session(session)['investigators'][0]['appearance_record']['_dossier_identities'],
                         [['渡舟', '渡舟plus'], ['渡舟plus', '渡舟plus']])

    def nickname_round(self, title='旧站'):
        raw = ('20:10:00 <渡舟plus>: #在旧站查看门牌。\n'
               '20:10:01 <骰娘>: <渡舟plus>的侦查检定结果为: D100=35/60 成功\n'
               '20:10:02 <骰娘>: <渡舟plus>的聆听检定结果为: D100=45/60 成功\n'
               f'20:10:03 <KP>: 渡舟记下了{title}的地址。').encode()
        return self.store.import_log(title + '.txt', raw)['id']

    def test_folding_a_later_round_removes_the_temporary_receipt_profile(self):
        first, second = self.nickname_round(), self.nickname_round('旅店')
        draft = {'investigators': [{'name': '渡舟', 'player': '渡舟plus', 'refs': [4]}]}
        kept, = self.store.complete_analysis(first, draft)
        self.assertEqual(self.store.complete_analysis(second, draft), [kept])
        self.assertEqual([(p['id'], p['session_count']) for p in self.store.library()['investigators']], [(kept, 2)])

    def test_another_full_nickname_is_not_evidence_that_the_short_name_matches(self):
        raw = ('20:10:00 <渡舟plus>: #查看门牌。\n'
               '20:10:01 <骰娘>: <渡舟plus>的侦查检定结果为: D100=35/60 成功\n'
               '20:10:02 <骰娘>: <渡舟plus>的聆听检定结果为: D100=45/60 成功\n'
               '20:10:03 <KP>: 渡舟pro记下了地址。').encode()
        session = self.store.import_log('相似昵称.txt', raw)['id']
        self.store.complete_analysis(session, {'investigators': [{'name': '渡舟', 'player': '渡舟plus', 'refs': [4]}]})
        self.assertEqual(len(self.store.get_session(session)['investigators']), 2)

    def test_repair_folds_legacy_receipt_alias_into_its_sourced_role(self):
        session = self.nickname_round()
        with self.store.connect() as db:
            self.store._put_profile(db, 'legacy-role', {'name':'渡舟', 'player':'渡舟plus',
                '_identity': [['渡舟','渡舟plus']], 'field_sources': {'name': {'session_id': session, 'refs': [4]}}})
            db.execute('INSERT INTO appearances VALUES (?,?,?)', (session, 'legacy-role',
                       encode({'_dossier_identities': [['渡舟','渡舟plus']], 'text': '记下地址。', 'refs': [4]})))
        reopened = Store(Path(self.directory.name))
        self.assertEqual([(p['id'], p['name']) for p in reopened.library()['investigators']], [('legacy-role', '渡舟')])

    def test_repairs_two_old_records_even_when_the_recorded_players_differ(self):
        first, second = self.add('旧站'), self.add('码头')
        kept, = self.store.get_session(first)['investigators']
        with self.store.connect() as db:
            self.store._put_profile(db, 'legacy-copy', {'name': '渡舟', 'player': '长灯', '_identity': [['渡舟', '长灯']]})
            db.execute("UPDATE appearances SET investigator_id=?, record=json_remove(record, '$._dossier_identities') "
                       'WHERE session_id=?', ('legacy-copy', second))
        reopened = Store(Path(self.directory.name))
        self.assertEqual([(p['id'], p['session_count']) for p in reopened.library()['investigators']], [(kept['id'], 2)])
        self.assertEqual({r['id'] for r in reopened.get_investigator(kept['id'])['sessions']}, {first, second})
        self.assertEqual(reopened.get_session(second)['investigators'][0]['appearance_record']['_dossier_identities'],
                         [['渡舟', '长灯']])

    def test_alias_review_and_reuse(self):
        sid=self.store.import_log('别称.txt',('小甲（饰演森泽悠）：我走向山坡。\n小甲（饰演悠）：看见树了。\n'
                '小乙（饰演森泽）：树下是河。\n小甲（饰演许安plus）：一。\n小甲（饰演许安pro）：二。').encode())['id']
        ids={p['name']:p['id'] for p in self.store.get_session(sid)['investigators']}
        a,b=ids['悠'],ids['森泽悠']
        def matches():
            return {(m['source'],m['target']):m for m in self.store.alias_suggestions()['matches']}
        self.assertIn('玩家一致',matches()[a,b]['reasons'])
        self.assertFalse(any(ids['森泽'] in pair or set(pair)=={ids['许安plus'],ids['许安pro']} for pair in matches()))
        self.store.separate_alias(a,b,True)
        self.assertTrue(matches()[a,b]['separate'])
        self.store.separate_alias(a,b,False)
        self.assertFalse(matches()[a,b]['separate'])
        self.store.merge_investigators(a,b)
        self.assertIn('悠',self.store.alias_suggestions()['people'][b]['aliases'])
        new=self.store.import_log('新团.txt','小甲（饰演悠）：我来到湖边。'.encode())['id']
        self.assertEqual([p['id'] for p in self.store.get_session(new)['investigators']],[b])

    def test_keeper_confirmed_alias_reuses_profile_without_matching_group(self):
        def analyzed(title, name, player, peer):
            raw = f'20:10:00 <{player}>: #{name}在{title}记下地址。\n20:10:01 <{peer}>: #查看地图。'.encode()
            session = self.store.import_log(title + '.txt', raw)['id']
            profile, = self.store.complete_analysis(session, {'investigators': [{'name': name, 'player': player, 'refs': [1]}]})
            return profile

        kept = analyzed('树林', '渡舟', '渡舟', '旧友')
        source = analyzed('渡口', '渡舟pro', '渡舟pro', '青木')
        self.store.merge_investigators(source, kept)
        self.assertEqual(analyzed('车站', '渡舟pro', '渡舟pro', '长灯'), kept)
        self.assertNotEqual(analyzed('山城', '渡舟pro', '其他玩家', '长灯'), kept)
        unclear = self.store.import_log('新团.txt', '20:10:00 <渡舟pro>: #看了地图。'.encode())['id']
        self.assertNotEqual(self.store.complete_analysis(unclear, {'investigators': [{'name': '渡舟pro', 'refs': [1]}]}), [kept])
