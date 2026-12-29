"""An upgrade must never overwrite a library or silently replace one with a blank."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from archive.__main__ import lock_archive
from archive.store import Store
from desktop.inheritance import ARCHIVE_DB, inherit_archive, preview_archive, source_directory
from desktop.main import select_data_dir


class InheritanceTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.program = self.root / '新版'
        self.program.mkdir()
        self.old = self.root / '旧版 #1' / 'data'
        self.target = self.program / 'data'
        self.local = self.root / 'local' / 'PaoPaoArchive' / 'data'
        env = patch.dict('os.environ', LOCALAPPDATA=str(self.root / 'local'))
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(self.old)
        self.store.demo()

    def clone(self, *, settings=True):
        inherit_archive(self.old, self.target, preview=preview_archive(self.old), settings=settings)

    def test_reading_position_follows_the_archive_without_model_keys_and_stays_independent(self):
        from archive.reading import positions, save_position
        sid = self.store.library()['sessions'][0]['id']
        save_position(self.store,sid,2)
        (self.old/'settings.json').write_text('{"text_protected":"not-for-the-copy"}','utf8')
        self.clone(settings=False)
        self.assertFalse((self.target/'settings.json').exists())
        self.assertEqual(positions(self.target),{sid:2})
        save_position(Store(self.target),sid,1)
        self.assertEqual(positions(self.old),{sid:2})
        self.assertEqual(positions(self.target),{sid:1})

    def test_an_unreadable_bookmark_does_not_break_inheritance_or_copy_unknown_content(self):
        (self.old/'reading.json').write_text('{"private":"not a position"}','utf8')
        self.clone()
        self.assertFalse((self.target/'reading.json').exists())
        self.assertEqual(len(Store(self.target).library()['sessions']),2)

    def test_first_run_and_cancel_are_distinct_from_an_existing_archive_or_custom_path(self):
        choose = Mock(return_value=False)
        self.assertIsNone(select_data_dir(self.program, None, None, offer=choose))
        choose.assert_called_once_with(self.target, self.local, False)
        self.assertFalse(self.target.exists())
        choose.reset_mock()
        self.assertEqual(select_data_dir(self.program, self.old, None, offer=choose), self.old)
        self.assertEqual(select_data_dir(self.program, None, str(self.old), offer=choose), self.old)
        self.assertEqual(select_data_dir(self.old.parent, None, None, offer=choose), self.old)
        choose.assert_not_called()
        (self.program / 'installed.flag').touch()
        choose.return_value = True
        with patch('desktop.main.installer_legacy_dir', return_value=None):
            self.assertEqual(select_data_dir(self.program, None, None, offer=choose), self.local)
        choose.assert_called_once_with(self.local, None, True)

    def test_current_installed_library_wins_even_with_an_old_neighbour_and_registry(self):
        (self.program / 'installed.flag').touch()
        Store(self.target)
        Store(self.local).demo()
        self.assertEqual(source_directory(self.program, self.local), self.local)
        self.assertEqual(source_directory(self.target, self.local), self.target)
        self.assertEqual(source_directory(self.old.parent, self.local), self.old)
        with patch('desktop.main.installer_legacy_dir') as legacy:
            chosen = select_data_dir(self.program, None, None, offer=self.fail)
        legacy.assert_not_called()
        self.assertEqual(chosen, self.local)
        self.assertEqual(preview_archive(chosen).sessions, 2)
        self.assertEqual(preview_archive(self.target).sessions, 0)

    def test_explicit_copy_is_independent_resumable_and_does_not_duplicate_on_restart(self):
        point = self.store.recovery_point('restore')
        originals = {'settings.json': {'text_model': 'model-a', 'image_enabled': False},
                     'appearance.json': {'theme': 3},
                     'intake.json': {'config': {'enabled': True, 'folders': [{'path': 'D:/团录'}]},
                                     'tasks': [{'status': '已完成', 'id': 'last'}], 'seen': {'one.txt': [2, 10]}}}
        for name, obj in originals.items():
            (self.old / name).write_text(json.dumps(obj), 'utf8')
        preview = preview_archive(self.old)
        self.assertEqual((preview.sessions, preview.investigators, preview.points), (2, 1, 1))
        self.assertTrue(preview.includes('settings.json'))
        self.target.mkdir()
        self.assertEqual(select_data_dir(self.program, None, None, inherit_from=self.old.parent), self.target)
        self.assertEqual(select_data_dir(self.program, None, None, offer=self.fail), self.target)
        self.assertEqual(preview_archive(self.target).sessions, 2)
        self.assertEqual((self.target / 'recovery' / point).read_bytes(), (self.old / 'recovery' / point).read_bytes())
        for name, obj in originals.items():
            self.assertEqual(json.loads((self.old / name).read_bytes()), obj)
            if name == 'intake.json':
                obj['config']['enabled'] = False
            self.assertEqual(json.loads((self.target / name).read_bytes()), obj)
        (self.target / 'settings.json').write_text('{}', 'utf8')
        with self.assertRaisesRegex(ValueError, '不会覆盖'):
            self.clone()
        self.assertEqual((self.target / 'settings.json').read_bytes(), b'{}')
        self.assertEqual(json.loads((self.old / 'settings.json').read_bytes())['text_model'], 'model-a')

    def test_model_settings_optional_and_no_unrelated_files_even_in_recovery(self):
        self.store.recovery_point('daily')
        names = ('settings.json', 'dsh-connector.json', 'connection.log', 'raw.txt',
                 'recovery/private.zip', 'recovery/20261220-110010-111111-daily.part')
        for name in names:
            (self.old / name).write_bytes(b'private')
        self.clone(settings=False)
        for name in names:
            self.assertFalse((self.target / name).exists())
        self.assertEqual(preview_archive(self.target).sessions, 2)

    def test_busy_source_then_stale_preview_then_retry(self):
        before = preview_archive(self.old)
        with lock_archive(self.old), self.assertRaisesRegex(SystemExit, '另一个'):
            self.clone()
        self.assertFalse(self.target.exists())
        (self.old / 'appearance.json').write_text('{}', 'utf8')
        with self.assertRaisesRegex(ValueError, '预览后'):
            inherit_archive(self.old, self.target, preview=before)
        self.assertFalse(self.target.exists())
        self.clone()
        self.assertEqual(preview_archive(self.target).sessions, 2)

    def test_opening_an_idle_wal_archive_does_not_invalidate_its_own_preview(self):
        with closing(sqlite3.connect(self.old / ARCHIVE_DB)) as db:
            self.assertEqual(db.execute('PRAGMA journal_mode=WAL').fetchone(), ('wal',))
        first = preview_archive(self.old)
        self.assertEqual(first, preview_archive(self.old))
        inherit_archive(self.old, self.target, preview=first)
        self.assertEqual(preview_archive(self.target).sessions, 2)

    def test_overlapping_folders_and_nonempty_destinations_are_untouched(self):
        self.target.mkdir()
        unrelated = self.target / 'keep.md'
        unrelated.write_bytes(b'keep')
        with self.assertRaisesRegex(ValueError, '不会覆盖'):
            self.clone()
        self.assertEqual(list(self.target.iterdir()), [unrelated])
        for dest in (self.old.parent, self.old, self.old / 'nested' / 'data'):
            with self.assertRaisesRegex(ValueError, '相互独立'):
                inherit_archive(self.old, dest, preview=preview_archive(self.old))
        self.assertFalse((self.old / 'nested').exists())

    def test_partial_existing_archive_or_zero_length_db_is_never_reinitialized(self):
        for name in ('settings.json', 'appearance.json', 'intake.json', 'recovery',
                     ARCHIVE_DB + '-wal', ARCHIVE_DB):
            root = self.program / name
            folder = root / 'data'
            folder.mkdir(parents=True)
            item = folder / name
            if name == 'recovery':
                item.mkdir()
            else:
                item.touch()
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, '数据库'):
                select_data_dir(root, None, None, offer=self.fail)
            self.assertEqual(list(folder.iterdir()), [item])

    def test_missing_corrupt_and_unrelated_databases_never_become_libraries(self):
        with self.assertRaisesRegex(ValueError, '未找到'):
            source_directory(self.target)
        self.target.mkdir()
        dbfile = self.target / ARCHIVE_DB
        with closing(sqlite3.connect(dbfile)) as db:
            db.execute('CREATE TABLE unrelated (id TEXT)')
        with self.assertRaisesRegex(ValueError, '不属于'):
            preview_archive(self.target)
        (self.program / 'installed.flag').touch()
        with patch('desktop.main.installer_legacy_dir', return_value=self.target), \
                self.assertRaisesRegex(ValueError, '不属于'):
            select_data_dir(self.program, None, None)
        self.assertFalse(self.local.exists())
        dbfile.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, '无法读取'):
            preview_archive(self.target)

    def test_bad_preferences_are_reported_before_publish_without_disclosing_content(self):
        for name, content in [('settings.json', 'bad_secret'), ('appearance.json', '{"theme":999}'),
                              ('intake.json', '{"tasks":[null]}'), ('intake.json', '{"config":{"folders":42}}'),
                              ('intake.json', '{"seen":[]}')]:
            (self.old / name).write_text(content, 'utf8')
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, name) as caught:
                    self.clone()
                self.assertNotIn(content, str(caught.exception))
                self.assertFalse(self.target.exists())
            (self.old / name).unlink()

    def test_disk_full_mid_copy_change_and_copy_failure_leave_no_partial_destination(self):
        self.store.recovery_point('auto')
        with patch('desktop.inheritance.shutil.disk_usage', return_value=SimpleNamespace(free=0)), \
                self.assertRaisesRegex(ValueError, '空间不足'):
            self.clone()
        with patch('desktop.inheritance.shutil.copyfile', side_effect=OSError('disk error')), \
                self.assertRaisesRegex(OSError, 'disk error'):
            self.clone()
        copy = shutil.copyfile
        def change_during_copy(src, dest):
            copy(src, dest)
            (self.old / 'settings.json').write_bytes(b'{}')
        with patch('desktop.inheritance.shutil.copyfile', side_effect=change_during_copy), \
                self.assertRaisesRegex(ValueError, '发生了变化'):
            self.clone()
        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.program.glob('upgrade-*')))
        self.assertEqual(preview_archive(self.old).sessions, 2)
