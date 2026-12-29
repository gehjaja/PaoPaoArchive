"""Import into an empty local library. Never graft tables onto an existing archive."""

from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path
import re
import shutil
import sqlite3
from tempfile import TemporaryDirectory

from archive.__main__ import lock_archive


ARCHIVE_DB = 'archive.sqlite3'
ARCHIVE_SETTINGS = 'settings.json'
PREFERENCES = (ARCHIVE_SETTINGS, 'appearance.json', 'intake.json', 'reading.json')
RECOVERY = re.compile(r'\d{8}-\d{6}-\d{6}-[a-z0-9]+\.zip')


@dataclass(frozen=True)
class Preview:
    directory: Path
    sessions: int
    investigators: int
    points: int
    files: tuple

    @property
    def size(self):
        return sum(size for _, size, _ in self.files)

    def includes(self, name):
        return any(path == name for path, _, _ in self.files)


def archive_files_present(directory):
    """Treat interrupted archives as occupied, not as new libraries."""
    return any((directory / name).exists() for name in
               (ARCHIVE_DB, *PREFERENCES, 'recovery', ARCHIVE_DB+'-wal', ARCHIVE_DB+'-shm', ARCHIVE_DB+'-journal'))


def existing_library(directory):
    if not archive_files_present(directory):
        return False
    database = directory / ARCHIVE_DB
    if not database.is_file() or not database.stat().st_size:
        raise ValueError(f'档案目录中存在旧文件，但数据库缺失或为空。已停止启动，未新建空档案。\n{directory}\n'
                         '请核对原目录。若只有备份，请在新的空目录打开档案馆并从备份恢复。')
    return True


def source_directory(selected, installed_data=None):
    """A selected installed executable's neighbour can be a very old portable copy."""
    folder = Path(selected).expanduser().resolve()
    if (folder / 'installed.flag').is_file() and installed_data and (installed_data / ARCHIVE_DB).is_file():
        return installed_data.resolve()
    if not (folder / ARCHIVE_DB).is_file() and (folder / 'data' / ARCHIVE_DB).is_file():
        folder = (folder / 'data').resolve()
    if not (folder / ARCHIVE_DB).is_file():
        raise ValueError('未找到旧档案。请选择旧程序所在的文件夹，或其中包含 archive.sqlite3 的 data 文件夹。')
    return folder


def _plain(path):
    if path.is_symlink() or path.is_junction():
        raise ValueError(f'档案中的 {path.name} 是链接。请先核对旧档案目录。')


def _inventory(directory):
    """Do not follow links or copy logs, locks, work files and pairing credentials."""
    recovery = directory / 'recovery'
    _plain(recovery)
    _plain(directory / '.running')
    _plain(directory / (ARCHIVE_DB + '-shm'))
    _plain(directory / (ARCHIVE_DB + '-journal'))
    paths = [directory / name for name in (ARCHIVE_DB, ARCHIVE_DB+'-wal', *PREFERENCES)]
    if recovery.is_dir():
        paths.extend(sorted(path for path in recovery.iterdir() if RECOVERY.fullmatch(path.name)))
    records = []
    for path in paths:
        _plain(path)
        if path.is_file():
            stat = path.stat()
            # Opening an idle WAL database read-only can create an empty sidecar.
            # A nonempty WAL is part of the archive and must invalidate stale previews.
            if path.name == ARCHIVE_DB + '-wal' and stat.st_size == 0:
                continue
            records.append((path.relative_to(directory).as_posix(), stat.st_size, stat.st_mtime_ns))
    return tuple(records)


def _open_database(directory):
    path = directory / ARCHIVE_DB
    if not path.is_file() or not path.stat().st_size:
        raise ValueError('旧版档案数据库缺失或为空，请重新选择。')
    return closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=2))


