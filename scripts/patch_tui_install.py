#!/usr/bin/env python3
"""Apply NanoCode TUI fixes and the install-flow hooks to an installed tui.py.

The patch is idempotent: every replacement is skipped when its new text is
already present. It targets the published upstream tui.py.
"""

from __future__ import annotations

import sys
from pathlib import Path


def replace_once(text: str, old: str, new: str, name: str) -> str:
    if new in text:
        return text
    if old not in text:
        raise SystemExit(f"patch_tui_install: не найден фрагмент {name}")
    return text.replace(old, new, 1)


imports_block = '''from .installer import Installer
from .logo import CLAW_BLOCK_ROWS, CLAW_GLYPH
from .slang import parse_intent
from .tui_install import InstallSession, progress_panel
from .websearch import SearchError, search_web_checked
from .ui import system_status'''

install_methods = '''    def _cmd_install_words(self, text: str, intent=None) -> None:
        intent = intent or parse_intent(text, assume_install=True)
        if self.busy:
            self._set_status("Дождитесь завершения текущей операции")
            return
        self._start_pkg_flow(text, intent)

    def _start_pkg_flow(self, text: str, intent) -> None:
        self.busy = True
        self.busy_start = time.perf_counter()
        self.cancel = threading.Event()
        self.modal = None
        self.pkg_view = None
        self.pkg_session = InstallSession(self.cfg, self.q)
        name = intent.display_name or intent.app_query or text[:30]
        self.pkg_op = self._op(f"Установка: {name} — ищут 25 агентов")
        threading.Thread(target=self._pkg_flow_worker, args=(text, intent), daemon=True).start()

    def _pkg_flow_worker(self, text: str, intent) -> None:
        session = self.pkg_session
        try:
            session.run(text, intent, cancel=self.cancel)
        except Exception as exc:
            self.q.put(
                (
                    "pkg_final",
                    "error",
                    f"**Ошибка установки:** {short(exc, 300)}\n",
                    f"Ошибка: {short(exc, 60)}",
                )
            )

    def _cmd_pkg(self, arg: str) -> None:'''

drain_events = '''            elif kind == "op_live":
                self._set_status(event[2], 20)
            elif kind == "pkg_view":
                self.pkg_view = event[1]
            elif kind == "pkg_choice":
                self.pkg_view = None
                self.modal = {
                    "type": "pkg_choice",
                    "index": 0,
                    "scroll": 0,
                    "prompt": event[1].get("prompt", ""),
                    "options": event[1].get("options") or [],
                    "session": event[2],
                }
            elif kind == "pkg_confirm":
                self.pkg_view = None
                self.modal = {
                    "type": "pkg_confirm",
                    "title": event[1].get("title", "Подтверждение"),
                    "lines": event[1].get("lines") or [],
                    "session": event[2],
                }
            elif kind == "pkg_password":
                self.modal = {
                    "type": "prompt",
                    "title": event[1].get("title", "Пароль sudo"),
                    "text": event[1].get("text", ""),
                    "value": "",
                    "action": "pkg_pass",
                    "secret": True,
                    "session": event[2],
                }
            elif kind == "pkg_final":
                _k, status, message, op_text = event[:4]
                self.modal = None
                self.pkg_view = None
                self.pkg_session = None
                op = getattr(self, "pkg_op", None)
                self._op_done(op, "✓" if status in ("ok", "cancel") else "✕", op_text)
                self._add_message("assistant", message)
                self.busy = False
                self.busy_start = 0.0
                self._set_status(op_text or ("Готово" if status == "ok" else "Ошибка"), 8)'''

