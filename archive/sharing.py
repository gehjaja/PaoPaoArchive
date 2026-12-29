"""Review the exact member contents before packaging an offline collection."""
from hashlib import sha256
from tempfile import SpooledTemporaryFile
from zipfile import ZIP_DEFLATED,ZipFile
from fastapi.responses import StreamingResponse
from .exports import attachment


def collection(members,name,review=False,token=''):
    digest=sha256()
    pages=[]
    output=SpooledTemporaryFile(max_size=4*1024*1024)
    try:
        with ZipFile(output,'w',ZIP_DEFLATED) as bundle:
            for filename,html in members:
                payload=html.encode('utf8')
                digest.update(sha256(filename.encode('utf8')).digest())
                digest.update(sha256(payload).digest())
                if review:
                    pages.append(dict(name=filename,html=html))
                else:
                    bundle.writestr(filename,payload)
        if review:
            output.close()
            return dict(pages=pages,token=digest.hexdigest())
        if token and digest.hexdigest()!=token:
            raise ValueError('成员或内容已变更，请先重新预览。')
        output.seek(0)
    except Exception:
        output.close()
        raise

    def stream():
        with output:
            while chunk:=output.read(1024*1024):
                yield chunk
    return StreamingResponse(stream(),media_type='application/zip',headers={'Content-Disposition':attachment(name)})
