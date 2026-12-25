"""Tests for the per-function CLI commands and new config keys."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nanocode.cli import build_parser, main
from nanocode.config import Config, config_path, load_config, save_config


def run_cli(argv: list[str], *, stdin_text: str | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old_stdin = os.sys.stdin
    if stdin_text is not None:
        os.sys.stdin = io.StringIO(stdin_text)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(argv)
            except SystemExit as exc:
                code = int(exc.code or 0)
    finally:
        os.sys.stdin = old_stdin
    return code, out.getvalue(), err.getvalue()


class ConfigExtraKeysTests(unittest.TestCase):
    def test_new_keys_roundtrip_and_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_CONFIG_HOME": tmp, "OPENROUTER_API_KEY": "", "GROQ_API_KEY": "", "GITHUB_TOKEN": "", "GH_TOKEN": ""}
            with patch.dict(os.environ, env, clear=False):
                cfg = Config(
                    groq_api_key="groq-secret",
                    gemini_api_key="gemini-secret",
                    mistral_api_key="mistral-secret",
                    cerebras_api_key="cerebras-secret",
                    github_token="ghp-secret",
                    github_repo="octo/demo",
                )
                path = save_config(cfg)
                loaded = load_config()
                self.assertEqual(loaded.groq_api_key, "groq-secret")
                self.assertEqual(loaded.gemini_api_key, "gemini-secret")
                self.assertEqual(loaded.mistral_api_key, "mistral-secret")
                self.assertEqual(loaded.cerebras_api_key, "cerebras-secret")
                self.assertEqual(loaded.github_token, "ghp-secret")
                self.assertEqual(loaded.github_repo, "octo/demo")
                redacted = json.dumps(loaded.redacted())
                for secret in ("groq-secret", "gemini-secret", "mistral-secret", "cerebras-secret", "ghp-secret"):
                    self.assertNotIn(secret, redacted)
                self.assertEqual(path, config_path())

    def test_env_overrides_extra_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "XDG_CONFIG_HOME": tmp,
                "GROQ_API_KEY": "env-groq",
                "GEMINI_API_KEY": "env-gemini",
                "MISTRAL_API_KEY": "env-mistral",
                "CEREBRAS_API_KEY": "env-cerebras",
                "GITHUB_TOKEN": "env-gh",
            }
            with patch.dict(os.environ, env, clear=False):
                loaded = load_config()
                self.assertEqual(loaded.groq_api_key, "env-groq")
                self.assertEqual(loaded.gemini_api_key, "env-gemini")
                self.assertEqual(loaded.mistral_api_key, "env-mistral")
                self.assertEqual(loaded.cerebras_api_key, "env-cerebras")
                self.assertEqual(loaded.github_token, "env-gh")


class CliFileCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_read_find_mv_rm_files(self):
        code, out, err = run_cli(["-w", str(self.ws), "write", "notes.txt", "hello", "world"])
        self.assertEqual(code, 0, err)
        self.assertEqual((self.ws / "notes.txt").read_text(), "hello world")
        code, out, _ = run_cli(["-w", str(self.ws), "read", "notes.txt"])
        self.assertEqual(code, 0)
        self.assertEqual(out, "hello world\n")
        code, out, _ = run_cli(["-w", str(self.ws), "find", "world"])
        self.assertEqual(code, 0)
        self.assertIn("notes.txt:1", out)
        code, out, _ = run_cli(["-w", str(self.ws), "files", "--tree"])
        self.assertEqual(code, 0)
        self.assertIn("notes.txt", out)
        code, _, err = run_cli(["-w", str(self.ws), "mv", "notes.txt", "sub/renamed.txt"])
        self.assertEqual(code, 0, err)
        self.assertFalse((self.ws / "notes.txt").exists())
        self.assertEqual((self.ws / "sub/renamed.txt").read_text(), "hello world")
        code, _, err = run_cli(["-w", str(self.ws), "rm", "sub/renamed.txt"])
        self.assertEqual(code, 0, err)
        self.assertFalse((self.ws / "sub/renamed.txt").exists())

    def test_write_reads_stdin(self):
        code, _, err = run_cli(["-w", str(self.ws), "write", "piped.txt"], stdin_text="from stdin\n")
        self.assertEqual(code, 0, err)
        self.assertEqual((self.ws / "piped.txt").read_text(), "from stdin\n")

    def test_read_missing_and_binary_errors_are_clean(self):
        code, _, err = run_cli(["-w", str(self.ws), "read", "missing.txt"])
        self.assertEqual(code, 1)
        self.assertIn("не найден", err)
        (self.ws / "bin.dat").write_bytes(b"\xff\xfe\x00")
        code, _, err = run_cli(["-w", str(self.ws), "read", "bin.dat"])
        self.assertEqual(code, 1)
        self.assertIn("двоичный", err)

    def test_run_command_uses_workspace(self):
        (self.ws / "hello.txt").write_text("ok")
        code, _, err = run_cli(["-w", str(self.ws), "run", "cat hello.txt"])
        self.assertEqual(code, 0, err)


class CliPkgAndKeyTests(unittest.TestCase):
    def test_pkg_dry_run_on_termux_and_debian(self):
        with patch("nanocode.cli.detect_distro", return_value=("termux", "Termux", "pkg")):
            code, out, _ = run_cli(["pkg", "--dry-run", "--yes", "python"])
            self.assertEqual(code, 0)
            self.assertIn("pkg install -y python", out)
        with patch("nanocode.cli.detect_distro", return_value=("debian", "Debian/Ubuntu", "apt")):
            code, out, _ = run_cli(["pkg", "--dry-run", "firefox"])
            self.assertEqual(code, 0)
            self.assertIn("apt install -y firefox", out)
        code, out, _ = run_cli(["pkg", "--dry-run", "--pip", "requests"])
        self.assertEqual(code, 0)
        self.assertIn("pip install", out)
        self.assertIn("requests", out)
        code, _, err = run_cli(["pkg", "--dry-run", "bad;name"])
        self.assertEqual(code, 2)
        self.assertIn("недопустимое", err.lower())

    def test_key_command_saves_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_CONFIG_HOME": tmp, "GROQ_API_KEY": ""}
            with patch.dict(os.environ, env, clear=False):
                code, out, err = run_cli(["key", "groq", "secret-groq-key"])
                self.assertEqual(code, 0, err)
                self.assertIn("Groq", out)
                self.assertNotIn("secret-groq-key", out)
                loaded = load_config()
                self.assertEqual(loaded.groq_api_key, "secret-groq-key")
                code, _, err = run_cli(["key", "unknown", "x"])
                self.assertEqual(code, 2)

    def test_github_help_and_unknown_provider(self):
        code, out, _ = run_cli(["github"])
        self.assertEqual(code, 0)
        self.assertIn("github push", out)
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp, "GITHUB_TOKEN": "", "GH_TOKEN": ""}, clear=False):
                code, _, err = run_cli(["github", "whoami"])
                self.assertEqual(code, 1)
                self.assertIn("Токен GitHub не задан", err)


class ParserTests(unittest.TestCase):
    def test_every_function_has_a_command(self):
        parser = build_parser()
        expectations = {
            "build": ["build", "создай", "игру"],
            "create": ["create", "app.py", "игра"],
            "edit": ["edit", "app.py", "добавь", "кнопку"],
            "files": ["files", "--tree"],
            "read": ["read", "app.py"],
            "write": ["write", "a.txt", "hi"],
            "find": ["find", "text"],
            "mv": ["mv", "a", "b"],
            "rm": ["rm", "a"],
            "run": ["run", "python3", "app.py"],
            "search": ["search", "linux", "kernel"],
            "pkg": ["pkg", "--pip", "requests"],
            "key": ["key", "gemini"],
            "github": ["github", "push", "octo/demo", "-m", "msg"],
            "agents": ["agents"],
            "providers": ["providers"],
            "setup": ["setup"],
            "doctor": ["doctor"],
            "ask": ["ask", "hi"],
            "tui": ["tui", "/tmp"],
        }
        for expected, argv in expectations.items():
            args = parser.parse_args(argv)
            self.assertEqual(args.command, expected.split()[0], argv)

    def test_github_parser_flags(self):
        args = build_parser().parse_args(
            ["github", "push", "octo/demo", "app.py", "-m", "Update", "--branch", "dev", "--dry-run"]
        )
        self.assertEqual(args.action, "push")
        self.assertEqual(args.rest, ["octo/demo", "app.py"])
        self.assertEqual(args.message, "Update")
        self.assertEqual(args.branch, "dev")
        self.assertTrue(args.dry_run)


if __name__ == "__main__":
    unittest.main()
