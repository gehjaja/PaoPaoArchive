"""Use two isolated desktop-like starts and two fresh, unrelated Edge profiles."""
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

sys.path.insert(0,str(Path.cwd()/'tests'))
from test_api import completion, log


def stage(folder, name):
    app=create_app(folder/'data')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        server=uvicorn.Server(uvicorn.Config(app,log_level='error'))
        thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True)
        thread.start()
        try:
            deadline=time.monotonic()+18
            while not server.started and thread.is_alive() and time.monotonic()<deadline:
                time.sleep(.05)
            assert server.started
            port=sock.getsockname()[1]
            subprocess.run(['node',str(Path(__file__).with_suffix('.cjs')),str(port),str(folder),name],
                           timeout=110,check=True)
        finally:
            server.should_exit=True
            thread.join(10)
        assert not thread.is_alive()
    return app.state.store.library()


def run(folder):
    (folder/'ai.txt').write_bytes(log('阅读确认'))
    calls=[]
    def respond(path,payload):
        assert path=='/chat/completions' and payload['model']=='本机模拟乙'
        assert '阅读确认' in payload['messages'][-1]['content']
        calls.append('synthetic')
        return completion('无星车站 · 候车厅','记者')
    with (patch('archive.service.make_request',return_value=respond) as provider,
          patch('archive.service.generate_image',side_effect=AssertionError) as image,
          patch('archive.dsh.request_for',side_effect=AssertionError) as dsh):
        first=stage(folder,'first')
        assert not calls and len(first['sessions'])==3, len(first['sessions'])
        mark=json.loads((folder/'data'/'reading.json').read_text('utf-8'))
        assert len(mark)==3 and all(isinstance(v,int) for v in mark.values())
        second=stage(folder,'reopen')
        assert len(second['sessions'])==4
        assert any(s['status']=='complete' and '候车厅' in s['title'] for s in second['sessions'])
        assert provider.call_count==1 and calls==['synthetic']
        assert not image.call_count and not dsh.call_count
    print('PASS fresh browser and server, one synthetic analysis after consent. No external, DSH or image requests.')


if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='reader-ui-') as temp:
        run(Path(temp))
