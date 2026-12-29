import io
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from archive.store import Busy, Store


class ModuleFeatureTest(unittest.TestCase):
    def test_restore_waits_for_a_module_job(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            snapshot = store.backup()
            with store.module_task('潮声钟楼', 'portrait'):
                with self.assertRaises(Busy):
                    store.restore(snapshot)
            store.restore(snapshot)

    def test_feature_images_and_metadata_survive_backup(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            store.demo()
            module = '潮声钟楼'
            evidence = {'本地团次': {'entities': [], 'relationships': []}}
            store.put_module_feature(module, 'world', evidence)
            store.put_module_feature(module, 'portrait', {'status': 'ready'}, ('image/png', b'example'))
            store.put_module_feature(module, 'portrait', {'status': 'failed'})
            restored = Store(Path(directory) / 'restored')
            restored.restore(store.backup())
            self.assertEqual(restored.get_module_feature(module, 'world'), evidence)
            self.assertEqual(restored.get_module_feature_image(module, 'portrait'), ('image/png', b'example'))

    def test_old_backup_can_be_restored_and_extended(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            store.demo()
            data = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(store.backup())) as archive, sqlite3.connect(':memory:') as legacy:
                legacy.deserialize(archive.read('archive.sqlite3'))
                legacy.execute('DROP TABLE module_features')
                with zipfile.ZipFile(data, 'w') as snapshot:
                    snapshot.writestr('archive.sqlite3', legacy.serialize())
            store.restore(data.getvalue())
            self.assertEqual(len(store.library()['sessions']), 2)
            self.assertEqual(store.get_module_feature('潮声钟楼', 'memoir'), {})

    def test_deleted_session_no_longer_keeps_world_excerpts(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory))
            identifier = store.demo()[0]['id']
            store.put_module_feature('潮声钟楼', 'world', {identifier: {'entities': [], 'relationships': []}})
            store.delete_session(identifier)
            self.assertEqual(store.get_module_feature('潮声钟楼', 'world'), {})
