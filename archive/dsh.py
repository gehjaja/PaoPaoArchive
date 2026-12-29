"""Local, per-user DSH NEXT bridge. Never use an HTTP proxy or follow redirects."""
import base64
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path

from .providers import ProviderError, _dpapi


class Offline(ProviderError):
    """Handshake failed before any inference data could be sent."""


class Uncertain(ProviderError):
    """The connector may already have submitted this request upstream."""


def call(route, payload=None):
    conn = None
    submitted = False
    try:
        path = Path(os.environ['LOCALAPPDATA']) / 'PaoPaoArchive' / 'dsh-connector.json'
        pairing = json.loads(path.read_text(encoding='utf8'))
        key = _dpapi(base64.b64decode(pairing['key'], validate=True), encrypt=False)
        port = int(pairing['port'])
        if not hmac.compare_digest(pairing['proof'], hmac.new(key, str(port).encode(), hashlib.sha256).hexdigest()):
            raise ValueError()
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=4)
        headers = {'Authorization': 'Bearer ' + hmac.digest(key, b'client', 'sha256').hex(), 'Content-Type': 'application/json'}

        def post(endpoint, data):
            conn.request('POST', endpoint, json.dumps(data, ensure_ascii=False).encode(), headers)
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError()
            result = json.loads(response.read(8 * 1024 * 1024))
            if not isinstance(result, dict):
                raise ValueError()
            return result

        nonce = os.urandom(24).hex()
        result = post('/status', {'nonce': nonce})
        signature = hmac.digest(key, ('status:' + nonce).encode(), 'sha256').hex()
        if not hmac.compare_digest(result.pop('signature', ''), signature):
            raise ValueError()
        if route != '/status':
            if conn.sock is None:
                raise ValueError()
            conn.sock.settimeout(190 if route == '/infer' else 6)
            submitted = route == '/infer'
            result = post(route, payload or {})
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, OverflowError):
        if submitted:
            raise Uncertain('推理期间连接中断或超时，本段可能已计费。已保留断点，不会自动重发。确认后可继续生成卷宗。') from None
        raise Offline('DSH NEXT 未启动或连接已断开，请打开桌面端并检查泡泡档案馆连接器后重试。') from None
    finally:
        if conn:
            conn.close()
    if result.get('error'):
        raise ProviderError(str(result['error'])[:200])
    return result


def request_for(settings):
    provider, model = settings['dsh_provider'], settings['dsh_model']
    if not provider or not model:
        raise ProviderError('请先在系统设置同步 DSH 当前聊天模型。')

    def request(path, payload):
        system, user = payload['messages']
        result = call('/infer', {'provider': provider, 'model': model,
                                 'system': system['content'], 'user': user['content']})
        if not isinstance(result.get('text'), str):
            raise ProviderError('DSH 未返回文本，请检查渠道后重试。')
        return {'choices': [{'message': {'content': result['text']}}]}
    return request
