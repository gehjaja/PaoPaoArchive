"""Model transport, image validation and local credential storage."""

import base64
import binascii
from collections.abc import Callable
import ctypes
from ctypes import wintypes
import http.client
from io import BytesIO
import ipaddress
import json
import math
import os
import re
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import SplitResult, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from PIL import Image


MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000
MAX_MODEL_BYTES = 4 * 1024 * 1024
MAX_IMAGE_RESPONSE_BYTES = (MAX_IMAGE_BYTES + 2) // 3 * 4 + 64 * 1024
IMAGE_TYPES = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
IMAGE_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}


class ProviderError(ValueError):
    """An error whose text can be displayed in the application."""


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _parse_http_url(url: str) -> SplitResult:
    if not isinstance(url, str) or re.search(r"[\s\\\x00-\x1f\x7f]", url):
        raise ProviderError("API 或图片地址格式无效。")
    try:
        target = urlsplit(url)
        host = target.hostname
        port = target.port
    except ValueError:
        raise ProviderError("API 或图片地址格式无效。") from None
    if not host or target.username is not None or target.password is not None or port == 0:
        raise ProviderError("请填写有效的 API 或图片地址，密钥应填写在单独的输入框。")
    if target.scheme != "https" and (target.scheme != "http" or not _loopback(host)):
        raise ProviderError("API 或图片地址须使用 HTTPS。本机回环地址可使用 HTTP。")
    return target


def validate_endpoint(base_url: str) -> str:
    """Validate and normalize a provider base URL while preserving its path prefix."""
    if not isinstance(base_url, str) or not base_url.strip():
        raise ProviderError("请先在设置中填写 API 地址。")
    target = _parse_http_url(base_url.strip())
    if target.query or target.fragment:
        raise ProviderError("API 地址应为基础地址，例如 https://example.com/v1。")
    return urlunsplit(target._replace(path=target.path.rstrip("/")))


def _api_headers(key: str, content_type: str) -> dict[str, str]:
    headers = {"Content-Type": content_type, "Accept": "application/json"}
    if key:
        if not re.fullmatch(r"[!-~]+", key):
            raise ProviderError("API 密钥包含无效字符。")
        headers["Authorization"] = f"Bearer {key}"
    return headers


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_bounded(response, limit: int) -> bytes:
    data = response.read(limit + 1)
    if len(data) > limit:
        raise ProviderError("服务商返回的内容超过大小限制。")
    return data


def _read_url(request: Request, limit: int, timeout: int) -> bytes:
    handlers = [_NoRedirect()]
    host = urlsplit(request.full_url).hostname or ""
    if _loopback(host):
        handlers.append(ProxyHandler({}))
    try:
        with build_opener(*handlers).open(request, timeout=timeout) as response:
            return _read_bounded(response, limit)
    except HTTPError as error:
        error.close()
        hint = {
            400: "请核对模型名称，并确认该模型支持当前接口。",
            401: "请检查 API 密钥是否有效。",
            403: "请检查 API 密钥是否有权使用此模型。",
            404: "请核对模型名称（模型 ID）和 API 基础地址。",
            429: "请检查服务商的额度或请求频率限制。",
        }.get(error.code, "请检查 API 地址、密钥和模型。")
        raise ProviderError(f"服务商返回 HTTP {error.code}。{hint}") from None
    except (OSError, URLError, http.client.HTTPException, ValueError) as error:
        if isinstance(error, ProviderError):
            raise
        raise ProviderError("无法读取服务商响应，请检查网络连接或稍后再试。") from None


def _post_json_response(
    endpoint: str, key: str, body: bytes, content_type: str, limit: int, timeout: int,
) -> dict:
    request = Request(endpoint, data=body, headers=_api_headers(key, content_type), method="POST")
    raw = _read_url(request, limit, timeout)
    try:
        result = json.loads(raw)
    except (UnicodeError, ValueError, RecursionError):
        raise ProviderError("服务商返回的内容无法解析为 JSON。") from None
    if not isinstance(result, dict) or result.get("error"):
        raise ProviderError("服务商返回了错误或不兼容的响应。请检查 API 地址和模型。")
    return result


