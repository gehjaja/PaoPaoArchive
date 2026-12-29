from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from archive.app import create_app
from archive.automation import Folder, Intake, Watch
from archive.providers import ProviderError
from test_api import completion, log


class IntakeRetryTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = create_app(self.root / 'data')
        self.store = self.app.state.store
        self.service = self.app.state.service
        self.service.update_settings({'text_url': 'http://127.0.0.1:8766/v1', 'text_model': 'offline'})
        self.addCleanup(self.service.close)
        self.client = TestClient(self.app, base_url='http://localhost')
        self.addCleanup(self.client.close)
        self.intake = self.app.state.intake
        self.intake.configure(Watch(enabled=True, folders=[
            Folder(path=str(self.root), auto=True, module='无星车站')
        ]))
        self.write('first.txt')
        self.task, = self.intake.tasks
        self.sid = self.task['sid']
        self.job = '/api/jobs/' + self.sid
        self.form = '/api/intake/' + self.task['id']
        self.session = '/api/sessions/' + self.sid + '/analyze'
        mock = patch('archive.service.make_request')
        self.model = mock.start().return_value
        self.model.return_value = completion('车站', '记者')
        self.addCleanup(mock.stop)

    def write(self, name):
        (self.root / name).write_bytes(log('原件'))
        for _ in range(3):
            self.intake.scan()

    def post(self, path, consent=True, action='分析'):
        return self.client.post(path, json={'action': action, 'consent': consent})

    def task_view(self):
        tasks = self.client.get('/api/intake').raise_for_status().json()['tasks']
        return next(t for t in tasks if t['id'] == self.task['id'])

    def wait(self, terminal='完成'):
        deadline = monotonic() + 4
        while monotonic() < deadline:
            if self.sid not in self.service.analyzing and self.task['status'] == terminal:
                return
            sleep(.02)
        self.fail(f"归档任务仍为 {self.task['status']}，预期 {terminal}")

    def previous_failure(self):
        self.store.fail_analysis(self.sid, '模拟中断')
        self.task.update(status='失败', error='模拟中断', calls=3, usage={'total_tokens': 120}, progress=70)
        self.intake.persist()

    def assert_recovered(self):
        self.wait()
        self.assertEqual(self.store.get_session(self.sid)['status'], 'complete')
        task = self.task_view()
        self.assertEqual((task['progress'], task['calls'], task['error']), (100, 1, ''))
        self.assertEqual(task['usage'], {'total_tokens': 53})
        restored = Intake(self.store, self.service).tasks[0]
        for key in ('status', 'usage', 'calls', 'error', 'progress'):
            self.assertEqual(restored[key], task[key])
        self.assertEqual(self.model.call_count, 1)

    def test_job_retry_updates_the_original_without_claiming_a_skipped_duplicate(self):
        self.previous_failure()
        self.write('duplicate.txt')
        self.assertEqual(self.intake.tasks[-1]['status'], '已跳过')
        self.assertEqual(self.post(self.job, False).status_code, 400)
        self.assertEqual(self.model.call_count, 0)
        self.post(self.job).raise_for_status()
        self.assert_recovered()
        self.assertEqual(self.intake.tasks[-1]['status'], '已跳过')
        self.assertEqual(self.post(self.job).status_code, 409)
        self.assertEqual(self.model.call_count, 1)

    def test_session_analysis_updates_the_same_task(self):
        self.previous_failure()
        self.assertEqual(self.post(self.session, False).status_code, 400)
        self.post(self.session).raise_for_status()
        self.assert_recovered()

    def test_import_with_analysis_reuses_existing_intake_record(self):
        self.previous_failure()
        self.client.post('/api/import', files={'files': ('again.txt', log('原件'))},
                         data={'analyze': 'true', 'consent': 'true'}).raise_for_status()
        self.assert_recovered()

    def test_live_retry_replaces_previous_usage_and_rejects_another_submission(self):
        self.previous_failure()
        running, release = Event(), Event()
        def hold(*_):
            running.set()
            self.assertTrue(release.wait(5))
            return completion('告示', '记者')
        self.model.side_effect = hold
        try:
            self.post(self.job).raise_for_status()
            self.assertTrue(running.wait(3))
            current = self.task_view()
            self.assertEqual(current['status'], '分析中')
            self.assertEqual((current['progress'], current['calls'], current['usage'], current['error']),
                             (0, 1, {}, ''))
            self.assertEqual(self.post(self.job).status_code, 409)
        finally:
            release.set()
        self.assert_recovered()

    def test_failed_attempt_stays_failed_when_only_refreshing_the_report(self):
        self.model.side_effect = ProviderError('暂时离线')
        self.post(self.form).raise_for_status()
        self.wait('失败')
        self.post(self.form, False, '重试').raise_for_status()
        self.assertEqual(self.task['status'], '失败')
        self.assertIn('暂时离线', self.task['error'])
        self.assertEqual(self.model.call_count, 1)

    def test_completed_session_with_an_old_failure_can_refresh_offline(self):
        self.post(self.session).raise_for_status()
        self.wait()
        self.task.update(status='失败', error='旧的失败提示')
        self.intake.persist()
        current = self.task_view()
        self.assertTrue(current['report_outdated'])
        self.post(self.form, False, '重试').raise_for_status()
        self.assertFalse(self.task_view().get('report_outdated'))
        self.assert_recovered()

    def test_manual_session_does_not_create_a_watched_task(self):
        other = self.store.import_log('manual.txt', log('手动'))['id']
        self.post('/api/sessions/' + other + '/analyze').raise_for_status()
        self.service.close()
        self.assertEqual(self.store.get_session(other)['status'], 'complete')
        self.assertEqual(len(self.intake.tasks), 1)
        self.assertEqual(self.task['calls'], 0)

    def test_model_omitting_usage_does_not_turn_into_a_zero_token_report(self):
        result = completion('车站', '记者')
        result.pop('usage')
        self.model.return_value = result
        self.post(self.form).raise_for_status()
        self.wait()
        self.assertEqual(self.task['calls'], 1)
        self.assertEqual(self.task['usage_reports'], 0)
        self.assertEqual(self.task['usage'], {})

    def test_recovery_point_failure_keeps_the_analysis_and_can_be_fixed_locally(self):
        with patch.object(self.store, 'recovery_point', side_effect=OSError('可用空间不足')):
            self.post(self.form).raise_for_status()
            self.wait('失败')
            view = self.task_view()
            self.assertTrue(view['report_outdated'])
            self.assertIn('可用空间不足', view['error'])
            self.assertEqual(self.post(self.form).status_code, 409)
        self.post(self.form, False, '重试').raise_for_status()
        self.assert_recovered()

    def test_old_failed_attempt_does_not_supply_billing_for_a_later_session(self):
        self.post(self.session).raise_for_status()
        self.wait()
        self.task.update(status='失败', error='旧失败', calls=4, usage={'total_tokens': 29})
        self.intake.persist()
        other = create_app(self.root / 'data')
        self.addCleanup(other.state.service.close)
        with TestClient(other, base_url='http://localhost') as client:
            self.assertTrue(client.get('/api/intake').json()['tasks'][0]['report_outdated'])
            self.assertEqual(client.post(self.form, json={'action':'分析','consent':True}).status_code,409)
            result=client.post(self.form, json={'action':'重试'}).raise_for_status().json()['tasks'][0]
            self.assertEqual(result['status'],'完成')
            self.assertTrue(result['usage_unknown'])
            self.assertNotIn('usage',result)
            self.assertNotIn('calls',result)
            self.assertFalse(other.state.service.calls)
        self.assertEqual(self.model.call_count,1)

    def test_skipped_copy_cannot_generate_another_analysis(self):
        self.write('duplicate.txt')
        path='/api/intake/'+self.intake.tasks[-1]['id']
        self.assertEqual(self.post(path).status_code,409)
        self.assertEqual(self.post(path,False,'重试').status_code,409)
        self.assertEqual(self.model.call_count,0)

    def test_stale_retry_confirmation_cannot_repeat_an_analysis_from_either_page(self):
        self.previous_failure()
        retry = {'action': '分析', 'consent': True, 'retry_only': True}
        self.assertEqual(self.client.post(self.session, json={**retry, 'reset': True}).status_code, 400)
        self.client.post(self.session, json=retry).raise_for_status()
        self.assert_recovered()
        for path in (self.form, self.session, self.job):
            self.assertEqual(self.client.post(path, json=retry).status_code, 409, path)
        self.assertEqual(self.model.call_count, 1)

    def test_manual_reset_still_allows_deliberate_reanalysis(self):
        self.post(self.session).raise_for_status()
        self.wait()
        self.client.post(self.session, json={'consent': True, 'reset': True}).raise_for_status()
        self.wait()
        self.assertEqual(self.model.call_count, 2)
        self.assertEqual(self.task['calls'], 1)
