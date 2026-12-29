from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from archive.app import create_app


class EasyImportTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = create_app(Path(folder.name))
        self.service = self.app.state.service
        self.addCleanup(self.service.close)
        self.api = TestClient(self.app, base_url='http://localhost')
        self.addCleanup(self.api.close)
        self.files = [('files', ('一团.txt', '林（饰演沈知秋）：我扮演沈知秋。\n守密人：钟响了。'.encode()))]

    def review(self):
        return self.api.post('/api/import/preview',files=self.files).raise_for_status().json()

    def commit(self, preview, **options):
        plan = dict(token=preview['token'], sources=[], choices=[item['proposed_source'] for item in preview['files']])
        return self.api.post('/api/import',files=self.files,data=dict(plan=json.dumps(plan),**options))

    def test_unconfigured_local_save_is_useful_and_duplicate_opens_the_same_session(self):
        review=self.review()
        self.assertIsNone(review['target'])
        self.assertEqual(self.app.state.store.library()['sessions'],[])
        with patch.object(self.service,'configured',side_effect=AssertionError):
            original=self.commit(review).raise_for_status().json()['sessions'][0]
            repeat=self.review()
        self.assertEqual(repeat['files'][0]['duplicate_id'],original['id'])
        self.assertEqual(len(self.app.state.store.library()['investigators']),1)

    def test_dsh_preview_never_connects_and_changed_destination_requires_new_review(self):
        self.service.update_settings(dict(text_source='dsh',dsh_provider='渠道甲',dsh_model='示例模型'))
        with patch('archive.dsh.request_for',side_effect=AssertionError), \
             patch.object(self.app.state.intake,'queue_analysis',side_effect=AssertionError):
            review=self.review()
            target=review['target']
            self.assertEqual((target['source'],target['channel'],target['model']),('dsh','渠道甲','示例模型'))
            self.assertFalse(target['portraits'])
            self.assertEqual(self.commit(review,analyze=True,analysis_target=target['token']).status_code,400)
            self.service.update_settings(dict(dsh_provider='渠道乙'))
            response=self.commit(review,analyze=True,consent=True,analysis_target=target['token'])
            self.assertEqual(response.status_code,409)
            self.assertIn('重新核对',response.text)
            self.assertEqual(self.app.state.store.library()['sessions'],[])

    def test_only_new_files_are_queued_and_the_confirmed_model_is_used(self):
        self.service.update_settings(dict(text_model='client-1',text_url='https://example.com/private-api/v1'))
        original=self.commit(self.review()).raise_for_status().json()['sessions'][0]
        self.files.extend([('files',('二团.txt','守密人：调查员到达月台。'.encode()))]*2)
        review=self.review()
        self.assertEqual(review['target']['channel'],'example.com')
        self.assertNotIn('private-api',json.dumps(review))
        with patch.object(self.app.state.intake,'queue_analysis') as queue:
            results=self.commit(review,analyze=True,consent=True,analysis_target=review['target']['token']).raise_for_status().json()['sessions']
        self.assertEqual([i['duplicate'] for i in results],[True,False,True])
        self.assertEqual(results[0]['id'],original['id'])
        queue.assert_called_once()
        self.assertEqual(queue.call_args.args[0],results[1]['id'])
        self.assertEqual(queue.call_args.kwargs['config'][0]['text_model'],'client-1')

    def test_new_image_fees_or_new_endpoint_cannot_inherit_an_old_confirmation(self):
        self.service.update_settings(dict(text_model='client-1',text_url='https://example.com/v1',
            image_url='https://example.org/v1',image_model='drawing',auto_portraits=True,image_enabled=False))
        review=self.review()
        self.assertFalse(review['target']['portraits'])
        for delta in [dict(image_enabled=True),dict(text_url='https://example.com/new')]:
            self.service.update_settings(delta)
            response=self.commit(review,analyze=True,consent=True,analysis_target=review['target']['token'])
            self.assertEqual(response.status_code,409)
            review=self.review()
            self.assertTrue(review['target']['portraits'])
