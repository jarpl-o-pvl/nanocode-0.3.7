"""Terminal input/output helpers for NanoCode."""

from __future__ import annotations

import os
import re
import select as _select
import sys
import termios
import threading
import time
import tty
from typing import TextIO

from .logo import CLAW_GLYPH


class Console:
    """Small console wrapper that works with real terminals and StringIO."""

    def __init__(
        self,
        inp: TextIO | None = None,
        out: TextIO | None = None,
        err: TextIO | None = None,
        color: bool | None = None,
        animation: bool | None = None,
    ) -> None:
        self.inp = inp if inp is not None else sys.stdin
        self.out = out if out is not None else sys.stdout
        self.err = err if err is not None else sys.stderr
        if color is None:
            color = (
                hasattr(self.out, "isatty")
                and self.out.isatty()
                and not os.environ.get("NO_COLOR")
                and os.environ.get("TERM") != "dumb"
            )
        self.color = bool(color)
        if animation is None:
            animation = (
                not os.environ.get("NANOCODE_NO_ANIMATION")
                and not os.environ.get("NO_ANIMATION")
            )
        self.animation = bool(animation)
        self._lock = threading.RLock()
        self.log_lines: list[str] = []

    def _c(self, text: str, code: str) -> str:
        if not self.color:
            return text
        return f"\033[{code}m{text}\033[0m"

    def line(self, text: str = "", style: str | None = None, *, end: str = "\n") -> None:
        styles = {
            "bold": "1",
            "dim": "2",
            "red": "31",
            "green": "32",
            "yellow": "33",
            "cyan": "36",
            "magenta": "35",
        }
        if style and style in styles:
            text = self._c(text, styles[style])
        with self._lock:
            self.out.write(text + end)
            self.out.flush()

    def raw(self, text: str) -> None:
        with self._lock:
            self.out.write(text)
            self.out.flush()

    def log(self, text: str) -> None:
        """Write one timestamped line to the mini-log of actions."""
        stamp = time.strftime("%H:%M:%S")
        self.log_lines.append(f"{stamp} │ {text}")
        with self._lock:
            self.out.write(self._c(f"  {stamp} │ ", "2") + text + "\n")
            self.out.flush()

    def error(self, text: str) -> None:
        with self._lock:
            self.err.write(self._c(f"Ошибка: {text}", "31") + "\n")
            self.err.flush()

    def warn(self, text: str) -> None:
        self.line(f"! {text}", "yellow")

    def info(self, text: str) -> None:
        self.line(f"  {text}")

    def step(self, text: str) -> None:
        self.line(f"→ {text}", "cyan")

    def ok(self, text: str) -> None:
        self.line(f"✓ {text}", "green")

    def dim(self, text: str) -> None:
        self.line(text, "dim")

    def header(self, title: str) -> None:
        self.line()
        self.line(f"{CLAW_GLYPH} {title}", "bold")
        self.line("─" * min(64, max(24, len(title) + 4)), "dim")

    def ask(self, prompt: str) -> str:
        """Read a line; raise EOFError when input ends.

        A real terminal uses input(), so line editing and history work.
        StringIO and other streams keep the simple readline path.
        """
        if self.inp is sys.stdin:
            return input(prompt)
        self.raw(prompt)
        line = self.inp.readline()
        if line == "":
            raise EOFError()
        return line.rstrip("\r\n")

    def confirm(self, question: str, default: bool = True) -> bool:
        """Ask a yes/no question. EOF returns the safe default."""
        suffix = "[Y/n]" if default else "[y/N]"
        yes = {"y", "yes", "д", "да", "1"}
        no = {"n", "no", "н", "нет", "0"}
        while True:
            try:
                answer = self.ask(f"{question} {suffix}: ").strip().lower()
            except EOFError:
                self.raw("\n")
                return False
            if not answer:
                return default
            if answer in yes:
                return True
            if answer in no:
                return False
            self.warn("Ответьте «y» или «n».")


