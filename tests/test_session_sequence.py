import tempfile
import unittest
from pathlib import Path

from archive.store import Store
from archive.player_dossier import _index


class SameDaySessions(unittest.TestCase):
    def test_recency_is_exact_reverse_of_dossier_chapters_even_on_a_timestamp_tie(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            for marker in ('钟声', '海声', '风声'):
                sid = store.import_log(marker + '.txt', f'守密人：你听到了{marker}。'.encode())['id']
                store.edit_session(sid, {'module': '听潮', 'date': '1926-03-01'})
            with store.connect() as db:
                db.execute("UPDATE sessions SET created='2026-03-01T08:00:00'")
                # Reproduce files imported together in ascending id order.
                db.execute('CREATE TEMP TABLE batch AS SELECT * FROM sessions ORDER BY id')
                db.execute('DELETE FROM sessions')
                db.execute('INSERT INTO sessions SELECT * FROM batch')
                chronology = [s['id'] for s in _index(db, '听潮')]
            self.assertEqual(len(chronology), 3)
            self.assertEqual([s['id'] for s in store.library()['sessions']], chronology[::-1])
