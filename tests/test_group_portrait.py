import unittest
from contextlib import nullcontext
from threading import Event, RLock, Thread
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from archive.group_portrait import register_group_portrait
from archive.providers import ProviderError


class PortraitStore:
    def __init__(self):
        self.lock = RLock()
        self.saved = {}
        self.images = {}

    def library(self):
        return {'sessions': [{'id': 's1', 'module': '船站'}, {'id': 's2', 'module': '别处'}]}

    def get_session(self, identifier):
        return {'investigators': [{'id': 'a', 'name': '甲', 'appearance': '青衣', 'player': '玩家真名',
                                  'bio': '私下日志'}, {'id': 'b', 'name': '乙', 'appearance': '灰帽'}] if identifier == 's1'
                else [{'id': 'c', 'name': '丙', 'appearance': '白衣'}]}

    def portrait_appearance(self, person, session):
        return next(p['appearance'] for p in self.get_session(session)['investigators'] if p['id']==person)

    def get_module_feature(self, module, feature):
        return self.saved.get((module, feature), {})

    def module_task(self, module, feature):
        return nullcontext()

    def put_module_feature(self, module, feature, data, image=None):
        self.saved[module, feature] = data
        if image:
            self.images[module, feature] = image

    def get_module_feature_image(self, module, feature):
        return self.images.get((module, feature))


class PortraitService:
    def configured(self, kind):
        assert kind == 'image'
        return {'image_model': 'simulator', 'image_style': '旧报摄影'}, 'local-test-only'

    def get_settings(self):
        return {'image_style': '旧报摄影'}


class GroupPortraitTest(unittest.TestCase):
    def setUp(self):
        self.store = PortraitStore()
        app = FastAPI()
        register_group_portrait(app, self.store, PortraitService())
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.path = '/api/p2/portrait'
        self.params = {'module': '船站'}

    def generate(self, **values):
        body = {'investigator_ids': ['a', 'b'], 'consent': True, 'style': '剪影插画', **values}
        return self.client.post(self.path, params=self.params, json=body)

    @patch('archive.group_portrait.generate_image')
    def test_checks_consent_and_cast_before_calling_provider(self, generate):
        self.assertEqual(self.generate(consent=False).status_code, 400)
        self.assertEqual(self.generate(investigator_ids=['a', 'a']).status_code, 400)
        self.assertEqual(self.generate(investigator_ids=['a', 'c']).status_code, 400)
        body = {'investigator_ids': ['a', 'b'], 'consent': True}
        self.assertEqual(self.client.post(self.path, params={'module': '未知'}, json=body).status_code, 400)
        self.assertEqual(self.client.post(self.path, params={'module': '无此模组'}, json=body).status_code, 404)
        generate.assert_not_called()

    @patch('archive.group_portrait.generate_image', return_value=(b'picture', 'image/png', {}))
    def test_saves_image_and_transmits_only_approved_fields(self, generate):
        response = self.generate()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([item['id'] for item in response.json()['current']['members']], ['a', 'b'])
        _, _, prompt, reference = generate.call_args.args
        self.assertIsNone(reference)
        for approved in ('青衣', '灰帽', '剪影插画'):
            self.assertIn(approved, prompt)
        for private in ('玩家真名', '私下日志', '船站'):
            self.assertNotIn(private, prompt)
        stored = self.client.get(self.path, params=self.params).json()
        self.assertEqual({item['id'] for item in stored['roster']}, {'a', 'b'})
        self.assertEqual(stored['current']['style'], '剪影插画')
        image = self.client.get(self.path + '/image', params={**self.params, 'download': True})
        self.assertEqual(image.content, b'picture')
        self.assertIn('attachment', image.headers['content-disposition'])

    @patch('archive.group_portrait.generate_image', return_value=(b'picture', 'image/png', {}))
    def test_failed_retry_preserves_previous_image(self, generate):
        self.assertEqual(self.generate().status_code, 200)
        previous = self.store.get_module_feature('船站', 'portrait')
        generate.side_effect = ProviderError('服务暂不可用')
        self.assertEqual(self.generate(style='水彩').status_code, 502)
        self.assertEqual(self.store.get_module_feature('船站', 'portrait'), previous)
        self.assertEqual(self.store.get_module_feature_image('船站', 'portrait'), ('image/png', b'picture'))

    @patch('archive.group_portrait.generate_image')
    def test_same_module_does_not_submit_a_second_generation(self, generate):
        entered, release = Event(), Event()

        def simulator(*_args):
            entered.set()
            release.wait(3)
            return b'picture', 'image/png', {}

        generate.side_effect = simulator
        results = []
        worker = Thread(target=lambda: results.append(self.generate().status_code))
        worker.start()
        try:
            self.assertTrue(entered.wait(3))
            self.assertEqual(self.generate().status_code, 409)
        finally:
            release.set()
            worker.join(3)
        self.assertEqual(results, [200])
        generate.assert_called_once()

    @patch('archive.group_portrait.generate_image')
    def test_rejects_result_if_member_appearance_changed_during_generation(self, generate):
        old_session = self.store.get_session

        def simulator(*_args):
            def changed(identifier):
                session = old_session(identifier)
                session['investigators'][0]['appearance'] = '更换后的服饰'
                return session

            self.store.get_session = changed
            return b'picture', 'image/png', {}

        generate.side_effect = simulator
        self.assertEqual(self.generate().status_code, 409)
        self.assertFalse(self.store.get_module_feature('船站', 'portrait'))
