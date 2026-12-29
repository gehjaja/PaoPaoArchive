import sys
from pathlib import Path
import unittest

from desktop.tray import activation


@unittest.skipUnless(sys.platform == 'win32', 'Windows activation events')
class ActivationTests(unittest.TestCase):
    def test_second_launch_wakes_only_its_archive_and_exit_allows_restart(self):
        first = Path.cwd() / 'tray-test-one'
        with activation(first) as pending, activation(first.with_name('tray-test-two')) as other:
            self.assertFalse(pending())
            with activation(Path(str(first).upper())) as duplicate:
                self.assertIsNone(duplicate)
            self.assertTrue(pending())
            self.assertFalse(pending())
            self.assertFalse(other())
        with activation(first) as restarted:
            self.assertFalse(restarted())

