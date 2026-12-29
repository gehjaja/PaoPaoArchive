"""Exercise the actual UI and importer, with a fake inference function and no personal data."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

import uvicorn
from archive.app import create_app
from archive.store import Store

sys.path.insert(0,str(Path.cwd()/'tests'))
from test_api import completion, log


def verify(root):
    old=Store(root/'data')
    old.demo()
    old.recovery_point('before140')
    app=create_app(root/'data',upgraded=True)
    (root/'log.txt').write_bytes(log('新手验收'))
    calls=[]

    def respond(path,payload):
        assert path=='/chat/completions'
        assert payload['model']=='本地模拟乙'
        assert '新手验收' in payload['messages'][-1]['content']
        calls.append('mock')
        return completion('无星车站 · 旧告示','记者')

    with (socket.socket() as sock, patch('archive.service.make_request',return_value=respond) as model,
          patch('archive.service.generate_image',side_effect=AssertionError) as image,
          patch('archive.dsh.request_for', side_effect=AssertionError) as dsh):
        sock.bind(('127.0.0.1',0))
        server=uvicorn.Server(uvicorn.Config(app,log_level='error'))
        worker=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True)
        worker.start()
        try:
            deadline=time.monotonic()+18
            while not server.started and worker.is_alive() and time.monotonic()<deadline:
                time.sleep(.05)
            assert server.started
            subprocess.run(['node',str(Path(__file__).with_suffix('.cjs')),str(sock.getsockname()[1]),str(root)],
                           timeout=95,check=True)
            assert model.call_count==1 and calls==['mock']
            assert image.call_count==dsh.call_count==0
            inventory=app.state.store.library()
            assert len(inventory['sessions'])==7
            assert any(s['status']=='complete' and '旧告示' in s['title'] for s in inventory['sessions'])
            print('7 sessions. One synthetic analysis, no DSH or image calls. No duplicate jobs.')
        finally:
            server.should_exit=True
            worker.join(8)


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as name:
        verify(Path(name))
