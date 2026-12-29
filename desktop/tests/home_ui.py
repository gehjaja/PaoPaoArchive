import io
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import socket
import uvicorn
from PIL import Image
from fastapi.testclient import TestClient
from archive.app import create_app
from archive.automation import Watch,Folder


with tempfile.TemporaryDirectory() as directory, socket.socket() as sock:
    root=Path(directory)
    folder=root/'watch'
    folder.mkdir()
    app=create_app(root/'library')
    st=app.state.store
    st.demo()
    image=io.BytesIO()
    Image.new('RGB',(126,84),'#7b6f43').save(image,'PNG')
    client=TestClient(app,base_url='http://localhost')
    client.post('/api/cover',params={'module':'潮声钟楼'},files={'file':('cover.png',image.getvalue())}).raise_for_status()
    for i,session in enumerate(st.library()['sessions']):
        img=io.BytesIO()
        Image.new('RGB',(160,200),['#815950','#344478'][i]).save(img,'PNG')
        person=next(p for p in st.library()['investigators'] if p['name']=='沈知秋')
        # The exact then-current portrait must be visible in both panes.
        st.set_image(person['id'],'portrait','image/png',img.getvalue(),session_id=session['id'])
    client.close()
    sock.bind(('127.0.0.1',0))
    server=uvicorn.Server(uvicorn.Config(app,log_level='error'))
    worker=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True)
    worker.start()
    try:
        while not server.started and worker.is_alive(): time.sleep(.05)
        assert server.started
        test=subprocess.Popen(['node',str(Path(__file__).with_suffix('.cjs')),str(sock.getsockname()[1]),str(folder)])
        try:
            deadline=time.monotonic()+125
            while not (root/'next').exists() and test.poll() is None and time.monotonic()<deadline:
                time.sleep(.15)
            if (root/'next').exists():
                q=app.state.intake
                q.configure(Watch(enabled=True,folders=[Folder(path=str(folder),module='没有封面的新模组',auto=True)]))
                (folder/'归档补验.txt').write_text('小甲（饰演甲）：我扮演甲。\n守密人：【在场：甲】\n守密人：又一声轻响。',encoding='utf-8')
            assert test.wait(timeout=55)==0
            assert not app.state.service.calls
        finally:
            if test.poll() is None:
                test.terminate()
                test.wait(timeout=5)
    finally:
        server.should_exit=True
        worker.join(10)
