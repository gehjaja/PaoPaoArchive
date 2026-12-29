import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from archive import dsh
from archive.demo import SAMPLE
from archive.providers import ProviderError, generate_image
from archive.service import Service
from archive.store import Store


class LinkTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name))
        self.service = Service(self.store)
        self.addCleanup(self.service.close)

    def test_legacy_off_and_cancel(self):
        s = self.service
        old = {'image_url': 'https://example.org', 'image_model': 'x', 'image_style': 'ink',
               'auto_portraits': True, 'text_model':'a', 'text_url':'https://example.org'}
        s.settings_path.write_text(json.dumps(old))
        person = self.store.get_session(self.store.demo()[0]['id'])['investigators'][0]['id']
        with patch('archive.providers._post_json_response') as outbound:
            self.assertFalse(s.get_settings()['image_enabled'])
            self.assertNotIn('_image_secret',s.configured('text')[0])
            with self.assertRaisesRegex(ValueError,'生图功能已关闭'):
                s.queue_portrait(person)
            s.update_settings({'image_enabled': True})
            config, secret = s.configured('image')
            self.assertEqual(config['image_style'], 'ink')
            self.assertIn('_image_secret',s.configured('text')[0])
            gate = threading.Event()
            try:
                for _ in range(2):
                    s.jobs.submit(gate.wait, 10)
                s.queue_portrait(person)
                self.assertTrue(s.pending_images)
                s.update_settings({'image_enabled': False})
                self.assertFalse(s.pending_images)
                self.assertIn('取消',self.store.get_investigator(person)['portrait_error'])
                s.update_settings({'image_enabled': True})
                with self.assertRaisesRegex(ValueError,'生图功能已关闭'):
                    generate_image(config,secret,'example',None)
            finally:
                gate.set()
            outbound.assert_not_called()

    def test_sync_pin_failure_retry_and_source(self):
        s = self.service
        s.update_settings({'text_model':'custom', 'text_url':'https://example.org'})
        sample = SAMPLE[0]
        case = self.store.import_log(sample['file'], sample['raw'].encode())['id']
        with patch('archive.dsh.call') as call, patch('archive.service.make_request') as fallback:
            call.return_value = {'provider':'p1','model':'m1'}
            s.sync_dsh()
            snapshot = s.configured('text')
            call.return_value = {'provider':'p2','model':'m2'}
            self.assertEqual(s.configured('text')[0]['text_model'],'m1')
            call.side_effect = ProviderError('额度不足')
            s._analyze(case,*snapshot)
            self.assertIn('额度不足',self.store.get_session(case)['error'])
            self.assertEqual(call.call_args.args[1]['provider'],'p1')
            first = self.store.checkpoints(case)[-1]
            call.side_effect = None
            call.return_value = {'provider':'p2','model':'m1'}
            s.sync_dsh()
            call.return_value = {'text':json.dumps({'module':{'text':'《潮声钟楼》','refs':[1]},
                'summary':{'text':'码头','refs':[1]}})}
            s._analyze(case,*s.configured('text'))
            self.assertEqual(self.store.get_session(case)['module'],'潮声钟楼')
            self.assertNotEqual(first['signature'],self.store.checkpoints(case)[-1]['signature'])
            fallback.assert_not_called()
            s.update_settings({'text_source':'api'})
            self.assertEqual(s.configured('text')[0]['text_model'],'custom')

    def test_resume_only_before_dispatch(self):
        s = self.service
        s.update_settings({'text_source':'dsh','dsh_provider':'test','dsh_model':'fixed'})
        sample = SAMPLE[0]
        case = self.store.import_log(sample['file'], sample['raw'].encode())['id']
        data = {'text':json.dumps({'summary':{'text':'钟楼','refs':[1]}})}
        with patch('archive.dsh.call', side_effect=[dsh.Offline('offline'), {'ok':True}, data]) as call, \
                patch.object(s.stopping, 'wait') as wait:
            s._analyze(case,*s.configured('text'))
            self.assertEqual([c.args[0] for c in call.call_args_list],['/infer','/status','/infer'])
            self.assertEqual(self.store.get_session(case)['status'],'complete')
            wait.assert_called_once_with(10)
        self.assertNotIn('钟楼',(self.store.directory/'connection.log').read_text(encoding='utf8'))
        self.store.clear_checkpoints(case)
        with patch('archive.dsh.call', side_effect=dsh.Uncertain('结果未知')) as call:
            s._analyze(case,*s.configured('text'))
            self.assertEqual(call.call_count,1)
            self.assertEqual(self.store.get_session(case)['status'],'failed')

    def test_disconnect_during_send_never_retried(self):
        import hmac
        key = b'test'
        path = self.store.directory/'PaoPaoArchive'
        path.mkdir()
        (path/'dsh-connector.json').write_text(json.dumps({'key':'YWJj','port':1234,
            'proof':hmac.digest(key,b'1234','sha256').hex()}))
        with patch.dict(os.environ,LOCALAPPDATA=str(self.store.directory)), \
                patch('archive.dsh._dpapi',return_value=key), \
                patch('archive.dsh.http.client.HTTPConnection') as conn:
            http = conn.return_value
            http.getresponse.return_value.status = 200
            def body(limit):
                nonce = json.loads(http.request.call_args.args[2])['nonce']
                return json.dumps({'signature':hmac.digest(key,('status:'+nonce).encode(),'sha256').hex()})
            http.getresponse.return_value.read.side_effect = body
            http.request.side_effect = [None,ConnectionResetError()]
            with self.assertRaises(dsh.Uncertain):
                dsh.call('/infer',{'user':'test'})
            self.assertEqual(http.request.call_count,2)

    def test_stop_and_model_change_while_waiting(self):
        s = self.service
        s.update_settings({'text_source':'dsh','dsh_provider':'test','dsh_model':'fixed'})
        sample = SAMPLE[0]
        case = self.store.import_log(sample['file'], sample['raw'].encode())['id']
        with patch('archive.dsh.call',side_effect=[dsh.Offline('offline'),{'ok':True}]) as call, \
                patch.object(s.stopping,'wait',side_effect=lambda t:s.update_settings({'dsh_model':'new'})):
            s._analyze(case,*s.configured('text'))
            self.assertIn('已更改', self.store.get_session(case)['error'])
            self.assertEqual(call.call_count,2)
        with patch('archive.dsh.call',side_effect=dsh.Offline('offline')) as call, \
                patch.object(s.stopping,'wait',side_effect=lambda t:s.stopping.set()):
            s._analyze(case,*s.configured('text'))
            self.assertIn('应用退出', self.store.get_session(case)['error'])
            self.assertEqual(call.call_count,1)

    def test_missing_connector(self):
        with patch.dict(os.environ,LOCALAPPDATA=str(self.store.directory)):
            with self.assertRaisesRegex(ProviderError,'未启动'):
                dsh.call('/status')

