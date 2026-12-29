import argparse
import os
import threading
import webbrowser
from contextlib import contextmanager
from pathlib import Path

import uvicorn


@contextmanager
def lock_archive(directory):
    directory.mkdir(parents=True, exist_ok=True)
    lockfile = directory / '.running'
    with lockfile.open('a+b') as handle:
        if handle.tell() == 0:
            handle.write(b'\0')
            handle.flush()
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise SystemExit('该档案目录已由另一个泡泡档案馆进程打开。') from error
        yield


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='启动本机泡泡档案馆')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--data-dir', type=Path)
    parser.add_argument('--browser', action='store_true')
    options = parser.parse_args()
    directory = options.data_dir or Path(os.environ.get('YOG_ARCHIVE_DATA', Path(__file__).resolve().parent.parent / 'data'))
    directory = directory.resolve()
    os.environ['YOG_ARCHIVE_DATA'] = str(directory)
    config = uvicorn.Config('archive.app:create_app', factory=True, host='127.0.0.1', port=options.port, access_log=False)
    with lock_archive(directory), config.bind_socket() as socket:
        if options.browser:
            url = f'http://127.0.0.1:{socket.getsockname()[1]}/'
            timer = threading.Timer(1.2, webbrowser.open, args=(url,))
            timer.daemon = True
            timer.start()
        uvicorn.Server(config).run(sockets=[socket])

