"""Drive the actual task UI against a temporary archive, with no provider network."""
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

from fastapi.testclient import TestClient
import uvicorn
from archive.app import create_app
from archive.automation import Folder, Watch
from archive.providers import ProviderError

sys.path.insert(0, str(Path.cwd() / 'tests'))
from test_api import log, completion


def wait_for(condition):
    end = time.monotonic() + 32
    while time.monotonic() < end:
        if condition():
            return
        time.sleep(.05)
    raise AssertionError('操作超时')


def verify(tmp):
    out = Path(os.environ['PAO_VERIFY_OUT'])
    app = create_app(tmp / 'archive')
    q, st, svc = app.state.intake, app.state.store, app.state.service
    svc.update_settings({'text_url': 'http://127.0.0.1:8766/v1', 'text_model': 'mock-offline', 'image_enabled': False})
    watch = tmp / 'incoming'
    watch.mkdir()
    q.configure(Watch(enabled=True, folders=[Folder(path=str(watch), auto=True, module='无星车站')]))
    for fn, text in [('旧记录', '第一团'), ('重试', '第二团'), ('重复', '第二团')]:
        (watch / (fn + '.txt')).write_bytes(log(text))
        for _ in range(3):
            q.scan()
    old, retry, duplicate = q.tasks
    assert duplicate['status'] == '已跳过'
    st.complete_analysis(old['sid'], {'title': '第一团', 'module': '无星车站',
        'investigators': [{'name': '乔岚', 'player': '小北', 'refs': [2, 3]}]})
    old.update(status='失败', error='旧记录离线', calls=7, usage={'total_tokens': 98765})
    st.fail_analysis(retry['sid'], '模拟断线')
    retry.update(status='失败', error='模拟断线', calls=3, usage={'total_tokens': 96}, usage_reports=1)
    q.persist()
    pid = st.get_session(retry['sid'])['investigators'][0]['id']
    c = TestClient(app, base_url='http://localhost')
    url = '/api/investigators/' + pid + '/life'
    profile = c.get(url).raise_for_status().json()
    c.put(url, json={'revision': profile['revision'], 'data': {**profile['data'], 'auto': True},
                     'consent': True}).raise_for_status()
    c.close()
    calls = []
    release = tmp / 'continue'
    def analyze(path, payload):
        assert path == '/chat/completions' and payload['model'] == 'mock-offline'
        assert '第二团' in payload['messages'][-1]['content']
        calls.append('分析')
        wait_for(release.is_file)
        return completion('车站', '记者')

    def biography(path, payload):
        assert path == '/chat/completions' and payload['model'] == 'mock-offline'
        calls.append('续写')
        sources = json.loads(payload['messages'][-1]['content'])['sources']
        ref, source = next(iter(sources.items()))
        chapter = {'title': '车站', 'summary': '记录', 'body': source, 'analysis': '未知', 'refs': [int(ref)]}
        return {'choices': [{'message': {'content': json.dumps(chapter)}}], 'usage': {'total_tokens': 19}}

    with (socket.socket() as sock, patch('archive.service.make_request', return_value=analyze),
          patch('archive.life.make_request', return_value=biography),
          patch('archive.service.generate_image', side_effect=AssertionError('不允许生图')) as image):
        sock.bind(('127.0.0.1', 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
        worker = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
        worker.start()
        try:
            wait_for(lambda: server.started)
            subprocess.run(['node', str(Path(__file__).with_suffix('.cjs')),
                            str(sock.getsockname()[1]), str(release)], timeout=92, check=True)
            assert calls == ['分析', '续写'] and not image.called
            assert old['status'] == '完成' and old['usage_unknown']
            assert retry['status'] == '完成' and retry['usage']['total_tokens'] == 72
            assert retry['calls'] == retry['usage_reports'] == 2
            assert duplicate['status'] == '已跳过'
            results = json.loads((out / '断点界面.json').read_text('utf8'))
            results.update(本地模拟调用=calls, 生图请求=0, 旧记录调用=svc.calls.get(old['sid'], 0))
            (out / '断点界面.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), 'utf8')
            print('Two windows, refresh without inference, stale confirmation, two task calls and zero image requests OK')
        finally:
            release.touch()
            server.should_exit = True
            worker.join(10)


with tempfile.TemporaryDirectory() as folder:
    verify(Path(folder))