def make_request(base_url: str, key: str) -> Callable[[str, dict], dict]:
    base_url = validate_endpoint(base_url)

    def request(path: str, payload: dict) -> dict:
        if not re.fullmatch(r"/[a-z0-9][a-z0-9/_-]*", path):
            raise ProviderError("请求路径无效。")
        body = json.dumps(payload, ensure_ascii=False).encode()
        return _post_json_response(base_url + path, key, body, "application/json", MAX_MODEL_BYTES, 120)

    return request


def validate_image(data: bytes) -> str:
    """Return the MIME type of a supported, decodable image."""
    if len(data) > MAX_IMAGE_BYTES:
        raise ProviderError("图片文件须小于 20 MB。")
    try:
        with Image.open(BytesIO(data), formats=tuple(IMAGE_TYPES)) as picture:
            width, height = picture.size
            if width > 8192 or height > 8192 or width * height > MAX_IMAGE_PIXELS:
                raise ProviderError("图片尺寸过大。")
            mime = IMAGE_TYPES[picture.format]
            picture.verify()
        with Image.open(BytesIO(data), formats=tuple(IMAGE_TYPES)) as picture:
            picture.load()
    except ProviderError:
        raise
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise ProviderError("请使用可打开的 PNG、JPEG 或 WebP 图片。") from None
    return mime


def _multipart(model: str, prompt: str, data: bytes) -> tuple[bytes, str]:
    mime = validate_image(data)
    filename = f"reference.{IMAGE_EXTENSIONS[mime]}"
    name = "image[]" if model.startswith("gpt-image-") else "image"
    boundary = uuid4().hex
    parts = []
    for field, value in (("model", model), ("prompt", prompt)):
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"\r\n\r\n{value}\r\n'.encode()
        )
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
        f"Content-Type: {mime}\r\n\r\n".encode()
    )
    parts.extend((data, f"\r\n--{boundary}--\r\n".encode()))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _origin(target: SplitResult) -> tuple[str, str | None, int]:
    port = target.port or (443 if target.scheme == "https" else 80)
    return target.scheme, target.hostname, port


def _read_public_image(target: SplitResult) -> bytes:
    host = target.hostname
    port = target.port or 443
    try:
        resolved = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise ProviderError("无法解析服务商返回的图片地址。") from None
    addresses = list(dict.fromkeys(item[4][0] for item in resolved))
    if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
        raise ProviderError("服务商返回的图片地址指向其他本地服务。")

    connection = http.client.HTTPSConnection(host, port, timeout=30)
    # Connect only to addresses validated above while retaining the CDN hostname for TLS.
    def connect_address(_address, timeout, source_address):
        for address in addresses:
            try:
                return socket.create_connection((address, port), timeout, source_address)
            except OSError:
                continue
        raise OSError("Image host unreachable")

    connection._create_connection = connect_address
    path = urlunsplit(("", "", target.path or "/", target.query, ""))
    try:
        connection.request("GET", path, headers={"Accept": "image/*"})
        with connection.getresponse() as response:
            if response.status != 200:
                raise ProviderError(f"图片下载返回 HTTP {response.status}。")
            return _read_bounded(response, MAX_IMAGE_BYTES)
    except ProviderError:
        raise
    except (OSError, http.client.HTTPException, ValueError):
        raise ProviderError("无法从服务商返回的地址下载图片。") from None
    finally:
        connection.close()


def _download_image(url: str, base_url: str) -> bytes:
    target = _parse_http_url(url)
    if target.fragment:
        raise ProviderError("服务商返回的图片地址格式无效。")
    if _origin(target) == _origin(urlsplit(base_url)):
        request = Request(url, headers={"Accept": "image/*"}, method="GET")
        return _read_url(request, MAX_IMAGE_BYTES, 30)
    if target.scheme != "https" or target.hostname is None or _loopback(target.hostname):
        raise ProviderError("服务商返回的图片地址指向其他本地服务。")
    return _read_public_image(target)


