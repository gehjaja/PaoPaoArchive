"""Regression tests for RC8. The keeper edits one archive from several pages."""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from archive.app import create_app
from archive.life_export import Selection, bundle
from archive.screening import Edits, Cut, read_edits
from archive.timecapsule import hash_of


class VisibilityEditTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app = create_app(root)
        self.store = app.state.store
        self.api = self.enterContext(TestClient(app, base_url='http://localhost'))
        self.film = '/api/screening'
        self.book = '/api/p3/dossiers'
        self.module = {'module': '潮汐'}
        raw = ('小甲（饰演甲）：我扮演甲\n小乙（饰演乙）：我扮演乙\n'
               '守密人：【在场：甲、乙】\n守密人：你们听到钟响。\n'
               '守密人：你们看到天台的脚印。\n守密人：你们看到红灯。')
        self.sid = self.store.import_log('潮汐.txt', raw.encode())['id']
        self.store.edit_session(self.sid, self.module)
        people = {p['name']: p['id'] for p in self.info()['people']}
        self.a, self.b = people['甲'], people['乙']
        self.shared, self.restricted, self.private = [r['id'] for r in self.movie('keeper')['rows']]
        self.paper = '/api/paper/' + self.sid

    def info(self):
        return self.api.get(self.film, params=self.module).raise_for_status().json()

    def movie(self, view):
        return self.api.get(self.film + '/play', params=dict(self.module, view=view)).raise_for_status().json()

    def restrict(self):
        info = self.info()
        edits = info['edits']
        edits['cuts'][self.restricted] = dict(boundary='split', audience=[self.a], title='天台',
                                              adaptation='改编', share=['public'])
        edits['cuts'][self.private] = dict(audience=[], share=[self.b])
        edits['unlocked'] = [self.sid]
        edits['clips'] = [dict(start=self.shared, end=self.private, title='现场')]
        self.api.put(self.film, params=self.module, json=info).raise_for_status()

    def assert_markers(self, view, data):
        self.assertIn('钟响', data)
        self.assertEqual('天台' in data, view in (self.a, 'keeper'))
        self.assertEqual('红灯' in data, view == 'keeper')

    def verify_all(self):
        for view in ('keeper', 'public', self.a, self.b):
            self.assert_markers(view, str(self.movie(view)['rows']))
            self.assert_markers(view, self.api.get('/api/time/' + self.sid, params={'view': view}).raise_for_status().text)
            self.assert_markers(view, self.api.get(self.paper, params={'view': view}).raise_for_status().text)
            if view != 'keeper':
                opt = Selection(view='public' if view == 'public' else 'personal', hide=False, parts=['回放'])
                self.assert_markers(view, bundle(self.store, self.a if view == 'public' else view, opt)[3])
        query = dict(self.module, through=self.sid)
        with zipfile.ZipFile(io.BytesIO(self.api.get(self.book + '/export-all', params=query).raise_for_status().content)) as z:
            for who, name in ((self.a, '甲'), (self.b, '乙')):
                html = self.api.get(self.book + '/export', params=dict(query, investigator=who)).raise_for_status().text
                self.assert_markers(who, html)
                self.assertEqual(z.read(next(k for k in z.namelist() if name in k)).decode(), html)

    def test_reset_keeps_only_limits_through_reopen_and_restore(self):
        self.restrict()
        self.verify_all()
        self.api.put(self.film + '/progress', params=dict(self.module, scope='demo', frame=self.restricted)).raise_for_status()
        for _ in range(2):
            before = self.info()
            self.api.delete(self.film, params=dict(self.module, revision=before['revision'])).raise_for_status()
            self.store.restore(self.store.backup())
            with self.store.connect() as db:
                revision, saved = read_edits(db, '潮汐')
                self.assertGreater(revision, before['revision'])
                self.assertEqual(saved, Edits(cuts={self.restricted: Cut(audience=[self.a]), self.private: Cut(audience=[])}))
                self.assertFalse(db.execute('SELECT 1 FROM screening_progress').fetchone())
            self.assertEqual(self.api.put(self.film, params=self.module, json=before).status_code, 409)
            self.verify_all()

    def test_explicit_private_limit_is_not_a_public_grant(self):
        info = self.info()
        info['edits']['cuts'][self.private] = {'audience': [self.a, self.b]}
        self.api.put(self.film, params=self.module, json=info).raise_for_status()
        for view in (self.a, self.b):
            self.assertIn('红灯', str(self.movie(view)))
        self.assertNotIn('红灯', str(self.movie('public')))
        self.store.merge_investigators(self.b, self.a)
        self.assertNotIn('红灯', str(self.movie('public')))
        self.assertIn('红灯', str(self.movie(self.a)))

    def test_correction_cannot_overwrite_an_unrelated_limit(self):
        self.restrict()
        info = self.info()
        info['edits']['cuts'][self.restricted]['title'] = '新标题'
        info['edits']['cuts'][self.private]['audience'] = None
        info['audience_changes'] = [self.restricted]
        self.assertEqual(self.api.put(self.film, params=self.module, json=info).status_code, 409)
        self.verify_all()
        info['audience_changes'] = [self.private]
        self.api.put(self.film, params=self.module, json=info).raise_for_status()
        self.assertIn('红灯', str(self.movie('public')))
        self.assertNotIn('天台', str(self.movie(self.b)))

    def test_identical_revision_cannot_overwrite_restored_archive(self):
        self.restrict()
        archive = self.store.backup()
        rev = self.info()['revision']
        with self.store.connect() as db:
            db.execute('UPDATE screenings SET edits=?', (Edits().model_dump_json(),))
        stale = self.info()
        self.store.restore(archive)
        self.assertEqual(self.info()['revision'], rev)
        self.assertEqual(self.api.put(self.film, params=self.module, json=stale).status_code, 409)
        self.assertEqual(self.api.delete(self.film, params=dict(self.module, revision=rev, guard=stale['guard'])).status_code, 409)
        self.verify_all()

    def test_individual_download_compares_the_reviewed_document(self):
        query = dict(self.module, through=self.sid, investigator=self.b)
        url = self.book + '/export'
        def preview():
            return self.api.get(self.book + '/preview', params=query).raise_for_status().json()['preview']
        original = preview()
        self.restrict()
        self.assertEqual(self.api.get(url, params=dict(query, preview=original)).status_code, 409)
        token = preview()
        self.assert_markers(self.b, self.api.get(url, params=dict(query, preview=token)).raise_for_status().text)
        self.api.put(self.film, params=self.module, json=dict(self.info(), edits={})).raise_for_status()
        self.assertEqual(self.api.get(url, params=dict(query, preview=token)).status_code, 409)
        self.assertIn('红灯', self.api.get(url, params=dict(query, preview=preview())).raise_for_status().text)

    def test_review_reports_actual_audience_and_rejects_an_old_dialog(self):
        self.restrict()
        query = dict(self.module, session=self.sid, scope='all')
        def review():
            return self.api.get(self.book + '/review', params=query).raise_for_status().json()['items']
        public, limited, hidden = review()
        self.assertEqual(set(limited['investigators']), {self.a, self.b})
        self.assertEqual(limited['visible_to'], [self.a])
        self.assertEqual(hidden['visible_to'], [])
        self.assertEqual(set(public['visible_to']), {self.a, self.b})
        self.assertIsNone(public['limit'])
        self.assertEqual(hidden['limit'], [])
        self.assertEqual(limited['frame'], self.restricted)
        payload = dict(session=self.sid, item=public['id'], guard=public['guard'], investigators=[])
        self.api.put(self.book + '/review', params=self.module, json=payload).raise_for_status()
        for stale in (dict(payload, reset=True), dict(payload, investigators=[self.a], excerpt='钟响')):
            self.assertEqual(self.api.put(self.book + '/review', params=self.module, json=stale).status_code, 409)
        self.assertNotIn('钟响', str(self.movie(self.a)))

    def test_movie_preview_bound_to_character_and_current_editor(self):
        a, b = self.movie(self.a), self.movie(self.b)
        self.assertEqual(a['rows'], b['rows'])
        self.assertNotEqual(a['preview'], b['preview'])
        query = dict(self.module, view=self.b, download=True, preview=a['preview'])
        self.assertEqual(self.api.get(self.film + '/play', params=query).status_code, 409)
        guard = self.info()['guard']
        self.restrict()
        self.assertEqual(self.api.get(self.film + '/play', params=dict(self.module, guard=guard)).status_code, 409)

    def test_report_scope_separates_people_with_identical_visible_text(self):
        def report(pid):
            return self.api.get(self.paper, params={'view': pid}).raise_for_status().json()
        a, b = report(self.a), report(self.b)
        self.assertEqual(a['lines'], b['lines'])
        self.assertNotEqual(a['scope'], b['scope'])
        draft = dict(scope=a['scope'], view=self.b, edits={'剧情摘要': '甲的手动备注'})
        self.assertEqual(self.api.post(self.paper + '/preview', json=draft).status_code, 400)
        # An old saved draft is still available to its author while the content matches.
        from archive.screening import preview_digest
        legacy = hash_of([a['label'], a['issue'], a['lines'], {}, preview_digest(self.movie(self.a))])
        with self.store.connect() as db:
            doc = json.loads(self.store._row(db, 'sessions', self.sid)['document'])
            doc['_reports'] = {self.a: [dict(date='2026-12-01', scope=legacy, draft=dict(draft, scope=legacy, view=self.a))]}
            db.execute('UPDATE sessions SET document=? WHERE id=?', (json.dumps(doc), self.sid))
        self.assertEqual(report(self.a)['versions'][0]['draft']['scope'], a['scope'])
        self.assertFalse(report(self.b)['versions'])
        self.restrict()
        self.assertFalse(report(self.a)['versions'])
