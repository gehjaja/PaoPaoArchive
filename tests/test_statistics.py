import unittest

from archive.parser import parse_log
from archive.statistics import investigator_statistics, session_statistics


def check(name, skill, result):
    return {'character': name, 'skill': skill, 'result': result, 'roll': 17, 'target': 50}


class StatisticsTest(unittest.TestCase):
    def test_check_totals_ignore_system_traffic_and_accept_a_message_list(self):
        messages = [
            {'id': 1, 'speaker': '骰娘', 'role': 'dice', 'kind': 'system'},
            {'id': 2, 'speaker': '骰娘', 'role': 'dice', 'kind': 'dice_reply'},
            {'id': 3, 'speaker': '骰娘', 'role': 'dice', 'kind': 'dice', 'checks': [check('渡舟', '侦查', '成功')]},
        ]
        report = session_statistics(messages)
        self.assertEqual(report, session_statistics({'messages': messages}))
        self.assertEqual(report['checks']['total'], 1)
        speaker, = report['speakers']
        self.assertEqual((speaker['dice'], speaker['system'], speaker['total']), (2, 1, 3))

    def test_counts_explicit_outcomes_and_separates_speaker_and_character(self):
        session = {'messages': [
            {'id': 1, 'speaker': '玩家甲', 'role': 'player', 'kind': 'story', 'character': '渡舟'},
            {'id': 2, 'speaker': '玩家甲', 'role': 'player', 'kind': 'ooc', 'character': '渡舟'},
            {'id': 3, 'speaker': '玩家乙', 'role': 'player', 'kind': 'story'},
            {'id': 4, 'speaker': '骰娘', 'role': 'dice', 'kind': 'dice', 'checks': [
                check('渡舟', '侦查', '大成功'), check('渡舟', '侦查', '失败'),
                check('渡舟', '聆听', '困难成功'), check('云台', '聆听', '大失败'),
                check('云台', '聆听', '无结果'),
            ]},
        ]}
        result = session_statistics(session)
        self.assertEqual(result['checks'], {'total': 4, 'success': 2, 'failure': 2,
                                           'critical': 1, 'fumble': 1, 'success_rate': 50, 'failure_rate': 50})
        self.assertEqual({skill['name']: skill['total'] for skill in result['skills']}, {'侦查': 2, '聆听': 2})
        self.assertEqual(result['skills'][0]['refs'], [4])
        speaker = next(person for person in result['speakers'] if person['name'] == '玩家甲')
        self.assertEqual((speaker['story'], speaker['ooc'], speaker['total']), (1, 1, 2))
        character = next(person for person in result['characters'] if person['name'] == '渡舟')
        self.assertEqual((character['story'], character['ooc'], character['checks']['total']), (1, 1, 3))
        self.assertNotIn('玩家乙', {person['name'] for person in result['characters']})

    def test_absolute_vitals_require_an_anchor_and_every_point_preserves_reference(self):
        parsed = parse_log(('20:00:00 <玩家>: 我扮演渡舟。\n'
                            '20:01:00 <玩家>: SAN损失2\n'
                            '20:02:00 <<KP>>: 渡舟的SAN为48/99\n'
                            '20:03:00 <玩家>: SAN损失3\n'
                            '20:04:00 <玩家>: HP损失1\n'
                            '20:05:00 <<KP>>: HP损失8').encode())
        result = session_statistics(parsed)
        self.assertIsNone(result['checks']['success_rate'])
        self.assertEqual(result['unassigned_changes'], 1)
        person, = result['characters']
        self.assertEqual([(point['ref'], point['delta'], point['value'], point['max']) for point in person['trends']['san']],
                         [(2, -2, None, None), (3, None, 48, 99), (4, -3, 45, 99)])
        hp, = person['trends']['hp']
        self.assertEqual((hp['ref'], hp['delta'], hp['value']), (5, -1, None))

    def test_cross_session_timeline_preserves_absent_and_delta_only_as_gaps(self):
        person = {'sessions': [{'id': 'later', 'title': '第三团', 'date': '2026-06-03'},
                               {'id': 'middle', 'title': '第二团', 'date': '2026-06-02'},
                               {'id': 'start', 'title': '第一团', 'date': '2026-06-01'}],
                  'experiences': [{'session_id': 'later', 'san': {'value': None, 'delta': -5, 'refs': [2]}},
                                  {'session_id': 'start', 'san': {'value': 48, 'delta': -2, 'refs': [3]}}]}
        trend = investigator_statistics(person)['sessions']
        self.assertEqual([point['session_id'] for point in trend], ['start', 'middle', 'later'])
        self.assertEqual([point['san']['value'] for point in trend], [48, None, None])
        self.assertEqual(trend[2]['san']['delta'], -5)
        self.assertEqual(trend[0]['san']['refs'], [3])

    def test_same_name_players_keep_distinct_messages_and_unattributed_rolls(self):
        parsed = parse_log(('20:00:00 <甲>: 我扮演渡舟。\n'
                            '20:01:00 <乙>: 我扮演渡舟。\n'
                            '20:02:00 <甲>: 我的SAN为48\n'
                            '20:03:00 <<KP>>: 渡舟的SAN损失3\n'
                            '20:04:00 <骰娘>: <渡舟>的侦查检定: D100=25/70 <成功>\n'
                            '20:05:00 <云台>: #查看门框。\n'
                            '20:06:00 <骰娘>: <云台>的侦查检定: D100=45/70 <成功>').encode())
        result = session_statistics(parsed)
        self.assertEqual(result['checks']['total'], 2)
        self.assertEqual(result['unassigned_checks'], 1)
        self.assertEqual(result['unassigned_changes'], 1)
        players = {row['player']: row for row in result['characters'] if row['name'] == '渡舟'}
        self.assertEqual((players['甲']['total'], players['乙']['total']), (2, 1))
        self.assertEqual(players['甲']['trends']['san'][0]['value'], 48)
        self.assertEqual(players['乙']['trends']['san'], [])
        other = next(row for row in result['characters'] if row['name'] == '云台')
        self.assertEqual((other['story'], other['checks']['total']), (1, 1))