class Thinking:
    """Animated «thinking •••» line shown while NanoCode waits for work.

    In a color terminal the dots cycle on one line. In tests and pipes a
    single static line is printed instead, so output stays plain text.
    """

    FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

    def __init__(
        self,
        console: Console,
        label: str = "thinking",
        interval: float = 0.25,
    ) -> None:
        self.console = console
        self.label = label
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._active = False

    def __enter__(self) -> "Thinking":
        self.start()
        return self

    def __exit__(self, *exc_info: object) -> bool:
        self.stop()
        return False

    def start(self) -> None:
        if self._active:
            return
        self._active = True
        console = self.console
        if not console.color:
            console.raw(f"  {self.label} {self.FRAMES[0]}\n")
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._spin, daemon=True)
        self._thread.start()

    def _spin(self) -> None:
        console = self.console
        index = 0
        while not self._stop.is_set():
            dots = self.FRAMES[index % len(self.FRAMES)]
            with console._lock:
                console.out.write("\r\033[K" + console._c(f"  {self.label} {dots}", "36"))
                console.out.flush()
            index += 1
            self._stop.wait(self.interval)

    def stop(self) -> None:
        if not self._active:
            return
        self._active = False
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self.console.color:
            with self.console._lock:
                self.console.out.write("\r\033[K")
                self.console.out.flush()


