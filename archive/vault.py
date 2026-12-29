"""Local recovery points contain a full, consistent archive without settings."""
import re
import json
import hashlib
from pydantic import BaseModel,Field
from fastapi.responses import Response
from .providers import validate_image,MAX_IMAGE_BYTES

class Appearance(BaseModel):
    theme:int=Field(0,ge=0,le=4)
    size:int=Field(16,ge=13,le=23)
    zoom:int=Field(100,ge=75,le=140)
    background:str=Field('',max_length=6000000,pattern=r'^$|^data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+$')
    motion:bool=True
    sound:bool=False
    music:bool=False
from fastapi import UploadFile
from fastapi.responses import StreamingResponse
from tempfile import TemporaryFile
from .exports import attachment
from . import screening, life_data


def register_vault(app,store):
    folder=store.directory/'recovery'

    prefs=store.directory/'appearance.json'

    @app.get('/api/appearance')
    def appearance():
        return Appearance.model_validate_json(prefs.read_text('utf8')) if prefs.exists() else Appearance()

    @app.put('/api/appearance')
    def change_appearance(body:Appearance):
        with store.lock:
            temp=prefs.with_suffix('.tmp')
            temp.write_text(body.model_dump_json(),'utf8')
            temp.replace(prefs)
        return {'ok':True}

    @app.get('/api/cover')
    def cover(module:str):
        with store.connect() as db:
            row=db.execute("""SELECT mime,data FROM screening_assets WHERE digest=(
                SELECT json_extract(document,'$._cover') FROM sessions
                WHERE json_extract(document,'$.module')=? AND json_extract(document,'$._cover') IS NOT NULL LIMIT 1)""",(module,)).fetchone()
            if not row or not row['mime'].startswith('image/'):
                return Response(status_code=204)
            return Response(row['data'],media_type=row['mime'])

    @app.post('/api/cover')
    def save_cover(module:str,file:UploadFile):
        data=file.file.read(MAX_IMAGE_BYTES+1)
        mime=validate_image(data)
        digest=hashlib.sha256(data).hexdigest()
        with store.connect() as db:
            if not db.execute("UPDATE sessions SET document=json_set(document,'$._cover',?) WHERE json_extract(document,'$.module')=?",(digest,module)).rowcount:
                raise KeyError(module)
            db.execute('INSERT OR IGNORE INTO screening_assets VALUES(?,?,?)',(digest,mime,data))
        return {'ok':True}

    def locate(name):
        if not re.fullmatch(r'\d{8}-\d{6}-\d{6}-[a-z0-9]+\.zip',name):
            raise ValueError('恢复点名称无效。')
        path=folder/name
        if not path.is_file() or path.is_symlink():
            raise KeyError(name)
        return path

    @app.get('/api/backup')
    def download():
        stream=TemporaryFile(dir=store.directory)
        try:
            store.backup_to(stream)
            stream.seek(0)
        except Exception:
            stream.close()
            raise
        def chunks():
            with stream:
                while chunk:=stream.read(1024*1024):
                    yield chunk
        return StreamingResponse(chunks(),media_type='application/zip',
                                 headers={'Content-Disposition':attachment('泡泡档案馆-备份.zip')})

    @app.post('/api/restore/preview')
    def preview(file: UploadFile):
        return store.restore(file.file,preview=True)

    @app.post('/api/vault/{name}/preview')
    def inspect(name:str):
        return store.restore(locate(name),preview=True)

    @app.post('/api/vault/{name}/restore')
    def restore(name:str, guard:str | None = None):
        with app.state.intake.lock:
            store.restore(locate(name), guard=guard)
            app.state.intake.reconcile()
        return {'ok':True}

    def unused(db):
        used={d for raw, in db.execute('SELECT edits FROM screenings')
              for d in screening.references(screening.Edits.model_validate_json(raw))}
        used.update(k for k, in db.execute("SELECT json_extract(document,'$._cover') FROM sessions"))
        return {k:n for k,n in db.execute('SELECT digest,length(data) FROM screening_assets') if k not in used}

    @app.get('/api/vault')
    def overview():
        with store.connect() as db:
            def total(table,col='data'):
                return db.execute(f'SELECT coalesce(sum(length({col})),0) FROM {table}').fetchone()[0]
            current = dict(directory=str(store.directory.resolve()),
                           sessions=db.execute('SELECT count(*) FROM sessions').fetchone()[0],
                           investigators=db.execute('SELECT count(*) FROM investigators').fetchone()[0])
            return dict(current=current,
                        points=[dict(name=p.name,size=p.stat().st_size) for p in sorted(folder.glob('*.zip'),reverse=True)],
                        sizes={'数据库':store.path.stat().st_size,'日志':total('sessions','raw'),
                               '画像':total('portrait_versions')+total('images')+total('module_features','image'),
                               '插画和相册':total("screening_assets WHERE mime LIKE 'image/%'")+total('life_assets'),
                               '音频':total("screening_assets WHERE mime LIKE 'audio/%'"),
                               '可清理素材':sum(unused(db).values())})

    @app.post('/api/vault/clean')
    def clean():
        with store.connect() as db:
            keys=unused(db)
            if keys:
                store.recovery_point('clean')
                db.executemany('DELETE FROM screening_assets WHERE digest=?',[(k,) for k in keys])
                life_data.collect(db)
            return {'count':len(keys)}
