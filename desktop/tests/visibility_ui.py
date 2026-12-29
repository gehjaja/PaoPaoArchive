"""Run the visibility workflow on a disposable local archive, without any external model."""
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from archive.app import create_app


def prepare(store, client, name):
    text = ('小甲（饰演甲）：我扮演甲\n小乙（饰演乙）：我扮演乙\n'
            f'守密人：【在场：甲、乙】\n守密人：你们听到钟响，{name}。\n'
            '守密人：你们看到天台的脚印。\n守密人：你们看到红灯。')
    sid = store.import_log(name + '.txt', text.encode())['id']
    store.edit_session(sid, {'module': name})
    query = {'module': name}
    api = '/api/screening'
    info = client.get(api, params=query).raise_for_status().json()
    people = {p['name']: p['id'] for p in info['people']}
    rows = client.get(api + '/play', params=query).raise_for_status().json()['rows']
    assert len(rows) == 3 and '天台' in rows[1]['text']
    info['edits']['cuts'] = {
        rows[1]['id']: {'boundary': 'split', 'audience': [people['甲']]},
        rows[2]['id']: {'audience': []},
    }
    client.put(api, params=query, json=info).raise_for_status()
    return sid


def main():
    with tempfile.TemporaryDirectory() as directory, socket.socket() as sock:
        app = create_app(Path(directory))
        client = TestClient(app, base_url='http://localhost')
        ids = [prepare(app.state.store, client, name) for name in ('雾港', '潮汐')]
        sock.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
        thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        thread.start()
        try:
            while not server.started and thread.is_alive():
                time.sleep(.05)
            assert server.started
            subprocess.run(['node', str(Path(__file__).with_suffix('.cjs')), str(sock.getsockname()[1]), *ids],
                           check=True, timeout=130, env=os.environ.copy())
        finally:
            client.close()
            server.should_exit = True
            thread.join(10)


if __name__ == '__main__':
    main()
