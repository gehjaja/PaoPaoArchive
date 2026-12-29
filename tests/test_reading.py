from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from archive.app import create_app


class DirectReadingTests(unittest.TestCase):
    def setUp(self):
        home = TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        self.api = self.client(self.root)
        self.log = '林夏（饰演沈知秋）：我扮演沈知秋。\n守密人：钟楼落满灰尘。'

    def client(self, folder):
        app = create_app(folder)
        self.addCleanup(app.state.service.close)
        api = TestClient(app, base_url='http://localhost')
        self.addCleanup(api.close)
        return api

    def pick(self, text, filename='今日.txt', **extra):
        return self.api.post('/api/import/open', files=[('files', (filename, text.encode()))],
                             data=extra).raise_for_status().json()

    def test_open_deduplicate_continue_and_never_send_even_with_saved_model(self):
        service = self.api.app.state.service
        service.update_settings(dict(text_source='dsh', dsh_provider='测试', dsh_model='本地模拟'))
        with patch.object(service, 'configured', side_effect=AssertionError), \
                patch.object(self.api.app.state.intake, 'queue_analysis', side_effect=AssertionError), \
                patch('archive.dsh.request_for', side_effect=AssertionError):
            item = self.pick(self.log, analyze='true', consent='true')['opened']
            self.assertFalse(item['duplicate'])
            twin = self.pick(self.log.replace('\n', '\r\n'), '另一个名字.txt')['opened']
            self.assertTrue(twin['duplicate'])
            self.assertEqual(item['id'], twin['id'])
            child = self.pick(self.log + '\n守密人：快走。')['opened']
            self.assertEqual(child['continuation'], {'from_session_id':item['id'], 'skipped_messages':2})
            page = self.api.get('/api/sessions/'+child['id']+'/reading').raise_for_status().json()
            self.assertEqual([m['text'] for m in page['session']['messages']], ['快走。'])
            self.assertEqual(page['target']['channel'], '测试')
            self.assertEqual(len(self.api.get('/api/library').json()['sessions']), 2)

    def test_a_different_log_with_the_same_name_needs_a_decision_before_writing(self):
        self.pick(self.log)
        changed = '守密人：另外一个故事。'
        preview = self.pick(changed)['review']
        self.assertEqual(preview['files'][0]['kind'], 'review')
        self.assertEqual(len(self.api.get('/api/library').json()['sessions']), 1)
        body = dict(token=preview['token'], sources=[], choices=[None])
        reply = self.api.post('/api/import',files=[('files',('今日.txt',changed.encode()))],
                              data={'plan':json.dumps(body)})
        self.assertFalse(reply.raise_for_status().json()['sessions'][0]['duplicate'])
        self.assertEqual(len(self.api.get('/api/library').json()['sessions']), 2)

    def test_no_silent_import_of_unidentified_text_or_batch(self):
        self.assertIn('warning', self.pick('这是我的备忘录'))
        self.assertIn('warning', self.pick('备忘录：下班记得带伞。'))
        self.assertIn('warning', self.pick('   \n    '))
        self.assertEqual(self.api.post('/api/import/open',files=[('files',('a.txt',b'a'))]*2).status_code,400)
        self.assertEqual(self.api.post('/api/import/open',files=[('files',('a.exe',b'a'))]).status_code,400)
        self.assertEqual(self.api.get('/api/library').json()['sessions'], [])

    @staticmethod
    def transcript(theme, count=70):
        return [f'{"守密人" if i%2 else "林夏"}：{theme}第{i}段。' for i in range(count)]

    def test_occasional_unsigned_lines_still_open_with_the_original_and_warning(self):
        lines=self.transcript('海港')
        lines.insert(3,'远处传来三声汽笛。')
        opened=self.pick('\n'.join(lines))['opened']
        detail=self.api.get('/api/sessions/'+opened['id']+'/reading').json()['session']
        self.assertEqual(detail['parse_quality']['unmatched'],1)
        self.assertTrue(detail['warnings'])
        self.assertEqual(detail['messages'][3]['text'],lines[3])
        self.assertFalse(detail['messages'][3]['speaker'])

    def test_quick_open_still_checks_corrupt_or_hard_to_identify_files(self):
        lines=self.transcript('港口')
        cases=[lines+['有疑问的内容']*12,lines[:5]+['记录一'],lines+['\x00不可靠'],
               ['甲：仅有一个说话人。']*70+['记录二']]
        for case in cases:
            self.assertIn('warning',self.pick('\n'.join(case)))
        self.assertFalse(self.api.get('/api/library').json()['sessions'])

    def test_long_unrelated_stories_with_same_filename_and_boilerplate_keep_all_lines(self):
        opening=self.transcript('开团',4)
        first=self.pick('\n'.join(opening+self.transcript('海港')))['opened']
        second='\n'.join(opening+self.transcript('钟楼'))
        # Detailed imports retain the ability to compare and explicitly choose.
        full=self.api.post('/api/import/preview',files=[('files',('今日.txt',second.encode()))]).json()
        self.assertEqual(full['files'][0]['kind'],'review')
        opened=self.pick(second)['opened']
        self.assertNotEqual(first['id'],opened['id'])
        self.assertNotIn('continuation',opened)
        self.assertEqual(self.api.get('/api/sessions/'+opened['id']+'/raw').content,second.encode())
        self.assertEqual(self.pick(second,'另一个文件名.txt')['opened']['id'],opened['id'])
        extra=self.pick(second+'\n守密人：全新的内容。')['opened']
        self.assertEqual(extra['continuation'],{'from_session_id':opened['id'],'skipped_messages':74})
        self.assertEqual(len(self.api.get('/api/library').json()['sessions']),3)

    def test_old_revisions_subset_and_moved_passage_still_need_a_choice(self):
        original=self.transcript('门厅',100)
        self.pick('\n'.join(original))
        variants=[['守密人：修正开头。']+original[1:],original[:70],
                  self.transcript('楼梯')+original[60:65],
                  self.transcript('船舱')+original[::6]]
        for variant in variants:
            self.assertEqual(self.pick('\n'.join(variant))['review']['files'][0]['kind'],'review')
        self.assertEqual(len(self.api.get('/api/library').json()['sessions']),1)

    def test_repeated_text_and_single_speaker_are_not_enough_to_remove_a_conflict(self):
        self.pick('\n'.join(self.transcript('钟楼')))
        for variant in [self.transcript('同样的话',2)*50,[f'守密人：天台第{i}句' for i in range(70)]]:
            self.assertIn('review',self.pick('\n'.join(variant)))
        self.assertEqual(len(self.api.get('/api/library').json()['sessions']),1)

    def test_weak_match_does_not_hide_a_real_conflict_or_invalidate_manual_review(self):
        self.pick('\n'.join(self.transcript('走廊')))
        original=self.transcript('喧闹街市')
        self.pick('\n'.join(original))
        text='\n'.join(['守密人：新增说明。']+original)
        preview=self.pick(text)['review']
        self.assertEqual(len(preview['files'][0]['candidates']),2)
        plan=dict(token=preview['token'],sources=[],choices=[None])
        self.api.post('/api/import',files=[('files',('今日.txt',text.encode()))],
                      data={'plan':json.dumps(plan)}).raise_for_status()
        self.assertEqual(len(self.api.get('/api/library').json()['sessions']),3)

    def test_ambiguous_edited_export_does_not_overwrite_the_first_log_or_resume_stale_plan(self):
        first = self.pick(self.log)['opened']['id']
        text = self.log + '\n守密人：新的钟声。'
        preview = self.api.post('/api/import/preview',files=[('files',('今日.txt',text.encode()))]).json()
        self.pick(text)
        body=dict(token=preview['token'],sources=[],choices=[first])
        stale=self.api.post('/api/import',files=[('files',('今日.txt',text.encode()))],
                            data={'plan':json.dumps(body)})
        self.assertEqual(stale.status_code,409)
        self.assertEqual(self.api.get('/api/sessions/'+first+'/raw').content,self.log.encode())
        self.assertEqual(len(self.api.get('/api/library').json()['sessions']),2)

    def test_last_opened_and_per_session_progress_survive_restart_but_never_cross_libraries(self):
        older = self.pick(self.log)['opened']['id']
        later = self.pick('守密人：潮水涨起来了。','次日.txt')['opened']['id']
        def page(sid):
            return '/api/sessions/'+sid+'/reading'
        self.assertEqual(self.api.get(page(older)).json()['position'], 1)
        self.assertNotIn('reading', self.api.get('/api/library').json())
        for sid, at in [(older,2), (later,1), (older,2)]:
            self.api.put(page(sid), json={'position':at}).raise_for_status()
        again = self.client(self.root)
        self.assertEqual(again.get('/api/library').json()['reading'],dict(session_id=older,position=2))
        self.assertEqual(again.get(page(older)).json()['position'],2)
        self.assertEqual(again.get(page(later)).json()['position'],1)
        independent = self.client(self.root/'empty')
        self.assertNotIn('reading', independent.get('/api/library').json())
        self.assertEqual(independent.put(page(later),json={'position':1}).status_code,404)
        self.assertNotIn('沈知秋',(self.root/'reading.json').read_text('utf8'))
        self.assertEqual(self.api.put(page(older),json={'position':99999}).status_code,400)
        self.assertEqual(self.api.put(page(older),json={'position':0}).status_code,422)
        self.api.delete('/api/sessions/'+older).raise_for_status()
        self.assertEqual(again.get('/api/library').json()['reading']['session_id'],later)
        (self.root/'reading.json').write_text('{bad',encoding='utf8')
        self.assertNotIn('reading', again.get('/api/library').json())
        self.assertEqual(again.get(page(later)).raise_for_status().json()['position'],1)

    def test_an_old_reader_cannot_charge_a_changed_model_or_start_twice(self):
        service = self.api.app.state.service
        service.update_settings(dict(text_url='https://example.com/v1',text_model='A'))
        sid = self.pick(self.log)['opened']['id']
        endpoint = '/api/sessions/'+sid
        target = self.api.get(endpoint+'/reading').raise_for_status().json()['target']
        body = {'analysis_target':target['token']}
        with patch.object(service.jobs, 'submit') as submit:
            self.assertGreaterEqual(self.api.post(endpoint+'/analyze',json=body).status_code,400)
            body.update(consent=True)
            service.update_settings(dict(text_model='B'))
            self.assertEqual(self.api.post(endpoint+'/analyze',json=body).status_code,409)
            submit.assert_not_called()
            body['analysis_target']=self.api.get(endpoint+'/reading').json()['target']['token']
            self.api.post(endpoint+'/analyze',json=body).raise_for_status()
            self.assertEqual(self.api.post(endpoint+'/analyze',json=body).status_code,409)
            submit.assert_called_once()
