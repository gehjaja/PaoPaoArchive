import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from archive.app import create_app
from archive.providers import ProviderError
from archive.service import Service
from archive.store import Store


TEXT_URL = 'http://127.0.0.1:9001/v1'
PRIVATE_LOG = '只写在用户日志里的铜钥匙'


class OnboardingTest(unittest.TestCase):
    def test_unreadable_optional_image_key_does_not_block_text_configuration(self):
        def read_key(kind, protected):
            if kind == 'image' and protected:
                raise ProviderError('本地 API 密钥无法读取，请在设置中重新保存。')
            return ''

        with tempfile.TemporaryDirectory() as temp, patch('archive.service.read_secret', side_effect=read_key):
            service = Service(Store(Path(temp)))
            self.addCleanup(service.close)
            service.settings_path.write_text(json.dumps({
                'image_url': TEXT_URL, 'image_model': 'image', 'image_protected': 'unreadable', 'auto_portraits': True,
            }), encoding='utf-8')
            self.assertIn('无法读取', service.get_settings()['image_key_error'])
            saved = service.update_settings({'text_url': TEXT_URL, 'text_model': 'text'})
            self.assertEqual(saved['text_model'], 'text')
            config, _ = service.configured('text')
            self.assertNotIn('_image_secret', config)
            self.assertNotIn('image_key_error', service.update_settings({'image_key': ''}))

    def test_connection_probe_is_fictional_and_does_not_save_settings(self):
        calls = []

        def respond(path, payload):
            calls.append((path, payload))
            return {'choices': [{'message': {'content': '{"summary":{"text":"测试通过。","refs":[1]}}'}}]}

        with tempfile.TemporaryDirectory() as temp:
            service = Service(Store(Path(temp)))
            self.addCleanup(service.close)
            service.update_settings({'text_prompt': PRIVATE_LOG})
            original = service.get_settings()
            with patch('archive.service.make_request', return_value=respond):
                self.assertEqual(service.test_text_settings({'text_url': TEXT_URL, 'text_model': 'model'}), {'ok': True})
            self.assertEqual(service.get_settings(), original)
        self.assertEqual(calls[0][0], '/chat/completions')
        self.assertEqual(calls[0][1]['model'], 'model')
        prompt = json.dumps(calls[0][1]['messages'], ensure_ascii=False)
        self.assertIn('内置虚构', prompt)
        self.assertNotIn(PRIVATE_LOG, prompt)

    def test_wrong_text_model_can_be_corrected_without_reimporting_or_an_image_service(self):
        calls = []

        def respond(path, payload):
            calls.append((path, payload))
            if payload['model'] != 'working-model':
                raise ProviderError('服务商返回 HTTP 404。请核对模型名称和 API 基础地址。')
            draft = {'summary': {'text': '找到了钥匙。', 'refs': [1]}}
            return {'choices': [{'message': {'content': json.dumps(draft, ensure_ascii=False)}}]}

        with tempfile.TemporaryDirectory() as temp, patch('archive.service.make_request', return_value=respond):
            with TestClient(create_app(Path(temp)), base_url='http://127.0.0.1') as client:
                raw = ('20:01:00 <<守密人>>: ' + PRIVATE_LOG + '。').encode()
                imported = client.post('/api/import', files={'files': ('第一团.txt', raw)}).raise_for_status()
                sid = imported.json()['sessions'][0]['id']
                endpoint = '/api/sessions/' + sid
                settings = {'text_url': TEXT_URL, 'text_model': 'missing-model'}
                incorrect = client.post('/api/settings/test-text', json=settings)
                self.assertEqual(incorrect.status_code, 400)
                self.assertIn('模型名称', incorrect.json()['detail'])
                self.assertEqual(client.get('/api/settings').json()['text_model'], '')
                self.assertEqual(client.get(endpoint).json()['status'], 'imported')
                self.assertEqual(client.get(endpoint + '/raw').content, raw)

                settings['text_model'] = 'working-model'
                self.assertEqual(client.post('/api/settings/test-text', json=settings).raise_for_status().json(), {'ok': True})
                self.assertTrue(all(PRIVATE_LOG not in json.dumps(payload, ensure_ascii=False) for _, payload in calls))
                saved = client.put('/api/settings', json=settings).raise_for_status().json()
                self.assertEqual((saved['image_url'], saved['image_model']), ('', ''))
                self.assertEqual(client.post(endpoint + '/analyze', json={}).status_code, 400)
                client.post(endpoint + '/analyze', json={'consent': True}).raise_for_status()
                for _ in range(100):
                    status = client.get(endpoint).raise_for_status().json()
                    if status['status'] in ('complete', 'failed'):
                        break
                    time.sleep(0.02)
                self.assertEqual(status['status'], 'complete', status.get('error'))
                self.assertEqual(status['summary'], '找到了钥匙。')
                self.assertEqual([item['id'] for item in client.get('/api/library').json()['sessions']], [sid])
                self.assertEqual(client.get(endpoint + '/raw').content, raw)
                self.assertEqual(len(calls), 3)
                self.assertIn(PRIVATE_LOG, json.dumps(calls[-1][1], ensure_ascii=False))
