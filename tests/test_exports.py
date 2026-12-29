import unittest
from html.parser import HTMLParser

from archive.exports import dossier_html, dossier_md


class Markup(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.elements = []
        self.feed(text)

    def handle_starttag(self, tag, attributes):
        self.elements.append((tag, dict(attributes)))


class PortraitStore:
    def get_image(self, identifier, kind, *, session_id):
        assert (identifier, kind, session_id) == ('person', 'portrait', 'dossier')
        return {'mime': 'image/webp', 'data': b'local portrait'}


def dossier():
    return {
        'id': 'dossier', 'title': '风暴中的档案', 'module': '午夜列车', 'era': '1926 年', 'date': '2026-11-30',
        'sample': True, 'filename': '第一次.txt', 'encoding': 'utf-8',
        'summary': '开门以后，灯灭了。', 'recap': '列车已到站。', 'ending': '幸存者离开了。',
        'events': [{'text': '第一次开门', 'refs': [1, 1, 42]}],
        'clues': [{'text': '一道划痕', 'refs': [2]}],
        'quotes': [{'text': '灯灭了。', 'refs': [1]}],
        'sources': {'summary': [1], 'recap': [2]},
        'parse_quality': {'speakers': 2, 'checks': 1, 'ooc': 0, 'messages': 2},
        'investigators': [{
            'id': 'person', 'name': '安澜', 'occupation': '车站职员', 'player': '青木', 'age': 32,
            'appearance': '灰制服', 'bio': '当地人。',
            'field_sources': {'appearance': {'session_id': 'dossier', 'refs': [2]}},
            'appearance_record': {
                'text': '注意到了响声。', 'refs': [1], 'san': {'value': 48, 'max': 99, 'delta': -2, 'refs': [2]},
                'character_cards': [{'values': {'力量': 50, '理智': {'value': 48, 'max': 99}}, 'refs': [2]}],
            },
        }],
        'messages': [
            {'id': 1, 'line': 7, 'speaker': '青木', 'time': '20:00:00', 'role': 'player', 'kind': 'story', 'text': '灯灭了。'},
            {'id': 2, 'line': 9, 'speaker': '主持', 'time': '20:01:00', 'role': 'keeper', 'kind': 'story', 'text': '看到一条划痕。'},
        ],
    }


class ExportTest(unittest.TestCase):
    def test_html_is_printable_and_anchors_all_sources_and_local_portraits(self):
        text = dossier_html(dossier(), PortraitStore())
        elements = Markup(text).elements
        ids = {attributes['id'] for _, attributes in elements if 'id' in attributes}
        hrefs = {attributes['href'] for tag, attributes in elements if tag == 'a'}
        self.assertTrue({'summary', 'events', 'investigators', 'source-log', 'source-1', 'source-2'}.issubset(ids))
        self.assertTrue({'#summary', '#events', '#investigators', '#source-log', '#source-1', '#source-2'}.issubset(hrefs))
        self.assertTrue(all(href.startswith('#') and href[1:] in ids for href in hrefs))
        self.assertIn('@media print', text)
        self.assertIn('原文件第 7 行', text)
        self.assertIn('48 / 99', text)
        self.assertIn('data:image/webp;base64,', text)
        self.assertIn('人物卡', text)

    def test_markdown_has_navigation_metadata_and_original_line_links(self):
        text = dossier_md(dossier())
        self.assertIn('[时间线](#events)', text)
        self.assertIn('[原始日志](#source-log)', text)
        self.assertIn('[#2](#source-2)', text)
        self.assertNotIn('(#source-42)', text)
        self.assertIn('20:00:00', text)
        self.assertIn('原文件第 7 行', text)
        self.assertIn('48 / 99', text)

    def test_untrusted_content_cannot_add_html_or_an_external_image(self):
        data = dossier()
        data['title'] = '<script>alert(1)</script>\n## 伪造标题'
        data['investigators'][0]['name'] = '" onerror="alert(1)'
        data['messages'][0]['text'] = '```\n![诱导](https://example.invalid/image.png)\n<div>\n```'
        rendered = dossier_html(data, PortraitStore())
        elements = Markup(rendered).elements
        self.assertNotIn('script', [tag for tag, _ in elements])
        self.assertTrue(all('onerror' not in attributes for _, attributes in elements))
        self.assertTrue(all(attrs['src'].startswith('data:image/') for tag, attrs in elements if tag == 'img'))
        markdown = dossier_md(data)
        self.assertIn('````\n```\n![诱导](https://example.invalid/image.png)', markdown)
        self.assertNotIn('\n## 伪造标题', markdown)

    def test_exported_statistics_use_recognized_check_evidence(self):
        data = dossier()
        data['messages'][1]['checks'] = [{'character': '安澜', 'skill': '聆听', 'result': '大成功'}]
        rendered = dossier_html(data, PortraitStore())
        self.assertIn('id="statistics"', rendered)
        self.assertIn('聆听', rendered)
        self.assertIn('100%', rendered)
        markdown = dossier_md(data)
        self.assertIn('[检定统计](#statistics)', markdown)
        self.assertIn('| 聆听 | 1 | 1 | 0 | 1 | 0 | [#2](#source-2) |', markdown)


if __name__ == '__main__':
    unittest.main()
