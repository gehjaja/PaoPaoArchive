import base64
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from archive.app import create_app
from test_providers import PNG, provider_server


def completion(title, occupation):
    draft = {
        'title': {'text': title, 'refs': [1]},
        'module': {'text': '无星车站', 'refs': [1]},
        'summary': {'text': '乔岚读到了旧告示。', 'refs': [2, 3]},
        'events': [{'text': '乔岚在旧车站发现告示。', 'refs': [2, 3]}],
        'quotes': [{'text': '到站时请熄灯。', 'refs': [3]}],
        'investigators': [{'name': '乔岚', 'player': '小北', 'occupation': occupation,
                           'experience': '乔岚看过旧车站的告示。', 'refs': [2, 3]}],
    }
    return {'choices': [{'message': {'content': json.dumps(draft, ensure_ascii=False)}}],
            'usage': {'total_tokens': 53}}


def log(word):
    return f'''KP(QQ:10000) 2026-11-30 19:10:00
《无星车站》，虚构测试团次{word}。

小北(QQ:10001) 2026-11-30 19:12:00
我扮演乔岚。乔岚在旧车站查看告示。她的职业是记者。

KP(QQ:10000) 2026-11-30 19:15:00
告示上写着：到站时请熄灯。
'''.encode()


class ApiTest(unittest.TestCase):
    def client(self, path):
        return TestClient(create_app(path), base_url='http://127.0.0.1')

    def wait(self, client, path, field, expected):
        state = {}
        for _ in range(100):
            response = client.get(path)
            self.assertEqual(response.status_code, 200)
            state = response.json()
            if state.get(field) == expected:
                return state
            if state.get(field) == 'failed' and expected != 'failed':
                break
            time.sleep(0.02)
        self.fail(f'{field}={state.get(field)!r}: {state.get("error") or state.get("portrait_error")}')

    def test_raw_search_returns_literal_excerpts_and_resolvable_message_references(self):
        with tempfile.TemporaryDirectory() as tmp, self.client(Path(tmp)) as client:
            raw = ('20:01:00 <Élodie（扮演乔岚）>: ' + '前' * 250 + '铜钥匙[1]🔑' + '后' * 250).encode()
            imported = client.post('/api/import', files={'files': ('第六团.txt', raw)})
            imported.raise_for_status()
            sid = imported.json()['sessions'][0]['id']
            path = '/api/library/raw-search'
            found = client.post(path, json={'q': '铜钥匙[1]🔑'})
            found.raise_for_status()
            hit, = found.json()['hits']
            self.assertEqual((hit['session_id'], hit['speaker'], hit['character']), (sid, 'Élodie', '乔岚'))
            self.assertEqual(hit['excerpt']['match'], '铜钥匙[1]🔑')
            self.assertTrue(hit['excerpt']['before'].startswith('…'))
            self.assertTrue(hit['excerpt']['after'].endswith('…'))
            original, = client.get('/api/sessions/' + sid).json()['messages']
            self.assertEqual((original['id'], original['line']), (hit['ref'], hit['line']))
            self.assertIn(hit['excerpt']['match'], original['text'])
            self.assertEqual([row['ref'] for row in client.post(path, json={'q': 'éLODIE'}).json()['hits']], [hit['ref']])
            self.assertEqual([row['ref'] for row in client.post(path, json={'q': '乔岚'}).json()['hits']], [hit['ref']])
            self.assertEqual(client.post(path, json={'q': '%'}).json()['hits'], [])
            self.assertEqual(client.post(path, json={'q': '  '}).json()['hits'], [])
            self.assertEqual(client.post(path, json={'q': '铜钥匙', 'page': 0}).status_code, 422)
            self.assertEqual(client.post(path, json={'q': '铜钥匙'}, headers={'Origin': 'https://example.invalid'}).status_code, 403)

    def test_adopted_log_appearance_is_used_in_each_portrait_request(self):
        routes = {'/image/v1/images/generations': (200, {}, {'data': [{'b64_json': base64.b64encode(PNG).decode()}]})}
        with provider_server(routes) as (url, calls), tempfile.TemporaryDirectory() as tmp, self.client(Path(tmp)) as client:
            ids = []
            for index, sentence in enumerate(('她留着长发。', '等事情结束，我想剪短发。', '她剪下长辫，收进盒里。'), 1):
                raw = ('20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <KP>: ' + sentence).encode()
                imported = client.post('/api/import', files={'files': (f'第{index}团.txt', raw)})
                imported.raise_for_status()
                ids.append(imported.json()['sessions'][0]['id'])
            member = client.get('/api/sessions/' + ids[0]).json()['investigators'][0]['id']
            endpoint = '/api/investigators/' + member
            item, = client.get(endpoint).json()['appearance_suggestions']
            adoption = client.post(endpoint + '/appearance/adopt', json={'suggestion_id': item['id'], 'session_id': ids[2]})
            adoption.raise_for_status()
            self.assertEqual(adoption.json()['appearance_suggestions'], [])
            self.assertEqual(calls, [])
            client.put('/api/settings', json={'image_url': url + '/image/v1', 'image_enabled': True, 'image_model': 'local-image',
                                              'image_key': 'test-key'}).raise_for_status()
            for sid in (ids[2], ids[0]):
                client.post(endpoint + '/portrait', json={'consent': True, 'regenerate': True, 'session_id': sid}).raise_for_status()
                self.wait(client, endpoint, 'portrait_status', 'complete')
            latest, historical = [json.loads(call[3])['prompt'] for call in calls]
            self.assertIn('本团原始或人工确认的外貌：短发。', latest)
            self.assertIn('本团原始或人工确认的外貌：长发。', historical)
            self.assertNotIn('长发', latest)
            self.assertNotIn('短发', historical)
            base = '一位长发、戴着眼镜的年轻女性，左眼下方有泪痣，穿灰色长风衣。'
            client.patch(endpoint, json={'appearance': base}).raise_for_status()
            client.post(endpoint + '/portrait', json={'consent': True, 'regenerate': True, 'session_id': ids[2]}).raise_for_status()
            self.wait(client, endpoint, 'portrait_status', 'complete')
            prompt = json.loads(calls[-1][3])['prompt']
            self.assertIn('本团原始或人工确认的外貌：' + base.replace('长发', '短发') + '\n', prompt)
            self.assertEqual(client.get(endpoint).json()['appearance'], base)

    def test_two_sessions_with_local_models_resume_link_and_restore(self):
        png = base64.b64encode(PNG).decode()
        image = (200, {}, {'data': [{'b64_json': png}], 'usage': {'total_tokens': 9}})
        routes = {'/text/v1/chat/completions': (502, {}, {}),
                  '/image/v1/images/generations': image, '/image/v1/images/edits': image}
        with provider_server(routes) as (url, calls), tempfile.TemporaryDirectory() as tmp:
            with self.client(Path(tmp) / 'initial') as client:
                settings = {'text_url': url + '/text/v1', 'text_model': 'local-text', 'text_key': 'text-test-only',
                            'image_url': url + '/image/v1', 'image_enabled': True, 'image_model': 'local-image', 'image_key': 'image-test-only',
                            'auto_portraits': True}
                saved = client.put('/api/settings', json=settings)
                self.assertEqual(saved.status_code, 200, saved.text)
                self.assertTrue(saved.json()['text_key_set'])
                self.assertNotIn('text-test-only', saved.text)
                failed_settings = client.put('/api/settings', json={
                    'text_url': url + '/wrong/v1', 'text_key': 'replacement-key', 'image_key': 'invalid\nkey',
                })
                self.assertEqual(failed_settings.status_code, 400)
                self.assertEqual(client.get('/api/settings').json()['text_url'], settings['text_url'])
                initial = {'files': ('第一次.txt', log('一'), 'text/plain')}
                blocked = client.post('/api/import', files=initial, data={'analyze': 'true'})
                self.assertEqual(blocked.status_code, 400)
                self.assertEqual(calls, [])
                response = client.post('/api/import', files=initial, data={'analyze': 'true', 'consent': 'true'})
                self.assertEqual(response.status_code, 200, response.text)
                first = '/api/sessions/' + response.json()['sessions'][0]['id']
                self.wait(client, first, 'status', 'failed')
                routes['/text/v1/chat/completions'] = (200, {}, completion('告示', '记者'))
                self.assertEqual(client.post(first + '/analyze', json={'consent': True}).status_code, 200)
                session = self.wait(client, first, 'status', 'complete')
                self.assertEqual(session['quotes'][0]['refs'], [3])
                self.assertEqual(session['usage']['total_tokens'], 53)
                self.assertEqual(client.get(first + '/raw').content, log('一'))
                person = '/api/investigators/' + session['investigators'][0]['id']
                self.wait(client, person, 'portrait_status', 'complete')
                self.assertEqual(client.get(person + '/image').content, PNG)
                self.assertEqual(client.patch(person, json={'occupation': '档案员'}).status_code, 200)
                second_file = {'files': ('第二次.txt', log('二'), 'text/plain')}
                response = client.post('/api/import', files=second_file, data={'analyze': 'true', 'consent': 'true'})
                second = '/api/sessions/' + response.json()['sessions'][0]['id']
                self.wait(client, second, 'status', 'complete')
                updated = client.get(person).json()
                self.assertEqual(len(updated['experiences']), 2)
                self.assertEqual(updated['occupation'], '档案员')
                self.assertEqual(updated['conflicts'][0]['suggested'], '记者')
                duplicate = client.post('/api/import', files={'files': ('改名.txt', log('一'))}).json()['sessions'][0]
                self.assertEqual((duplicate['id'], duplicate['duplicate']), (session['id'], True))
                self.assertIn('href="#source-3"', client.get(first + '/export?format=html').text)
                self.assertIn('(#source-3)', client.get(first + '/export?format=md').text)
                self.assertEqual(client.post(person + '/image?kind=reference', files={'file': ('ref.png', PNG)}).status_code, 200)
                self.assertEqual(client.post(person + '/portrait', json={'consent': True, 'regenerate': True}).status_code, 200)
                self.wait(client, person, 'portrait_status', 'complete')
                backup = client.get('/api/backup').content
                self.assertNotIn(b'text-test-only', backup)
                self.assertNotIn(b'image-test-only', backup)
            with self.client(Path(tmp) / 'restored') as restored:
                response = restored.post('/api/restore', files={'file': ('backup.zip', backup)})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(len(response.json()['sessions']), 2)
                self.assertEqual(restored.get(person + '/image').content, PNG)
                self.assertEqual(restored.get(first + '/raw').content, log('一'))
                self.assertFalse(restored.get('/api/settings').json()['text_key_set'])
            image_calls = [call for call in calls if '/images/' in call[1]]
            self.assertEqual([call[1] for call in image_calls], ['/image/v1/images/generations', '/image/v1/images/edits'])
            self.assertTrue(all(call[2]['Authorization'] == 'Bearer image-test-only' for call in image_calls))
            text_calls = [call for call in calls if '/chat/' in call[1]]
            self.assertTrue(all(call[2]['Authorization'] == 'Bearer text-test-only' for call in text_calls))

    def test_portrait_versions_pin_session_exports_and_restore(self):
        def picture(color):
            output = io.BytesIO()
            Image.new('RGB', (8, 8), color).save(output, 'PNG')
            return output.getvalue()

        first_image, second_image, current_image = (picture(color) for color in ('red', 'green', 'blue'))
        reply = (200, {}, {'data': [{'b64_json': base64.b64encode(second_image).decode()}]})
        with provider_server({'/image/v1/images/generations': reply}) as (url, calls), tempfile.TemporaryDirectory() as tmp:
            with self.client(Path(tmp) / 'initial') as client:
                def round_id(name):
                    response = client.post('/api/import', files={'files': (name + '.txt', (
                        '20:00:00 <安澜>: 我扮演乔岚。\n20:01:00 <安澜>: ' + name).encode())})
                    response.raise_for_status()
                    return response.json()['sessions'][0]['id']

                first = round_id('第一团')
                session = client.get('/api/sessions/' + first).json()
                identifier = session['investigators'][0]['id']
                person = '/api/investigators/' + identifier
                second = round_id('第二团')
                client.put('/api/settings', json={'image_url': url + '/image/v1', 'image_enabled': True, 'image_model': 'local-image',
                                                 'image_key': 'test-key'}).raise_for_status()
                store = client.app.state.store
                self.assertTrue(store.queue_portrait(identifier, session_id=first))
                busy = client.post('/api/sessions/' + second + '/portraits', json={'consent': True})
                busy.raise_for_status()
                self.assertEqual(busy.json()['needs_selection'], 1)
                store.portrait_progress(identifier, portrait_status='failed')
                upload = client.post(person + '/image', files={'file': ('red.png', first_image)},
                                     data={'session_id': first, 'note': '进城前的旧外套'})
                upload.raise_for_status()
                old_version, = upload.json()['portrait_versions']
                self.assertEqual((old_version['session_id'], old_version['note'], old_version['origin']),
                                 (first, '进城前的旧外套', 'uploaded'))
                generation = client.post(person + '/portrait', json={
                    'consent': True, 'regenerate': True, 'session_id': second, 'note': '肩上增加一条绷带',
                })
                generation.raise_for_status()
                after = self.wait(client, person, 'portrait_status', 'complete')
                new_version = after['portrait_versions'][0]
                self.assertEqual((new_version['session_id'], new_version['origin']), (second, 'generated'))
                client.post(person + '/image', files={'file': ('blue.png', current_image)}).raise_for_status()
                self.assertEqual(client.get(person + '/image').content, current_image)
                self.assertEqual(client.get(person + '/image', params={'version_id': old_version['id']}).content, first_image)
                self.assertIn('肩上增加一条绷带', json.loads(calls[0][3])['prompt'])
                for sid, expected in ((first, first_image), (second, second_image)):
                    page = client.get('/api/sessions/' + sid + '/export?format=html').text
                    self.assertIn(base64.b64encode(expected).decode(), page)
                    self.assertNotIn(base64.b64encode(current_image).decode(), page)
                self.assertIn('进城前的旧外套', client.get('/api/sessions/' + first + '/export?format=html').text)
                backup = client.get('/api/backup').content
            with self.client(Path(tmp) / 'restored') as restored:
                restored.post('/api/restore', files={'file': ('backup.zip', backup)}).raise_for_status()
                self.assertEqual(len(restored.get(person).json()['portrait_versions']), 3)
                self.assertEqual(restored.get(person + '/image', params={'session_id': first}).content, first_image)
                restored.put(person + '/portrait/assignment', json={
                    'session_id': second, 'version_id': old_version['id'],
                }).raise_for_status()
                self.assertEqual(restored.get(person + '/image', params={'session_id': second}).content, first_image)
                self.assertEqual(restored.get(person + '/image').content, current_image)
                rejected = restored.get(person + '/portrait/plan', params={'session_id': second, 'version_id': new_version['id']})
                self.assertEqual(rejected.status_code, 400)
                self.assertIn('模组名称', rejected.json()['detail'])
                restored.patch('/api/sessions/' + second, json={'module': '雾港'}).raise_for_status()
                preview = restored.get(person + '/portrait/plan', params={'session_id': second, 'version_id': new_version['id']})
                preview.raise_for_status()
                self.assertEqual([item['id'] for item in preview.json()['changed']], [second])
                restored.put(person + '/portrait/assignment', json={
                    'session_id': second, 'version_id': new_version['id'], 'scope': 'forward', 'scope_token': preview.json()['token'],
                }).raise_for_status()
                self.assertEqual(restored.get(person + '/image', params={'session_id': second}).content, second_image)
                path = '/api/sessions/' + second
                fields = {'module': ''}
                impact = restored.post(path + '/portrait-impact', json=fields)
                impact.raise_for_status()
                self.assertEqual([(item['before'], item['after']) for item in impact.json()['portraits']],
                                 [(new_version['id'], old_version['id'])])
                self.assertEqual([(item['module'], item['version_id']) for item in impact.json()['retained_rules']],
                                 [('雾港', new_version['id'])])
                self.assertEqual(restored.get(person + '/image', params={'session_id': second}).content, second_image)
                saved = restored.patch(path, json=fields, params={'portrait_impact_token': impact.json()['token']})
                saved.raise_for_status()
                self.assertEqual(restored.get(person + '/image', params={'session_id': second}).content, first_image)

    def test_demo_and_cross_origin_request_controls(self):
        with tempfile.TemporaryDirectory() as tmp, self.client(Path(tmp)) as client:
            blocked = client.post('/api/demo', headers={'Origin': 'https://other.example'})
            self.assertEqual(blocked.status_code, 403)
            first = client.post('/api/demo').json()['sessions']
            second = client.post('/api/demo').json()['sessions']
            self.assertEqual(len(first), 2)
            self.assertTrue(all(row['duplicate'] for row in second))
            self.assertTrue(all(row['sample'] for row in client.get('/api/library').json()['sessions']))

    def test_import_reports_parser_quality_before_model_analysis(self):
        raw = '20:01:00 <<明灯>>: 远处传来脚步。\n20:02:00 <渡舟>: （我先喝口茶）'.encode()
        with tempfile.TemporaryDirectory() as tmp, self.client(Path(tmp)) as client:
            response = client.post('/api/import', files={'files': ('原文.txt', raw)})
            self.assertEqual(response.status_code, 200, response.text)
            row = response.json()['sessions'][0]
            self.assertEqual((row['quality']['speakers'], row['quality']['ooc'], row['quality']['unmatched']), (2, 1, 0))
            self.assertIsInstance(row['warnings'], list)
            archived = client.get('/api/sessions/' + row['id']).json()
            self.assertEqual(archived['status'], 'imported')
            self.assertEqual(archived['parse_quality'], row['quality'])

    def test_cumulative_import_archives_only_new_messages_and_replays_deduplicate(self):
        original = '20:00:00 <安澜>: 我扮演乔岚。\r\n' + ''.join(
            f'20:00:00 <安澜>: 旧发言 {index}。\r\n' for index in range(1, 99)
        ) + '20:01:00 <骰娘>: <乔岚>的侦查检定：D100=30/60 成功\r\n'
        appended = ''.join(f'20:03:00 <安澜>: 新发言 {index}。\n' for index in range(1, 30))
        appended += '20:04:00 <骰娘>: <乔岚>的聆听检定：D100=20/60 成功\n'
        cumulative = (original.replace('\r\n', '\n') + appended).encode('utf-16')
        with tempfile.TemporaryDirectory() as tmp, self.client(Path(tmp)) as client:
            first = client.post('/api/import', files={'files': ('跑团.txt', original.encode('utf-8-sig'))})
            first.raise_for_status()
            first, = first.json()['sessions']
            second = client.post('/api/import', files={'files': ('续导.txt', cumulative)})
            second.raise_for_status()
            second, = second.json()['sessions']
            self.assertEqual(first['quality']['messages'], 100)
            self.assertEqual(second['quality']['messages'], 30)
            self.assertEqual(second['continuation'], {'from_session_id': first['id'], 'skipped_messages': 100})
            self.assertEqual(second['quality']['checks'], 1)
            path = '/api/sessions/' + second['id']
            archived = client.get(path).json()
            self.assertEqual(archived['continuation'], second['continuation'])
            self.assertEqual((archived['messages'][0]['id'], archived['messages'][0]['line']), (1, 101))
            self.assertEqual(archived['messages'][0]['character'], '乔岚')
            self.assertEqual(archived['investigators'][0]['name'], '乔岚')
            self.assertNotIn('旧发言', str(archived['messages']))
            self.assertEqual(client.get(path + '/statistics').json()['checks']['total'], 1)
            self.assertEqual(client.get(path + '/raw').content, cumulative)
            replay = client.post('/api/import', files={'files': ('副本.txt', cumulative)}).json()['sessions'][0]
            self.assertTrue(replay['duplicate'])
            self.assertEqual(replay['id'], second['id'])
            sessions = client.get('/api/library').json()['sessions']
            self.assertCountEqual([entry['messages_count'] for entry in sessions], [100, 30])

    def test_import_preview_confirms_only_after_review_and_rejects_stale_source(self):
        original = ''.join(f'KP: 旧发言 {index}。\n' for index in range(1, 101))
        cumulative = original + ''.join(f'KP: 新发言 {index}。\n' for index in range(1, 31))
        with tempfile.TemporaryDirectory() as tmp, self.client(Path(tmp)) as client:
            imported = client.post('/api/import', files={'files': ('旧团.txt', original.encode())})
            source = imported.json()['sessions'][0]['id']
            client.patch('/api/sessions/' + source, json={'module': '雾港'}).raise_for_status()
            files = {'files': ('累计.txt', cumulative.encode())}
            review = client.post('/api/import/preview', files=files)
            review.raise_for_status()
            plan = review.json()
            item, = plan['files']
            candidate, = item['candidates']
            self.assertEqual(item['proposed_source'], source)
            self.assertEqual((candidate['module'], candidate['round'], candidate['common_messages'], candidate['new_messages']),
                             ('雾港', 1, 100, 30))
            self.assertEqual(candidate['first_new']['text'], '新发言 1。')
            self.assertEqual(len(client.get('/api/library').json()['sessions']), 1)

            client.patch('/api/sessions/' + source, json={'title': '改名后的团次'}).raise_for_status()
            stale = client.post('/api/import', files=files, data={'plan': json.dumps({'token': plan['token'], 'choices': [source]})})
            self.assertEqual(stale.status_code, 409)
            self.assertEqual(len(client.get('/api/library').json()['sessions']), 1)
            plan = client.post('/api/import/preview', files=files).json()
            result = client.post('/api/import', files=files, data={'plan': json.dumps({'token': plan['token'], 'choices': [source]})})
            result.raise_for_status()
            self.assertEqual(result.json()['sessions'][0]['quality']['messages'], 30)

    def test_import_review_shows_rewritten_message_and_can_archive_independently(self):
        original = ''.join(f'KP: 第 {index} 条线索。\n' for index in range(1, 101))
        changed = original.replace('第 50 条线索。', '第 50 条已改写。') + 'KP: 新内容。\n'
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp))
            store = app.state.store
            source = store.import_log('旧日志.txt', original.encode())['id']
            store.complete_analysis(source, {'events': [{'text': '旧线索', 'refs': [50]}]})
            with TestClient(app, base_url='http://127.0.0.1') as client:
                files = {'files': ('改名后的日志.txt', changed.encode())}
                result = client.post('/api/import/preview', files=files, data={'sources': json.dumps([source])})
                result.raise_for_status()
                plan = result.json()
                item, = plan['files']
                candidate = next(entry for entry in item['candidates'] if entry['id'] == source)
                self.assertFalse(candidate['can_continue'])
                self.assertEqual(candidate['difference']['number'], 50)
                self.assertEqual(candidate['difference']['old']['text'], '第 50 条线索。')
                self.assertEqual(candidate['difference']['new']['text'], '第 50 条已改写。')
                choices = {'token': plan['token'], 'sources': [source], 'choices': [source]}
                self.assertEqual(client.post('/api/import', files=files, data={'plan': json.dumps(choices)}).status_code, 400)
                choices['choices'] = [None]
                imported = client.post('/api/import', files=files, data={'plan': json.dumps(choices)})
                imported.raise_for_status()
                self.assertEqual(imported.json()['sessions'][0]['quality']['messages'], 101)
                self.assertEqual(store.get_session(source)['events'][0]['refs'], [50])
                self.assertEqual(store.raw(source), original.encode())

    def test_import_review_detects_rewrite_in_a_renamed_cumulative_source(self):
        prefix = 'KP: 第一句。\nKP: 第二句。\n'
        archived = prefix + 'KP: 第三句。\nKP: 第四句。\n'
        incoming = archived.replace('第四句。', '改写第四句。') + 'KP: 第五句。\n'
        with tempfile.TemporaryDirectory() as tmp, self.client(Path(tmp)) as client:
            older = client.post('/api/import', files={'files': ('开头.txt', prefix.encode())}).json()['sessions'][0]['id']
            later = client.post('/api/import', files={'files': ('续导.txt', archived.encode())}).json()['sessions'][0]['id']
            files = {'files': ('改名.txt', incoming.encode())}
            plan = client.post('/api/import/preview', files=files).json()
            item, = plan['files']
            self.assertEqual(item['kind'], 'review')
            self.assertEqual({candidate['id'] for candidate in item['candidates']}, {older, later})
            self.assertIsNone(item['proposed_source'])
            explicit = client.post('/api/import/preview', files=files, data={'sources': json.dumps([later])}).json()
            candidate, = explicit['files'][0]['candidates']
            self.assertEqual(candidate['difference']['number'], 4)
            choices = {'token': explicit['token'], 'sources': [later], 'choices': [older]}
            self.assertEqual(client.post('/api/import', files=files, data={'plan': json.dumps(choices)}).status_code, 400)
            self.assertEqual(len(client.get('/api/library').json()['sessions']), 2)

    def test_import_review_preserves_per_file_choice_for_shared_opening(self):
        opening = 'KP: 一样的开场。\n'
        longer = opening + 'KP: 另一团也用了这段开场。\n'
        with tempfile.TemporaryDirectory() as tmp, self.client(Path(tmp)) as client:
            first = client.post('/api/import', files={'files': ('甲团.txt', opening.encode())}).json()['sessions'][0]['id']
            second = client.post('/api/import', files={'files': ('乙团.txt', longer.encode())},
                                 data={'continuation': 'false'}).json()['sessions'][0]['id']
            files = [('files', ('累计甲.txt', (longer + 'KP: 追加甲。').encode())),
                     ('files', ('累计乙.txt', (longer + 'KP: 追加乙。').encode()))]
            plan = client.post('/api/import/preview', files=files).json()
            for item in plan['files']:
                self.assertEqual(item['kind'], 'review')
                self.assertEqual({candidate['id'] for candidate in item['candidates']}, {first, second})
                self.assertTrue(all(candidate['matching']['text'] for candidate in item['candidates']))
            result = client.post('/api/import', files=files,
                                 data={'plan': json.dumps({'token': plan['token'], 'choices': [first, None]})})
            result.raise_for_status()
            continued, standalone = result.json()['sessions']
            self.assertEqual(continued['continuation']['from_session_id'], first)
            self.assertEqual(continued['quality']['messages'], 2)
            self.assertEqual(standalone['quality']['messages'], 3)
            self.assertNotIn('continuation', standalone)

    def test_import_preview_flags_nested_uploads_and_reports_header_only_edits(self):
        opening = 'KP(QQ:101) 2026-11-30 19:10:00\n第一条。\n'
        added = 'KP(QQ:101) 2026-11-30 19:11:00\n第二条。\n'
        extra = 'KP(QQ:101) 2026-11-30 19:12:00\n第三条。\n'
        with tempfile.TemporaryDirectory() as tmp, self.client(Path(tmp)) as client:
            client.post('/api/import', files={'files': ('旧团.txt', opening.encode())}).raise_for_status()
            nested = [('files', ('短版.txt', (opening + added).encode())),
                      ('files', ('长版.txt', (opening + added + extra).encode()))]
            checked = client.post('/api/import/preview', files=nested)
            checked.raise_for_status()
            self.assertTrue(all(entry['kind'] == 'review' and entry['warning'] and not entry['proposed_source']
                                for entry in checked.json()['files']))
            edited = (opening.replace('QQ:101', 'QQ:102') + added).encode()
            response = client.post('/api/import/preview', files={'files': ('旧团.txt', edited)})
            response.raise_for_status()
            candidate, = response.json()['files'][0]['candidates']
            self.assertEqual((candidate['difference']['unit'], candidate['difference']['number']), ('line', 1))
            self.assertIn('QQ:101', candidate['difference']['old']['text'])
            self.assertIn('QQ:102', candidate['difference']['new']['text'])

    def test_full_import_can_keep_an_identical_opening(self):
        original = 'KP: 独立团次的惯用开场。\n'
        complete = (original + 'KP: 今天从另一处开始。\n').encode()
        with tempfile.TemporaryDirectory() as tmp, self.client(Path(tmp)) as client:
            client.post('/api/import', files={'files': ('团次一.txt', original.encode())}).raise_for_status()
            uploaded = client.post('/api/import', files={'files': ('团次二.txt', complete)},
                                   data={'continuation': 'false'})
            uploaded.raise_for_status()
            session, = uploaded.json()['sessions']
            self.assertEqual(session['quality']['messages'], 2)
            self.assertNotIn('continuation', session)

    def test_adopting_a_sourced_profile_field_through_the_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp))
            with TestClient(app, base_url='http://127.0.0.1') as client:
                store = app.state.store
                session = store.import_log('角色.txt', 'KP: 调查员乔岚在报社工作。'.encode())['id']
                person = store.complete_analysis(session, {'investigators': [
                    {'name': '乔岚', 'occupation': '记者', 'refs': [1]},
                ]})[0]
                path = '/api/investigators/' + person
                client.patch(path, json={'occupation': '档案员'})
                result = client.post(path + '/adopt', json={'session_id': session, 'field': 'occupation'})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()['occupation'], '记者')
                self.assertEqual(result.json()['field_sources']['occupation']['refs'], [1])

    def test_job_retry_skips_saved_chunk(self):
        requested = []

        def provider(_path, payload):
            messages = json.loads(payload['messages'][-1]['content'])
            requested.append(messages[0]['id'])
            if len(requested) == 2:
                raise ValueError('模拟第二个分段中断')
            return completion('告示', '记者')

        raw = log('一') + ('KP: 第二处站台没有名字。\n' * 135).encode()
        # A separate, timestamped message becomes the second fragment of this long log.
        raw += '\nKP(QQ:10000) 2026-11-30 19:16:00\n'.encode() + ('雾气。' * 3300).encode()
        with tempfile.TemporaryDirectory() as tmp, patch('archive.service.make_request', return_value=provider):
            with self.client(Path(tmp)) as client:
                settings = {'text_url': 'http://127.0.0.1:8766/v1', 'text_model': 'mock-text'}
                self.assertEqual(client.put('/api/settings', json=settings).status_code, 200)
                reply = client.post('/api/import', files={'files': ('多段.txt', raw)},
                                    data={'analyze': 'true', 'consent': 'true'})
                self.assertEqual(reply.status_code, 200, reply.text)
                session = '/api/sessions/' + reply.json()['sessions'][0]['id']
                self.wait(client, session, 'status', 'failed')
                self.assertEqual(len(requested), 2)
                client.post(session + '/analyze', json={'consent': True})
                self.wait(client, session, 'status', 'complete')
                self.assertEqual(requested[0], 1)
                self.assertEqual(requested[1], requested[2])
                self.assertEqual(requested.count(1), 1)


if __name__ == '__main__':
    unittest.main()
