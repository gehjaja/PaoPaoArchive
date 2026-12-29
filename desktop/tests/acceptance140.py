"""Run from project root with .venv Python and -B -X utf8."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
parser = argparse.ArgumentParser()
parser.add_argument("mode", choices=["matrix", "large", "snapshot", "ui"])
parser.add_argument("--db", type=Path, help="Existing SQLite file (read-only)")
parser.add_argument("--package", type=Path, help="Portable ZIP under test (required for matrix)")
parser.add_argument("--sample-dir", type=Path, help="Folder for the six freshly exported HTML reports")
args = parser.parse_args()
if args.mode == "snapshot" and not args.db:
    parser.error("snapshot requires --db")
if args.mode == "matrix" and not args.package:
    parser.error("matrix requires --package; select the current candidate ZIP explicitly")
Path("desktop/.build").mkdir(exist_ok=True)

if args.mode == "matrix":
    import io,zipfile,json,tempfile,hashlib
    from pathlib import Path
    from fastapi.testclient import TestClient
    from archive.app import create_app
    from archive.timecapsule import PALETTES
    from PIL import Image
    from unittest.mock import patch
    import shutil
    with tempfile.TemporaryDirectory() as d:
     app=create_app(Path(d))
     st=app.state.store
     st.demo()
     sid=min(st.library()['sessions'],key=lambda s:s['date'])['id']
     pid=st.library()['investigators'][0]['id']
     url='/api/paper/'+sid
     with TestClient(app,base_url='http://localhost') as c:
      count=0
      for view in ('keeper','public',pid):
       for template in PALETTES:
        form=dict(view=view,template=template,watermark='验收水印')
        preview=c.post(url+'/preview',json=form).raise_for_status().json()
        assert '地窖' not in preview['html'] and '空白的名字' not in preview['html']
        form['token']=preview['token']
        for fmt in ('html','pdf','png'):
         result=c.post(url+'/'+fmt,json=form).raise_for_status()
         if fmt=='html': assert result.text==preview['html']
         if fmt=='pdf': assert result.content.startswith(b'%PDF') and b'%%EOF' in result.content[-32:]
         if fmt=='png':
          with Image.open(io.BytesIO(result.content)) as image:
           assert image.width==1100
           image.verify()
         count+=1
      print('report exports',count)
      demo=args.sample_dir or Path('desktop/.build/preview140')
      demo.mkdir(parents=True,exist_ok=True)
      for theme in PALETTES:
       form=dict(view='keeper',template=theme)
       data=c.post(url+'/preview',json=form).raise_for_status().json()
       (demo/(theme+'.html')).write_text(data['html'],encoding='utf8')
      with patch('archive.store.shutil.disk_usage',return_value=shutil._ntuple_diskusage(10,10,0)):
       try:st.delete_session(sid);raise AssertionError('unsafe delete')
       except ValueError as e:assert '空间不足' in str(e)
      assert len(st.library()['sessions'])==2
      print('disk shortage protected original')
      img=io.BytesIO();Image.new('RGB',(15,20),'blue').save(img,'PNG')
      params={'module':'潮声钟楼'}
      c.post('/api/cover',params=params,files={'file':('cover.png',img.getvalue())}).raise_for_status()
      c.post('/api/vault/clean').raise_for_status()
      st.restore(st.backup())
      assert c.get('/api/cover',params=params).content==img.getvalue()
      print('cover kept across cleanup and restore')
    with zipfile.ZipFile(args.package) as z:
     bad=[n for n in z.namelist() if Path(n).name in ['settings.json','archive.sqlite3','intake.json','dsh-connector.json','appearance.json']]
     assert not bad and z.testzip() is None
     print('no local credentials or archive, zip integrity ok')

if args.mode == "large":
    from pathlib import Path
    from archive.store import Store
    from tempfile import TemporaryDirectory
    from PIL import Image
    import zipfile,time,io,hashlib
    with TemporaryDirectory(dir='desktop/.build') as d:
     root=Path(d);s=Store(root);s.demo()
     image=io.BytesIO()
     Image.new('RGB',(8,8),'red').save(image,'PNG')
     pid=s.library()['investigators'][0]['id']
     blob=image.getvalue()+b'\x00'*(8*1024*1024)
     with s.connect() as db:
      for i in range(65):
       db.execute("INSERT INTO portrait_versions VALUES (?,?,NULL,'uploaded','','2026-01-01','image/png',?,0)",(str(i),pid,blob))
     z=root/'large.zip'
     t=time.perf_counter()
     s.backup_to(z)
     with zipfile.ZipFile(z) as f:
      size=f.getinfo('archive.sqlite3').file_size
      print('uncompressed',size,'zip',z.stat().st_size)
      assert size>512*1024*1024
     c=Store(root/'copy')
     preview=c.restore(z,preview=True)
     assert preview['portrait_versions']['added']==65
     assert preview['sessions']['added']==2
     c.restore(z,guard=preview['guard'])
     with c.connect() as db:
      assert db.execute('SELECT count(*) FROM portrait_versions').fetchone()[0]==65
      assert all(data==blob for data, in db.execute('select data from portrait_versions'))
     print('previewed and restored all 65 image blobs, seconds',round(time.perf_counter()-t,1))

if args.mode == "snapshot":
    import tempfile,sqlite3,hashlib,time
    from pathlib import Path
    from archive.store import Store
    from archive.timecapsule import historical,edition
    from archive.automation import summary
    from archive import life
    def sig(db):
     out={}
     for t,cols in [('sessions','id,raw,parsed,document'),('appearances','*'),('investigators','*'),('portrait_versions','*'),('session_portraits','*'),('screenings','*'),('life_profiles','*')]:
      rows=sorted(str(tuple(r)) for r in db.execute('select '+cols+' from '+t))
      out[t]=(len(rows),hashlib.sha256(str(rows).encode()).hexdigest())
     return out
    with tempfile.TemporaryDirectory() as d:
     path=Path(d)
     source=args.db.resolve(strict=True)
     db=sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)
     target=sqlite3.connect(path/'archive.sqlite3')
     db.backup(target);db.close()
     old=sig(target);target.close()
     st=Store(path)
     with st.connect() as db:
      upgraded=sig(db)
     print('counts',{k:v[0] for k,v in upgraded.items()},'diff',[k for k in old if old[k]!=upgraded[k]])
     assert old == upgraded
     t=time.perf_counter()
     for s in st.library()['sessions']:
      sid=s['id']
      summary(st,sid)
      for view in ('public','keeper'):
       historical(st,sid,view);edition(st,sid,view)
     print('projection seconds',round(time.perf_counter()-t,2))
     for p in st.library()['investigators']:life.build(st,p['id'])
     copy=Store(path/'roundtrip')
     snapshot=st.backup()
     preview=copy.restore(snapshot,preview=True)
     assert preview['sessions']['added']==upgraded['sessions'][0]
     copy.restore(snapshot,guard=preview['guard'])
     with copy.connect() as db:
      cloned=sig(db)
     print('roundtrip diff',[k for k in upgraded if cloned[k]!=upgraded[k]])
     assert cloned == upgraded

if args.mode == "ui":
    import tempfile,threading,subprocess,time,socket,uvicorn
    from pathlib import Path
    from archive.app import create_app
    with tempfile.TemporaryDirectory() as d:
     app=create_app(Path(d))
     app.state.store.demo()
     with socket.socket() as s:
      s.bind(('127.0.0.1',0))
      port=s.getsockname()[1]
      server=uvicorn.Server(uvicorn.Config(app,log_level='error'))
      t=threading.Thread(target=server.run,kwargs={'sockets':[s]},daemon=True);t.start()
      while not server.started and t.is_alive():time.sleep(.05)
      try:
       subprocess.run(['node','desktop/tests/capsule.cjs',str(port)],check=True,timeout=100)
      finally:
       server.should_exit=True;t.join(10)