modal_choice_key = '''        if mtype == "pkg_choice":
            options = modal.get("options") or []
            n = len(options)
            session = modal.get("session")
            if isinstance(ch, int):
                if ch == curses.KEY_UP:
                    modal["index"] = max(0, modal.get("index", 0) - 1)
                elif ch == curses.KEY_DOWN:
                    modal["index"] = min(max(0, n - 1), modal.get("index", 0) + 1)
                elif ch in (curses.KEY_ENTER, 10, 13):
                    self.modal = None
                    if session is not None and options:
                        session.answer(min(modal.get("index", 0), n - 1))
                elif ch == curses.KEY_MOUSE:
                    self._mouse_modal_simple()
                return
            if ch in ("\\r", "\\n"):
                self.modal = None
                if session is not None and options:
                    session.answer(min(modal.get("index", 0), n - 1))
            elif ch in ("\\x1b", "q", "Q"):
                self.modal = None
                if session is not None:
                    session.answer(None)
            return
        if mtype == "pkg_confirm":
            session = modal.get("session")
            if isinstance(ch, int):
                if ch in (curses.KEY_ENTER, 10, 13):
                    self.modal = None
                    if session is not None:
                        session.answer(True)
                elif ch == curses.KEY_MOUSE:
                    self._mouse_modal_simple()
                return
            if isinstance(ch, str) and (ch in ("\\r", "\\n") or ch.lower() in ("y", "д")):
                self.modal = None
                if session is not None:
                    session.answer(True)
            elif isinstance(ch, str) and ch in ("\\x1b", "q", "Q", "n", "н"):
                self.modal = None
                if session is not None:
                    session.answer(False)
            return
        if mtype == "confirm":
            if isinstance(ch, str) and ch.lower() in ("y", "д"):'''

prompt_key_old = '''        if mtype == "prompt":
            if ch == "\\x1b":
                self.modal = None
                return
            if isinstance(ch, str) and ch in ("\\r", "\\n"):
                value = modal["value"].strip()
                action = modal["action"]
                self.modal = None
                if action == "rename_chat" and value:'''

prompt_key_new = '''        if mtype == "prompt":
            if ch == "\\x1b":
                session = modal.get("session")
                self.modal = None
                if session is not None:
                    session.answer(None)
                return
            if isinstance(ch, str) and ch in ("\\r", "\\n"):
                raw_value = modal["value"]
                value = raw_value.strip()
                action = modal["action"]
                self.modal = None
                if action == "pkg_pass":
                    session = modal.get("session")
                    if session is not None:
                        session.answer(raw_value or None)
                    return
                if action == "rename_chat" and value:'''

modal_render_branches = '''        if mtype == "files":
            self._render_files(h, w)
            return
        if mtype == "pkg_choice":
            self._render_pkg_choice(h, w)
            return
        if mtype == "pkg_confirm":
            lines = modal.get("lines") or []
            x, y, bw, bh = self._modal_geom(h, w, 76, min(h - 1, max(8, len(lines) + 6)))
            self._box(y, x, bh, bw, modal.get("title", "Подтверждение"))
            inner_w = max(10, bw - 4)
            for i, line in enumerate(lines[: max(0, bh - 5)]):
                text = line if isinstance(line, str) else str(line)
                style = "ok" if text.startswith("✓") else (
                    "err" if text.startswith("✕") else ("warn" if text.startswith("⚠") else "fg")
                )
                self._put(y + 2 + i, x + 2, cell_slice(text, 0, inner_w), self._style_attr(style))
            self._put(
                y + bh - 2,
                x + 2,
                cell_slice("Enter — разрешить · Esc / N — отмена", 0, inner_w),
                self._attr("accent"),
            )
            return'''