def format_elapsed(seconds: float) -> str:
    """Format seconds as MM:SS.cc."""
    if seconds < 0:
        seconds = 0.0
    minutes = int(seconds // 60)
    rem = seconds - minutes * 60
    return f"{minutes:02d}:{rem:05.2f}"


class LiveLine:
    """Centralized single-line live status updater."""

    def __init__(self, console: "Console", prefix: str = f"{CLAW_GLYPH} NanoCode") -> None:
        self.console = console
        self.prefix = prefix
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._active = False
        self._text = ""
        self._start = time.perf_counter()
        self._interval = 0.1

    def start(self, text: str = "") -> None:
        if self._active:
            return
        self._active = True
        self._text = text or "Working..."
        self._start = time.perf_counter()
        self._stop.clear()
        console = self.console
        if not (console.color and getattr(console, "animation", True)
                and getattr(console.out, "isatty", lambda: False)()):
            console.raw(f"{self.prefix}  {self._text}\n")
            return
        self._thread = threading.Thread(target=self._spin, daemon=True)
        self._thread.start()

    def update(self, text: str) -> None:
        self._text = text

    def stop(self, final: str | None = None) -> None:
        if not self._active:
            return
        self._active = False
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        console = self.console
        if console.color and getattr(console.out, "isatty", lambda: False)():
            with console._lock:
                console.out.write("\r\033[K")
                if final:
                    console.out.write(console._c(f"{self.prefix}  {final}", "32") + "\n")
                console.out.flush()

    def _spin(self) -> None:
        console = self.console
        frames = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
        i = 0
        while not self._stop.is_set():
            elapsed = time.perf_counter() - self._start
            frame = frames[i % len(frames)]
            line = f"\r\033[K{self.prefix}  {frame} {self._text}  {format_elapsed(elapsed)}"
            with console._lock:
                console.out.write(console._c(line, "36"))
                console.out.flush()
            i += 1
            self._stop.wait(self._interval)

    def __enter__(self) -> "LiveLine":
        self.start(self._text)
        return self

    def __exit__(self, *exc) -> bool:
        self.stop()
        return False


class ActivityPanel:
    """Collapsible activity log panel."""

    def __init__(self, console: "Console", title: str = "NanoCode выполняет задачу") -> None:
        self.console = console
        self.title = title
        self.expanded = False
        self.steps: list[tuple[str, str, float | None]] = []  # (status, text, elapsed)
        self.active_ai = 0
        self.active_agents = 0
        self.sources = 0
        self.start = time.perf_counter()

    def add_step(self, text: str, status: str = "○") -> None:
        self.steps.append((status, text, None))

    def update_step(self, index: int, status: str, elapsed: float | None = None) -> None:
        if 0 <= index < len(self.steps):
            _s, text, _e = self.steps[index]
            self.steps[index] = (status, text, elapsed)

    def toggle(self) -> None:
        self.expanded = not self.expanded

    def render(self) -> str:
        console = self.console
        lines: list[str] = []
        collapsed_icon = "⌄" if not self.expanded else "⌃"
        lines.append("╭" + "─" * 40 + "╮")
        lines.append(f"│ {CLAW_GLYPH} {self.title[:33]:<33} [{collapsed_icon}]  │")
        if not self.expanded:
            # show current active step
            active = None
            for st in self.steps:
                if st[0] in ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"):
                    active = st
                    break
            if active is None and self.steps:
                active = self.steps[-1]
            if active is not None:
                lines.append(f"│ {active[0]} {active[1][:36]:<36} │")
            elapsed = time.perf_counter() - self.start
            lines.append(f"│ ⏱ {format_elapsed(elapsed):<35} │")
        else:
            lines.append("│" + " " * 42 + "│")
            for status, text, elapsed in self.steps:
                el = format_elapsed(elapsed) if elapsed is not None else ""
                lines.append(f"│ {status} {text[:28]:<28} {el:>10} │")
            lines.append("│" + " " * 42 + "│")
            lines.append(f"│ Активных ИИ: {self.active_ai:<27} │")
            lines.append(f"│ Активных агентов: {self.active_agents:<23} │")
            lines.append(f"│ Источников: {self.sources:<28} │")
            lines.append("│" + " " * 42 + "│")
            total = time.perf_counter() - self.start
            lines.append(f"│ Общее время: {format_elapsed(total):<27} │")
        lines.append("╰" + "─" * 40 + "╯")
        return "\n".join(lines)

    def print(self) -> None:
        self.console.line(self.render())


def _read_key(fd, timeout: float = 0.05) -> str:
    ready, _, _ = _select.select([fd], [], [], timeout)
    if not ready:
        return ""
    data = os.read(fd, 1024)
    try:
        return data.decode("utf-8", errors="replace")
    except Exception:
        return ""


def select(
    console: "Console",
    title: str,
    options: list[str],
    *,
    selected: int = 0,
    multi: bool = False,
    checkboxes: bool = False,
) -> int | list[int] | None:
    """Interactive selection. Returns index (or list for multi) or None on cancel.

    Falls back to numbered input when terminal is not interactive.
    """
    if not options:
        return None
    is_tty = getattr(console.out, "isatty", lambda: False)()
    if not (is_tty and console.color and getattr(console, "animation", True)
            and sys.stdin.isatty()):
        # numbered fallback
        console.line(f"{CLAW_GLYPH} {title}", "bold")
        for i, opt in enumerate(options, 1):
            mark = "◉" if i - 1 == selected else "○"
            console.line(f"  {i}. {mark} {opt}")
        try:
            raw = console.ask("Выберите номер (Enter — отмена): ").strip()
        except (EOFError, KeyboardInterrupt):
            return None
        if not raw:
            return [selected] if multi else selected
        try:
            idx = int(raw) - 1
        except ValueError:
            return None
        if 0 <= idx < len(options):
            return [idx] if multi else idx
        return None

    # interactive TUI
    fd = sys.stdin.fileno()
    old_attrs = termios.tcgetattr(fd)
    chosen = selected if not multi else [selected]
    cursor = selected
    scroll = 0
    visible = min(len(options), 12)
    result = None
    cancelled = False
    # enable alternate screen + mouse
    console.raw("\033[?1049h\033[?25l\033[?1000h\033[?1003h\033[?1006h")
    try:
        tty.setraw(fd)
        while True:
            # adjust scroll
            if cursor < scroll:
                scroll = cursor
            if cursor >= scroll + visible:
                scroll = cursor - visible + 1
            # draw
            _draw_menu(console, title, options, cursor, chosen, multi, checkboxes, scroll, visible)
            buf = _read_key(fd, 0.1)
            if not buf:
                continue
            # mouse SGR
            m = re.search(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])", buf)
            if m:
                btn = int(m.group(1))
                x = int(m.group(2))
                y = int(m.group(3))
                press = m.group(4) == "M"
                # wheel
                if btn == 64:
                    cursor = max(0, cursor - 3)
                    continue
                if btn == 65:
                    cursor = min(len(options) - 1, cursor + 3)
                    continue
                # click
                if press and btn == 0:
                    # first option row is 5 (title 1-2, blank 3, header 4?) approximate
                    first_row = 5
                    idx = y - first_row + scroll
                    if 0 <= idx < len(options):
                        cursor = idx
                        if multi:
                            if idx in chosen:
                                chosen.remove(idx)
                            else:
                                chosen.append(idx)
                        else:
                            result = cursor
                            break
                continue
            # keyboard
            if buf == "\x1b[A":  # up
                cursor = max(0, cursor - 1)
            elif buf == "\x1b[B":  # down
                cursor = min(len(options) - 1, cursor + 1)
            elif buf == "\x1b[5~":  # page up
                cursor = max(0, cursor - visible)
            elif buf == "\x1b[6~":  # page down
                cursor = min(len(options) - 1, cursor + visible)
            elif buf in ("\r", "\n"):
                if multi:
                    if cursor in chosen:
                        chosen.remove(cursor)
                    else:
                        chosen.append(cursor)
                else:
                    result = cursor
                    break
            elif buf == " ":
                if multi or checkboxes:
                    if cursor in chosen:
                        chosen.remove(cursor)
                    else:
                        chosen.append(cursor)
            elif buf == "\t":
                # toggle between? just move down
                cursor = min(len(options) - 1, cursor + 1)
            elif buf in ("\x1b",):  # esc
                cancelled = True
                break
            elif buf == "\x03":  # ctrl-c
                cancelled = True
                break
            elif buf == "q":
                cancelled = True
                break
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)
        console.raw("\033[?1003l\033[?1000l\033[?1006l\033[?25h\033[?1049l")

    if cancelled:
        return None
    if multi:
        return chosen if chosen else None
    return result


