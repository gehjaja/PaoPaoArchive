from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from archive.app import create_app
from archive.store import Store


class UpdateTests(unittest.TestCase):
    def setUp(self):
        directory=TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data=Path(directory.name)/'data'

    def test_first_open_after_update_creates_a_real_pre_migration_recovery_point(self):
        old=Store(self.data)
        old.demo()
        old.recovery_point('before140')
        today=old.recovery_point('daily')
        (self.data/'settings.json').write_text('{"text_model":"keep-private"}','utf8')
        old.import_log('新记录.txt','守密人：只有本次升级前存在的原文。'.encode())
        app=create_app(self.data, upgraded=True)
        self.addCleanup(app.state.service.close)
        upgraded=app.state.store
        point=upgraded.upgrade_point
        self.assertTrue(point.endswith('-upgrade.zip'))
        self.assertTrue((self.data/'recovery'/today).is_file())
        with ZipFile(self.data/'recovery'/point) as archive:
            self.assertEqual(archive.namelist(),['archive.sqlite3'])
            self.assertIsNone(archive.testzip())
            whole=archive.read('archive.sqlite3')
            self.assertNotIn(b'keep-private',whole)
        check=Store(self.data.parent/'compare')
        copy=self.data/'recovery'/point
        with copy.open('rb') as stream:
            review=check.restore(stream,preview=True)
        self.assertEqual(review['sessions']['added'],3)
        self.assertEqual(review['investigators']['added'],1)
        with copy.open('rb') as stream:
            check.restore(stream,guard=review['guard'])
        self.assertEqual(len(check.library()['sessions']),3)
        reopened=Store(self.data)
        self.assertIsNone(reopened.upgrade_point)
        self.assertEqual([p.name for p in (self.data/'recovery').glob('*-upgrade.zip')],[point])

    def test_empty_first_install_never_claims_data_was_restored(self):
        app=create_app(self.data,upgraded=True)
        self.addCleanup(app.state.service.close)
        self.assertIsNone(app.state.store.upgrade_point)
        self.assertFalse((self.data/'recovery').exists())

    def test_backup_failure_aborts_before_any_migration(self):
        old=Store(self.data)
        old.demo()
        before=old.path.read_bytes()
        with patch.object(Store,'backup_to',side_effect=OSError('disk full')), \
                patch.object(Store,'_upgrade_logs') as upgrade, self.assertRaisesRegex(RuntimeError,'升级前'):
            Store(self.data,upgraded=True)
        self.assertEqual(old.path.read_bytes(),before)
        upgrade.assert_not_called()
        self.assertFalse(list((self.data/'recovery').glob('*.part')))
