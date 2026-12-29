import unittest

from archive.world import local_observations, validate_observations, build_world


def fixture():
    return {'id': 'one', 'title': '第一夜', 'date': '2026-11-01', 'messages': [
        {'id': 1, 'line': 22, 'role': 'keeper', 'kind': 'story', 'text': 'NPC：老陈。地点：黑水港。组织：守灯会。传闻：夜里能听见钟声。'},
        {'id': 2, 'line': 25, 'role': 'keeper', 'kind': 'story', 'text': '调查员「林恩」救下「老陈」。'},
        {'id': 3, 'line': 26, 'role': 'player', 'kind': 'ooc', 'text': 'NPC：张五。'},
        {'id': 4, 'line': 29, 'role': 'keeper', 'kind': 'story', 'text': '林恩和老陈站在这里。'},
    ], 'investigators': [{'id': 'lin', 'name': '林恩'}]}


class WorldTest(unittest.TestCase):
    def test_explicit_npc_markers_link_to_exact_keeper_evidence(self):
        for marker in ['【NPC：老陈】', '【人物: 老陈】', 'NPC：老陈', '【npc:老陈】NPC：老陈',
                       '【私聊：林恩】【NPC：老陈】', '非玩家角色：「老陈」']:
            with self.subTest(marker=marker):
                case = fixture()
                case['messages'][0]['text'] = marker + '。地点：黑水港。'
                facts = local_observations(case)
                npc, = [f for f in facts['entities'] if f['kind']=='npc']
                self.assertEqual((npc['name'],npc['ref'],npc['line']),('老陈',1,22))
                self.assertIn(npc['quote'],marker)
                self.assertNotIn('私聊', npc['quote'])
                self.assertIn('黑水港', [f['name'] for f in facts['entities']])
                edge, = facts['relationships']
                self.assertEqual((edge['from'], edge['to'], edge['label'], edge['ref']),('林恩','老陈','救下',2))

    def test_npc_markers_require_keeper_story_and_a_direct_action(self):
        case = fixture()
        case['messages'][0]['text'] = '【NPC：老陈】【人物：阿福】'
        case['messages'][1]['text'] = '如果林恩救下老陈。林恩未能救下阿福。'
        for i,(role,kind,text) in enumerate([
            ('player','story','【NPC：甲】'), ('keeper','ooc','【NPC：乙】'),
            ('dice','story','【人物：丙】'),('keeper','story','【NPC：】【NPC：坏【私聊：甲】'),
            ('keeper','story','有人自称张三的朋友。')], 5):
            case['messages'].append(dict(id=i,line=i,role=role,kind=kind,text=text))
        facts = local_observations(case)
        self.assertEqual([e['name'] for e in facts['entities']],['老陈','阿福'])
        self.assertFalse(facts['relationships'])

    def test_offline_entities_and_explicit_edges_have_message_sources(self):
        case = fixture()
        result = build_world([case], {})
        self.assertEqual({(item['kind'], item['name']) for item in result['entities']},
                         {('npc','老陈'), ('place','黑水港'), ('organization','守灯会'),
                          ('lore','夜里能听见钟声'), ('investigator','林恩')})
        self.assertEqual(len(result['relationships']), 1)
        edge = result['relationships'][0]
        self.assertEqual((edge['from'], edge['to'], edge['observations'][0]['label']),
                         ('investigator:林恩','npc:老陈','救下'))
        self.assertEqual(edge['observations'][0]['source']['ref'], 2)

    def test_unanchored_ooc_and_missing_name_cannot_create_model_world_entries(self):
        case = fixture()
        parsed = validate_observations({
            'entities': [
                {'name': '老陈', 'kind': 'npc', 'ref': 1, 'quote': 'NPC：老陈。'},
                {'name': '张五', 'kind': 'npc', 'ref': 3, 'quote': 'NPC：张五。'},
                {'name': '虚构', 'kind': 'place', 'ref': 1, 'quote': '地点：黑水港。'},
            ],
            'relationships': [
                {'from': '林恩', 'to': '老陈', 'label': '仇恨', 'ref': 4, 'quote': '林恩和老陈站在这里。'},
                {'from': '林恩', 'to': '老陈', 'label': '救下', 'ref': 2, 'quote': '调查员「林恩」救下「老陈」。'},
            ],
        }, case['messages'])
        self.assertEqual([item['name'] for item in parsed['entities']], ['老陈'])
        self.assertEqual([item['label'] for item in parsed['relationships']], ['救下'])
        self.assertTrue(all(item['ref'] != 3 for item in local_observations(case)['entities']))

    def test_does_not_infer_links_from_negation_omitted_subject_or_label_substring(self):
        case = fixture()
        sentences = ['林恩不信任老陈。', '林恩协助张五，老陈站在远处。', '林恩与老陈解除合作。',
                     '别信「林恩信任老陈」的说法。', '林恩与老陈达成合作。']
        case['messages'].extend({'id': number, 'line': number, 'role': 'keeper', 'kind': 'story', 'text': text}
                                for number, text in enumerate(sentences, 5))
        expected = [('救下',2), ('解除合作',7), ('合作',9)]
        observed = local_observations(case)['relationships']
        self.assertEqual([(item['label'], item['ref']) for item in observed], expected)
        payload = {'relationships': [
            {'from':'林恩','to':'老陈','label':'合作','quote':sentences[2],'ref':7},
            {'from':'林恩','to':'老陈','label':'信任','quote':'林恩信任老陈','ref':8},
        ]}
        self.assertFalse(validate_observations(payload, case['messages'])['relationships'])