render_methods = '''    def _render_pkg_choice(self, h: int, w: int) -> None:
        modal = self.modal
        options = modal.get("options") or []
        n = len(options)
        idx = max(0, min(n - 1, modal.get("index", 0))) if n else 0
        x, y, bw, bh = self._modal_geom(h, w, 84, max(14, min(h - 1, 3 * min(n, 6) + 9)))
        self._box(y, x, bh, bw, "Выбор пакета · 25 агентов")
        inner_w = max(10, bw - 4)
        list_rows = max(2, (bh - 4) * 2 // 3)
        visible = max(1, list_rows // 2)
        scroll = modal.get("scroll", 0)
        if idx < scroll:
            scroll = idx
        elif idx >= scroll + visible:
            scroll = idx - visible + 1
        modal["scroll"] = scroll
        row = 0
        for k in range(visible):
            i = scroll + k
            if i >= n:
                break
            opt = options[i]
            sel = i == idx
            mark = "❯" if sel else " "
            ver = f" {opt.get('version')}" if opt.get("version") else ""
            src = f" [{opt.get('repo')}]" if opt.get("repo") else ""
            rec = "  ★ рекомендовано" if opt.get("recommended") else ""
            line = f"{mark} {i + 1}. {opt.get('name', '')}{ver}{src}{rec}"
            attr = self._attr("hl") if sel else self._attr("fg")
            self._put(y + 2 + row, x + 2, cell_slice(line, 0, inner_w), attr)
            row += 1
            desc = opt.get("summary") or opt.get("description") or ""
            self._put(
                y + 2 + row,
                x + 2,
                cell_slice("   " + short(desc, inner_w - 4), 0, inner_w),
                self._attr("dim"),
            )
            row += 1
        sep_y = y + 2 + list_rows
        self._put(sep_y, x + 2, "─" * inner_w, self._attr("dim"))
        detail_top = sep_y + 1
        detail_rows = max(1, bh - 3 - (detail_top - y))
        if n:
            opt = options[idx]
            explanation = [("Описание: " + (opt.get("description") or "нет описания"), "fg")]
            reasons = opt.get("reasons") or []
            if reasons:
                explanation.append(("Почему: " + "; ".join(reasons[:3]), "fg"))
            warnings = opt.get("warnings") or []
            if warnings:
                explanation.append(("Важно: " + "; ".join(warnings[:2]), "warn"))
            explanation.append(("Источник: " + (opt.get("url") or "—"), "dim"))
            wrapped: list[tuple[str, str]] = []
            for text, style in explanation:
                for piece in wrap_line(text, inner_w):
                    wrapped.append((piece, style))
                    if len(wrapped) >= detail_rows:
                        break
                if len(wrapped) >= detail_rows:
                    break
            if opt.get("recommended") and len(wrapped) < detail_rows:
                wrapped.append(("★ Рекомендовано: лучший баланс доверия и совпадения с запросом.", "ok"))
            for j, (text, style) in enumerate(wrapped[:detail_rows]):
                self._put(detail_top + j, x + 2, text, self._style_attr(style))
        hint = "↑↓ — выбор · Enter — установить · Esc — отмена"
        self._put(y + bh - 2, x + 2, cell_slice(hint, 0, inner_w), self._attr("accent"))

    def _render_pkg_progress(self, h: int, w: int) -> None:
        view = getattr(self, "pkg_view", None)
        if not view:
            return
        spinner = SPINNER[self._frame % len(SPINNER)]
        x, y, bw, bh = self._modal_geom(h, w, 68, 13)
        self._box(y, x, bh, bw, "")
        inner_w = max(8, bw - 4)
        lines = progress_panel(view, inner_w, spinner)
        for i, (text, style) in enumerate(lines[: bh - 4]):
            self._put(y + 2 + i, x + 2, cell_slice(text, 0, inner_w), self._style_attr(style))

    def _render_details(self, h: int, w: int) -> None:'''


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: patch_tui_install.py <tui.py>")
    path = Path(sys.argv[1])
    text = path.read_text(encoding="utf-8")

    text = replace_once(
        text,
        "from .installer import Installer\nfrom .websearch import SearchError, search_web_checked\nfrom .ui import system_status",
        imports_block,
        "imports",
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
        "    def _cmd_pkg(self, arg: str) -> None:",
        install_methods,
        "install words method",
    )
    text = replace_once(
        text,
        '            elif kind == "op_live":\n                self._set_status(event[2], 20)',
        drain_events,
        "pkg events",
    )
    text = replace_once(
        text,
        '        if mtype == "confirm":\n            if isinstance(ch, str) and ch.lower() in ("y", "д"):',
        modal_choice_key,
        "pkg modal keys",
    )
    text = replace_once(text, prompt_key_old, prompt_key_new, "prompt password key")
    text = replace_once(
        text,
        '        left_w = int(w * 0.75)\n'
        '        right_w = w - left_w\n'
        '        self._render_left(h, left_w)\n'
        '        self._render_sidebar(h, w, left_w, right_w)\n'
        '        self._render_modal(h, w)\n',
        '        left_w = int(w * 0.75)\n'
        '        right_w = w - left_w\n'
        '        self._render_left(h, left_w)\n'
        '        self._render_sidebar(h, w, left_w, right_w)\n'
        '        self._render_modal(h, w)\n'
        '        if getattr(self, "pkg_view", None) is not None and self.modal is None:\n'
        '            self._render_pkg_progress(h, w)\n',
        "render pkg progress",
    )
    text = replace_once(
        text,
        '        if w < 64 or h < 14:\n'
        '            self._render_compact(h, w)\n'
        '            self._render_modal(h, w)\n'
        '            stdscr.refresh()\n'
        '            return\n',
        '        if w < 64 or h < 14:\n'
        '            self._render_compact(h, w)\n'
        '            self._render_modal(h, w)\n'
        '            if getattr(self, "pkg_view", None) is not None and self.modal is None:\n'
        '                self._render_pkg_progress(h, w)\n'
        '            stdscr.refresh()\n'
        '            return\n',
        "render compact pkg progress",
    )
    text = replace_once(
        text,
        '        if mtype == "files":\n            self._render_files(h, w)\n            return',
        modal_render_branches,
        "pkg modal render",
    )
    text = replace_once(
        text,
        '            self._put(y + 4, x + 2, "Enter — сохранить · Esc — отмена", self._attr("dim"))',
        '            hint = (\n'
        '                "Enter — подтвердить · Esc — отмена"\n'
        '                if modal.get("action") == "pkg_pass"\n'
        '                else "Enter — сохранить · Esc — отмена"\n'
        '            )\n'
        '            self._put(y + 4, x + 2, cell_slice(hint, 0, bw - 4), self._attr("dim"))',
        "prompt hint",
    )
    text = replace_once(
        text,
        "    def _render_details(self, h: int, w: int) -> None:",
        render_methods,
        "render pkg methods",
    )
    # --- terminal claw mark in the TUI --------------------------------------
    text = replace_once(
        text,
        '            curses.init_pair(idx, palette["fg"], palette["bg"])\n'
        '            self._pairs["plain"] = curses.color_pair(idx)\n'
        '        except curses.error:\n'
        '            self._pairs = {}\n',
        '            curses.init_pair(idx, palette["fg"], palette["bg"])\n'
        '            self._pairs["plain"] = curses.color_pair(idx)\n'
        '        except curses.error:\n'
        '            self._pairs = {}\n'
        '        try:\n'
        '            if curses.COLORS >= 256:\n'
        '                curses.init_pair(40, 209, palette["bg"])\n'
        '                self._pairs["claw"] = curses.color_pair(40)\n'
        '        except curses.error:\n'
        '            pass\n'
        '        if "claw" not in self._pairs:\n'
        '            self._pairs["claw"] = self._pairs.get("accent", 0)\n',
        "claw colour",
    )
    text = replace_once(
        text,
        '        # greeting (wrapped to max 2 lines)\n'
        '        gre_h = 1 if display_width(self.greeting) <= w - 4 else 2\n'
        '        glines = wrap_line(self.greeting, max(10, w - 4))[:2]\n'
        '        for i, line in enumerate(glines):\n'
        '            self._put(2 + i, 1, line, self._attr("dim"))\n'
        '        sep_y = 2 + len(glines)\n',
        '        # greeting (wrapped to max 2 lines) + terminal claw mark below\n'
        '        gre_h = 1 if display_width(self.greeting) <= w - 4 else 2\n'
        '        glines = wrap_line(self.greeting, max(10, w - 4))[:2]\n'
        '        for i, line in enumerate(glines):\n'
        '            self._put(2 + i, 1, line, self._attr("dim"))\n'
        '        claw_y = 2 + len(glines)\n'
        '        for i, row in enumerate(CLAW_BLOCK_ROWS):\n'
        '            self._put(claw_y + i, 2, row, self._attr("claw"))\n'
        '        sep_y = claw_y + len(CLAW_BLOCK_ROWS)\n',
        "claw under greeting",
    )
    text = replace_once(
        text,
        '        self._put(0, 1, f"◈ NanoCode {__version__}", self._attr("accent", curses.A_BOLD))',
        '        self._put(0, 1, f"{CLAW_GLYPH} NanoCode {__version__}", self._attr("accent", curses.A_BOLD))',
        "compact title",
    )
    text = replace_once(
        text,
        '        title = f"◈ NanoCode"',
        '        title = f"{CLAW_GLYPH} NanoCode"',
        "left title",
    )
    text = replace_once(
        text,
        '                out.append(("◈ NanoCode", "accent"))',
        '                out.append((f"{CLAW_GLYPH} NanoCode", "accent"))',
        "assistant label",
    )
    text = replace_once(
        text,
        '        self._put(0, x0 + 2, " NanoCode ", self._attr("plain"))',
        '        self._put(0, x0 + 2, f" {CLAW_GLYPH} NanoCode ", self._attr("plain"))',
        "sidebar title",
    )
    path.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
