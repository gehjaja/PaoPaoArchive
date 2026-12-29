import unittest

from archive.memoir import build_memoir, render_html, render_markdown


def message(identifier, text, kind='story'):
    return {'id': identifier, 'line': identifier * 2, 'speaker': '守密人', 'kind': kind,
            'role': 'keeper', 'text': text, 'time': '20:00:00'}


class MemoirTest(unittest.TestCase):
    def test_scope_chronology_and_grounded_content(self):
        later = {'id': 'later', 'module': '镜湖', 'date': '2026-12-01', 'title': '雾散',
                 'recap': '两人回到了码头。', 'sources': {'recap': [2, 8]},
                 'messages': [message(2, '你们回到了码头。'), message(8, '场外重连', 'ooc')]}
        earlier = {'id': 'early', 'module': '镜湖', 'date': '2026-11-20', 'title': '登船',
                   'summary': '众人在雾中登船。', 'sources': {'summary': [1]},
                   'quotes': [{'text': '离开前不要回头。', 'refs': [1]}, {'text': '虚构的一句', 'refs': [1]}],
                   'messages': [message(1, '雾里有人说，离开前不要回头。')]}
        memoir = build_memoir('镜湖', [later, {'id': 'other', 'module': '镜湖番外'}, earlier])
        self.assertEqual([item['id'] for item in memoir['chapters']], ['early', 'later'])
        first, second = memoir['chapters']
        self.assertEqual(first['sections'][0]['entries'][0]['refs'], [1])
        self.assertEqual(second['sections'][0]['entries'][0]['refs'], [2])
        self.assertEqual([item['text'] for item in first['sections'][-1]['entries']], ['离开前不要回头。'])

    def test_raw_fallback_is_labelled_and_never_uses_dice_or_ooc(self):
        memoir = build_memoir('镜湖', [{'id': 'first', 'module': '镜湖', 'title': '仅导入', 'messages': [
            message(1, '骰娘播报', 'dice'), message(2, '今晚到此结束', 'ooc'), message(3, '青白色的光掠过门槛。'),
        ]}])
        chapter, = memoir['chapters']
        self.assertEqual(chapter['sections'][0]['label'], '原文片段')
        self.assertEqual(chapter['sections'][0]['entries'], [{'text': '青白色的光掠过门槛。', 'refs': [3]}])
        self.assertIn('青白色的光掠过门槛。', render_markdown(memoir))
        self.assertNotIn('今晚到此结束', render_html(memoir))

    def test_standalone_exports_retain_sources_and_escape_editor_input(self):
        session = {'id': 'a12', 'module': '镜湖', 'title': '开始',
                   'summary': '回到桥边。', 'sources': {'summary': [1]},
                   'messages': [message(1, '桥边发现 <script>alert(1)</script>。')]}
        memoir = build_memoir('镜湖', [session], {'title': '朋友的回忆', 'intro': '<img src=x>'})
        html = render_html(memoir)
        markdown = render_markdown(memoir)
        self.assertIn('朋友的回忆', html)
        self.assertIn('href="#memoir-source-a12-1"', html)
        self.assertIn('id="memoir-source-a12-1"', html)
        self.assertIn('(#memoir-source-a12-1)', markdown)
        self.assertNotIn('<script>', html)
        self.assertNotIn('<img src=x>', html)
        self.assertNotIn('localhost', html)