def _image_usage(result: dict) -> dict:
    usage = result.get("usage")
    if not isinstance(usage, dict):
        usage = {}
    public_usage = {}
    for name in ("input_tokens", "output_tokens", "total_tokens", "prompt_tokens", "completion_tokens"):
        number = usage.get(name)
        if type(number) is int and number >= 0:
            public_usage[name] = number
    cost = usage.get("cost", result.get("cost"))
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) and 0 <= cost < math.inf:
        public_usage["cost"] = cost
    currency = usage.get("currency", result.get("currency"))
    if isinstance(currency, str) and re.fullmatch(r"[A-Z]{3}", currency):
        public_usage["currency"] = currency
    return public_usage


def generate_image(
    settings: dict, key: str, prompt: str, reference: tuple[bytes, str] | None,
) -> tuple[bytes, str, dict]:
    """Generate a portrait or send an uploaded reference to the image edit endpoint."""
    base_url = validate_endpoint(settings.get("image_url", ""))
    model = settings.get("image_model", "").strip()
    if not model:
        raise ProviderError("请先在设置中填写图像模型名称。")
    if reference:
        path = "/images/edits"
        body, content_type = _multipart(model, prompt, reference[0])
    else:
        path = "/images/generations"
        body = json.dumps({"model": model, "prompt": prompt}, ensure_ascii=False).encode()
        content_type = "application/json"
    if not settings.get('image_enabled'):
        raise ProviderError('生图功能已关闭，前往设置开启')
    if '_check_image' in settings:
        settings['_check_image']()
    result = _post_json_response(base_url + path, key, body, content_type, MAX_IMAGE_RESPONSE_BYTES, 300)
    images = result.get("data")
    if not isinstance(images, list) or not images or not isinstance(images[0], dict):
        raise ProviderError("服务商未返回可保存的图片。")
    item = images[0]
    encoded = item.get("b64_json")
    url = item.get("url") or item.get("image_url")
    if isinstance(encoded, str) and encoded:
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise ProviderError("服务商返回的图片编码无效。") from None
    elif isinstance(url, str) and url:
        data = _download_image(url, base_url)
    else:
        raise ProviderError("服务商未返回可保存的图片。")
    return data, validate_image(data), _image_usage(result)


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_byte))]


def _dpapi(value: bytes, encrypt: bool) -> bytes:
    library = ctypes.WinDLL("crypt32", use_last_error=True)
    protect = library.CryptProtectData if encrypt else library.CryptUnprotectData
    description_type = wintypes.LPCWSTR if encrypt else ctypes.POINTER(wintypes.LPWSTR)
    protect.argtypes = [
        ctypes.POINTER(_DataBlob), description_type, ctypes.POINTER(_DataBlob), ctypes.c_void_p,
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    protect.restype = wintypes.BOOL
    release = ctypes.WinDLL("kernel32", use_last_error=True).LocalFree
    release.argtypes = [ctypes.c_void_p]
    release.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(value)
    source = _DataBlob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))
    result = _DataBlob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN. User scope is the Windows default.
        if not protect(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
            raise ProviderError("Windows 无法处理系统保护的 API 密钥。")
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(buffer, 0, len(buffer))
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            release(result.data)


def _secret_kind(kind: str):
    if kind not in {"text", "image"}:
        raise ProviderError("未知的模型密钥类型。")


def read_secret(kind: str, protected: str = "") -> str:
    _secret_kind(kind)
    value = os.environ.get(f"YOG__{kind.upper()}_KEY", "").strip()
    if value:
        return value
    if not protected or os.name != "nt":
        return ""
    try:
        return _dpapi(base64.b64decode(protected, validate=True), encrypt=False).decode()
    except (UnicodeError, binascii.Error):
        raise ProviderError("本地 API 密钥无法读取，请在设置中重新保存。") from None


def protect_secret(kind: str, value: str) -> str:
    _secret_kind(kind)
    value = value.strip()
    if not value:
        return ""
    if os.name != "nt":
        raise ProviderError(f"此系统请通过环境变量 YOG__{kind.upper()}_KEY 提供 API 密钥。")
    _api_headers(value, "application/json")
    return base64.b64encode(_dpapi(value.encode(), encrypt=True)).decode("ascii")
