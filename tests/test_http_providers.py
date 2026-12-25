import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from nanocode.ai import AIError, OpenRouterProvider, default_providers, discover_pool
from nanocode.config import Config


FREE_MODELS = [
    {
        "id": "nvidia/nemotron-3-ultra-550b-a55b:free",
        "context_length": 1000000,
        "created": 10,
        "pricing": {"prompt": "0", "completion": "0"},
        "architecture": {"output_modalities": ["text"]},
    },
    {
        "id": "z-ai/glm-5.3:free",
        "context_length": 900000,
        "created": 9,
        "pricing": {"prompt": "0.000000", "completion": "0.000000"},
        "architecture": {"output_modalities": ["text"]},
    },
    {
        "id": "google/gemma-4-31b-it:free",
        "context_length": 262144,
        "created": 8,
        "pricing": {"prompt": "0", "completion": "0"},
    },
    {
        "id": "nvidia/nemotron-3.5-lightning:free",
        "context_length": 1000000,
        "created": 7,
        "pricing": {"prompt": "0", "completion": "0"},
    },
    {
        "id": "prime-intellect/intellect-4:free",
        "context_length": 1000000,
        "created": 6,
        "pricing": {"prompt": "0", "completion": "0"},
    },
    {
        "id": "paid/model:free",
        "context_length": 2000000,
        "created": 99,
        "pricing": {"prompt": "0.000001", "completion": "0"},
    },
    {
        "id": "paid/nonfree",
        "context_length": 2000000,
        "created": 99,
        "pricing": {"prompt": "0", "completion": "0"},
    },
]


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        pass

    def _send(self, code, payload, headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        self.server.requests.append(("GET", self.path, dict(self.headers), None))
        if self.path.startswith("/api/v1/models"):
            if self.server.mode == "models_429":
                self._send(429, {"error": {"message": "slow down"}}, {"Retry-After": "3"})
                return
            self._send(200, {"data": FREE_MODELS})
            return
        if self.path == "/api/v1/key":
            self._send(200, {"data": {"label": "test key", "usage": 0}})
            return
        self._send(404, {"error": {"message": "not found"}})

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except ValueError:
            payload = None
        self.server.requests.append(("POST", self.path, dict(self.headers), payload))
        if self.path != "/api/v1/chat/completions":
            self._send(404, {"error": {"message": "not found"}})
            return
        if self.server.mode == "chat_429":
            self._send(429, {"error": {"message": "rate limit"}}, {"Retry-After": "3"})
            return
        if self.server.mode == "chat_402":
            self._send(402, {"error": {"message": "daily limit"}}, {"Retry-After": "5"})
            return
        if self.server.mode == "empty":
            self._send(200, {"choices": [{"message": {"role": "assistant", "content": ""}}]})
            return
        if self.server.mode == "malformed":
            body = b"<html>bad gateway</html>"
            self.send_response(502)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        content = json.dumps(
            {"choice": "gimp", "source": "official", "confidence": 0.8}, ensure_ascii=False
        )
        self._send(
            200,
            {
                "choices": [
                    {"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
                ]
            },
        )


class LocalOpenRouterServer:
    def __init__(self, mode="ok"):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.mode = mode
        self.server.requests = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base(self):
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}/api/v1"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


class OpenRouterHttpTests(unittest.TestCase):
    def test_models_key_and_chat_roundtrip(self):
        with LocalOpenRouterServer("ok") as local:
            provider = OpenRouterProvider(local.base, "secret-key", timeout=5)
            models = provider.list_free_models()
            self.assertEqual(
                models,
                [
                    "nvidia/nemotron-3-ultra-550b-a55b:free",
                    "z-ai/glm-5.3:free",
                    "google/gemma-4-31b-it:free",
                    "nvidia/nemotron-3.5-lightning:free",
                    "prime-intellect/intellect-4:free",
                ],
            )
            info = provider.key_info()
            self.assertEqual(info["label"], "test key")

            messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "привет"}]
            answer = provider.chat("nvidia/nemotron-3-ultra-550b-a55b:free", messages, max_tokens=123, temperature=0.1)
            self.assertIn('"choice": "gimp"', answer)

            requests = local.server.requests
            self.assertTrue(requests)
            for _method, _path, headers, _payload in requests:
                self.assertEqual(headers.get("Authorization"), "Bearer secret-key")
                self.assertEqual(headers.get("X-Title"), "NanoCode")
            posts = [row for row in requests if row[0] == "POST"]
            self.assertEqual(len(posts), 1)
            payload = posts[0][3]
            self.assertEqual(payload["model"], "nvidia/nemotron-3-ultra-550b-a55b:free")
            self.assertEqual(payload["messages"], messages)
            self.assertEqual(payload["max_tokens"], 123)
            self.assertEqual(payload["temperature"], 0.1)
            self.assertEqual(payload["reasoning"], {"exclude": True})
            gets = [row for row in requests if row[0] == "GET"]
            self.assertTrue(any("max_price=0" in row[1] for row in gets))

    def test_rate_limit_and_payment_errors(self):
        with LocalOpenRouterServer("chat_429") as local:
            provider = OpenRouterProvider(local.base, "secret-key", timeout=5)
            with self.assertRaises(AIError) as ctx:
                provider.chat("free/model:free", [{"role": "user", "content": "x"}])
            self.assertEqual(ctx.exception.status, 429)
            self.assertEqual(ctx.exception.retry_after, 3.0)
            self.assertIn("Повторите через 4 с.", str(ctx.exception))

        with LocalOpenRouterServer("chat_402") as local:
            provider = OpenRouterProvider(local.base, "secret-key", timeout=5)
            with self.assertRaises(AIError) as ctx:
                provider.chat("free/model:free", [{"role": "user", "content": "x"}])
            self.assertEqual(ctx.exception.status, 402)
            self.assertIn("бесплатный лимит исчерпан", str(ctx.exception))
            self.assertIn("Повторите через 6 с.", str(ctx.exception))

    def test_models_rate_limit(self):
        with LocalOpenRouterServer("models_429") as local:
            provider = OpenRouterProvider(local.base, "secret-key", timeout=5)
            with self.assertRaises(AIError) as ctx:
                provider.list_free_models()
            self.assertEqual(ctx.exception.status, 429)

    def test_empty_content_and_html_error(self):
        with LocalOpenRouterServer("empty") as local:
            provider = OpenRouterProvider(local.base, "secret-key", timeout=5)
            with self.assertRaises(AIError) as ctx:
                provider.chat("free/model:free", [{"role": "user", "content": "x"}])
            self.assertIn("пустой ответ", str(ctx.exception))

        with LocalOpenRouterServer("malformed") as local:
            provider = OpenRouterProvider(local.base, "secret-key", timeout=5)
            with self.assertRaises(AIError) as ctx:
                provider.chat("free/model:free", [{"role": "user", "content": "x"}])
            self.assertEqual(ctx.exception.status, 502)
            self.assertIn("HTTP 502", str(ctx.exception))
            self.assertNotIn("<html>", str(ctx.exception))

    def test_connection_failure_is_wrapped(self):
        # Port 1 is not expected to run an HTTP server in the test sandbox.
        provider = OpenRouterProvider("http://127.0.0.1:1/api/v1", "secret-key", timeout=1)
        with self.assertRaises(AIError) as ctx:
            provider.chat("free/model:free", [{"role": "user", "content": "x"}])
        self.assertIn("нет связи", str(ctx.exception))
        self.assertNotIn("secret-key", str(ctx.exception))

    def test_discover_pool_with_real_openrouter_provider(self):
        with LocalOpenRouterServer("ok") as local:
            cfg = Config(
                openrouter_api_key="secret-key",
                openrouter_base=local.base,
                pollinations_enabled=False,
                ollama_base="http://127.0.0.1:1",
                request_timeout=5,
            )
            pool = discover_pool(cfg, default_providers(cfg))
            self.assertEqual(len(pool.workers), 10)
            self.assertEqual(pool.unique_model_count, 5)
            self.assertEqual([w.route.provider for w in pool.workers], ["openrouter"] * 10)
            self.assertEqual(len({w.route.model for w in pool.workers}), 5)
            self.assertNotIn("paid/model:free", [w.route.model for w in pool.workers])
            self.assertEqual(pool.council_slots, [0, 1, 2, 3, 4])


if __name__ == "__main__":
    unittest.main()
