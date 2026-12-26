import contextlib
import io
import json
import os
import stat
import tempfile
import unittest
from unittest.mock import patch

from nanocode.cli import build_parser, main
from nanocode.config import Config, config_path, config_permissions_warning, load_config, save_config
from nanocode.repl import NanoCodeREPL, route_request
from nanocode.ui import Console, Thinking
from tests.fakes import make_console, make_pool


class ConfigTests(unittest.TestCase):
    def test_save_and_load_roundtrip_with_owner_only_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_CONFIG_HOME": tmp, "OPENROUTER_API_KEY": ""}
            with patch.dict(os.environ, env, clear=False):
                cfg = Config(openrouter_api_key="secret-key-123", request_timeout=17)
                path = save_config(cfg)
                self.assertEqual(path, config_path())
                mode = stat.S_IMODE(path.stat().st_mode)
                self.assertEqual(mode, 0o600)
                loaded = load_config()
                self.assertEqual(loaded.openrouter_api_key, "secret-key-123")
                self.assertEqual(loaded.request_timeout, 17)
                self.assertIsNone(config_permissions_warning())

                os.chmod(path, 0o644)
                self.assertIsNotNone(config_permissions_warning())

    def test_environment_overrides_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_CONFIG_HOME": tmp, "OPENROUTER_API_KEY": "env-key"}
            with patch.dict(os.environ, env, clear=False):
                save_config(Config(openrouter_api_key="file-key"))
                loaded = load_config()
                self.assertEqual(loaded.openrouter_api_key, "env-key")

    def test_broken_file_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_CONFIG_HOME": tmp, "OPENROUTER_API_KEY": ""}
            with patch.dict(os.environ, env, clear=False):
                path = config_path()
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("{not json", encoding="utf-8")
                loaded = load_config()
                self.assertIsNone(loaded.openrouter_api_key)
                self.assertEqual(loaded.request_timeout, 45)

    def test_redacted_hides_key(self):
        cfg = Config(openrouter_api_key="secret-key-123")
        self.assertNotIn("secret-key-123", json.dumps(cfg.redacted()))


class CliTests(unittest.TestCase):
    def test_agents_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["agents"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("10 ИИ × 10 = 100 агентов", text)
        self.assertIn("50 поисковиков", text)
        self.assertIn("30 аналитиков", text)
        self.assertIn("20 исполнителей", text)

    def test_version_exits_zero(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit) as ctx:
                main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("1.0.1 Beta", out.getvalue())

    def test_help_exits_zero(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit) as ctx:
                main(["--help"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("nanocode", out.getvalue())
        self.assertIn("install", out.getvalue())

    def test_install_parser(self):
        args = build_parser().parse_args(
            ["install", "--dry-run", "--choice", "1", "--verbose", "Скачай", "Майнкрафт"]
        )
        self.assertEqual(args.command, "install")
        self.assertTrue(args.dry_run)
        self.assertTrue(args.verbose)
        self.assertEqual(args.choice, "1")
        self.assertEqual(args.request, ["Скачай", "Майнкрафт"])

    def test_nano_alias_parser(self):
        args = build_parser().parse_args(["nano", "Скачай", "Майнкрафт"])
        self.assertEqual(args.command, "nano")


class FakeWorkflow:
    def __init__(self):
        self.requests = []

    def run(self, text):
        self.requests.append(text)
        return 0


class ReplTests(unittest.TestCase):
    def test_route_request_chooses_ask_or_install(self):
        self.assertEqual(route_request("Скачай мне Майнкрафт"), "install")
        self.assertEqual(route_request("поставь телегу пж"), "install")
        self.assertEqual(route_request("телега"), "install")
        self.assertEqual(route_request("что такое Linux?"), "ask")
        self.assertEqual(route_request("как установить firefox"), "ask")
        self.assertEqual(route_request("Привет"), "ask")

    def test_repl_prints_answer_above_next_prompt(self):
        pool, provider = make_pool(
            unique=1, responder=lambda model, messages: "Linux — это ядро."
        )
        console, out, err = make_console("\nПривет\n/exit\n")
        code = NanoCodeREPL(Config(), console, pool=pool).run()
        text = out.getvalue()
        self.assertEqual(code, 0, err.getvalue() + text)
        self.assertIn("Linux — это ядро.", text)
        self.assertEqual(text.count("❯ "), 2)
        self.assertGreater(text.rfind("❯ "), text.index("Linux — это ядро."))
        self.assertEqual(provider.calls[0][1][-1]["content"], "Привет")

    def test_repl_routes_install_request_and_slash_command(self):
        pool, _provider = make_pool(unique=1)
        workflow = FakeWorkflow()
        console, out, err = make_console(
            "\nСкачай мне Майнкрафт\n/install blender\n/help\n/exit\n"
        )
        code = NanoCodeREPL(Config(), console, pool=pool, workflow=workflow).run()
        text = out.getvalue()
        self.assertEqual(code, 0, err.getvalue() + text)
        self.assertEqual(workflow.requests, ["Скачай мне Майнкрафт", "blender"])
        self.assertIn("Команды", text)
        self.assertEqual(text.count("❯ "), 4)

    def test_repl_clear_resets_dialog_history(self):
        pool, provider = make_pool(
            unique=1, responder=lambda model, messages: "Ответ."
        )
        console, out, err = make_console("\nПервый\n/clear\nВторой\n/exit\n")
        NanoCodeREPL(Config(), console, pool=pool).run()
        second_messages = provider.calls[1][1]
        roles_contents = [(m["role"], m["content"]) for m in second_messages]
        self.assertEqual(roles_contents[0][0], "system")
        self.assertEqual(roles_contents[-1], ("user", "Второй"))
        self.assertFalse(any("Первый" in content for _role, content in roles_contents))

    def test_repl_shows_thinking_indicator_and_mini_log(self):
        pool, _provider = make_pool(unique=1, responder=lambda model, messages: "Ответ.")
        console, out, err = make_console("\nПривет\n/exit\n")
        code = NanoCodeREPL(Config(), console, pool=pool).run()
        text = out.getvalue()
        self.assertEqual(code, 0, err.getvalue() + text)
        self.assertIn("thinking ⠋", text)
        self.assertIn("Вопрос ИИ: «Привет»", text)
        self.assertIn("Ответ от ", text)
        self.assertTrue(any("Вопрос ИИ" in line for line in console.log_lines))


class ThinkingTests(unittest.TestCase):
    def test_static_line_without_color(self):
        out = io.StringIO()
        console = Console(inp=io.StringIO(), out=out, err=io.StringIO(), color=False)
        with Thinking(console):
            pass
        self.assertEqual(out.getvalue(), "  thinking ⠋\n")
        self.assertTrue(console.log_lines == [])
        console.log("шаг")
        self.assertRegex(console.log_lines[0], r"^\d\d:\d\d:\d\d │ шаг$")
        self.assertIn("│ шаг", out.getvalue())

    def test_animated_frames_reach_color_terminal(self):
        class TtyBuffer(io.StringIO):
            def isatty(self):
                return True

        out = TtyBuffer()
        console = Console(inp=io.StringIO(), out=out, err=io.StringIO(), color=True)
        with Thinking(console, interval=0.01):
            import time

            time.sleep(0.08)
        text = out.getvalue()
        self.assertIn("thinking ⠋", text)
        self.assertIn("thinking ⠙", text)
        self.assertIn("\r\033[K", text)
        self.assertNotIn("thinking ⠋\n", text)


if __name__ == "__main__":
    unittest.main()
