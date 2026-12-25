"""Tests for the AI file builder (plain words -> files in the workspace)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from nanocode.builder import (
    apply_blocks,
    build_system_prompt,
    looks_like_create,
    parse_blocks,
    run_build,
    strip_blocks,
)
from nanocode.files import Workspace
from tests.fakes import make_pool


class BlockParsingTests(unittest.TestCase):
    def test_parse_multiple_blocks_and_markers(self):
        text = (
            "Создаю игру.\n"
            "=== FILE: index.html ===\n"
            "<h1>Игра</h1>\n"
            "=== END FILE ===\n"
            "=== FILE: style.css ===\n"
            "body { color: red; }\n"
            "=== END FILE ===\n"
            "=== DELETE: old.txt ===\n"
            "=== READ: app.py ===\n"
        )
        actions = parse_blocks(text)
        self.assertEqual(
            actions,
            [
                ("file", "index.html", "<h1>Игра</h1>\n"),
                ("file", "style.css", "body { color: red; }\n"),
                ("delete", "old.txt", ""),
                ("read", "app.py", ""),
            ],
        )

    def test_strip_blocks_keeps_explanation(self):
        text = "Готово!\n=== FILE: a.txt ===\nsecret\n=== END FILE ===\nЗапустите a.txt."
        cleaned = strip_blocks(text)
        self.assertIn("Готово!", cleaned)
        self.assertIn("Запустите a.txt.", cleaned)
        self.assertNotIn("secret", cleaned)
        self.assertNotIn("=== FILE", cleaned)

    def test_looks_like_create(self):
        self.assertTrue(looks_like_create("создай игру змейка"))
        self.assertTrue(looks_like_create(" сделай сайт портфолио"))
        self.assertTrue(looks_like_create("Create a snake game"))
        self.assertFalse(looks_like_create("что такое Linux?"))
        self.assertFalse(looks_like_create(""))


class ApplyBlocksTests(unittest.TestCase):
    def test_writes_creates_folders_deletes_and_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            ws.write_text("old.txt", "x")
            ws.write_text("src/app.py", "print('hi')\n")
            text = (
                "=== FILE: game/index.html ===\n<h1>Game</h1>\n=== END FILE ===\n"
                "=== FILE: src/app.py ===\nprint('new')\n=== END FILE ===\n"
                "=== DELETE: old.txt ===\n"
                "=== READ: src/app.py ===\n"
            )
            result = apply_blocks(ws, text)
            self.assertEqual(result["files"], ["game/index.html", "src/app.py"])
            self.assertEqual(result["deleted"], ["old.txt"])
            self.assertEqual(result["errors"], [])
            self.assertEqual((Path(tmp) / "game/index.html").read_text(), "<h1>Game</h1>\n")
            self.assertEqual(ws.read_text("src/app.py"), "print('new')\n")
            self.assertFalse((Path(tmp) / "old.txt").exists())
            self.assertEqual(result["reads"][0]["path"], "src/app.py")
            self.assertIn("print('new')", result["reads"][0]["content"])

    def test_path_outside_workspace_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            result = apply_blocks(
                ws, "=== FILE: ../escape.txt ===\nhacked\n=== END FILE ===\n"
            )
            self.assertEqual(result["files"], [])
            self.assertTrue(result["errors"])
            self.assertFalse((Path(tmp).parent / "escape.txt").exists())

    def test_delete_missing_file_is_reported_not_raised(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            result = apply_blocks(ws, "=== DELETE: nope.txt ===\n")
            self.assertEqual(result["deleted"], [])
            self.assertTrue(result["errors"])


class RunBuildTests(unittest.TestCase):
    def test_plain_words_create_files(self):
        answer = (
            "Создал игру.\n"
            "=== FILE: index.html ===\n<!DOCTYPE html><title>Змейка</title>\n=== END FILE ===\n"
            "=== FILE: game.js ===\nconsole.log('snake');\n=== END FILE ===\n"
        )
        pool, provider = make_pool(unique=5, responder=lambda model, messages: answer)
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            result = run_build(pool, ws, "создай игру змейка")
            self.assertEqual(result["files"], ["index.html", "game.js"])
            self.assertEqual(result["errors"], [])
            self.assertIn("Создал игру.", result["text"])
            self.assertEqual((Path(tmp) / "index.html").read_text(), "<!DOCTYPE html><title>Змейка</title>\n")
            self.assertTrue((Path(tmp) / "game.js").exists())
            self.assertEqual(len(provider.calls), 1)

    def test_read_round_sends_file_back_to_ai(self):
        first = "=== READ: app.py ===\n"
        second = "=== FILE: app.py ===\nprint('fixed')\n=== END FILE ===\n"

        def responder(model, messages):
            joined = "\n".join(str(m.get("content")) for m in messages)
            if "Содержимое запрошенных файлов" in joined:
                return second
            return first

        pool, provider = make_pool(unique=5, responder=responder)
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            ws.write_text("app.py", "print('broken')\n")
            result = run_build(pool, ws, "исправь app.py")
            self.assertEqual(result["files"], ["app.py"])
            self.assertEqual(ws.read_text("app.py"), "print('fixed')\n")
            self.assertEqual(len(provider.calls), 2)
            last_user = provider.calls[1][1][-1]["content"]
            self.assertIn("print('broken')", last_user)

    def test_single_code_block_fallback_for_named_file(self):
        pool, _provider = make_pool(
            unique=5, responder=lambda model, messages: "```python\nprint('hello')\n```"
        )
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            result = run_build(pool, ws, "создай hello.py который печатает hello")
            self.assertEqual(result["files"], ["hello.py"])
            self.assertEqual(ws.read_text("hello.py"), "print('hello')\n")

    def test_no_blocks_and_no_code_returns_text_only(self):
        pool, _provider = make_pool(unique=5, responder=lambda model, messages: "Просто ответ.")
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            result = run_build(pool, ws, "расскажи что-нибудь")
            self.assertEqual(result["files"], [])
            self.assertEqual(result["text"], "Просто ответ.")

    def test_system_prompt_caps_file_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            for i in range(150):
                ws.write_text(f"src/module_{i // 30}/very_long_file_name_{i:03d}.py", "x")
            prompt = build_system_prompt(ws, "ДОПОЛНИТЕЛЬНЫЕ ПРАВИЛА")
            self.assertIn("и ещё", prompt)
            self.assertIn("ДОПОЛНИТЕЛЬНЫЕ ПРАВИЛА", prompt)
            self.assertLess(len(prompt), 7000)


if __name__ == "__main__":
    unittest.main()
