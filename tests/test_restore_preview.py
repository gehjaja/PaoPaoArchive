import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from archive.app import create_app


class RestorePreviewTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app = create_app(root)
        self.store = app.state.store
        self.api = self.enterContext(TestClient(app, base_url='http://localhost'))
        self.sid = self.store.import_log('塔楼.txt', (
            '甲（饰演甲）：我扮演甲\n乙（饰演乙）：我扮演乙\n'
            '守密人：【在场：甲、乙】\n守密人：你们听见塔楼的暗号。').encode())['id']
        self.params = dict(module='塔楼')
        self.store.edit_session(self.sid, self.params)
        self.info = self.api.get('/api/screening', params=self.params).raise_for_status().json()
        self.ids = [p['id'] for p in self.info['people']]
        self.frame = self.api.get('/api/screening/play', params=self.params).raise_for_status().json()['rows'][0]['id']

    def limit(self, audience, unlock=False):
        info = self.api.get('/api/screening', params=self.params).raise_for_status().json()
        info['edits']['cuts'][self.frame] = {'audience': audience}
        info['edits']['unlocked'] = [self.sid] if unlock else []
        self.api.put('/api/screening', params=self.params, json=info).raise_for_status()

    def upload(self, content, guard=None):
        url = '/api/restore/preview' if guard is None else '/api/restore'
        return self.api.post(url, params={} if guard is None else {'guard': guard},
                             files={'file': ('archive.zip', content)})

    def test_permissions_only_changes_are_not_reported_as_no_difference(self):
        original = self.store.backup()
        self.limit(self.ids, unlock=True)
        wider = self.store.backup()
        self.limit([])
        diff = self.upload(original).raise_for_status().json()
        self.assertEqual(diff['sessions']['changed'], 0)
        self.assertEqual(diff['limits']['removed'], 1)
        self.assertEqual(diff['privacy']['wider_limits'], 1)
        self.assertNotIn('塔楼的暗号', str(diff))
        self.assertNotIn(self.sid, str(diff))
        changed = self.upload(wider).raise_for_status().json()
        self.assertEqual(changed['limits']['changed'], 1)
        self.assertEqual(changed['privacy']['wider_limits'], 1)
        self.assertEqual(changed['grants']['added'], 1)
        self.assertEqual(self.upload(original, changed['guard']).status_code, 409)
        self.assertNotIn('塔楼的暗号', self.api.get('/api/screening/play', params=dict(self.params, view=self.ids[0])).text)
        self.upload(wider, changed['guard']).raise_for_status()
        self.assertEqual(self.upload(wider).json()['privacy']['wider_limits'], 0)
        self.limit([self.ids[0]])
        narrower = self.store.backup()
        self.limit(self.ids)
        self.assertEqual(self.upload(narrower).json()['privacy']['wider_limits'], 0)

    def test_stale_local_or_uploaded_preview_cannot_discard_new_edits(self):
        old = self.store.backup()
        local = '/api/vault/' + self.store.recovery_point('session')
        diff = self.api.post(local + '/preview').raise_for_status().json()
        check = self.upload(old).raise_for_status().json()
        self.store.edit_session(self.sid, {'title': '刚刚校对的标题'})
        self.assertEqual(self.upload(old, check['guard']).status_code, 409)
        result = self.api.post(local + '/restore', params={'guard': diff['guard']})
        self.assertEqual(result.status_code, 409)
        self.assertIn('重新预览', result.text)
        self.assertEqual(self.store.get_session(self.sid)['title'], '刚刚校对的标题')
        fresh = self.api.post(local + '/preview').raise_for_status().json()
        self.api.post(local + '/restore', params={'guard': fresh['guard']}).raise_for_status()
        self.assertNotEqual(self.store.get_session(self.sid)['title'], '刚刚校对的标题')

    def test_keeper_only_review_and_life_are_counted_separately(self):
        from archive.life_data import read, write
        backup = self.store.backup()
        url = '/api/p3/dossiers/review'
        item = self.api.get(url, params=dict(self.params, scope='all')).json()['items'][0]
        self.api.put(url, params=self.params, json=dict(item=item['id'], session=self.sid, investigators=[])).raise_for_status()
        with self.store.connect() as db:
            revision, data = read(db, self.ids[0])
            data.periods[self.sid] = '1926-01-07'
            write(db, self.ids[0], revision, data)
        diff = self.upload(backup).raise_for_status().json()
        self.assertEqual(diff['reviews']['removed'], 1)
        self.assertEqual(diff['privacy']['wider_reviews'], 1)
        self.assertEqual(diff['life_profiles']['removed'], 1)
