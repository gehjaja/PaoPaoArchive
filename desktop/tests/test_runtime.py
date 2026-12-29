from pathlib import Path
from contextlib import closing, nullcontext
import json
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from archive.store import Store
from desktop.main import bundle_directory, lock_archive, main, pending_upgrade, select_data_dir, verify_server


class DesktopRuntimeTest(unittest.TestCase):
    def test_upgrade_is_scoped_to_the_installed_library_and_never_an_arbitrary_file(self):
        with TemporaryDirectory() as tmp, patch.dict('os.environ', {'LOCALAPPDATA':tmp}):
            root = Path(tmp).resolve()
            main = root/'PaoPaoArchive/data'
            marker = root/'upgrade.pending'
            marker.write_bytes(b'installer')
            self.assertIsNone(pending_upgrade(root, main))
            (root/'installed.flag').write_bytes(b'installer')
            self.assertIsNone(pending_upgrade(root, root/'isolated'))
            self.assertEqual(pending_upgrade(root, main),marker)
            marker.write_bytes(b'unrelated')
            self.assertIsNone(pending_upgrade(root, main))

    def test_update_failure_preserves_retry_and_does_not_blame_webview(self):
        with TemporaryDirectory() as tmp, patch.dict('os.environ', {'LOCALAPPDATA':tmp,'YOG_ARCHIVE_DATA':''}):
            root = Path(tmp).resolve()
            directory = root/'PaoPaoArchive/data'
            Store(directory).demo()
            for filename in ('installed.flag','upgrade.pending'):
                (root/filename).write_bytes(b'installer')
            with (patch('desktop.main.bundle_directory',return_value=root),
                  patch('desktop.main.activation',return_value=nullcontext(lambda: False)),
                  patch('desktop.main.notify_error') as error,
                  patch.object(Store,'backup_to',side_effect=OSError('disk full'))):
                self.assertEqual(main([]),1)
            self.assertIsNotNone(pending_upgrade(root,directory))
            warning=error.call_args.args[0]
            self.assertIn('空间',warning)
            self.assertIn('快捷方式重试',warning)
            self.assertNotIn('WebView2',warning)

    def test_installer_moves_personal_files_and_recovery_together_but_not_pairing_or_logs(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'installed.flag').touch()
            old = root / 'data'
            source = Store(old)
            source.demo()
            point = source.recovery_point('session')
            prefs = {'settings.json':{'text_model':'pinned','text_protected':'protected-test'},
                     'appearance.json':{'theme':3,'zoom':115},
                     'intake.json':{'config':{'enabled':True},'tasks':[],'seen':{'a.txt':[1,2]}}}
            for name, value in prefs.items():
                (old / name).write_text(json.dumps(value), 'utf8')
            for name in ['connection.log','dsh-connector.json','settings.tmp','other.txt','recovery/stale.part']:
                (old / name).write_text('do not transfer','utf8')
            with patch.dict('os.environ',{'LOCALAPPDATA':str(root/'local')}), \
                    patch('desktop.main.installer_legacy_dir',return_value=old):
                target = select_data_dir(root,None,None)
            self.assertEqual(target,root/'local/PaoPaoArchive/data')
            self.assertEqual(len(Store(target).library()['sessions']),2)
            for name in [*prefs, 'recovery/'+point]:
                self.assertTrue((target/name).is_file(),name)
                self.assertEqual((old/name).read_bytes(),(target/name).read_bytes())
            for name in ['connection.log','dsh-connector.json','settings.tmp','other.txt','recovery/stale.part']:
                self.assertFalse((target/name).exists(), name)

    def test_installer_can_find_the_old_portable_folder_without_a_registry_value(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'installed.flag').touch()
            Store(root/'data').demo()
            with patch.dict('os.environ',{'LOCALAPPDATA':str(root/'local')}), \
                    patch('desktop.main.installer_legacy_dir',return_value=None):
                target=select_data_dir(root,None,None)
            self.assertTrue((target/'archive.sqlite3').is_file())
            self.assertEqual(len(Store(target).library()['sessions']),2)

    def test_source_and_portable_keep_data_beside_the_application(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "archive"
            portable = root / "portable"
            self.assertEqual(bundle_directory(source, None), source)
            self.assertEqual(bundle_directory(source, portable / "PaoPaoArchive.exe"), portable)
            self.assertEqual(select_data_dir(portable, None, None), portable / "data")

    def test_command_line_selection_overrides_environment(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(select_data_dir(root, root / "manual", str(root / "env")), root / "manual")
            self.assertEqual(select_data_dir(root, None, str(root / "env")), root / "env")

    def test_installed_upgrade_inherits_archive_and_settings_from_the_previous_location(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            old = root / 'old' / 'data'
            old.mkdir(parents=True)
            Store(old).demo()
            settings = b'{"text_model":"custom-model","text_protected":"protected-value"}'
            with closing(sqlite3.connect(old / 'archive.sqlite3')) as db:
                db.execute('CREATE TABLE history (label TEXT)')
                db.execute('INSERT INTO history VALUES (?)', ('archived',))
                db.commit()
            (old / 'settings.json').write_bytes(settings)
            installed = root / 'new program'
            installed.mkdir()
            (installed / 'installed.flag').touch()
            with patch.dict('os.environ', {'LOCALAPPDATA': str(root / 'local')}), \
                    patch('desktop.main.installer_legacy_dir', return_value=old, create=True):
                stable = root / 'local' / 'PaoPaoArchive' / 'data'
                self.assertEqual(select_data_dir(installed, None, None), stable)
                self.assertEqual((stable / 'settings.json').read_bytes(), settings)
                with closing(sqlite3.connect(stable / 'archive.sqlite3')) as db:
                    self.assertEqual(db.execute('SELECT label FROM history').fetchall(), [('archived',)])
                self.assertEqual((old / 'settings.json').read_bytes(), settings)
                (stable / 'settings.json').write_bytes(b'new user settings')
                self.assertEqual(select_data_dir(installed, None, None), stable)
                self.assertEqual((stable / 'settings.json').read_bytes(), b'new user settings')

    def test_unavailable_legacy_archive_never_opens_an_empty_installation(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'installed.flag').touch()
            with patch.dict('os.environ', {'LOCALAPPDATA': str(root / 'local')}), \
                    patch('desktop.main.installer_legacy_dir', return_value=root / 'missing', create=True):
                with self.assertRaisesRegex(RuntimeError, '旧版档案'):
                    select_data_dir(root, None, None)
            self.assertFalse((root / 'local' / 'PaoPaoArchive' / 'data').exists())

    def test_migration_waits_for_the_archive_lock_and_copies_committed_wal_data(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            old = root / 'legacy'
            old.mkdir()
            Store(old).demo()
            (root / 'installed.flag').touch()
            with closing(sqlite3.connect(old / 'archive.sqlite3')) as db:
                db.execute('PRAGMA journal_mode=WAL')
                db.execute('PRAGMA wal_autocheckpoint=0')
                db.execute('CREATE TABLE history (label TEXT)')
                db.execute('INSERT INTO history VALUES (?)', ('committed from WAL',))
                db.commit()
                with patch.dict('os.environ', {'LOCALAPPDATA': str(root / 'local')}), \
                        patch('desktop.main.installer_legacy_dir', return_value=old):
                    stable = root / 'local' / 'PaoPaoArchive' / 'data'
                    with lock_archive(old), self.assertRaises(SystemExit):
                        select_data_dir(root, None, None)
                    self.assertFalse(stable.exists())
                    self.assertEqual(select_data_dir(root, None, None), stable)
                with closing(sqlite3.connect(stable / 'archive.sqlite3')) as copied:
                    self.assertEqual(copied.execute('SELECT label FROM history').fetchall(), [('committed from WAL',)])

    def test_verification_requires_assets_and_functional_local_api(self):
        response = {
            "/api/health": b'{"ok":true}',
            "/": b'<link href="/assets/main.css"><script src="/assets/main.js"></script>',
            "/assets/main.css": b".archive{}",
            "/assets/main.js": b"console.log('Archive')",
            "/api/library": b'{"sessions":[],"investigators":[]}',
        }
        self.assertEqual(verify_server(response.__getitem__)["assets"], 2)
        response["/assets/main.js"] = b""
        with self.assertRaisesRegex(RuntimeError, "静态资源"):
            verify_server(response.__getitem__)


if __name__ == "__main__":
    unittest.main()

