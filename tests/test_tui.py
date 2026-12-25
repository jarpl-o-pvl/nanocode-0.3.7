"""Tests for the full-screen TUI helpers and streaming chat."""

from __future__ import annotations

import http.server
import json
import os
import queue
import stat
import tempfile
import threading
import time
import unittest

from nanocode import tui
import nanocode.ai as ai_module
from nanocode.ai import ModelRoute, stream_chat
from nanocode.config import Config
from nanocode.files import Workspace
from nanocode.websearch import search_web_checked


class _StreamHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):  # pragma: no cover - silence test output
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        if payload.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            try:
                for word in ("Hello", " from", " NanoCode"):
                    chunk = json.dumps({"choices": [{"delta": {"content": word}}]})
                    self.wfile.write(f"data: {chunk}\n\n".encode())
                    self.wfile.flush()
                    time.sleep(0.15)
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            self.close_connection = True
        else:
            body = json.dumps({"choices": [{"message": {"content": "plain answer"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


class StreamChatTests(unittest.TestCase):
    def setUp(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _StreamHandler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_stream_collects_chunks(self):
        cfg = Config(ollama_base=f"http://127.0.0.1:{self.port}", request_timeout=5)
        route = ModelRoute("ollama", "test-model", cfg.ollama_base)
        deltas: list[str] = []
        text, stopped = stream_chat(
            cfg, route, [{"role": "user", "content": "hi"}], deltas.append, threading.Event()
        )
        self.assertFalse(stopped)
        self.assertEqual(text, "Hello from NanoCode")
        self.assertEqual("".join(deltas), text)

    def test_stream_cancel_keeps_received_text(self):
        cfg = Config(ollama_base=f"http://127.0.0.1:{self.port}", request_timeout=5)
        route = ModelRoute("ollama", "test-model", cfg.ollama_base)
        cancel = threading.Event()
        got: list[str] = []

        def on_delta(chunk: str) -> None:
            got.append(chunk)
            if len(got) == 1:
                cancel.set()

        start = time.time()
        text, stopped = stream_chat(
            cfg, route, [{"role": "user", "content": "hi"}], on_delta, cancel
        )
        self.assertTrue(stopped)
        self.assertEqual(text, "Hello")
        self.assertLess(time.time() - start, 2.0)

    def test_non_stream_response_still_works(self):
        cfg = Config(ollama_base=f"http://127.0.0.1:{self.port}", request_timeout=5)
        route = ModelRoute("ollama", "test-model", cfg.ollama_base)
        deltas: list[str] = []
        # Server returns JSON when stream field is absent; emulate by using json body
        text, stopped = stream_chat(
            cfg, route, [{"role": "user", "content": "hi"}], deltas.append, threading.Event()
        )
        self.assertFalse(stopped)
        self.assertTrue(text)


class _SizeLimitHandler(http.server.BaseHTTPRequestHandler):
    bodies: list[dict] = []

    def log_message(self, *args):  # pragma: no cover - silence test output
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        _SizeLimitHandler.bodies.append(payload)
        total = sum(len(m.get("content", "")) for m in payload.get("messages", []))
        if total > 8000:
            body = json.dumps({
                "error": {"message": "Prompt too long for the free Classic API: 16,000 characters max"}
            }).encode()
            self.send_response(413)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = json.dumps({"choices": [{"message": {"content": "short answer"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Always413Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):  # pragma: no cover - silence test output
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        body = json.dumps({
            "error": {"message": "Prompt too long for the free Classic API: 16,000 characters max"}
        }).encode()
        self.send_response(413)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Region502Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):  # pragma: no cover - silence test output
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        body = json.dumps({
            "error": {
                "message": (
                    "Classic text isn't available from your region right now. "
                    "The current API at https://gen.pollinations.ai may work"
                )
            }
        }).encode()
        self.send_response(502)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _BackupStreamHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):  # pragma: no cover - silence test output
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            for word in ("Hello", " backup"):
                chunk = json.dumps({"choices": [{"delta": {"content": word}}]})
                self.wfile.write(f"data: {chunk}\n\n".encode())
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        self.close_connection = True


class KeylessFallbackTests(unittest.TestCase):
    def test_stream_switches_to_backup_when_pollinations_502(self):
        primary = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Region502Handler)
        backup = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _BackupStreamHandler)
        p_port = primary.server_address[1]
        b_port = backup.server_address[1]
        threading.Thread(target=primary.serve_forever, daemon=True).start()
        threading.Thread(target=backup.serve_forever, daemon=True).start()
        original = ai_module.keyless_fallbacks
        ai_module.keyless_fallbacks = lambda: [
            ("Backup AI", f"http://127.0.0.1:{b_port}/chat/completions", "backup-model", {})
        ]
        try:
            cfg = Config(
                pollinations_base=f"http://127.0.0.1:{p_port}",
                request_timeout=5,
            )
            route = ModelRoute("pollinations", "openai-fast", cfg.pollinations_base)
            deltas: list[str] = []
            notices: list[str] = []
            text, stopped = stream_chat(
                cfg, route, [{"role": "user", "content": "привет"}],
                deltas.append, threading.Event(), on_notice=notices.append,
            )
            self.assertFalse(stopped)
            self.assertEqual(text, "Hello backup")
            self.assertEqual("".join(deltas), "Hello backup")
            self.assertTrue(notices)
            self.assertIn("резервный", notices[0])
        finally:
            ai_module.keyless_fallbacks = original
            primary.shutdown()
            primary.server_close()
            backup.shutdown()
            backup.server_close()


class LimitAndOpsTests(unittest.TestCase):
    def test_stream_retries_with_compact_prompt_after_413(self):
        _SizeLimitHandler.bodies = []
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SizeLimitHandler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            cfg = Config(ollama_base=f"http://127.0.0.1:{port}", request_timeout=5)
            route = ModelRoute("ollama", "test-model", cfg.ollama_base)
            messages = [{"role": "system", "content": "правила " * 100}]
            for i in range(10):
                messages.append({"role": "user", "content": f"сообщение {i} " + "x" * 1200})
            deltas: list[str] = []
            text, stopped = stream_chat(cfg, route, messages, deltas.append, threading.Event())
            self.assertFalse(stopped)
            self.assertEqual(text, "short answer")
            self.assertEqual(len(_SizeLimitHandler.bodies), 2)
            first = sum(len(m["content"]) for m in _SizeLimitHandler.bodies[0]["messages"])
            second = sum(len(m["content"]) for m in _SizeLimitHandler.bodies[1]["messages"])
            self.assertGreater(first, 8000)
            self.assertLessEqual(second, 6000)
        finally:
            server.shutdown()
            server.server_close()

    def test_error_closes_running_ops(self):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Always413Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                app = tui.NanoTUI.__new__(tui.NanoTUI)
                app.workspace = Workspace(tmp)
                app.cfg = Config(
                    selected_model="pollinations:openai-fast",
                    pollinations_base=f"http://127.0.0.1:{port}",
                    request_timeout=3,
                )
                app.chats = [{"id": "1", "title": "T", "messages": [], "updated": 0.0}]
                app.current_id = "1"
                app.mode = "Чат"
                app.q = queue.Queue()
                app.cancel = threading.Event()
                app.ops = []
                app.current_op = None
                app.pool = None
                app.log_collapsed = True
                op = app._op("Анализ запроса")
                assistant = {"role": "assistant", "content": ""}
                app._answer_worker("создай игру змейка", False, op, assistant)
                events = []
                while not app.q.empty():
                    events.append(app.q.get_nowait())
                kinds = [e[0] for e in events]
                self.assertIn("error", kinds)
                error = [e for e in events if e[0] == "error"][0][2]
                self.assertIn("413", error)
                self.assertEqual(app._busy_ops(), 0)
                self.assertEqual(app.ops[-1]["status"], "✕")
                app._frame = 0
                self.assertIn("есть ошибки", app._log_header())
                self.assertNotIn("выполняется", app._log_header())
        finally:
            server.shutdown()
            server.server_close()


class HelperTests(unittest.TestCase):
    def test_greeting_is_stable_within_hour_and_changes_pool(self):
        a = tui.greeting_for_now(1_700_000_000)
        b = tui.greeting_for_now(1_700_000_000 + 60)
        self.assertEqual(a, b)
        self.assertIn(a, tui.GREETINGS)
        values = {tui.greeting_for_now(1_700_000_000 + i * 3600) for i in range(24)}
        self.assertGreater(len(values), 1)

    def test_wrap_line_and_cell_slice(self):
        self.assertTrue(all(tui.display_width(x) <= 10 for x in tui.wrap_line("one two three four", 10)))
        self.assertEqual(tui.cell_slice("abcdef", 2, 3), "cde")
        self.assertEqual(tui.estimate_tokens("abcd"), 1)
        self.assertEqual(tui.estimate_tokens(""), 0)

    def test_editor_multiline(self):
        ed = tui.Editor()
        ed.insert("hello\nworld")
        self.assertEqual(ed.text, "hello\nworld")
        self.assertEqual(ed.row, 1)
        ed.backspace()
        self.assertEqual(ed.lines, ["hello", "worl"])
        ed.up()
        ed.end()
        ed.insert("!")
        self.assertEqual(ed.lines[0], "hello!")

    def test_chats_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("XDG_DATA_HOME")
            os.environ["XDG_DATA_HOME"] = tmp
            try:
                chats = [{"id": "1", "title": "T", "messages": [{"role": "user", "content": "hi"}]}]
                tui.save_chats(chats, "1")
                loaded, current = tui.load_chats()
                self.assertEqual(current, "1")
                self.assertEqual(loaded[0]["title"], "T")
            finally:
                if old is None:
                    os.environ.pop("XDG_DATA_HOME", None)
                else:
                    os.environ["XDG_DATA_HOME"] = old

    def test_system_info_has_real_ram(self):
        info = tui.collect_system()
        self.assertNotEqual(info["ram_total"], "N/A")
        self.assertIn("disk_total", info)

    def test_workspace_new_operations(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            ws.write_text("a.txt", "one\ntwo needle\n")
            dirs, files = ws.list_dir()
            self.assertIn("a.txt", files)
            hits = ws.find_text("needle")
            self.assertEqual(len(hits), 1)
            ws.rename("a.txt", "b.txt")
            self.assertTrue((ws.root / "b.txt").exists())
            ws.delete("b.txt")
            self.assertFalse((ws.root / "b.txt").exists())

    def test_search_checked_uses_provider(self):
        # Offline-safe check: monkeypatch search_web to count calls
        calls = []
        original = tui.search_web_checked

        import nanocode.websearch as ws
        old = ws.search_web
        ws.search_web = lambda q, m=5, *, provider="duckduckgo", timeout=15: (calls.append(provider), [])[1]
        try:
            res = search_web_checked("test", provider="duckduckgo", timeout=1)
            self.assertEqual(res, [])
            self.assertEqual(calls[:2], ["duckduckgo", "wikipedia"])
        finally:
            ws.search_web = old
            self.assertIs(tui.search_web_checked, original)


if __name__ == "__main__":
    unittest.main()