def system_status() -> dict:
    """Collect real system info using only the standard library.

    Values that cannot be determined are reported as ``N/A``.
    """
    import shutil as _shutil

    info: dict = {
        "ram_used": "N/A",
        "ram_total": "N/A",
        "ram_percent": "N/A",
        "cpu": "N/A",
        "gpu": "N/A",
        "disk_used": "N/A",
        "disk_total": "N/A",
        "disk_percent": "N/A",
    }

    # RAM from /proc/meminfo
    try:
        mem: dict[str, int] = {}
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2 and parts[0].endswith(":"):
                    mem[parts[0][:-1]] = int(parts[1])  # kB
        total_kb = mem.get("MemTotal", 0)
        avail_kb = mem.get("MemAvailable", mem.get("MemFree", 0))
        used_kb = max(0, total_kb - avail_kb)
        if total_kb > 0:
            info["ram_total"] = _fmt_bytes(total_kb * 1024)
            info["ram_used"] = _fmt_bytes(used_kb * 1024)
            info["ram_percent"] = f"{used_kb / total_kb * 100:.0f}%"
    except (OSError, ValueError):
        pass

    # CPU load average
    try:
        load1, load5, load15 = os.getloadavg()
        # normalize by cpu count
        try:
            with open("/proc/cpuinfo", encoding="utf-8") as fh:
                cores = sum(1 for line in fh if line.startswith("processor"))
        except OSError:
            cores = 1
        cores = cores or 1
        pct = min(100.0, load1 / cores * 100.0)
        info["cpu"] = f"{pct:.0f}% (load {load1:.2f}, {cores} cores)"
    except (OSError, AttributeError):
        pass

    # Disk
    try:
        usage = _shutil.disk_usage(os.getcwd())
        info["disk_total"] = _fmt_bytes(usage.total)
        info["disk_used"] = _fmt_bytes(usage.used)
        info["disk_percent"] = f"{usage.used / usage.total * 100:.0f}%" if usage.total else "N/A"
    except OSError:
        pass

    # GPU: try nvidia-smi
    try:
        import subprocess as _sp
        out = _sp.run(
            ["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3,
        )
        if out.returncode == 0 and out.stdout.strip():
            info["gpu"] = out.stdout.strip().splitlines()[0]
        else:
            info["gpu"] = "N/A"
    except (FileNotFoundError, Exception):
        info["gpu"] = "N/A"

    return info


def _fmt_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def _draw_menu(console, title, options, cursor, chosen, multi, checkboxes, scroll, visible):
    console.raw("\033[H\033[2J")
    console.raw(console._c(f"╭{'─'*50}╮\n", "36"))
    console.raw(console._c(f"│ {CLAW_GLYPH} {title[:45]:<45} │\n", "1;36"))
    console.raw(console._c(f"╰{'─'*50}╯\n", "36"))
    console.raw("\n")
    end = min(len(options), scroll + visible)
    for i in range(scroll, end):
        opt = options[i]
        if i == cursor:
            marker = "❯"
            style = "1;33"
        else:
            marker = " "
            style = "0"
        if i in (chosen if isinstance(chosen, list) else [chosen]):
            sel = "◉"
        else:
            sel = "○"
        line = f"  {marker} {sel} {opt}"
        console.raw(console._c(line, style) + "\n")
    if len(options) > visible:
        console.raw(console._c(f"\n  [{scroll+1}-{end}/{len(options)}]", "2") + "\n")
    console.raw("\n")
    console.raw(console._c("  ↑↓ Navigate  Enter Select  Space Toggle  Esc Back  Wheel Scroll", "2") + "\n")
