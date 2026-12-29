import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from archive.app import create_app
from archive.appearance_changes import DISMISSALS
from archive.store import Busy, Store
from test_providers import PNG


class AppearanceDecisionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.store = Store(self.directory)

    def round(self, number, narration):
        raw = ('20:00:00 <安澜>: 我扮演乔岚。\n' + narration).encode()
        sid = self.store.import_log(f'第{number}团.txt', raw)['id']
        self.store.edit_session(sid, {'module': '雾港'})
        return sid

    def reanalyze(self, sid):
        self.store.complete_analysis(sid, {
            'investigators': [{'name': '乔岚', 'player': '安澜', 'refs': [1, 2]}],
        })

    def restore(self):
        restored = Store(self.directory / 'restored')
        restored.restore(self.store.backup())
        return restored

    def test_ambiguous_evidence_shows_context_and_remembers_ignore(self):
        scene = '老医生来到门前。他摘下眼镜。'
        sid = self.round(1, f'20:01:00 <KP>: {scene}\n20:02:00 <KP>: 门外有人敲门。')
        person, = self.store.get_session(sid)['investigators']
        identifier = person['id']
        self.store.edit_investigator(identifier, {'appearance': '戴着黑框眼镜。'})
        suggestion, = self.store.get_investigator(identifier)['appearance_suggestions']
        self.assertTrue(suggestion['ambiguous'])
        self.assertEqual(suggestion['excerpt'], '他摘下眼镜。')
        self.assertIn(scene, [message['text'] for message in suggestion['context']])
        self.assertEqual(suggestion['ref'], 2)
        self.assertEqual(self.store.portrait_appearance(identifier, sid), '戴着黑框眼镜。')

        for _ in range(2):
            self.store.dismiss_appearance_change(identifier, suggestion['id'], action='ignored')
        with self.assertRaises(Busy):
            self.store.adopt_appearance_change(identifier, suggestion['id'], sid)
        self.reanalyze(sid)
        for store in (self.store, self.restore()):
            person = store.get_investigator(identifier)
            self.assertEqual(person['appearance_suggestions'], [])
            self.assertEqual(person['adopted_appearance_changes'], [])
            processed, = person['dismissed_appearance_changes']
            self.assertEqual((processed['id'], processed['decision']), (suggestion['id'], 'ignored'))
            self.assertEqual(store.portrait_appearance(identifier, sid), '戴着黑框眼镜。')
            basic = store.get_session(sid)['investigators'][0]
            self.assertNotIn('dismissed_appearance_changes', basic)
            self.assertNotIn('_appearance_dismissals', basic)

    def test_revoke_restores_prior_overlay_and_survives_reanalysis_and_restore(self):
        first = self.round(1, '20:01:00 <KP>: 乔岚戴上红色方框眼镜。')
        second = self.round(2, '20:01:00 <KP>: 老医生来到门前。\n20:02:00 <KP>: 他摘下眼镜。')
        third = self.round(3, '20:01:00 <KP>: 他走进雾里。')
        person, = self.store.get_session(first)['investigators']
        identifier = person['id']
        self.store.edit_investigator(identifier, {'appearance': '戴着黑框眼镜，穿白色外套。'})
        suggestions = {suggestion['source_session_id']: suggestion
                       for suggestion in self.store.get_investigator(identifier)['appearance_suggestions']}
        self.assertFalse(suggestions[first]['ambiguous'])
        self.assertTrue(suggestions[second]['ambiguous'])
        self.assertIn('老医生来到门前。', [item['text'] for item in suggestions[second]['context']])
        earlier = suggestions[first]['id']
        mistake = suggestions[second]['id']
        self.store.adopt_appearance_change(identifier, earlier, first)
        expected = self.store.portrait_appearance(identifier, third)
        self.assertEqual(expected, '戴红色方框眼镜，穿白色外套。')
        self.store.adopt_appearance_change(identifier, mistake, second)
        self.assertEqual(self.store.portrait_appearance(identifier, third), '不戴眼镜，穿白色外套。')
        for _ in range(2):
            self.store.dismiss_appearance_change(identifier, mistake, action='revoked')
        self.reanalyze(second)
        for store in (self.store, self.restore()):
            person = store.get_investigator(identifier)
            self.assertEqual(person['appearance_suggestions'], [])
            (accepted,) = person['adopted_appearance_changes']
            (processed,) = person['dismissed_appearance_changes']
            self.assertEqual(accepted['id'], earlier)
            self.assertEqual((processed['id'], processed['decision']), (mistake, 'revoked'))
            self.assertEqual(store.portrait_appearance(identifier, second), expected)
            self.assertEqual(store.portrait_appearance(identifier, third), expected)

    def test_processed_evidence_survives_when_reanalysis_adds_a_second_investigator(self):
        scene = '老医生来到门前。他摘下眼镜。'
        sid = self.round(1, f'20:01:00 <KP>: {scene}\n20:02:00 <KP>: 他换上灰色外套。')
        person, = self.store.get_session(sid)['investigators']
        identifier = person['id']
        suggestions = {item['slot']: item for item in self.store.get_investigator(identifier)['appearance_suggestions']}
        ignored = suggestions['glasses']['id']
        revoked = suggestions['coat']['id']
        self.store.dismiss_appearance_change(identifier, ignored, action='ignored')
        self.store.adopt_appearance_change(identifier, revoked, sid)
        self.store.dismiss_appearance_change(identifier, revoked, action='revoked')
        self.store.complete_analysis(sid, {'investigators': [
            {'name': '乔岚', 'player': '安澜', 'refs': [1]},
            {'name': '艾舟', 'player': '白露', 'refs': [2]},
        ]})
        self.assertCountEqual([member['name'] for member in self.store.get_session(sid)['investigators']], ['乔岚', '艾舟'])
        for store in (self.store, self.restore()):
            person = store.get_investigator(identifier)
            self.assertEqual(person['appearance_suggestions'], [])
            history = {item['id']: item for item in person['dismissed_appearance_changes']}
            self.assertEqual(set(history), {ignored, revoked})
            self.assertEqual((history[ignored]['decision'], history[ignored]['ref']), ('ignored', 2))
            self.assertEqual((history[revoked]['decision'], history[revoked]['ref']), ('revoked', 3))
            self.assertIn(scene, [item['text'] for item in history[ignored]['context']])
            self.assertIn(scene, [item['text'] for item in history[revoked]['context']])
            self.assertFalse(history[ignored]['can_restore'])
            with self.assertRaises(Busy):
                store.restore_appearance_suggestion(identifier, ignored, history[ignored]['restore_token'])
            self.assertEqual(store.get_investigator(identifier)['dismissed_appearance_changes'], list(history.values()))

    def test_restoring_a_p9_revocation_allows_a_new_start_without_reapplying_the_old_one(self):
        first = self.round(1, '20:01:00 <KP>: 乔岚戴上红色方框眼镜。')
        second = self.round(2, '20:01:00 <KP>: 北风吹过大街。')
        third = self.round(3, '20:01:00 <KP>: 门外有人敲门。')
        person, = self.store.get_session(first)['investigators']
        identifier = person['id']
        self.store.edit_investigator(identifier, {'appearance': '戴着黑框眼镜。'})
        suggestion, = self.store.get_investigator(identifier)['appearance_suggestions']
        self.store.adopt_appearance_change(identifier, suggestion['id'], second)
        self.store.dismiss_appearance_change(identifier, suggestion['id'], action='revoked')
        with self.store.connect() as db:
            profile = json.loads(db.execute('SELECT profile FROM investigators WHERE id=?', (identifier,)).fetchone()[0])
            item = profile[DISMISSALS][suggestion['id']]
            fields = ('decision', 'ambiguous', 'source_session_id', 'line', 'excerpt', 'summary')
            profile[DISMISSALS][suggestion['id']] = {field: item[field] for field in fields}
            db.execute('UPDATE investigators SET profile=? WHERE id=?', (json.dumps(profile), identifier))
        store = self.restore()
        history, = store.get_investigator(identifier)['dismissed_appearance_changes']
        self.assertTrue(history['can_restore'])
        restored = store.restore_appearance_suggestion(identifier, suggestion['id'], history['restore_token'])
        pending, = restored['appearance_suggestions']
        self.assertEqual(pending['id'], suggestion['id'])
        self.assertEqual({item['id'] for item in pending['starts']}, {first, second, third})
        self.assertEqual(restored['adopted_appearance_changes'], [])
        self.assertEqual(restored['dismissed_appearance_changes'], [])
        self.assertEqual(store.portrait_appearance(identifier, second), '戴着黑框眼镜。')
        store.complete_analysis(first, {'investigators': [{'name': '乔岚', 'player': '安澜', 'refs': [1]}]})
        self.assertEqual(store.get_investigator(identifier)['appearance_suggestions'][0]['id'], suggestion['id'])
        store.adopt_appearance_change(identifier, suggestion['id'], third)
        self.assertEqual(store.portrait_appearance(identifier, second), '戴着黑框眼镜。')
        self.assertEqual(store.portrait_appearance(identifier, third), '戴红色方框眼镜。')

    def test_appearance_restore_route_rejects_stale_tokens_after_ignoring_again(self):
        sid = self.round(1, '20:01:00 <KP>: 老医生来到门前。他摘下眼镜。')
        person, = self.store.get_session(sid)['investigators']
        identifier = person['id']
        endpoint = f'/api/investigators/{identifier}/appearance'
        suggestion, = self.store.get_investigator(identifier)['appearance_suggestions']
        payload = {'suggestion_id': suggestion['id']}
        with TestClient(create_app(self.directory), base_url='http://127.0.0.1') as client:
            def ignore():
                history, = client.post(endpoint + '/ignore', json=payload).raise_for_status().json()['dismissed_appearance_changes']
                return {**payload, 'restore_token': history['restore_token']}

            old = ignore()
            result = client.post(endpoint + '/restore', json=old).raise_for_status().json()
            self.assertEqual([item['id'] for item in result['appearance_suggestions']], [suggestion['id']])
            current = ignore()
            self.assertNotEqual(old, current)
            self.assertEqual(client.post(endpoint + '/restore', json=old).status_code, 409)
            self.assertEqual(client.post(endpoint + '/adopt', json={**payload, 'session_id': sid}).status_code, 409)
            result = client.post(endpoint + '/restore', json=current).raise_for_status().json()
            self.assertEqual([item['id'] for item in result['appearance_suggestions']], [suggestion['id']])
            self.assertEqual(result['dismissed_appearance_changes'], [])

    @patch('archive.service.generate_image', return_value=(PNG, 'image/png', {}))
    def test_decision_routes_restore_the_prompt_without_sending_context(self, generate):
        sid = self.round(1, '20:01:00 <KP>: 老医生来到门前。他摘下眼镜。\n'
                            '20:02:00 <KP>: 乔岚换上灰色外套。')
        person, = self.store.get_session(sid)['investigators']
        identifier = person['id']
        self.store.edit_investigator(identifier, {'appearance': '戴着黑框眼镜。'})
        endpoint = '/api/investigators/' + identifier
        with TestClient(create_app(self.directory), base_url='http://127.0.0.1') as client:
            client.put('/api/settings', json={'image_url': 'http://127.0.0.1:8766/v1',
                                              'image_enabled': True, 'image_model': 'mock-image', 'image_key': 'test-key'}).raise_for_status()
            suggestions = {item['slot']: item for item in client.get(endpoint).json()['appearance_suggestions']}
            client.post(endpoint + '/appearance/ignore', json={
                'suggestion_id': suggestions['coat']['id'],
            }).raise_for_status()
            suggestion = {'suggestion_id': suggestions['glasses']['id']}
            client.post(endpoint + '/appearance/adopt', json={**suggestion, 'session_id': sid}).raise_for_status()

            def create_portrait():
                client.post(endpoint + '/portrait', json={'consent': True, 'regenerate': True,
                                                         'session_id': sid}).raise_for_status()
                for _ in range(100):
                    person = client.get(endpoint).json()
                    if person['portrait_status'] == 'complete':
                        return person['portrait_prompt']
                    time.sleep(.02)
                self.fail(person['portrait_error'])

            self.assertIn('不戴眼镜。', create_portrait())
            revoked = client.post(endpoint + '/appearance/revoke', json=suggestion)
            revoked.raise_for_status()
            self.assertEqual(revoked.json()['appearance_suggestions'], [])
            self.assertIn('戴着黑框眼镜。', create_portrait())
        self.assertEqual(generate.call_count, 2)
        for call in generate.call_args_list:
            self.assertNotIn('老医生', call.args[2])
            self.assertNotIn('灰色外套', call.args[2])

