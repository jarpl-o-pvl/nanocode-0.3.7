#!/usr/bin/env python3
"""Apply small TUI fixes to an installed tui.py copy (idempotent)."""

from __future__ import annotations

import sys
from pathlib import Path


def replace_once(text: str, old: str, new: str, name: str) -> str:
    if new in text:
        return text
    if old not in text:
        raise SystemExit(f"patch_tui_install: не найден фрагмент {name}")
    return text.replace(old, new, 1)


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: patch_tui_install.py <tui.py>")
    path = Path(sys.argv[1])
    text = path.read_text(encoding="utf-8")

    text = replace_once(
        text,
        "from .installer import Installer\nfrom .websearch import SearchError, search_web_checked",
        "from .installer import Installer\nfrom .slang import parse_intent\nfrom .websearch import SearchError, search_web_checked",
        "import slang",
    )
    text = replace_once(
        text,
        'SPINNER = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")',
        'SPINNER = ("⣾", "⣽", "⣻", "⢿", "⡿", "⣟", "⣯", "⣷")',
        "spinner",
    )
    text = replace_once(
        text,
        '            elif isinstance(ch, str) and ch in ("\\x1b", "q", "n", "н", "\\r", "\\n"):\n'
        '                self.modal = None\n'
        '                self._set_status("Отменено")',
        '            elif isinstance(ch, str) and ch in ("\\r", "\\n"):\n'
        '                action = modal["action"]\n'
        '                arg = modal["arg"]\n'
        '                self.modal = None\n'
        '                if action == "rm":\n'
        '                    self._exec_rm(arg)\n'
        '                elif action == "run":\n'
        '                    self._run_command(arg)\n'
        '                elif action == "pkg":\n'
        '                    self._pkg_run("system", arg)\n'
        '                elif action == "gh_push":\n'
        '                    self._start_gh_worker("push", arg)\n'
        '                else:\n'
        '                    self._set_status("Подтверждено")\n'
        '            elif isinstance(ch, str) and ch.lower() in ("n", "н"):\n'
        '                self.modal = None\n'
        '                self._set_status("Отменено")\n'
        '            elif isinstance(ch, str) and ch in ("\\x1b", "q", "Q"):\n'
        '                self.modal = None\n'
        '                self._set_status("Отменено")',
        "confirm enter",
    )
    text = replace_once(
        text,
        '        if text.startswith("/"):\n'
        '            self._command(text)\n'
        '            return\n'
        '        self._add_message("user", text)\n'
        '        self._answer(text)',
        '        if text.startswith("/"):\n'
        '            self._command(text)\n'
        '            return\n'
        '        self._add_message("user", text)\n'
        '        intent = parse_intent(text)\n'
        '        if intent.install or (intent.recognized and not intent.question and not text.rstrip().endswith("?")):\n'
        '            self._cmd_install_words(text, intent)\n'
        '            return\n'
        '        self._answer(text)',
        "send install routing",
    )
    text = replace_once(
        text,
        '    def _cmd_pkg(self, arg: str) -> None:',
        '    def _cmd_install_words(self, text: str, intent=None) -> None:\n'
        '        intent = intent or parse_intent(text, assume_install=True)\n'
        '        package = (intent.hints[0] if intent.hints else intent.app_query) or intent.display_name\n'
        '        package = package.strip()\n'
        '        if not package or not _PKG_RE.fullmatch(package):\n'
        '            self._add_message(\n'
        '                "assistant",\n'
        '                "Не удалось понять название программы. Напишите, например: «установи firefox».",\n'
        '            )\n'
        '            return\n'
        '        label = intent.display_name or package\n'
        '        note = f"\\n{intent.note}" if intent.note else ""\n'
        '        self.modal = {\n'
        '            "type": "confirm",\n'
        '            "title": "Установить программу?",\n'
        '            "text": f"Программа: {label}\\nПакет: {package}{note}\\nМенеджер определится сам.",\n'
        '            "action": "pkg",\n'
        '            "arg": package,\n'
        '        }\n'
        '        self._set_status("Нужно подтверждение")\n'
        '\n'
        '    def _cmd_pkg(self, arg: str) -> None:',
        "install words method",
    )
    path.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
