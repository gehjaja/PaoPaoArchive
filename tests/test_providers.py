import base64
from contextlib import contextmanager
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from threading import Thread
import unittest
from unittest.mock import patch


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGMISjYG"
    "AAHzAOlJoDKdAAAAAElFTkSuQmCC"
)


@contextmanager
def provider_server(routes):
    captured = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.dispatch()

        def do_POST(self):
            self.dispatch()

        def dispatch(self):
            payload = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            captured.append((self.command, self.path, self.headers, payload))
            code, headers, body = routes.get(self.path, (404, {}, b""))
            if isinstance(body, dict):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            return

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", captured
        finally:
            server.shutdown()
            worker.join()


class ProviderTest(unittest.TestCase):
    def test_chat_posts_json_to_the_provider_prefix(self):
        from archive.providers import make_request

        completion = {"choices": [{"message": {"content": "卷宗"}}]}
        with provider_server({"/gateway/v1/chat/completions": (200, {}, completion)}) as (origin, calls):
            ask = make_request(f"{origin}/gateway/v1/", "unit-test-token")
            self.assertEqual(ask("/chat/completions", {"messages": ["中文"]}), completion)
        method, url, headers, body = calls[0]
        self.assertEqual((method, url), ("POST", "/gateway/v1/chat/completions"))
        self.assertEqual(headers["Authorization"], "Bearer unit-test-token")
        self.assertEqual(json.loads(body), {"messages": ["中文"]})

    def test_provider_errors_exclude_sensitive_response_and_redirects_are_blocked(self):
        from archive.providers import ProviderError, make_request

        marker = "unit-test-secret-transcript"
        with provider_server({"/elsewhere": (200, {}, {})}) as (redirect_origin, secondary):
            routes = {
                "/v1/denied": (403, {}, {"error": marker}),
                "/v1/redirect": (307, {"Location": f"{redirect_origin}/elsewhere"}, b""),
            }
            with provider_server(routes) as (origin, _):
                ask = make_request(f"{origin}/v1", marker)
                with self.assertRaises(ProviderError) as rejected:
                    ask("/denied", {})
                self.assertIn("403", str(rejected.exception))
                self.assertNotIn(marker, str(rejected.exception))
                with self.assertRaises(ProviderError):
                    ask("/redirect", {"sensitive": marker})
        self.assertEqual(secondary, [])

    def test_rejects_non_http_and_remote_plaintext_provider_urls(self):
        from archive.providers import ProviderError, make_request

        for origin in ("http://example.com/v1", "file:///api.json", "https://name:password@example.com/v1"):
            with self.subTest(origin=origin), self.assertRaises(ProviderError):
                make_request(origin, "unit-test-token")

    def test_validates_image_contents_and_rejects_truncated_signature(self):
        from archive.providers import ProviderError, validate_image

        self.assertEqual(validate_image(PNG), "image/png")
        with self.assertRaises(ProviderError):
            validate_image(PNG[:24])
        with self.assertRaises(ProviderError):
            validate_image(b"<svg xmlns='http://www.w3.org/2000/svg'/>")

    def test_image_generation_decodes_base64_and_returns_usage(self):
        from archive.providers import generate_image

        image = {"b64_json": base64.b64encode(PNG).decode()}
        routes = {"/v1/images/generations": (200, {}, {"data": [image], "usage": {"total_tokens": 7}})}
        with provider_server(routes) as (origin, calls):
            settings = {"image_url": f"{origin}/v1", "image_enabled": True, "image_model": "gpt-image-1"}
            result = generate_image(settings, "unit-test-token", "写实调查员", None)
        self.assertEqual(result, (PNG, "image/png", {"total_tokens": 7}))
        self.assertEqual(json.loads(calls[0][3]), {"model": "gpt-image-1", "prompt": "写实调查员"})

    def test_reference_uses_multipart_and_image_url_download_omits_credentials(self):
        from archive.providers import generate_image

        routes = {"/image/result.png": (200, {"Content-Type": "image/png"}, PNG)}
        with provider_server(routes) as (origin, calls):
            routes["/v1/images/edits"] = (200, {}, {"data": [{"url": f"{origin}/image/result.png"}]})
            settings = {"image_url": f"{origin}/v1", "image_enabled": True, "image_model": "compatible-image"}
            result = generate_image(settings, "unit-test-token", "用参考图", (PNG, "image/png"))
        self.assertEqual(result, (PNG, "image/png", {}))
        self.assertEqual([(call[0], call[1]) for call in calls], [
            ("POST", "/v1/images/edits"), ("GET", "/image/result.png"),
        ])
        self.assertIsNone(calls[1][2].get("Authorization"))
        media_type = calls[0][2]["Content-Type"]
        message = BytesParser(policy=default).parsebytes(
            f"Content-Type: {media_type}\r\n\r\n".encode() + calls[0][3]
        )
        fields = {part.get_param("name", header="content-disposition"): part for part in message.iter_parts()}
        self.assertEqual(fields["model"].get_payload(decode=True), b"compatible-image")
        self.assertEqual(fields["prompt"].get_payload(decode=True).decode(), "用参考图")
        self.assertEqual(fields["image"].get_content_type(), "image/png")
        self.assertEqual(fields["image"].get_payload(decode=True), PNG)

    def test_result_url_cannot_reach_a_different_local_service(self):
        from archive.providers import ProviderError, generate_image

        with provider_server({"/result.png": (200, {}, PNG)}) as (other_origin, secondary):
            routes = {"/v1/images/generations": (200, {}, {"data": [{"url": f"{other_origin}/result.png"}]})}
            with provider_server(routes) as (origin, _):
                settings = {"image_url": f"{origin}/v1", "image_enabled": True, "image_model": "compatible-image"}
                with self.assertRaises(ProviderError):
                    generate_image(settings, "unit-test-token", "写实调查员", None)
        self.assertEqual(secondary, [])

    def test_text_environment_secret_requires_no_local_storage(self):
        from archive.providers import read_secret

        with patch.dict(os.environ, {"YOG__TEXT_KEY": "env-test-token"}):
            self.assertEqual(read_secret("text"), "env-test-token")

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_windows_stored_secret_is_encrypted_and_roundtrips_independently(self):
        from archive.providers import read_secret, protect_secret

        with patch.dict(os.environ, {"YOG__TEXT_KEY": "", "YOG__IMAGE_KEY": ""}):
            self.assertEqual(read_secret("text"), "")
            text = protect_secret("text", "stored-test-token")
            image = protect_secret("image", "another-test-token")
            self.assertEqual(read_secret("text", text), "stored-test-token")
            self.assertEqual(read_secret("image", image), "another-test-token")
            self.assertTrue(all(b"test-token" not in base64.b64decode(value) for value in (text, image)))
            self.assertEqual(read_secret("text", protect_secret("text", "")), "")
