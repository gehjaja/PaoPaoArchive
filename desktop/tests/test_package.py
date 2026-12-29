from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import unittest

from desktop.package_zip import write_zip


class PortablePackageTest(unittest.TestCase):
    def test_archive_contains_bundled_application_and_excludes_personal_data(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "PaoPaoArchive"
            files = (
                "PaoPaoArchive.exe", "README.txt", "UPGRADE.txt", "_internal/frontend/dist/index.html", "使用教程.html",
                "data/archive.sqlite3", "data/settings.json", "private.txt",
            )
            for filename in files:
                path = folder / filename
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(filename, encoding="utf-8")
            destination = root / "portable.zip"
            write_zip(folder, destination)
            with ZipFile(destination) as package:
                self.assertCountEqual(package.namelist(), [f"PaoPaoArchive/{name}" for name in files[:5]])

    def test_misplaced_settings_inside_runtime_block_packaging(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / "PaoPaoArchive"
            runtime = folder / "_internal"
            runtime.mkdir(parents=True)
            (runtime / "DSH-connector.json").write_text("test", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, 'private file'):
                write_zip(folder, root / 'portable.zip')
            self.assertFalse((root / 'portable.zip').exists())