def preview_archive(directory):
    folder = Path(directory).resolve()
    files = _inventory(folder)
    try:
        with _open_database(folder) as db:
            tables = {name for name, in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
            if not {'sessions', 'investigators', 'appearances'} <= tables:
                raise ValueError('所选数据库不属于泡泡档案馆，请选择原程序的 data 目录。')
            sessions = db.execute('SELECT count(*) FROM sessions').fetchone()[0]
            people = db.execute('SELECT count(*) FROM investigators').fetchone()[0]
            db.execute('SELECT id, raw, parsed, document FROM sessions LIMIT 0')
            db.execute('SELECT id, profile FROM investigators LIMIT 0')
    except sqlite3.Error as exc:
        raise ValueError('无法读取旧档案。请退出旧版程序并核对数据库或备份。') from exc
    return Preview(folder, sessions, people, sum(n.startswith('recovery/') for n, _, _ in files), files)


def _copy_preferences(source, target, *, pause_watch):
    if source.name == 'reading.json':
        from archive.reading import positions
        bookmarks = positions(source.parent)
        if bookmarks:
            target.write_text(json.dumps(bookmarks), encoding='utf8')
        return
    try:
        content = source.read_bytes()
        obj = json.loads(content.decode('utf8'))
        if not isinstance(obj, dict):
            raise ValueError
        if source.name == 'appearance.json':
            from archive.vault import Appearance
            Appearance.model_validate(obj)
        if source.name == 'intake.json':
            from archive.automation import Watch
            config = obj.get('config', {})
            watch = Watch.model_validate(config)
            tasks = obj.get('tasks', [])
            if (not isinstance(tasks, list) or not isinstance(obj.get('seen', {}), dict)
                    or any(not isinstance(t, dict) or not isinstance(t.get('status'), str)
                           or (t.get('sid') is not None and not isinstance(t['sid'], str)) for t in tasks)):
                raise ValueError
            if pause_watch and watch.enabled:
                config['enabled'] = False
                content = json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode()
        target.write_bytes(content)
    except ValueError as exc:
        raise ValueError(f'旧版 {source.name} 内容不完整。已停止继承，请检查旧文件。') from exc


def _check_empty(destination):
    if destination.exists() and (not destination.is_dir() or any(destination.iterdir())):
        raise ValueError('目标目录已有档案或其他文件。为保护现有数据，请选择空目录，不会覆盖或合并。')


def inherit_archive(legacy, destination, *, preview=None, settings=True):
    """Publish a verified snapshot in a single rename. The original stays in place."""
    legacy, destination = Path(legacy).resolve(), Path(destination).resolve()
    if legacy.is_relative_to(destination) or destination.is_relative_to(legacy):
        raise ValueError('新旧档案目录必须相互独立，不能选同一目录或其子目录。')
    if not existing_library(legacy):
        raise RuntimeError(f'找不到旧版档案目录：{legacy}。请恢复目录后重试。')
    _plain(legacy / '.running')
    _plain(destination.parent / '.running')
    with lock_archive(destination.parent):
        if preview is None and existing_library(destination):
            return
        _check_empty(destination)
        with lock_archive(legacy), TemporaryDirectory(prefix='upgrade-', dir=destination.parent) as workspace:
            original = preview_archive(legacy)
            inventory = original.files
            if preview and preview != original:
                raise ValueError('预览后旧档案已变化，请重新选择并核对团次数量。')
            # Leave space for the database, its compact copy and the pre-upgrade recovery point.
            size = sum(length for _, length, _ in inventory)
            db_size = sum(length for name, length, _ in inventory if name.startswith(ARCHIVE_DB))
            if shutil.disk_usage(destination.parent).free < size + 2 * db_size:
                raise ValueError('目标磁盘可用空间不足，无法安全继承档案和恢复点。旧档案未改动。')
            staged = Path(workspace) / 'data'
            staged.mkdir()
            with _open_database(legacy) as source, closing(sqlite3.connect(staged / ARCHIVE_DB)) as snapshot:
                source.backup(snapshot)
                if snapshot.execute('PRAGMA quick_check').fetchone() != ('ok',):
                    raise ValueError('旧版档案数据库未通过完整性检查。')
            for name, _, _ in inventory:
                if name in PREFERENCES:
                    if name != ARCHIVE_SETTINGS or settings:
                        _copy_preferences(legacy / name, staged / name, pause_watch=preview is not None)
                elif name.startswith('recovery/'):
                    (staged / 'recovery').mkdir(exist_ok=True)
                    shutil.copyfile(legacy / name, staged / name)
            # Complete the same migrations as normal startup while the copy is disposable.
            from archive.store import Store
            Store(staged)
            with _open_database(staged) as check:
                if (check.execute('PRAGMA quick_check').fetchone() != ('ok',)
                        or check.execute('PRAGMA foreign_key_check').fetchone() is not None):
                    raise ValueError('升级后的档案未通过完整性检查。')
                if check.execute('SELECT count(*) FROM sessions').fetchone()[0] != original.sessions:
                    raise ValueError('升级后的团次数量不一致。')
            if inventory != _inventory(legacy):
                raise ValueError('复制过程中旧档案发生了变化。请退出旧版并重新选择。')
            _check_empty(destination)
            if destination.is_dir():
                destination.rmdir()  # Only an empty directory can be replaced.
            staged.rename(destination)
