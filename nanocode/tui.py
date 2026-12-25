"""NanoCode full-screen terminal UI (curses, standard library only).

Two vertical panes: a 75% chat area with a large multiline input panel and a
25% live system/model sidebar. Everything shown is real data or N/A.
"""

from __future__ import annotations

import curses
import json
import os
import queue
import random
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

from . import APP_NAME, __version__
from .ai import AIError, AIPool, build_pool, provider_label, route_from_spec, stream_chat
from .builder import (
    apply_blocks,
    build_system_prompt,
    describe_result,
    edit_file_content,
    generate_file_content,
)
from .config import Config, data_dir, load_config, save_config
from .files import Workspace, WorkspaceError
from .github import GitHubClient, GitHubError, collect_workspace_files
from .installer import Installer
from .websearch import SearchError, search_web_checked
from .ui import system_status
from .utils import short

GREETINGS = (
    "Привет! Что создадим сегодня?",
    "Рад видеть. С чего начнём?",
    "Готов помочь. Опишите задачу.",
    "Здравствуйте! Чем займёмся?",
    "На связи. Какую задачу решаем?",
    "Снова вместе. Что будем делать?",
    "Приветствую. Расскажите, что нужно.",
    "Добро пожаловать. Начнём работу?",
    "NanoCode на месте. Ваш ход.",
    "Что исследуем сегодня?",
    "Жду задачу. Можно писать код.",
    "Отличный день для новых идей.",
    "Помогу с кодом, файлами и поиском.",
    "Готов к работе. Слушаю вас.",
    "Расскажите о проекте — начнём.",
    "Есть вопрос? Разберёмся вместе.",
    "Чем могу быть полезен?",
    "Новый день, новые задачи. Поехали.",
    "Ваш терминальный помощник готов.",
    "Опишите цель — найду путь.",
    "С удовольствием помогу. Что дальше?",
    "Здесь и готов помочь.",
    "Начнём с малого? Или сразу к делу?",
    "Интересно, что вы придумали.",
    "Тихо, быстро, по делу.",
    "Покажите задачу — покажу решение.",
    "Сегодня свернём горы?",
    "Слушаю внимательно.",
    "Готов писать, искать и проверять.",
    "Продолжим с того места, где остановились.",
    "Рад вашему возвращению.",
    "Новая сессия — чистый лист.",
    "Что обсудим?",
    "Помогу разобраться с кодом.",
    "Всё под контролем. Что нужно?",
    "На старте. Дайте направление.",
    "Есть идея? Воплотим.",
    "Работаем. Я рядом.",
    "Привет! Начнём продуктивно.",
    "Задача есть? Приступаем.",
    "Удобного дня. Чем займёмся?",
    "Я готов, а вы?",
    "Сфокусируемся на главном.",
    "Диалог открыт. Пишите.",
    "Помощь на расстоянии вытянутой руки.",
    "Что-то новое или знакомое?",
    "Приветствую в рабочем пространстве.",
)

SPINNER = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

THEMES = {
    "nano": {
        "bg": curses.COLOR_BLACK,
        "fg": curses.COLOR_WHITE,
        "accent": curses.COLOR_CYAN,
        "dim": curses.COLOR_BLUE,
        "ok": curses.COLOR_GREEN,
        "warn": curses.COLOR_YELLOW,
        "err": curses.COLOR_RED,
        "special": curses.COLOR_MAGENTA,
    },
    "light": {
        "bg": curses.COLOR_WHITE,
        "fg": curses.COLOR_BLACK,
        "accent": curses.COLOR_BLUE,
        "dim": curses.COLOR_MAGENTA,
        "ok": curses.COLOR_GREEN,
        "warn": curses.COLOR_YELLOW,
        "err": curses.COLOR_RED,
        "special": curses.COLOR_MAGENTA,
    },
    "amber": {
        "bg": curses.COLOR_BLACK,
        "fg": curses.COLOR_YELLOW,
        "accent": curses.COLOR_YELLOW,
        "dim": curses.COLOR_RED,
        "ok": curses.COLOR_GREEN,
        "warn": curses.COLOR_YELLOW,
        "err": curses.COLOR_RED,
        "special": curses.COLOR_MAGENTA,
    },
}

SYSTEM_PROMPT = """
Ты — NanoCode, ИИ-помощник и разработчик в терминале.
Отвечай на языке пользователя, кратко и по делу. Используй Markdown и блоки кода ```.
У тебя есть доступ к папке проекта: можно читать, создавать, изменять и удалять файлы.
Правила работы с файлами описаны ниже. Если пользователь просит создать игру, сайт,
скрипт или программу обычными словами — создай все нужные файлы сам блоками FILE.
Команды инструментов: /read, /ls, /find, /build, /create, /edit, /mv, /rm, /run, /test,
/search, /pkg, /gh. Не утверждай, что выполнил действие, если его не было.
"""

DANGEROUS = (
    "rm -rf /", "rm -rf /*", "mkfs", "dd if=", "dd of=/dev", "shutdown", "reboot",
    "poweroff", "halt", ":(){", "> /dev/sd", "chmod -R 777 /", "mv / ",
)

_PKG_RE = re.compile(r"^[a-z0-9][a-z0-9+_.-]{0,40}$")
_PIP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,79}$")
_NPM_RE = re.compile(r"^(@[a-z0-9][a-z0-9._-]{0,40}/)?[a-z0-9][a-z0-9._-]{0,79}$")

GITHUB_HELP = """**GitHub-команды**

- `/gh token` — сохранить токен GitHub (ввод скрыт)
- `/gh status` — проверить токен и аккаунт
- `/gh repos` — список репозиториев
- `/gh branches <репо>` · `/gh commits <репо> [ветка]` — ветки и коммиты
- `/gh get <репо> <файл>` — прочитать файл из репозитория
- `/gh push <репо> <сообщение>` — закоммитить файлы папки проекта одним коммитом
- `/gh branch <репо> <имя> [от]` — создать ветку
- `/gh pr <репо> <заголовок> <ветка>` — создать pull request
- `/gh create-repo <имя> [private]` — создать репозиторий
"""


def greeting_for_now(now: float | None = None) -> str:
    """Pick one greeting per hour; stable within the hour and the dialog."""
    tm = time.localtime(now)
    key = (tm.tm_year, tm.tm_yday, tm.tm_hour)
    rng = random.Random(hash(key) & 0xFFFFFFFF)
    return rng.choice(GREETINGS)


def display_width(text: str) -> int:
    total = 0
    for ch in text:
        if unicodedata.combining(ch):
            continue
        total += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return total


def cell_slice(text: str, start: int, width: int) -> str:
    """Return the part of text that fits into [start, start+width) cells."""
    if width <= 0:
        return ""
    out: list[str] = []
    pos = 0
    used = 0
    for ch in text:
        w = 0 if unicodedata.combining(ch) else (2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1)
        if pos + w <= start:
            pos += w
            continue
        if used + w > width:
            break
        out.append(ch)
        pos += w
        used += w
    return "".join(out)


def wrap_line(text: str, width: int) -> list[str]:
    """Wrap one logical line to display width, keeping words when possible."""
    if width <= 0:
        return [""]
    if not text:
        return [""]
    result: list[str] = []
    for raw in text.split("\n"):
        if raw == "":
            result.append("")
            continue
        line = ""
        used = 0
        for word in re.split(r"(\s+)", raw):
            if not word:
                continue
            ww = display_width(word)
            if used + ww <= width:
                line += word
                used += ww
                continue
            if word.isspace():
                if line:
                    result.append(line)
                    line = ""
                    used = 0
                continue
            if used > 0:
                result.append(line)
                line = ""
                used = 0
            for ch in word:
                cw = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
                if used + cw > width and line:
                    result.append(line)
                    line = ""
                    used = 0
                line += ch
                used += cw
        result.append(line)
    return result


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def format_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def collect_system(workspace: str | None = None) -> dict:
    """Collect detailed real system info. Missing data is 'N/A'."""
    info: dict = {
        "os": "N/A", "host": "N/A", "kernel": "N/A",
        "ram_used": "N/A", "ram_free": "N/A", "ram_total": "N/A", "ram_percent": "N/A",
        "ram_used_raw": 0.0, "ram_total_raw": 0.0,
        "cpu_name": "N/A", "cpu_percent": "N/A", "cpu_load": "N/A",
        "cpu_cores": "N/A", "cpu_threads": "N/A", "cpu_freq": "N/A",
        "gpu_name": "N/A", "gpu_util": "N/A", "gpu_vram": "N/A", "gpu_temp": "N/A",
        "disk_used": "N/A", "disk_free": "N/A", "disk_total": "N/A", "disk_percent": "N/A",
        "disk_mount": "N/A",
    }
    try:
        with open("/etc/os-release", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("PRETTY_NAME="):
                    info["os"] = line.split("=", 1)[1].strip().strip('"')
                    break
    except OSError:
        pass
    try:
        import platform
        info["host"] = platform.node() or "N/A"
        info["kernel"] = platform.release() or "N/A"
    except Exception:
        pass
    try:
        mem: dict[str, int] = {}
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2 and parts[0].endswith(":"):
                    mem[parts[0][:-1]] = int(parts[1])
        total = mem.get("MemTotal", 0) * 1024
        avail = mem.get("MemAvailable", mem.get("MemFree", 0)) * 1024
        used = max(0, total - avail)
        if total > 0:
            info["ram_total_raw"] = total
            info["ram_used_raw"] = used
            info["ram_total"] = format_bytes(total)
            info["ram_used"] = format_bytes(used)
            info["ram_free"] = format_bytes(avail)
            info["ram_percent"] = f"{used / total * 100:.0f}%"
    except (OSError, ValueError):
        pass
    try:
        name = "N/A"
        cores = 0
        freq = "N/A"
        try:
            with open("/proc/cpuinfo", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("processor"):
                        cores += 1
                    elif line.startswith("model name") and name == "N/A":
                        name = line.split(":", 1)[1].strip()
                    elif line.startswith("cpu MHz") and freq == "N/A":
                        try:
                            mhz = float(line.split(":", 1)[1].strip())
                            freq = f"{mhz:.0f} MHz"
                        except ValueError:
                            pass
        except OSError:
            pass
        info["cpu_name"] = name
        info["cpu_threads"] = str(cores) if cores else "N/A"
        physical = set()
        try:
            with open("/proc/cpuinfo", encoding="utf-8") as fh:
                core_id = None
                phys_id = None
                for line in fh:
                    if line.startswith("core id"):
                        core_id = line.split(":", 1)[1].strip()
                    elif line.startswith("physical id"):
                        phys_id = line.split(":", 1)[1].strip()
                    elif line.startswith("processor") and core_id is not None:
                        physical.add((phys_id, core_id))
                        core_id = None
        except OSError:
            pass
        info["cpu_cores"] = str(len(physical)) if physical else (str(cores) if cores else "N/A")
        info["cpu_freq"] = freq
        try:
            load1, _l5, _l15 = os.getloadavg()
            n = cores or 1
            info["cpu_load"] = f"{load1:.2f}"
            info["cpu_percent"] = f"{min(100.0, load1 / n * 100):.0f}%"
        except (OSError, AttributeError):
            pass
    except Exception:
        pass
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=2,
        )
        if out.returncode == 0 and out.stdout.strip():
            first = [x.strip() for x in out.stdout.strip().splitlines()[0].split(",")]
            if len(first) >= 5:
                info["gpu_name"] = first[0] or "N/A"
                info["gpu_util"] = f"{first[1]}%" if first[1] != "[N/A]" else "N/A"
                info["gpu_vram"] = f"{first[2]} / {first[3]} MB" if first[3] != "[N/A]" else "N/A"
                info["gpu_temp"] = f"{first[4]}°C" if first[4] != "[N/A]" else "N/A"
    except Exception:
        pass
    try:
        target = workspace if workspace and os.path.isdir(workspace) else os.getcwd()
        usage = shutil.disk_usage(target)
        info["disk_used"] = format_bytes(usage.used)
        info["disk_free"] = format_bytes(usage.free)
        info["disk_total"] = format_bytes(usage.total)
        info["disk_percent"] = f"{usage.used / usage.total * 100:.0f}%" if usage.total else "N/A"
        info["disk_mount"] = target
    except OSError:
        pass
    return info


def load_chats() -> tuple[list[dict], str | None]:
    path = data_dir() / "chats.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        chats = data.get("chats") if isinstance(data, dict) else None
        current = data.get("current") if isinstance(data, dict) else None
        if isinstance(chats, list):
            valid = [c for c in chats if isinstance(c, dict) and isinstance(c.get("messages"), list)]
            return valid, current if isinstance(current, str) else None
    except (OSError, ValueError, TypeError):
        pass
    return [], None


def save_chats(chats: list[dict], current: str | None) -> None:
    path = data_dir() / "chats.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"chats": chats, "current": current}, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def list_mounts() -> list[tuple[str, str]]:
    """Return (mount point, label) pairs for root, home, disks and USB drives."""
    seen: dict[str, str] = {}
    try:
        with open("/proc/mounts", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 3:
                    continue
                dev, mount, fstype = parts[0], parts[1], parts[2]
                if fstype in ("proc", "sysfs", "tmpfs", "devpts", "cgroup", "cgroup2", "overlay",
                              "debugfs", "securityfs", "pstore", "efivarfs", "autofs", "mqueue",
                              "hugetlbfs", "bpf", "tracefs", "configfs", "fusectl", "nsfs", "ramfs"):
                    continue
                if not dev.startswith("/dev/"):
                    continue
                if mount.startswith(("/snap/", "/sys/", "/proc/", "/run/lock", "/run/user")):
                    continue
                seen[mount] = dev
    except OSError:
        pass
    if "/" not in seen:
        seen["/"] = "/"
    if not any(m == os.path.expanduser("~") for m in seen) and os.path.isdir(os.path.expanduser("~")):
        seen[os.path.expanduser("~")] = "home"
    # sort: /, home, /mnt and /media and /run/media next
    def rank(m: str) -> tuple[int, str]:
        if m == "/":
            return (0, m)
        if m == os.path.expanduser("~"):
            return (1, m)
        if m.startswith(("/mnt", "/media", "/run/media", "/storage")):
            return (2, m)
        return (3, m)
    return [(m, seen[m]) for m in sorted(seen, key=rank)]


def copy_text(text: str) -> bool:
    """Copy text to the system clipboard. Falls back to OSC 52."""
    for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"],
                ["pbcopy"], ["termux-clipboard-set"]):
        if shutil.which(cmd[0]):
            try:
                proc = subprocess.run(cmd, input=text.encode("utf-8"), timeout=3, capture_output=True)
                if proc.returncode == 0:
                    return True
            except Exception:
                continue
    try:
        import base64
        payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
        sys.stdout.write(f"\033]52;c;{payload}\a")
        sys.stdout.flush()
        return True
    except Exception:
        return False


def extract_code_blocks(markdown: str) -> list[str]:
    blocks = re.findall(r"```[^\n]*\n(.*?)```", markdown, re.S)
    return [b.rstrip("\n") for b in blocks]


class Editor:
    """Multiline text buffer with cursor."""

    def __init__(self) -> None:
        self.lines: list[str] = [""]
        self.row = 0
        self.col = 0
        self.scroll = 0

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    def clear(self) -> None:
        self.lines = [""]
        self.row = 0
        self.col = 0
        self.scroll = 0

    def set_text(self, text: str) -> None:
        self.lines = text.split("\n") or [""]
        self.row = len(self.lines) - 1
        self.col = len(self.lines[-1])

    def insert(self, text: str) -> None:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if not text:
            return
        for i, part in enumerate(text.split("\n")):
            if i > 0:
                self._newline()
            if part:
                line = self.lines[self.row]
                self.lines[self.row] = line[: self.col] + part + line[self.col :]
                self.col += len(part)

    def _newline(self) -> None:
        line = self.lines[self.row]
        head, tail = line[: self.col], line[self.col :]
        self.lines[self.row] = head
        self.lines.insert(self.row + 1, tail)
        self.row += 1
        self.col = 0

    def backspace(self) -> None:
        if self.col > 0:
            line = self.lines[self.row]
            self.lines[self.row] = line[: self.col - 1] + line[self.col :]
            self.col -= 1
        elif self.row > 0:
            prev = self.lines[self.row - 1]
            self.col = len(prev)
            self.lines[self.row - 1] = prev + self.lines[self.row]
            del self.lines[self.row]
            self.row -= 1

    def delete(self) -> None:
        line = self.lines[self.row]
        if self.col < len(line):
            self.lines[self.row] = line[: self.col] + line[self.col + 1 :]
        elif self.row < len(self.lines) - 1:
            self.lines[self.row] = line + self.lines[self.row + 1]
            del self.lines[self.row + 1]

    def left(self) -> None:
        if self.col > 0:
            self.col -= 1
        elif self.row > 0:
            self.row -= 1
            self.col = len(self.lines[self.row])

    def right(self) -> None:
        if self.col < len(self.lines[self.row]):
            self.col += 1
        elif self.row < len(self.lines) - 1:
            self.row += 1
            self.col = 0

    def up(self) -> None:
        if self.row > 0:
            self.row -= 1
            self.col = min(self.col, len(self.lines[self.row]))

    def down(self) -> None:
        if self.row < len(self.lines) - 1:
            self.row += 1
            self.col = min(self.col, len(self.lines[self.row]))

    def home(self) -> None:
        self.col = 0

    def end(self) -> None:
        self.col = len(self.lines[self.row])


class NanoTUI:
    def __init__(self, cfg: Config, workspace: str | None = None, *, classic_pool: AIPool | None = None) -> None:
        self.cfg = cfg
        self.workspace = Workspace(workspace or os.getcwd())
        self.explicit_ws = workspace is not None
        self.pool: AIPool | None = classic_pool
        self.workspace_ready = self.explicit_ws
        self.greeting = greeting_for_now()
        self.chats, current = load_chats()
        self.current_id: str | None = None
        for chat in self.chats:
            if chat.get("id") == current:
                self.current_id = chat["id"]
        if self.chats and self.current_id is None:
            self.current_id = self.chats[-1]["id"]
        if self.current_id is None:
            self._new_chat()
        self.editor = Editor()
        self.focus = "input"
        self.mode = "Чат"
        self.chat_scroll = 0
        self.chat_auto = True
        self.log_collapsed = True
        self.ops: list[dict] = []
        self.current_op: int | None = None
        self.busy = False
        self.busy_start = 0.0
        self.searching = False
        self.cancel: threading.Event | None = None
        self.active_resp = None
        self.q: queue.Queue = queue.Queue()
        self.sysinfo = collect_system(str(self.workspace.root))
        self.sys_time = 0.0
        self.pool_state = "Проверка…" if self.pool is None else "● Online"
        self.context_window: int | None = None
        self.model_provider = "N/A"
        self.model_name = "N/A"
        self.modal: dict | None = None
        self.clickables: list[tuple[int, int, int, int, str]] = []
        self.dirty_chat = True
        self._display: list[tuple[str, str]] = []
        self._frame = 0
        self._status_msg = ""
        self._status_until = 0.0
        self._last_code = ""
        self._paste = False
        self._paste_buf = ""
        self.stdscr = None
        self._pairs: dict[str, int] = {}

    # ----------------------------------------------------------- chat store
    def _new_chat(self, title: str = "Новый чат") -> None:
        cid = f"{int(time.time() * 1000)}-{random.randint(100, 999)}"
        self.chats.append({"id": cid, "title": title, "messages": [], "updated": time.time()})
        self.current_id = cid
        self.chat_scroll = 0
        self.chat_auto = True
        self.dirty_chat = True

    @property
    def chat(self) -> dict:
        for c in self.chats:
            if c["id"] == self.current_id:
                return c
        self._new_chat()
        return self.chats[-1]

    def _save(self) -> None:
        self.chat["updated"] = time.time()
        if self.chat["title"] == "Новый чат":
            for m in self.chat["messages"]:
                if m.get("role") == "user" and m.get("content"):
                    self.chat["title"] = m["content"].strip().splitlines()[0][:40]
                    break
        save_chats(self.chats, self.current_id)

    def _add_message(self, role: str, content: str, *, save: bool = True) -> dict:
        msg = {"role": role, "content": content, "time": time.time()}
        self.chat["messages"].append(msg)
        self.dirty_chat = True
        self.chat_auto = True
        if save:
            self._save()
        return msg

    # -------------------------------------------------------------- log/ops
    def _op(self, text: str) -> int:
        self.ops.append({"text": text, "status": "●", "start": time.perf_counter(), "elapsed": None})
        idx = len(self.ops) - 1
        self.current_op = idx
        return idx

    def _op_done(self, idx: int | None, status: str = "✓", text: str | None = None) -> None:
        if idx is None or not (0 <= idx < len(self.ops)):
            return
        op = self.ops[idx]
        op["status"] = status
        op["elapsed"] = time.perf_counter() - op["start"]
        if text is not None:
            op["text"] = text
        if self.current_op == idx:
            self.current_op = None

    def _op_fail(self, idx: int | None) -> None:
        """Close an operation that is still marked as running."""
        if idx is None or not (0 <= idx < len(self.ops)):
            return
        op = self.ops[idx]
        if op["status"] in ("●",) + SPINNER:
            self._op_done(idx, "✕", f"{op['text']} — ошибка")

    def _busy_ops(self) -> int:
        return sum(1 for o in self.ops if o["status"] in ("●",) + SPINNER)

    # ------------------------------------------------------------- system
    def _start_background(self) -> None:
        threading.Thread(target=self._pool_worker, daemon=True).start()
        threading.Thread(target=self._stats_worker, daemon=True).start()

    def _stats_worker(self) -> None:
        while True:
            try:
                self.q.put(("stats", collect_system(str(self.workspace.root))))
            except Exception:
                pass
            time.sleep(3.0)

    def _pool_worker(self) -> None:
        try:
            pool = self.pool or build_pool(self.cfg)
            self.q.put(("pool", pool))
        except AIError:
            self.q.put(("pool", None))

    def _pool_model(self) -> None:
        if self.cfg.selected_model:
            route = route_from_spec(self.cfg, self.cfg.selected_model)
            self.model_provider = provider_label(route.provider)
            self.model_name = route.model
            return
        if self.pool is not None:
            w = self.pool.workers[0]
            self.model_provider = provider_label(w.route.provider)
            self.model_name = w.route.model
        elif self.pool_state in ("Проверка…",):
            self.model_name = "N/A"
            self.model_provider = "N/A"

    def _fetch_context_window(self) -> None:
        """Ask OpenRouter for the real context length of the active model."""
        model = self.model_name
        if not model or model == "N/A" or "openrouter" not in self.cfg.openrouter_base and self.model_provider != "OpenRouter":
            return
        try:
            req = urllib.request.Request(
                f"{self.cfg.openrouter_base}/models",
                headers={"User-Agent": f"{APP_NAME}/{__version__}", "Accept": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read(3_000_000).decode("utf-8", "replace"))
            for item in data.get("data", []):
                if isinstance(item, dict) and item.get("id") == model:
                    ctx = item.get("context_length")
                    if isinstance(ctx, (int, float)) and ctx > 0:
                        self.context_window = int(ctx)
                        break
        except Exception:
            pass

    def _tokens_used(self) -> int:
        total = 0
        for m in self.chat["messages"]:
            total += estimate_tokens(m.get("content", ""))
        total += estimate_tokens(self.editor.text)
        return total

    def _set_status(self, msg: str, seconds: float = 5.0) -> None:
        self._status_msg = msg
        self._status_until = time.time() + seconds

    # ------------------------------------------------------------- actions
    def send(self) -> None:
        text = self.editor.text.strip()
        if not text or self.busy:
            return
        self.editor.clear()
        if text.startswith("/"):
            self._command(text)
            return
        self._add_message("user", text)
        self._answer(text)

    def _answer(self, question: str, *, web: bool = False) -> None:
        if self.busy:
            return
        self.busy = True
        self.busy_start = time.perf_counter()
        self.cancel = threading.Event()
        # A new request starts a fresh execution log, so old failed steps
        # cannot stay in the "running" state forever.
        self.ops = []
        self.current_op = None
        op_analysis = self._op("Анализ запроса")
        assistant = self._add_message("assistant", "", save=False)
        threading.Thread(target=self._answer_worker, args=(question, web, op_analysis, assistant), daemon=True).start()

    def _answer_worker(self, question: str, web: bool, op_analysis: int, assistant: dict) -> None:
        q = self.q
        cancel = self.cancel
        assert cancel is not None
        op_gen: int | None = None
        try:
            self._op_done(op_analysis, "✓", "Анализ запроса")
            messages = [
                {
                    "role": "system",
                    "content": build_system_prompt(self.workspace, SYSTEM_PROMPT),
                }
            ]
            for m in self.chat["messages"][:-1]:
                if m.get("error"):
                    continue
                if m.get("role") in ("user", "assistant") and m.get("content"):
                    messages.append({"role": m["role"], "content": m["content"]})
            # web search step
            needs = web or self.mode == "Поиск"
            if needs:
                op = self._op("Поиск в интернете")
                q.put(("op_live", op, f"Поиск: {question[:60]}"))
                try:
                    results = search_web_checked(
                        question, max_results=5, provider=self.cfg.search_provider,
                        timeout=self.cfg.search_timeout,
                    )
                    self._op_done(op, "✓", f"Найдено источников: {len(results)}")
                    if results:
                        ctx = "\n".join(f"- {r['title']}: {r['snippet']} ({r['url']})" for r in results)
                        messages.append({"role": "system", "content": "Результаты веб-поиска:\n" + ctx})
                        lines = [f"Найдено источников: {len(results)}"]
                        lines += [f"{i}. {r['title']}\n   {r['url']}" for i, r in enumerate(results, 1)]
                        q.put(("search_note", "\n".join(lines)))
                    else:
                        messages.append({"role": "system", "content": "Веб-поиск не дал результатов."})
                except SearchError as exc:
                    self._op_done(op, "✕", f"Поиск: {exc}")
                    q.put(("search_error", str(exc)))
                    messages.append({"role": "system", "content": f"Веб-поиск недоступен: {exc}. Скажи пользователю об ошибке."})
            if cancel.is_set():
                q.put(("done", assistant, "", True))
                return
            op_gen = self._op("Генерация ответа")
            gen_idx = op_gen
            q.put(("op_live", gen_idx, "Генерация ответа"))
            # resolve pool for auto mode
            if not self.cfg.selected_model:
                deadline = time.time() + 6.0
                while self.pool is None and time.time() < deadline and not cancel.is_set():
                    time.sleep(0.1)
                if self.pool is None:
                    raise AIError("Нет доступных моделей ИИ. Проверьте сеть или задайте модель в настройках.")
            route = self._resolve_route()
            if route is None:
                raise AIError("Модель не выбрана и пул моделей недоступен.")
            accum = {"text": ""}

            def on_delta(chunk: str) -> None:
                accum["text"] += chunk
                q.put(("delta", assistant, chunk))

            def on_resp(resp):
                self.active_resp = resp

            full_text = ""
            stopped = False
            files: list[str] = []
            deleted: list[str] = []
            errors: list[str] = []
            for round_no in range(3):
                accum["text"] = ""
                text, stopped = stream_chat(
                    self.cfg, route, messages, on_delta, cancel,
                    on_response=on_resp, max_tokens=2400, temperature=0.4,
                    on_wait=lambda sec: q.put(("wait", f"Лимит бесплатного ИИ: жду {int(sec)} с…")),
                    on_notice=lambda text: q.put(("notice", text)),
                )
                full_text += text
                applied = apply_blocks(self.workspace, text)
                files.extend(applied["files"])
                deleted.extend(applied["deleted"])
                errors.extend(applied["errors"])
                if stopped or cancel.is_set():
                    break
                if not applied["reads"] or round_no >= 2:
                    break
                messages.append({"role": "assistant", "content": text})
                contents = "\n\n".join(
                    f"=== {item['path']} ===\n{item['content']}" for item in applied["reads"]
                )
                messages.append({
                    "role": "user",
                    "content": (
                        "Содержимое запрошенных файлов:\n" + contents +
                        "\nТеперь верни изменённые файлы блоками === FILE: путь ===."
                    ),
                })
                q.put(("delta", assistant, "\n\n"))
                full_text += "\n\n"
            summary = describe_result({
                "files": list(dict.fromkeys(files)),
                "deleted": list(dict.fromkeys(deleted)),
                "errors": errors,
            })
            if summary:
                q.put(("files_note", summary))
                try:
                    q.put(("stats", collect_system(str(self.workspace.root))))
                except Exception:
                    pass
            if not stopped:
                self._op_done(op_gen, "✓", "Генерация ответа")
            else:
                self._op_done(op_gen, "✕", "Генерация остановлена")
            q.put(("done", assistant, full_text, stopped))
        except AIError as exc:
            self._op_fail(op_gen)
            q.put(("error", assistant, str(exc)))
        except Exception as exc:  # never leave the chat busy after a crash
            self._op_fail(op_gen)
            q.put(("error", assistant, f"Непредвиденная ошибка: {short(exc, 160)}"))

    def _resolve_route(self):
        spec = self.cfg.selected_model
        if spec:
            return route_from_spec(self.cfg, spec)
        if self.pool is not None:
            return self.pool.workers[0].route
        return None

    def stop_generation(self) -> None:
        if not self.busy:
            return
        if self.cancel is not None:
            self.cancel.set()
        resp = self.active_resp
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass
        self._set_status("Генерация остановлена")

    # ----------------------------------------------------------- commands
    def _command(self, text: str) -> None:
        parts = text.strip().split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        if cmd in ("/exit", "/quit"):
            raise SystemExit(0)
        if cmd == "/help":
            self._add_message("assistant", HELP_TEXT)
            return
        if cmd == "/new":
            self._new_chat()
            self._save()
            self._set_status("Новый чат создан")
            return
        if cmd == "/chats":
            self._open_chats()
            return
        if cmd == "/rename":
            if arg:
                self.chat["title"] = arg[:60]
                self._save()
                self._set_status("Чат переименован")
            else:
                self._open_prompt("Переименовать чат", self.chat["title"], "rename_chat")
            return
        if cmd == "/del":
            if len(self.chats) <= 1:
                self._new_chat()
            self.chats = [c for c in self.chats if c["id"] != self.current_id]
            self.current_id = None
            if self.chats:
                self.current_id = self.chats[-1]["id"]
            else:
                self._new_chat()
            self._save()
            self.chat_scroll = 0
            self.dirty_chat = True
            self._set_status("Чат удалён")
            return
        if cmd == "/clear":
            self.chat["messages"] = []
            self.dirty_chat = True
            self._save()
            self._set_status("История чата очищена")
            return
        if cmd == "/settings":
            self._open_settings()
            return
        if cmd == "/model":
            self._open_models()
            return
        if cmd in ("/status", "/status sidebar"):
            self._open_details("model")
            return
        if cmd == "/search":
            if not arg:
                self._set_status("Использование: /search <запрос>")
                return
            self._start_search(arg)
            return
        if cmd == "/ls":
            self._cmd_ls(arg)
            return
        if cmd == "/read":
            self._cmd_read(arg)
            return
        if cmd == "/find":
            self._cmd_find(arg)
            return
        if cmd == "/create":
            self._cmd_create(arg)
            return
        if cmd == "/edit":
            self._cmd_edit(arg)
            return
        if cmd == "/mv":
            self._cmd_mv(arg)
            return
        if cmd == "/rm":
            self._cmd_rm(arg)
            return
        if cmd == "/run":
            self._cmd_run(arg)
            return
        if cmd == "/test":
            self._cmd_test(arg)
            return
        if cmd == "/copy":
            if self._last_code:
                ok = copy_text(self._last_code)
                self._set_status("Код скопирован" if ok else "Не удалось скопировать")
            else:
                self._set_status("В чате нет блока кода")
            return
        if cmd == "/files":
            self._open_files()
            return
        if cmd == "/build":
            if not arg:
                self._set_status("Использование: /build <что создать обычными словами>")
                return
            self._add_message("user", arg)
            self._answer(arg)
            return
        if cmd == "/tree":
            self._cmd_tree(arg)
            return
        if cmd == "/mkdir":
            self._cmd_mkdir(arg)
            return
        if cmd == "/pkg":
            self._cmd_pkg(arg)
            return
        if cmd in ("/gh", "/github"):
            self._cmd_github(arg)
            return
        self._set_status(f"Неизвестная команда {cmd}. Введите /help")

    def _cmd_ls(self, arg: str) -> None:
        try:
            dirs, files = self.workspace.list_dir(arg or ".")
        except WorkspaceError as exc:
            self._add_message("assistant", f"Ошибка: {exc}")
            return
        lines = [f"Папка: {self.workspace.root if not arg else arg}"]
        lines += [f"  {d}/" for d in dirs]
        lines += [f"  {f}" for f in files]
        self._add_message("assistant", "```\n" + "\n".join(lines) + "\n```")

    def _cmd_read(self, arg: str) -> None:
        if not arg:
            self._set_status("Использование: /read <файл>")
            return
        try:
            content = self.workspace.read_text(arg)
        except WorkspaceError as exc:
            self._add_message("assistant", f"Ошибка: {exc}")
            return
        ext = Path(arg).suffix.lstrip(".") or "text"
        snippet = content[:12000]
        self._add_message("assistant", f"Файл `{arg}`:\n```{ext}\n{snippet}\n```")
        self._last_code = snippet

    def _cmd_find(self, arg: str) -> None:
        if not arg:
            self._set_status("Использование: /find <текст>")
            return
        hits = self.workspace.find_text(arg)
        if not hits:
            self._add_message("assistant", f"Совпадений не найдено: `{arg}`")
            return
        self._add_message("assistant", f"Найдено совпадений: {len(hits)}\n```\n" + "\n".join(hits) + "\n```")

    def _cmd_mv(self, arg: str) -> None:
        parts = arg.split()
        if len(parts) != 2:
            self._set_status("Использование: /mv <файл> <новое_имя>")
            return
        try:
            path = self.workspace.rename(parts[0], parts[1])
        except WorkspaceError as exc:
            self._add_message("assistant", f"Ошибка: {exc}")
            return
        self._add_message("assistant", f"Файл переименован: `{parts[0]}` → `{parts[1]}`")

    def _cmd_rm(self, arg: str) -> None:
        if not arg:
            self._set_status("Использование: /rm <файл>")
            return
        if not self.workspace.resolve(arg).exists():
            self._add_message("assistant", f"Ошибка: файл не найден: {arg}")
            return
        self.modal = {"type": "confirm", "title": "Удалить файл?", "text": f"Файл: {arg}\nДействие нельзя отменить.",
                      "action": "rm", "arg": arg}
        self._set_status("Нужно подтверждение")

    def _exec_rm(self, arg: str) -> None:
        try:
            self.workspace.delete(arg)
            self._add_message("assistant", f"Файл удалён: `{arg}`")
        except WorkspaceError as exc:
            self._add_message("assistant", f"Ошибка: {exc}")

    def _cmd_run(self, arg: str) -> None:
        if not arg:
            self._set_status("Использование: /run <команда>")
            return
        lowered = arg.lower()
        if any(bad in lowered for bad in DANGEROUS):
            self.modal = {"type": "confirm", "title": "Опасная команда", "text": f"Команда: {arg}\nОна может повредить систему. Выполнить?",
                          "action": "run", "arg": arg}
            return
        if "sudo" in lowered.split():
            self.modal = {"type": "confirm", "title": "Команда с sudo", "text": f"Команда: {arg}\nЗапустить с правами администратора?",
                          "action": "run", "arg": arg}
            return
        self._run_command(arg)

    def _run_command(self, cmd: str) -> None:
        if self.busy:
            self._set_status("Дождитесь завершения текущей операции")
            return
        self.busy = True
        self.busy_start = time.perf_counter()
        self.cancel = threading.Event()
        op = self._op(f"$ {cmd[:60]}")
        threading.Thread(target=self._run_worker, args=(cmd, op), daemon=True).start()

    def _run_worker(self, cmd: str, op: int) -> None:
        q = self.q
        cancel = self.cancel
        assert cancel is not None
        proc = None
        try:
            proc = subprocess.Popen(
                ["bash", "-lc", cmd] if shutil.which("bash") else ["sh", "-c", cmd],
                cwd=str(self.workspace.root), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, text=True, start_new_session=True,
            )
            q.put(("op_live", op, f"$ {cmd[:60]}"))
            out_chunks: list[str] = []
            deadline = time.time() + 120
            while True:
                if cancel.is_set():
                    self._kill(proc)
                    break
                try:
                    line = proc.stdout.readline() if proc.stdout else ""
                except Exception:
                    line = ""
                if line:
                    out_chunks.append(line)
                if proc.poll() is not None:
                    if proc.stdout:
                        rest = proc.stdout.read()
                        if rest:
                            out_chunks.append(rest)
                    break
                if time.time() > deadline:
                    self._kill(proc)
                    out_chunks.append("\n[таймаут 120 с]")
                    break
                if not line:
                    time.sleep(0.05)
            code = proc.poll()
            output = "".join(out_chunks).strip()
            if len(output) > 12000:
                output = output[:12000] + "\n… (обрезано)"
            if cancel.is_set() and code not in (0,):
                self._op_done(op, "✕", f"$ {cmd[:60]} — остановлено")
            elif code == 0:
                self._op_done(op, "✓", f"$ {cmd[:60]}")
            else:
                self._op_done(op, "✕", f"$ {cmd[:60]} — код {code}")
            block = f"```\n$ {cmd}\n{output or '(нет вывода)'}\n```"
            q.put(("tool_message", block, code))
        except Exception as exc:
            self._op_done(op, "✕", f"$ {cmd[:60]} — ошибка")
            q.put(("tool_message", f"Ошибка выполнения: {exc}", 1))

    @staticmethod
    def _kill(proc) -> None:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except Exception:
            try:
                proc.terminate()
            except Exception:
                pass
        try:
            proc.wait(timeout=2)
        except Exception:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                pass

    def _cmd_test(self, arg: str) -> None:
        if shutil.which("pytest") and (self.workspace.root / "pytest.ini").exists() or (self.workspace.root / "tests").is_dir():
            cmd = "python3 -m pytest -q" if shutil.which("pytest") else "python3 -m unittest discover -s tests -t . -v"
            if arg:
                cmd += " " + arg
        else:
            cmd = "python3 -m unittest discover -s tests -t . -v"
        self._run_command(cmd)

    def _cmd_create(self, arg: str) -> None:
        parts = arg.split(maxsplit=1)
        if len(parts) < 2:
            self._set_status("Использование: /create <файл> <описание>")
            return
        relative, desc = parts
        self._ai_file_action("create", relative, desc)

    def _cmd_edit(self, arg: str) -> None:
        parts = arg.split(maxsplit=1)
        if len(parts) < 2:
            self._set_status("Использование: /edit <файл> <инструкция>")
            return
        relative, instruction = parts
        self._ai_file_action("edit", relative, instruction)

    def _ai_file_action(self, mode: str, relative: str, instruction: str) -> None:
        if self.busy:
            self._set_status("Дождитесь завершения текущей операции")
            return
        self.busy = True
        self.busy_start = time.perf_counter()
        self.cancel = threading.Event()
        show = "генерация ИИ" if mode == "create" else "изменение ИИ"
        op = self._op(f"Файл {relative}: {show}")
        threading.Thread(
            target=self._file_worker, args=(mode, relative, instruction, op), daemon=True
        ).start()

    def _file_worker(self, mode: str, relative: str, instruction: str, op: int) -> None:
        q = self.q
        try:
            if self.pool is None:
                raise AIError("Модель недоступна. Проверьте сеть или настройки.")
            if mode == "edit":
                text, route = edit_file_content(self.pool, self.workspace, relative, instruction)
            else:
                text, route = generate_file_content(self.pool, self.workspace, relative, instruction)
            if not text.strip():
                raise AIError("ИИ вернул пустой файл.")
            path = self.workspace.write_text(relative, text)
            self._op_done(op, "✓", f"Файл {relative}: сохранён")
            q.put(("tool_message", f"Файл сохранён: `{path}` ({route.provider}:{route.model})\n```\n{text[:4000]}\n```", 0))
        except (AIError, WorkspaceError, OSError) as exc:
            self._op_done(op, "✕", f"Файл {relative}: ошибка")
            q.put(("tool_message", f"Ошибка: {exc}", 1))

    def _cmd_tree(self, arg: str) -> None:
        depth = 4
        if arg.strip().isdigit():
            depth = max(1, min(8, int(arg.strip())))
        names = self.workspace.list_tree(max_depth=depth)
        lines = [f"Папка: {self.workspace.root}", f"Файлов: {len(names)}"]
        lines += [f"  {name}" for name in names[:300]]
        self._add_message("assistant", "```\n" + "\n".join(lines) + "\n```")

    def _cmd_mkdir(self, arg: str) -> None:
        if not arg.strip():
            self._set_status("Использование: /mkdir <папка>")
            return
        try:
            path = self.workspace.mkdir(arg.strip())
        except WorkspaceError as exc:
            self._add_message("assistant", f"Ошибка: {exc}")
            return
        self._add_message("assistant", f"Папка создана: `{path}`")

    def _cmd_pkg(self, arg: str) -> None:
        if not arg.strip():
            self._set_status("Использование: /pkg <имя> · /pkg pip <пакет> · /pkg npm <пакет>")
            return
        parts = arg.split(maxsplit=1)
        kind = "system"
        name = arg.strip()
        if parts[0].lower() in ("pip", "pypi") and len(parts) == 2:
            kind, name = "pip", parts[1].strip()
        elif parts[0].lower() == "npm" and len(parts) == 2:
            kind, name = "npm", parts[1].strip()
        if kind == "system":
            if not _PKG_RE.fullmatch(name):
                self._add_message("assistant", "Ошибка: недопустимое имя пакета.")
                return
            self.modal = {
                "type": "confirm",
                "title": "Установить пакет?",
                "text": f"Пакет: {name}\nМенеджер определится сам: pacman, pkg (Termux), apt, dnf и другие.",
                "action": "pkg",
                "arg": name,
            }
            self._set_status("Нужно подтверждение")
            return
        self._pkg_run(kind, name)

    def _pkg_run(self, kind: str, name: str) -> None:
        if self.busy:
            self._set_status("Дождитесь завершения текущей операции")
            return
        if kind == "pip" and not _PIP_RE.fullmatch(name):
            self._add_message("assistant", "Ошибка: недопустимое имя пакета pip.")
            return
        if kind == "npm" and not _NPM_RE.fullmatch(name):
            self._add_message("assistant", "Ошибка: недопустимое имя пакета npm.")
            return
        self.busy = True
        self.busy_start = time.perf_counter()
        self.cancel = threading.Event()
        op = self._op(f"Установка пакета {name}")
        threading.Thread(target=self._pkg_worker, args=(kind, name, op), daemon=True).start()

    def _pkg_worker(self, kind: str, name: str, op: int) -> None:
        q = self.q
        try:
            if kind == "system":
                result = Installer().install_generic(name)
                if result.ok:
                    self._op_done(op, "✓", f"Пакет {name}: установлен")
                    q.put(("tool_message", f"Пакет установлен: `{name}`\n{result.message}", 0))
                else:
                    self._op_done(op, "✕", f"Пакет {name}: ошибка")
                    q.put(("tool_message", f"Не удалось установить `{name}`: {result.message}", 1))
                return
            if kind == "pip":
                argv = [sys.executable, "-m", "pip", "install", name]
                if "com.termux" not in sys.prefix:
                    argv.insert(4, "--user")
            else:
                if not shutil.which("npm"):
                    raise RuntimeError("npm не найден. Установите Node.js (Termux: pkg install nodejs).")
                argv = ["npm", "install", "-g", name]
            proc = subprocess.run(
                argv, capture_output=True, text=True, timeout=300, cwd=str(self.workspace.root)
            )
            output = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            block = f"```\n$ {' '.join(argv)}\n{(output or '(нет вывода)')[-1200:]}\n```"
            if proc.returncode == 0:
                self._op_done(op, "✓", f"Пакет {name}: установлен")
                q.put(("tool_message", block, 0))
            else:
                self._op_done(op, "✕", f"Пакет {name}: код {proc.returncode}")
                q.put(("tool_message", f"Ошибка установки `{name}` (код {proc.returncode}).\n{block}", 1))
        except Exception as exc:
            self._op_done(op, "✕", f"Пакет {name}: ошибка")
            q.put(("tool_message", f"Ошибка: {exc}", 1))

    def _gh_client(self) -> GitHubClient:
        if not self.cfg.github_token:
            raise GitHubError("Токен GitHub не задан. Введите /gh token")
        return GitHubClient(self.cfg.github_token)

    def _gh_repo_arg(self, text: str) -> tuple[str, str]:
        tokens = text.split()
        if tokens and "/" in tokens[0]:
            return tokens[0], (tokens[1] if len(tokens) > 1 else "")
        if self.cfg.github_repo:
            return self.cfg.github_repo, (tokens[0] if tokens else "")
        raise GitHubError("Укажите репозиторий: владелец/репо")

    def _cmd_github(self, arg: str) -> None:
        parts = arg.strip().split(maxsplit=1)
        action = parts[0].lower() if parts else ""
        rest = parts[1].strip() if len(parts) > 1 else ""
        if action in ("", "help"):
            self._add_message("assistant", GITHUB_HELP)
            return
        if action == "token":
            if rest:
                self.cfg.github_token = rest.strip()
                try:
                    save_config(self.cfg)
                except Exception as exc:
                    self._add_message("assistant", f"Ошибка: {exc}")
                    return
                self._add_message("assistant", "Токен GitHub сохранён (права 600).")
            else:
                self._open_prompt("Токен GitHub (ввод скрыт)", "", "github_token", secret=True)
            return
        if action == "push":
            self._gh_push(rest)
            return
        self._start_gh_worker(action, rest)

    def _gh_push(self, rest: str) -> None:
        tokens = rest.split(maxsplit=1)
        if not tokens:
            self._set_status("Использование: /gh push <владелец/репо> <сообщение коммита>")
            return
        if "/" in tokens[0]:
            repo = tokens[0]
            message = tokens[1].strip() if len(tokens) > 1 else ""
        else:
            repo = self.cfg.github_repo
            message = rest.strip()
        if not repo:
            self._add_message("assistant", "Укажите репозиторий: /gh push владелец/репо <сообщение коммита>")
            return
        if not message:
            self._set_status("Укажите сообщение коммита")
            return
        files = collect_workspace_files(self.workspace)
        if not files:
            self._add_message("assistant", "В папке нет текстовых файлов для коммита.")
            return
        self.modal = {
            "type": "confirm",
            "title": "Коммит в GitHub",
            "text": f"Репозиторий: {repo}\nФайлов: {len(files)}\nСообщение: {message[:60]}",
            "action": "gh_push",
            "arg": f"{repo}\t{message}",
        }
        self._set_status("Нужно подтверждение")

    def _start_gh_worker(self, action: str, rest: str) -> None:
        if self.busy:
            self._set_status("Дождитесь завершения текущей операции")
            return
        self.busy = True
        self.busy_start = time.perf_counter()
        self.cancel = threading.Event()
        op = self._op(f"GitHub: {action}")
        threading.Thread(target=self._github_worker, args=(action, rest, op), daemon=True).start()

    def _github_worker(self, action: str, rest: str, op: int) -> None:
        q = self.q
        try:
            client = self._gh_client()
            if action == "status":
                user = client.whoami()
                text = f"GitHub: {user['login']}" + (f" ({user['name']})" if user["name"] else "")
                if user.get("html_url"):
                    text += f"\n{user['html_url']} · публичных репозиториев: {user['public_repos']}"
            elif action == "repos":
                repos = client.list_repos(limit=30)
                if not repos:
                    text = "Репозиториев не найдено."
                else:
                    lines = []
                    for repo in repos:
                        mark = "🔒" if repo["private"] else "  "
                        line = f"{mark} {repo['full_name']} [{repo['default_branch']}]"
                        if repo["description"]:
                            line += f" — {repo['description'][:60]}"
                        lines.append(line)
                    text = "Репозитории GitHub:\n" + "\n".join(lines)
            elif action == "branches":
                repo, _extra = self._gh_repo_arg(rest)
                text = f"Ветки {repo}:\n" + "\n".join("  " + b for b in client.list_branches(repo))
            elif action == "commits":
                repo, branch = self._gh_repo_arg(rest)
                commits = client.list_commits(repo, branch=branch or None, per_page=10)
                head = f"Коммиты {repo}" + (f" [{branch}]" if branch else "") + ":"
                if commits:
                    text = head + "\n" + "\n".join(
                        f"  {c['sha'][:7]} {c['date'][:10]} {c['author']}: {c['message']}" for c in commits
                    )
                else:
                    text = head + "\n  (коммитов нет)"
            elif action == "get":
                parts = rest.split(maxsplit=1)
                if len(parts) < 2:
                    raise GitHubError("Использование: /gh get <репо> <путь>")
                repo, _extra = self._gh_repo_arg(parts[0])
                path = parts[1].strip()
                content = client.get_file(repo, path)
                self._op_done(op, "✓", f"GitHub: {action}")
                q.put(("tool_message", f"`{path}` из {repo}:\n```\n{content[:6000]}\n```", 0))
                return
            elif action == "push":
                fixed = rest.split("\t", 1)
                repo = fixed[0]
                message = fixed[1] if len(fixed) > 1 else "Update from NanoCode"
                files = collect_workspace_files(self.workspace)
                result = client.push_files(repo, files, message or "Update from NanoCode")
                text = (
                    f"Коммит {str(result.get('commit') or '')[:7]} в {result.get('branch')} ({repo})\n"
                    f"Файлов: {len(result.get('files', []))}"
                )
                if result.get("url"):
                    text += f"\n{result['url']}"
            elif action == "branch":
                tokens = rest.split()
                repo, _extra = self._gh_repo_arg(tokens[0] if tokens else "")
                if len(tokens) < 2:
                    raise GitHubError("Использование: /gh branch <репо> <имя> [от]")
                src = tokens[2] if len(tokens) > 2 else None
                res = client.create_branch(repo, tokens[1], from_branch=src)
                text = f"Ветка создана: {res['branch']} от {res['from']} ({res['sha'][:7]})"
            elif action == "pr":
                parts = rest.split(maxsplit=2)
                repo, _extra = self._gh_repo_arg(parts[0] if parts else "")
                if len(parts) < 3:
                    raise GitHubError("Использование: /gh pr <репо> <заголовок> <ветка>")
                res = client.create_pr(repo, parts[1], parts[2].split()[0])
                text = f"Pull request #{res['number']} создан: {res['url']}"
            elif action == "create-repo":
                tokens = rest.split()
                if not tokens:
                    raise GitHubError("Использование: /gh create-repo <имя> [private]")
                res = client.create_repo(tokens[0], private="private" in rest.lower())
                if not self.cfg.github_repo:
                    self.cfg.github_repo = res["full_name"]
                    save_config(self.cfg)
                text = f"Репозиторий создан: {res['full_name']} ({res['html_url']})"
            else:
                raise GitHubError("Неизвестное действие. Введите /gh для справки.")
            self._op_done(op, "✓", f"GitHub: {action}")
            q.put(("tool_message", text, 0))
        except (GitHubError, WorkspaceError, OSError) as exc:
            self._op_done(op, "✕", f"GitHub: {action} — ошибка")
            q.put(("tool_message", f"Ошибка GitHub: {exc}", 1))

    def _start_search(self, query: str) -> None:
        if self.busy:
            self._set_status("Дождитесь завершения текущей операции")
            return
        self.busy = True
        self.searching = True
        self.busy_start = time.perf_counter()
        self.cancel = threading.Event()
        op = self._op(f"Поиск в интернете: {query[:50]}")
        threading.Thread(target=self._search_worker, args=(query, op), daemon=True).start()

    def _search_worker(self, query: str, op: int) -> None:
        q = self.q
        try:
            results = search_web_checked(query, max_results=5, provider=self.cfg.search_provider,
                                         timeout=self.cfg.search_timeout)
            self._op_done(op, "✓", f"Поиск: {query[:40]} — источников {len(results)}")
            if not results:
                q.put(("search_done", f"Поиск «{query}» не дал результатов.", 0))
                return
            lines = [f"Поиск: «{query}»", f"Найдено источников: {len(results)}"]
            for i, r in enumerate(results, 1):
                lines.append(f"{i}. {r['title']}\n   {r['url']}\n   {r['snippet'][:240]}")
            q.put(("search_done", "\n".join(lines), 0))
        except SearchError as exc:
            self._op_done(op, "✕", f"Поиск: {exc}")
            q.put(("search_done", f"Ошибка поиска: {exc}", 1))

    # ------------------------------------------------------------- modals
    def _open_details(self, key: str) -> None:
        self.modal = {"type": "details", "key": key, "scroll": 0}

    def _open_settings(self) -> None:
        self.modal = {"type": "settings", "index": 0}

    def _open_models(self) -> None:
        if self.modal and self.modal.get("type") == "models" and self.modal.get("loaded"):
            return
        self.modal = {"type": "models", "index": 0, "items": [("auto", "Авто: бесплатный пул моделей")], "loaded": False}
        threading.Thread(target=self._models_worker, daemon=True).start()

    def _models_worker(self) -> None:
        items: list[tuple[str, str]] = [("auto", "Авто: бесплатный пул моделей")]
        notes: list[str] = []
        try:
            from .ai import OpenRouterProvider, OllamaProvider
            if self.cfg.openrouter_api_key:
                prov = OpenRouterProvider(self.cfg.openrouter_base, self.cfg.openrouter_api_key, timeout=10)
                for m in prov.list_free_models()[:40]:
                    items.append((m, f"OpenRouter · {m}"))
            else:
                notes.append("OpenRouter: ключ не задан")
        except Exception as exc:
            notes.append(f"OpenRouter: {str(exc)[:80]}")
        try:
            from .ai import OllamaProvider
            for m in OllamaProvider(self.cfg.ollama_base, timeout=2).list_models():
                items.append((f"ollama:{m}", f"Ollama · {m}"))
        except Exception:
            notes.append("Ollama: не запущен")
        try:
            from .ai import EXTRA_PROVIDER_SPECS, OpenAICompatProvider
            for name, cls, key_field, base_field, default_base, default_models in EXTRA_PROVIDER_SPECS:
                key = getattr(self.cfg, key_field, None)
                if not key:
                    continue
                prov = cls(getattr(self.cfg, base_field, default_base), key, timeout=8)
                models = []
                try:
                    models = prov.list_models()
                except Exception:
                    models = []
                if not models:
                    models = list(default_models)
                for m in models[:20]:
                    items.append((f"{name}:{m}", f"{getattr(prov, 'label', name)} · {m}"))
            del OpenAICompatProvider
        except Exception:
            pass
        items.append(("pollinations:openai-fast", "Pollinations · openai-fast (без ключа)"))
        self.q.put(("models", items, notes))

    def _open_chats(self) -> None:
        self.modal = {"type": "chats", "index": 0}

    def _open_files(self) -> None:
        self.modal = {"type": "files", "path": self.workspace.root, "index": 0, "hidden": False, "entries": None,
                      "scroll": 0, "pick_file": True}

    def _open_prompt(self, title: str, value: str, action: str, *, secret: bool = False) -> None:
        self.modal = {"type": "prompt", "title": title, "value": value, "action": action, "secret": secret}

    # ------------------------------------------------------------- main loop
    def run(self) -> int:
        os.environ.setdefault("ESCDELAY", "25")
        try:
            curses.wrapper(self._main)
            return 0
        except SystemExit as exc:
            return int(exc.code or 0)

    def _main(self, stdscr) -> None:
        self.stdscr = stdscr
        curses.curs_set(0)
        stdscr.keypad(True)
        stdscr.nodelay(True)
        stdscr.timeout(60)
        try:
            curses.mousemask(curses.ALL_MOUSE_EVENTS | curses.REPORT_MOUSE_POSITION)
        except curses.error:
            pass
        try:
            curses.start_color()
            curses.use_default_colors()
        except curses.error:
            pass
        self._apply_theme()
        # enable bracketed paste
        self._raw_write("\033[?2004h")
        try:
            if not self.workspace_ready:
                last = self.cfg.last_project
                self.modal = {"type": "picker", "path": Path(last) if last and os.path.isdir(last) else Path(os.getcwd()),
                              "index": 0, "hidden": False, "entries": None, "scroll": 0,
                              "offer_last": last if last and os.path.isdir(last) else None,
                              "startup": True}
            self._start_background()
            while True:
                self._drain()
                self._render()
                try:
                    ch = stdscr.get_wch()
                except curses.error:
                    ch = None
                except KeyboardInterrupt:
                    if self.busy:
                        self.stop_generation()
                        continue
                    break
                if ch is None:
                    continue
                self._handle_key(ch)
        finally:
            self._raw_write("\033[?2004l\033[?25h")
            if self.busy:
                self.stop_generation()
            self._save()

    def _raw_write(self, text: str) -> None:
        try:
            sys.stdout.write(text)
            sys.stdout.flush()
        except Exception:
            pass

    def _drain(self) -> None:
        while True:
            try:
                event = self.q.get_nowait()
            except queue.Empty:
                break
            kind = event[0]
            if kind == "delta":
                _k, msg, chunk = event
                msg["content"] += chunk
                self.dirty_chat = True
                self.chat_auto = True
            elif kind == "done":
                _k, msg, text, stopped = event
                if text and not msg["content"]:
                    msg["content"] = text
                if stopped and msg["content"]:
                    msg["content"] = msg["content"].rstrip() + "\n\n*Генерация остановлена.*"
                if not msg["content"]:
                    msg["content"] = "*(пустой ответ)*"
                self._last_code = ""
                blocks = extract_code_blocks(msg["content"])
                if blocks:
                    self._last_code = blocks[-1]
                total = time.perf_counter() - self.busy_start
                self.busy = False
                self.busy_start = 0.0
                self.active_resp = None
                self._set_status(f"Готово за {total:.1f} с · /copy копирует последний код", 6)
                self._save()
            elif kind == "error":
                _k, msg, err = event
                # Keep the error visible in the chat, not only in the status line.
                if msg["content"]:
                    msg["content"] = (msg["content"] + f"\n\n**Ошибка:** {err}").strip()
                else:
                    msg["content"] = f"**Ошибка:** {err}"
                msg["error"] = True
                self.dirty_chat = True
                self.busy = False
                self.busy_start = 0.0
                self.active_resp = None
                self._save()
                self._set_status(f"Ошибка: {err}"[:120], 12)
            elif kind == "wait":
                self._set_status(event[1], 95)
            elif kind == "notice":
                self._set_status(event[1], 12)
            elif kind == "files_note":
                self._add_message("assistant", "**Файлы:**\n```\n" + event[1] + "\n```")
                self._set_status(event[1].splitlines()[0], 6)
            elif kind == "search_note":
                self._add_message("assistant", event[1], save=False)
            elif kind == "tool_message":
                self._add_message("assistant", event[1])
                self.busy = False
                self.busy_start = 0.0
            elif kind == "search_done":
                self._add_message("assistant", event[1])
                self.busy = False
                self.searching = False
                self.busy_start = 0.0
            elif kind == "stats":
                self.sysinfo = event[1]
            elif kind == "pool":
                self.pool = event[1]
                if self.pool is not None:
                    self.pool_state = "● Online"
                else:
                    self.pool_state = "○ Offline"
                    self._set_status("Нет доступных ИИ-моделей. Проверьте сеть или /model", 8)
                self._pool_model()
                if self.pool is not None:
                    self._fetch_context_window()
            elif kind == "models":
                if self.modal and self.modal.get("type") == "models":
                    self.modal["items"] = event[1]
                    self.modal["notes"] = event[2]
                    self.modal["loaded"] = True
            elif kind == "op_live":
                self._set_status(event[2], 20)

    # ------------------------------------------------------------- keyboard
    def _handle_key(self, ch) -> None:
        if self.modal is not None:
            self._modal_key(ch)
            return
        self._pool_model()
        if isinstance(ch, int):
            if ch == curses.KEY_RESIZE:
                return
            if ch == curses.KEY_MOUSE:
                self._mouse()
                return
            if ch == curses.KEY_UP:
                if self.focus == "chat":
                    self.chat_scroll = max(0, self.chat_scroll - 1)
                    self.chat_auto = False
                else:
                    self.editor.up()
                return
            if ch == curses.KEY_DOWN:
                if self.focus == "chat":
                    self.chat_scroll += 1
                    self.chat_auto = False
                else:
                    self.editor.down()
                return
            if ch in (curses.KEY_LEFT, curses.KEY_RIGHT):
                if self.focus == "input":
                    self.editor.left() if ch == curses.KEY_LEFT else self.editor.right()
                return
            if ch == curses.KEY_HOME:
                self.editor.home()
                return
            if ch == curses.KEY_END:
                self.editor.end()
                return
            if ch == curses.KEY_PPAGE:
                self.chat_scroll = max(0, self.chat_scroll - 10)
                self.chat_auto = False
                return
            if ch == curses.KEY_NPAGE:
                self.chat_scroll += 10
                self.chat_auto = False
                return
            if ch == curses.KEY_BACKSPACE:
                self.editor.backspace()
                return
            if ch == curses.KEY_DC:
                self.editor.delete()
                return
            if ch == curses.KEY_F1:
                self._add_message("assistant", HELP_TEXT)
                return
            if ch == curses.KEY_F5:
                if self.busy:
                    self.stop_generation()
                return
            if ch == curses.KEY_F10:
                raise SystemExit(0)
            return
        # string key
        if self._paste:
            self._paste_key(ch)
            return
        if ch == "\x1b":
            self._escape_sequence()
            return
        if ch in ("\r", "\n"):
            self.send()
            return
        if ch == "\x03":  # Ctrl+C
            if self.busy:
                self.stop_generation()
            else:
                raise KeyboardInterrupt
            return
        if ch == "\x04":  # Ctrl+D
            raise SystemExit(0)
        if ch == "\t":
            self.focus = "chat" if self.focus == "input" else "input"
            return
        if ch == "\x7f" or ch == "\b":
            self.editor.backspace()
            return
        if ch == "\x15":  # Ctrl+U clear line
            self.editor.clear()
            return
        if ch == "\x19":  # Ctrl+Y copy last code
            self._command("/copy")
            return
        if ch == "\x08":
            self.editor.backspace()
            return
        if ch == "\x06":  # Ctrl+F settings
            self._open_settings()
            return
        if ch == "\x0e":  # Ctrl+N new chat
            self._command("/new")
            return
        if ch == "\x13":  # Ctrl+S search
            self._open_settings()
            return
        if ch >= " ":
            self.editor.insert(ch)
            self.focus = "input"

    def _escape_sequence(self) -> None:
        """Read what follows ESC: recognize paste and Shift+Enter sequences."""
        stdscr = self.stdscr
        seq = ""
        stdscr.timeout(15)
        try:
            while len(seq) < 40:
                try:
                    c = stdscr.get_wch()
                except curses.error:
                    break
                if isinstance(c, int):
                    if c == curses.KEY_RESIZE:
                        continue
                    break
                seq += c
                if seq == "[200~":
                    self._paste = True
                    self._paste_buf = ""
                    return
                if seq.startswith("[200~"):
                    self._paste = True
                    self._paste_buf = seq[len("[200~"):]
                    return
                if seq in ("[13;2u", "[27;2;13~", "\r", "\n"):
                    self.editor.insert("\n")
                    return
                if len(seq) == 1 and seq not in ("[", "O"):
                    # Alt+Enter etc.
                    if seq in ("\r", "\n"):
                        self.editor.insert("\n")
                    return
                if seq.startswith("[") and seq[-1].isalpha() or seq.endswith("~"):
                    return
        finally:
            stdscr.timeout(60)

    def _paste_key(self, ch) -> None:
        # terminal sends ESC[201~ to end paste
        self._paste_buf += ch
        if "[201~" in self._paste_buf:
            data, _sep, rest = self._paste_buf.partition("[201~")
            data = data.replace("\x1b", "")
            self.editor.insert(data)
            self._paste = False
            self._paste_buf = ""
            if rest:
                self.editor.insert(rest.replace("\x1b", ""))
        elif len(self._paste_buf) > 100000:
            self.editor.insert(self._paste_buf.replace("\x1b", ""))
            self._paste = False
            self._paste_buf = ""

    def _mouse(self) -> None:
        try:
            _id, x, y, _z, bstate = curses.getmouse()
        except curses.error:
            return
        if bstate & getattr(curses, "BUTTON4_PRESSED", 0):
            if self.modal and self.modal.get("type") in ("details", "models", "chats", "settings", "files", "picker"):
                self.modal["scroll"] = max(0, self.modal.get("scroll", 0) - 2)
                if "index" in self.modal:
                    self.modal["index"] = max(0, self.modal["index"] - 2)
            else:
                self.chat_scroll = max(0, self.chat_scroll - 3)
                self.chat_auto = False
            return
        if bstate & getattr(curses, "BUTTON5_PRESSED", 0):
            if self.modal and self.modal.get("type") in ("details", "models", "chats", "settings", "files", "picker"):
                self.modal["scroll"] = self.modal.get("scroll", 0) + 2
                if "index" in self.modal:
                    self.modal["index"] = self.modal["index"] + 2
            else:
                self.chat_scroll += 3
                self.chat_auto = False
            return
        if not (bstate & getattr(curses, "BUTTON1_PRESSED", 0) or bstate & getattr(curses, "BUTTON1_CLICKED", 0)):
            return
        if self.modal is not None:
            self._modal_click(x, y)
            return
        for y0, y1, x0, x1, action in self.clickables:
            if y0 <= y <= y1 and x0 <= x <= x1:
                if action == "stop":
                    self.stop_generation()
                elif action == "send":
                    self.send()
                elif action == "files":
                    self._open_files()
                elif action == "model":
                    self._open_models()
                elif action == "mode":
                    self.mode = "Поиск" if self.mode == "Чат" else ("Чат" if self.mode == "Поиск" else "Чат")
                    self._set_status(f"Режим: {self.mode}")
                elif action == "log":
                    self.log_collapsed = not self.log_collapsed
                elif action.startswith("detail:"):
                    self._open_details(action.split(":", 1)[1])
                elif action == "input":
                    self.focus = "input"
                return
        self.focus = "input"

    # ---------------------------------------------------------------- modal
    def _modal_key(self, ch) -> None:
        modal = self.modal
        assert modal is not None
        mtype = modal["type"]
        if mtype == "details":
            if ch in ("\x1b", "q", "Q", "\r", "\n"):
                self.modal = None
            elif isinstance(ch, int) and ch in (curses.KEY_UP, curses.KEY_DOWN):
                modal["scroll"] = max(0, modal.get("scroll", 0) + (-1 if ch == curses.KEY_UP else 1))
            elif isinstance(ch, int) and ch == curses.KEY_MOUSE:
                self._mouse_modal_simple()
            return
        if mtype == "confirm":
            if isinstance(ch, str) and ch.lower() in ("y", "д"):
                action = modal["action"]
                arg = modal["arg"]
                self.modal = None
                if action == "rm":
                    self._exec_rm(arg)
                elif action == "run":
                    self._run_command(arg)
                elif action == "pkg":
                    self._pkg_run("system", arg)
                elif action == "gh_push":
                    self._start_gh_worker("push", arg)
            elif isinstance(ch, str) and ch in ("\x1b", "q", "n", "н", "\r", "\n"):
                self.modal = None
                self._set_status("Отменено")
            elif isinstance(ch, int) and ch == curses.KEY_MOUSE:
                self._mouse_modal_simple()
            return
        if mtype == "prompt":
            if ch == "\x1b":
                self.modal = None
                return
            if isinstance(ch, str) and ch in ("\r", "\n"):
                value = modal["value"].strip()
                action = modal["action"]
                self.modal = None
                if action == "rename_chat" and value:
                    self.chat["title"] = value[:60]
                    self._save()
                elif action == "api_url" and value:
                    self.cfg.openrouter_base = value.rstrip("/")
                    save_config(self.cfg)
                elif action == "api_key" and value:
                    self.cfg.openrouter_api_key = value
                    save_config(self.cfg)
                    self._set_status("Ключ сохранён (права 600)")
                elif action == "github_token" and value:
                    self.cfg.github_token = value
                    save_config(self.cfg)
                    self._set_status("Токен GitHub сохранён (права 600)")
                elif action == "new_title" and value:
                    self._new_chat(value[:60])
                    self._save()
                return
            if isinstance(ch, int):
                if ch == curses.KEY_BACKSPACE:
                    modal["value"] = modal["value"][:-1]
                elif ch == curses.KEY_MOUSE:
                    self._handle_mouse_modal(ch)
                return
            if isinstance(ch, str):
                if ch in ("\x7f", "\b"):
                    modal["value"] = modal["value"][:-1]
                elif ch == "\x15":
                    modal["value"] = ""
                elif ch >= " ":
                    modal["value"] += ch
            return
        if mtype == "settings":
            items = self._settings_items()
            n = len(items)
            if isinstance(ch, int):
                if ch == curses.KEY_UP:
                    modal["index"] = (modal["index"] - 1) % n
                elif ch == curses.KEY_DOWN:
                    modal["index"] = (modal["index"] + 1) % n
                elif ch == curses.KEY_MOUSE:
                    self._handle_mouse_modal(ch)
                return
            if ch in ("\x1b", "q"):
                self.modal = None
            elif ch in ("\r", "\n"):
                self._settings_activate()
            return
        if mtype in ("models", "chats"):
            items = self._modal_list(mtype)
            n = len(items)
            if isinstance(ch, int):
                if ch == curses.KEY_UP:
                    modal["index"] = max(0, modal.get("index", 0) - 1)
                    self._ensure_visible(mtype, len(items))
                elif ch == curses.KEY_DOWN:
                    modal["index"] = min(max(0, n - 1), modal.get("index", 0) + 1)
                    self._ensure_visible(mtype, len(items))
                elif ch == curses.KEY_MOUSE:
                    self._handle_mouse_modal(ch)
                return
            if ch in ("\x1b", "q"):
                self.modal = None
            elif ch in ("\r", "\n") and items:
                idx = min(modal.get("index", 0), n - 1)
                if mtype == "models":
                    value = modal["items"][idx][0]
                    self.cfg.selected_model = "" if value == "auto" else value
                    save_config(self.cfg)
                    self._pool_model()
                    self.context_window = None
                    self.modal = None
                    self._set_status(f"Модель: {self.model_name}")
                    threading.Thread(target=self._fetch_context_window, daemon=True).start()
                else:
                    self.current_id = items[idx]["id"]
                    self.chat_scroll = 0
                    self.chat_auto = True
                    self.dirty_chat = True
                    self.modal = None
                    self._save()
            elif ch == "\x0e":  # Ctrl+N
                self.modal = None
                self._open_prompt("Название нового чата", "", "new_title")
            elif ch == "d" and mtype == "chats" and items:
                idx = min(modal.get("index", 0), n - 1)
                cid = items[idx]["id"]
                if len(self.chats) > 1:
                    self.chats = [c for c in self.chats if c["id"] != cid]
                    if self.current_id == cid:
                        self.current_id = self.chats[-1]["id"]
                    modal["index"] = min(modal.get("index", 0), len(self.chats) - 1)
                    self.dirty_chat = True
                    self._save()
            return
        if mtype in ("files", "picker"):
            self._picker_key(ch)
            return

    def _handle_mouse_modal(self, ch) -> None:
        if ch == curses.KEY_MOUSE:
            self._mouse_modal_simple()

    def _mouse_modal_simple(self) -> None:
        try:
            _id, x, y, _z, bstate = curses.getmouse()
        except curses.error:
            return
        if bstate & getattr(curses, "BUTTON4_PRESSED", 0):
            if "scroll" in self.modal:
                self.modal["scroll"] = max(0, self.modal["scroll"] - 2)
            if "index" in self.modal and self.modal["type"] not in ("prompt",):
                self.modal["index"] = max(0, self.modal["index"] - 2)
            return
        if bstate & getattr(curses, "BUTTON5_PRESSED", 0):
            if "scroll" in self.modal:
                self.modal["scroll"] += 2
            if "index" in self.modal and self.modal["type"] not in ("prompt",):
                self.modal["index"] += 2
            return
        if self.modal and self.modal.get("type") == "picker":
            self._picker_click(x, y)
            return
        if self.modal and self.modal.get("type") == "confirm":
            self.modal = None
            return
        for y0, y1, x0, x1, action in getattr(self, "_modal_clicks", []):
            if y0 <= y <= y1 and x0 <= x <= x1:
                if action == "close":
                    self.modal = None
                elif action == "pick":
                    idx = int(action.split(":")[1]) if ":" in action else 0
                    self.modal["index"] = idx
                    self._modal_key("\r")
                return

    def _ensure_visible(self, mtype: str, total: int) -> None:
        modal = self.modal
        idx = modal.get("index", 0)
        h = max(3, self._h - 8)
        scroll = modal.get("scroll", 0)
        if idx < scroll:
            modal["scroll"] = idx
        elif idx >= scroll + h:
            modal["scroll"] = idx - h + 1

    def _modal_list(self, mtype: str) -> list:
        if mtype == "models":
            return self.modal.get("items", [])
        if mtype == "chats":
            ordered = sorted(self.chats, key=lambda c: c.get("updated", 0), reverse=True)
            return ordered
        return []

    def _settings_items(self) -> list[tuple[str, str]]:
        extra = sum(
            1
            for field in (
                "groq_api_key",
                "gemini_api_key",
                "mistral_api_key",
                "cerebras_api_key",
            )
            if getattr(self.cfg, field, None)
        )
        return [
            ("Тема", self.cfg.ui_theme),
            ("Поисковый провайдер", self.cfg.search_provider),
            ("Модель", self.cfg.selected_model or "авто (бесплатный пул)"),
            ("API URL (OpenRouter)", self.cfg.openrouter_base),
            ("API ключ", "задан" if self.cfg.openrouter_api_key else "не задан"),
            ("GitHub токен", "задан" if self.cfg.github_token else "не задан"),
            ("Доп. ИИ", f"{extra} из 4 ключей (nanocode key)"),
            ("История чатов", f"{len(self.chats)} шт."),
            ("Горячие клавиши", "показать"),
            ("Закрыть", ""),
        ]

    def _settings_activate(self) -> None:
        modal = self.modal
        idx = modal.get("index", 0)
        if idx == 0:
            order = ["nano", "light", "amber"]
            self.cfg.ui_theme = order[(order.index(self.cfg.ui_theme) + 1) % len(order)]
            self._apply_theme()
            save_config(self.cfg)
        elif idx == 1:
            order = ["duckduckgo", "wikipedia"]
            self.cfg.search_provider = order[(order.index(self.cfg.search_provider) + 1) % len(order)]
            save_config(self.cfg)
        elif idx == 2:
            self._open_models()
        elif idx == 3:
            self._open_prompt("API URL", self.cfg.openrouter_base, "api_url")
        elif idx == 4:
            self._open_prompt("API ключ (ввод скрыт)", "", "api_key", secret=True)
        elif idx == 5:
            self._open_prompt("Токен GitHub (ввод скрыт)", "", "github_token", secret=True)
        elif idx == 6:
            self.modal = {
                "type": "details",
                "key": "providers",
                "scroll": 0,
            }
        elif idx == 7:
            self._open_chats()
        elif idx == 8:
            self.modal = {"type": "details", "key": "hotkeys", "scroll": 0}
        else:
            self.modal = None

    # ----------------------------------------------------------- file picker
    def _picker_entries(self, modal: dict) -> list[tuple[str, str, str]]:
        """Return list of (kind, label, path-or-name)."""
        path: Path = modal["path"]
        entries: list[tuple[str, str, str]] = []
        if modal["type"] == "picker":
            if modal.get("startup") and modal.get("offer_last") and modal.get("show_last_offer", True):
                entries.append(("last", f"Открыть последний проект: {modal['offer_last']}", modal["offer_last"]))
            entries.append(("select", f"Выбрать эту папку: {path}", str(path)))
            entries.append(("mounts", "Диски и внешние накопители", ""))
            entries.append(("root", "Корень /", "/"))
        else:
            entries.append(("selectfile", "Выбрать файл в этой папке", str(path)))
        if path.parent != path:
            entries.append(("up", ".. (назад)", str(path.parent)))
        try:
            items = sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            items = []
        for item in items:
            try:
                if not modal.get("hidden", False) and item.name.startswith("."):
                    continue
                if item.is_dir():
                    entries.append(("dir", item.name + "/", str(item)))
                else:
                    entries.append(("file", item.name, str(item)))
            except OSError:
                continue
        return entries

    def _picker_key(self, ch) -> None:
        modal = self.modal
        assert modal is not None
        if modal.get("entries") is None:
            modal["entries"] = self._picker_entries(modal)
        entries = modal["entries"]
        n = len(entries)
        if isinstance(ch, int):
            if ch == curses.KEY_UP:
                modal["index"] = max(0, modal.get("index", 0) - 1)
            elif ch == curses.KEY_DOWN:
                modal["index"] = min(max(0, n - 1), modal.get("index", 0) + 1)
            elif ch == curses.KEY_RIGHT:
                self._picker_enter(modal, entries, open_dir=True)
            elif ch == curses.KEY_LEFT:
                path: Path = modal["path"]
                if path.parent != path:
                    self._picker_go(modal, path.parent)
            elif ch == curses.KEY_PPAGE:
                modal["index"] = max(0, modal.get("index", 0) - 8)
            elif ch == curses.KEY_NPAGE:
                modal["index"] = min(max(0, n - 1), modal.get("index", 0) + 8)
            elif ch == curses.KEY_MOUSE:
                self._picker_click_dispatch()
            self._picker_scroll_fix(modal, entries)
            return
        if ch == "\x1b":
            if modal["type"] == "picker" and modal.get("startup"):
                self._finish_picker(str(modal["path"]))
            else:
                self.modal = None
            return
        if ch == "\x0c":  # Ctrl+L root
            self._picker_go(modal, Path("/"))
            return
        if ch == "\x08":  # Ctrl+H hidden
            modal["hidden"] = not modal.get("hidden", False)
            modal["entries"] = None
            modal["index"] = 0
            return
        if ch in ("\r", "\n"):
            self._picker_enter(modal, entries, open_dir=False)
            return
        self._picker_scroll_fix(modal, entries)

    def _picker_scroll_fix(self, modal: dict, entries: list) -> None:
        idx = modal.get("index", 0)
        height = max(4, self._h - 10)
        scroll = modal.get("scroll", 0)
        if idx < scroll:
            modal["scroll"] = idx
        elif idx >= scroll + height:
            modal["scroll"] = idx - height + 1

    def _picker_go(self, modal: dict, path: Path) -> None:
        try:
            if not path.is_dir():
                return
        except OSError:
            return
        modal["path"] = path
        modal["index"] = 0
        modal["scroll"] = 0
        modal["entries"] = None

    def _picker_enter(self, modal: dict, entries: list, *, open_dir: bool) -> None:
        if not entries:
            return
        idx = min(modal.get("index", 0), len(entries) - 1)
        kind, _label, value = entries[idx]
        if kind == "mounts":
            modal["type"] = "mounts"
            modal["entries"] = [("mount", f"{m}  ({dev})", m) for m, dev in list_mounts()] or [("mount", "/", "/")]
            modal["mount_saved"] = "picker" if modal["type"] == "mounts" else modal["type"]
            modal["_mount_mode"] = True
            modal["index"] = 0
            modal["scroll"] = 0
            return
        if kind in ("dir", "up", "root", "mount"):
            self._picker_go(modal, Path(value))
            if modal.get("_mount_mode"):
                modal["type"] = "picker"
                modal["_mount_mode"] = False
                modal["entries"] = None
            return
        if kind == "last":
            self._finish_picker(value)
            return
        if kind == "select":
            self._finish_picker(value)
            return
        if kind == "file":
            if modal["type"] == "files":
                self.modal = None
                rel = os.path.relpath(value, str(self.workspace.root))
                self.editor.insert(f"/read {rel} ")
                self._set_status(f"Вставлено: /read {rel}")
                self.focus = "input"
            else:
                # picker at startup: choose parent folder? use containing dir
                self._finish_picker(os.path.dirname(value) or "/")
            return
        if kind == "selectfile":
            if modal["type"] == "files":
                self.modal = None
            else:
                self._finish_picker(value)
            return

    def _finish_picker(self, path: str) -> None:
        try:
            self.workspace = Workspace(path)
        except WorkspaceError:
            return
        self.workspace_ready = True
        self.cfg.last_project = str(self.workspace.root)
        try:
            save_config(self.cfg)
        except Exception:
            pass
        self.modal = None
        self.sysinfo = collect_system(str(self.workspace.root))
        self._status_msg = f"Проект: {self.workspace.root}"
        self._status_until = time.time() + 5
        if self.pool is None:
            self.pool_state = "Проверка…"
            self._start_background()

    def _picker_click_dispatch(self) -> None:
        try:
            _id, x, y, _z, bstate = curses.getmouse()
        except curses.error:
            return
        modal = self.modal
        if modal is None:
            return
        if bstate & getattr(curses, "BUTTON4_PRESSED", 0):
            modal["scroll"] = max(0, modal.get("scroll", 0) - 2)
            modal["index"] = max(0, modal.get("index", 0) - 2)
            return
        if bstate & getattr(curses, "BUTTON5_PRESSED", 0):
            modal["scroll"] = modal.get("scroll", 0) + 2
            modal["index"] = modal.get("index", 0) + 2
            return
        if not (bstate & getattr(curses, "BUTTON1_PRESSED", 0) or bstate & getattr(curses, "BUTTON1_CLICKED", 0)):
            return
        entries = modal.get("entries") or []
        y0 = modal.get("_list_y0", 4)
        y1 = modal.get("_list_y1", y0)
        if y0 <= y <= y1:
            idx = modal.get("scroll", 0) + (y - y0)
            if 0 <= idx < len(entries):
                modal["index"] = idx
                if modal["type"] in ("picker", "files") and modal.get("_last_click") == (idx, time.time()):
                    self._picker_enter(modal, entries, open_dir=False)
                else:
                    modal["_last_click"] = (idx, time.time())

    def _picker_click(self, x: int, y: int) -> None:
        self._picker_click_dispatch()

    # ---------------------------------------------------------------- theme
    def _apply_theme(self) -> None:
        palette = THEMES.get(self.cfg.ui_theme, THEMES["nano"])
        self._pairs = {}
        try:
            curses.start_color()
            curses.use_default_colors()
            idx = 1
            for name, fg in palette.items():
                curses.init_pair(idx, fg, palette["bg"])
                self._pairs[name] = curses.color_pair(idx)
                idx += 1
            # highlight: accent on fg text
            curses.init_pair(idx, palette["bg"], palette["accent"])
            self._pairs["hl"] = curses.color_pair(idx)
            idx += 1
            curses.init_pair(idx, palette["fg"], palette["bg"])
            self._pairs["plain"] = curses.color_pair(idx)
        except curses.error:
            self._pairs = {}

    def _attr(self, name: str, extra: int = 0) -> int:
        return self._pairs.get(name, 0) | extra

    # -------------------------------------------------------------- render
    def _put(self, y: int, x: int, text: str, attr: int = 0) -> None:
        stdscr = self.stdscr
        if stdscr is None or y < 0 or x < 0 or not text:
            return
        h, w = stdscr.getmaxyx()
        if y >= h or x >= w:
            return
        avail = w - x
        if y == h - 1:
            avail -= 1
        if avail <= 0:
            return
        clipped = cell_slice(text, 0, min(avail, display_width(text)))
        try:
            stdscr.addstr(y, x, clipped, attr)
        except curses.error:
            pass

    def _render(self) -> None:
        stdscr = self.stdscr
        if stdscr is None:
            return
        h, w = stdscr.getmaxyx()
        self._h, self._w = h, w
        self._frame += 1
        self.clickables = []
        try:
            stdscr.erase()
            stdscr.bkgd(" ", self._attr("plain"))
        except curses.error:
            pass
        self._pool_model()
        if w < 64 or h < 14:
            self._render_compact(h, w)
            self._render_modal(h, w)
            stdscr.refresh()
            return
        left_w = int(w * 0.75)
        right_w = w - left_w
        self._render_left(h, left_w)
        self._render_sidebar(h, w, left_w, right_w)
        self._render_modal(h, w)
        # cursor
        try:
            if self.modal is None and self.focus == "input" and not self.busy:
                cy, cx = self._cursor_pos(h, left_w)
                curses.curs_set(1)
                stdscr.move(cy, cx)
            else:
                curses.curs_set(0)
        except curses.error:
            pass
        stdscr.refresh()

    def _render_compact(self, h: int, w: int) -> None:
        stdscr = self.stdscr
        self._put(0, 1, f"◈ NanoCode {__version__}", self._attr("accent", curses.A_BOLD))
        self._put(1, 1, self.greeting, self._attr("dim"))
        chat_h = max(2, h - 7)
        lines = self._chat_display(max(10, w - 2))
        start = max(0, len(lines) - chat_h - self.chat_scroll) if self.chat_auto else max(0, len(lines) - chat_h - self.chat_scroll)
        if self.chat_auto:
            self.chat_scroll = 0
            start = max(0, len(lines) - chat_h)
        for i, (text, style) in enumerate(lines[start:start + chat_h]):
            self._put(2 + i, 1, text, self._style_attr(style))
        # log
        self._put(h - 5, 1, self._log_header(), self._attr("dim"))
        self._render_input(h - 4, 0, w, compact=True, hint_y=h - 6)

    def _render_left(self, h: int, w: int) -> None:
        # header + greeting
        title = f"◈ NanoCode"
        self._put(0, 1, title, self._attr("accent", curses.A_BOLD))
        self._put(0, 1 + display_width(title) + 1, f"v{__version__}", self._attr("dim"))
        chat_title = self.chat.get("title", "")
        t = cell_slice(chat_title, 0, max(1, w - 30))
        self._put(0, max(20, w - display_width(t) - 2), t, self._attr("dim"))
        # greeting (wrapped to max 2 lines)
        gre_h = 1 if display_width(self.greeting) <= w - 4 else 2
        glines = wrap_line(self.greeting, max(10, w - 4))[:2]
        for i, line in enumerate(glines):
            self._put(2 + i, 1, line, self._attr("dim"))
        sep_y = 2 + len(glines)
        self._put(sep_y, 0, "─" * (w - 2), self._attr("dim"))
        # compute input height and log height
        input_lines = max(1, len(self.editor.lines))
        visible_input = min(6, input_lines)
        input_inner = visible_input
        input_h = input_inner + 3  # top border, text rows, buttons row, bottom border
        log_h = 1 if self.log_collapsed else min(len(self.ops) + 2, 8)
        chat_top = sep_y + 1
        chat_bottom = h - input_h - log_h - 2
        chat_h = max(1, chat_bottom - chat_top)
        lines = self._chat_display(max(10, w - 3))
        if self.chat_auto:
            self.chat_scroll = 0
            max_scroll = max(0, len(lines) - chat_h)
            start = max_scroll
        else:
            max_scroll = max(0, len(lines) - chat_h)
            self.chat_scroll = min(self.chat_scroll, max_scroll)
            start = max(0, max_scroll - self.chat_scroll)
        for i, (text, style) in enumerate(lines[start:start + chat_h]):
            self._put(chat_top + i, 1, text, self._style_attr(style))
        if len(lines) > chat_h:
            # scrollbar
            bar_h = max(1, int(chat_h * chat_h / len(lines)))
            bar_pos = chat_top + int((chat_h - bar_h) * (start / max(1, len(lines) - chat_h)))
            for i in range(chat_h):
                ch = "┃" if bar_pos <= chat_top + i < bar_pos + bar_h else "│"
                self._put(chat_top + i, w - 1, ch, self._attr("dim"))
        # log block
        log_y = h - input_h - log_h
        self._render_log(log_y, w, log_h)
        # input panel
        self._render_input(log_y + log_h, 0, w, hint_y=log_y - 1)

    def _log_header(self) -> str:
        total = len(self.ops)
        active = self._busy_ops()
        icon = "▸" if self.log_collapsed else "▾"
        if active:
            frame = SPINNER[self._frame % len(SPINNER)]
            status = f"{frame} выполняется ({active})"
        elif self.ops and self.ops[-1]["status"] == "✕":
            status = "есть ошибки"
        elif total:
            status = "готово"
        else:
            status = "пусто"
        return f"{icon} EXECUTION LOG · {total} операций · {status}"

    def _render_log(self, y: int, w: int, log_h: int) -> None:
        header = self._log_header()
        self._put(y, 1, cell_slice(header, 0, w - 3), self._attr("accent") if not self.ops or self.log_collapsed else self._attr("fg"))
        self.clickables.append((y, y, 0, w - 1, "log"))
        if self.log_collapsed:
            return
        for i in range(min(log_h - 1, len(self.ops))):
            op = self.ops[i]
            status = op["status"]
            if status == "●" and self._frame % 2:
                status = SPINNER[self._frame % len(SPINNER)]
            elapsed = op.get("elapsed")
            el = f"{elapsed:5.1f}s" if elapsed is not None else ""
            text = cell_slice(op["text"], 0, max(8, w - 16 - len(el)))
            style = "ok" if op["status"] == "✓" else ("err" if op["status"] == "✕" else "warn")
            self._put(y + 1 + i, 1, f"{status} {text}", self._attr(style))
            self._put(y + 1 + i, max(1, w - len(el) - 3), el, self._attr("dim"))
        if len(self.ops) > log_h - 1:
            self._put(y + log_h - 1, 1, f"… ещё {len(self.ops) - (log_h - 1)} операций", self._attr("dim"))

    def _render_input(self, y: int, x: int, w: int, *, compact: bool = False, hint_y: int | None = None) -> None:
        input_lines = max(1, len(self.editor.lines))
        visible = min(6, input_lines) if not compact else min(3, input_lines)
        panel_h = visible + 3
        if y + panel_h > self._h:
            y = max(0, self._h - panel_h)
        # scroll editor view
        if self.editor.row < self.editor.scroll:
            self.editor.scroll = self.editor.row
        elif self.editor.row >= self.editor.scroll + visible:
            self.editor.scroll = self.editor.row - visible + 1
        # border
        border = self._attr("accent" if self.focus == "input" else "dim")
        self._put(y, x, "╭" + "─" * (w - 2) + "╮", border)
        for i in range(visible):
            self._put(y + 1 + i, x, "│", border)
            self._put(y + 1 + i, x + w - 1, "│", border)
        # text rows
        inner_w = w - 4
        placeholder = "Напишите сообщение NanoCode..."
        for i in range(visible):
            row = self.editor.scroll + i
            if row < len(self.editor.lines):
                line = self.editor.lines[row]
                if row == 0 and len(self.editor.lines) == 1 and line == "":
                    self._put(y + 1 + i, x + 2, cell_slice(placeholder, 0, inner_w), self._attr("dim"))
                else:
                    # horizontal scroll to keep cursor visible
                    start_cells = 0
                    if row == self.editor.row and self.focus == "input":
                        before = display_width(line[: self.editor.col])
                        if before > inner_w:
                            start_cells = before - inner_w + 1
                    self._put(y + 1 + i, x + 2, cell_slice(line, start_cells, inner_w), self._attr("fg"))
            else:
                self._put(y + 1 + i, x + 2, " " * inner_w, self._attr("fg"))
        # buttons row
        by = y + 1 + visible
        self._put(by, x, "├" + "─" * (w - 2) + "┤", border)
        buttons = [
            ("files", " Файлы "),
            ("model", " Модель "),
            ("mode", f" {self.mode} "),
        ]
        bx = x + 2
        for action, label in buttons:
            lw = display_width(label)
            if bx + lw >= x + w - 1:
                break
            self._put(by, bx, label, self._attr("accent" if action == "files" else "dim"))
            self.clickables.append((by, by, bx, bx + lw - 1, action))
            bx += lw + 1
        # send + stop on the right
        send_label = " ➤ Отправить "
        stop_label = " ■ STOP "
        send_w = display_width(send_label)
        stop_w = display_width(stop_label)
        sx = x + w - 2 - send_w
        tx = sx - stop_w
        if tx > bx:
            stop_attr = self._attr("err", curses.A_BOLD) if self.busy else self._attr("dim")
            self._put(by, tx, stop_label, stop_attr)
            self.clickables.append((by, by, tx, tx + stop_w - 1, "stop"))
            send_attr = self._attr("hl") if not self.busy else self._attr("dim")
            self._put(by, sx, send_label, send_attr)
            self.clickables.append((by, by, sx, sx + send_w - 1, "send"))
        self._put(y + panel_h - 1, x, "╰" + "─" * (w - 2) + "╯", border)
        # click area for focusing input
        self.clickables.append((y, y + panel_h - 1, x, x + w - 1, "input"))
        # status / hint line above the log block
        hint_y = hint_y if hint_y is not None else y - 1
        if hint_y >= 0:
            if self._status_msg and time.time() < self._status_until:
                msg = self._status_msg
                style = "ok" if "Готово" in msg else ("err" if "Ошибка" in msg or "ошибк" in msg.lower() else "dim")
                self._put(hint_y, 1, cell_slice(msg, 0, w - 3), self._attr(style))
            else:
                if self.busy:
                    frame = SPINNER[self._frame % len(SPINNER)]
                    elapsed = time.perf_counter() - self.busy_start
                    live = self.ops[self.current_op]["text"] if self.current_op is not None and self.current_op < len(self.ops) else "Генерация ответа"
                    self._put(hint_y, 1, f"{frame} {live} · {elapsed:.1f} с · STOP или Ctrl+C — остановить", self._attr("warn"))
                else:
                    self._put(hint_y, 1, "Enter — отправить · Shift+Enter — новая строка · Tab — чат · /help", self._attr("dim"))

    def _cursor_pos(self, h: int, w: int) -> tuple[int, int]:
        input_lines = max(1, len(self.editor.lines))
        visible = min(6, input_lines)
        panel_y = h - (visible + 3) - (1 if self.log_collapsed else min(len(self.ops) + 2, 8))
        if panel_y < 0:
            panel_y = 0
        row_in_view = self.editor.row - self.editor.scroll
        line = self.editor.lines[self.editor.row]
        col_cells = display_width(line[: self.editor.col])
        inner_w = w - 4
        start_cells = 0
        if col_cells > inner_w:
            start_cells = col_cells - inner_w + 1
        cx = 2 + col_cells - start_cells
        cy = panel_y + 1 + row_in_view
        return min(h - 1, max(0, cy)), min(w - 2, max(0, cx))

    def _style_attr(self, style: str) -> int:
        if style == "user":
            return self._attr("hl")
        if style == "accent":
            return self._attr("accent", curses.A_BOLD)
        if style == "dim":
            return self._attr("dim")
        if style == "code":
            return self._attr("ok")
        if style == "codetitle":
            return self._attr("accent")
        if style == "err":
            return self._attr("err")
        if style == "warn":
            return self._attr("warn")
        if style == "bold":
            return self._attr("fg", curses.A_BOLD)
        if style == "link":
            return self._attr("accent", curses.A_UNDERLINE)
        return self._attr("fg")

    def _chat_display(self, width: int) -> list[tuple[str, str]]:
        if not self.dirty_chat:
            return self._display
        out: list[tuple[str, str]] = []
        for msg in self.chat["messages"]:
            role = msg.get("role")
            content = msg.get("content", "")
            if role == "user":
                for i, line in enumerate(wrap_line(content, max(10, width - 3))):
                    out.append((("❯ " if i == 0 else "  ") + line, "user"))
                out.append(("", "fg"))
            elif role == "assistant":
                out.append(("◈ NanoCode", "accent"))
                if not content.strip():
                    if self.busy:
                        out.append(("  " + SPINNER[self._frame % len(SPINNER)] + " думает...", "warn"))
                    else:
                        out.append(("  ", "fg"))
                    continue
                out.extend(self._markdown_lines(content, max(10, width - 2)))
                out.append(("", "fg"))
            else:
                out.extend(wrap_line(content, max(10, width - 2)))
        self._display = out
        if not (self.busy and self.chat["messages"] and self.chat["messages"][-1].get("content", "") == ""):
            self.dirty_chat = False
        return out

    def _markdown_lines(self, content: str, width: int) -> list[tuple[str, str]]:
        lines: list[tuple[str, str]] = []
        in_code = False
        lang = ""
        for raw in content.split("\n"):
            if raw.strip().startswith("```"):
                if not in_code:
                    in_code = True
                    lang = raw.strip()[3:].strip()
                    lines.append((f"╭─ {lang or 'code'}" + "─" * max(0, min(width - 8 - len(lang), 30)), "codetitle"))
                else:
                    in_code = False
                    lines.append(("╰" + "─" * min(width - 2, 30), "dim"))
                continue
            if in_code:
                for part in wrap_line(raw, max(8, width - 4)):
                    lines.append(("│ " + part, "code"))
                continue
            # plain markdown
            text = raw
            if text.startswith("#"):
                text = text.lstrip("#").strip()
                for part in wrap_line(text, width):
                    lines.append(("  " + part, "bold"))
                continue
            text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
            text = re.sub(r"`([^`]+)`", r"\1", text)
            text = re.sub(r"^\s*[-*]\s+", "• ", text)
            for part in wrap_line(text, max(10, width - 2)):
                style = "link" if part.strip().startswith("http") else "fg"
                lines.append(("  " + part, style))
        return lines

    def _render_sidebar(self, h: int, w: int, left_w: int, right_w: int) -> None:
        stdscr = self.stdscr
        x0 = left_w
        acc = self._attr("accent")
        dim = self._attr("dim")
        fg = self._attr("fg")
        inner = right_w - 4
        # border box
        self._put(0, x0, "╭" + "─" * (right_w - 2) + "╮", acc)
        for y in range(1, h - 1):
            self._put(y, x0, "│", acc)
            self._put(y, x0 + right_w - 1, "│", acc)
        self._put(h - 1, x0, "╰" + "─" * (right_w - 2) + "╯", acc)
        self._put(0, x0 + 2, " NanoCode ", self._attr("plain"))
        y = 1
        info = self.sysinfo

        def section(label: str, detail_key: str, lines: list[tuple[str, str]]) -> None:
            nonlocal y
            if y >= h - 2:
                return
            top_y = y
            self._put(y, x0 + 2, label, acc)
            # clickable label + rows
            y += 1
            for text, style in lines:
                if y >= h - 2:
                    break
                wrapped = wrap_line(text, max(4, inner))[:2]
                for part in wrapped:
                    if y >= h - 2:
                        break
                    attr = {"fg": fg, "dim": dim, "ok": self._attr("ok"), "err": self._attr("err"),
                            "warn": self._attr("warn"), "bar": acc}[style]
                    self._put(y, x0 + 2, part, attr)
                    y += 1
            self.clickables.append((top_y, y - 1, x0 + 1, x0 + right_w - 2, f"detail:{detail_key}"))
            if y < h - 2:
                y += 1

        # MODEL
        model = self.model_name if self.model_name else "N/A"
        section("MODEL", "model", [(model, "fg")])
        # PROVIDER
        section("PROVIDER", "model", [(self.model_provider or "N/A", "fg")])
        # STATUS
        status = self.pool_state
        if self.busy:
            status = f"{SPINNER[self._frame % len(SPINNER)]} Работает"
        st_style = "ok" if "Online" in status else ("err" if "Offline" in status else "warn")
        section("STATUS", "model", [(status, st_style)])
        # TOKENS LEFT
        used = self._tokens_used()
        ctx = self.context_window
        tok_lines: list[tuple[str, str]] = []
        if ctx:
            left = max(0, ctx - used)
            pct = min(100, int(used / ctx * 100))
            bar_w = max(4, min(inner - 6, 16))
            filled = int(bar_w * pct / 100)
            tok_lines.append(("█" * filled + "░" * (bar_w - filled), "bar"))
            tok_lines.append((f"{pct}% · {left} left", "fg"))
            tok_lines.append((f"{used} / {ctx}", "dim"))
        else:
            tok_lines.append(("░" * 10 + " N/A", "dim"))
            tok_lines.append((f"used {used} · лимит N/A", "dim"))
        section("TOKENS LEFT", "tokens", tok_lines)
        # RAM
        if info["ram_total"] != "N/A":
            ram = f"▰ {info['ram_percent']}  {info['ram_used']} / {info['ram_total']}"
        else:
            ram = "N/A"
        section("RAM", "ram", [(ram, "fg")])
        # CPU
        section("CPU", "cpu", [(info["cpu_percent"], "fg")])
        # GPU
        gpu = info["gpu_name"] if info["gpu_name"] != "N/A" else "N/A"
        section("GPU", "gpu", [(gpu, "fg")])
        # DISK
        section("DISK", "disk", [(f"{info['disk_percent']}  {info['disk_used']} / {info['disk_total']}", "fg")])
        # footer hint
        if h - 2 > y:
            self._put(h - 2, x0 + 2, "Клик — подробнее", dim)

    # ------------------------------------------------------------- modals render
    def _modal_geom(self, h: int, w: int, want_w: int, want_h: int) -> tuple[int, int, int, int]:
        pane_w = int(w * 0.75) if w >= 64 else w
        bw = max(20, min(want_w, pane_w - 2))
        bh = max(4, min(want_h, h - 1))
        x = max(0, (pane_w - bw) // 2)
        y = max(0, (h - bh) // 2)
        return x, y, bw, bh

    def _box(self, y: int, x: int, h: int, w: int, title: str) -> None:
        acc = self._attr("accent")
        plain = self._attr("plain")
        for i in range(1, h - 1):
            self._put(y + i, x + 1, " " * max(0, w - 2), plain)
        self._put(y, x, "╭" + "─" * (w - 2) + "╮", acc)
        for i in range(1, h - 1):
            self._put(y + i, x, "│", acc)
            self._put(y + i, x + w - 1, "│", acc)
        self._put(y + h - 1, x, "╰" + "─" * (w - 2) + "╯", acc)
        self._put(y, x + 2, f" {title} ", self._attr("plain"))
        inner_w = w - 4
        self._put(y + 1, x + 2, "─" * inner_w, self._attr("dim"))

    def _render_modal(self, h: int, w: int) -> None:
        modal = self.modal
        if modal is None:
            return
        mtype = modal["type"]
        self._modal_clicks = []
        if mtype == "details":
            self._render_details(h, w)
            return
        if mtype in ("picker", "mounts"):
            self._render_picker(h, w)
            return
        if mtype == "files":
            self._render_files(h, w)
            return
        if mtype == "confirm":
            x, y, bw, bh = self._modal_geom(h, w, 60, 7)
            self._box(y, x, bh, bw, modal["title"])
            for i, line in enumerate(wrap_line(modal["text"], bw - 4)[:3]):
                self._put(y + 2 + i, x + 2, line, self._attr("fg"))
            self._put(y + bh - 2, x + 2, "Y — да   N / Esc — нет", self._attr("accent"))
            self._modal_clicks = [(y, y + bh - 1, x, x + bw - 1, "close")]
            return
        if mtype == "prompt":
            x, y, bw, bh = self._modal_geom(h, w, 66, 7)
            self._box(y, x, bh, bw, modal["title"])
            value = modal["value"]
            shown = ("•" * len(value)) if modal.get("secret") else value
            self._put(y + 2, x + 2, cell_slice(shown, 0, bw - 5), self._attr("fg"))
            self._put(y + 4, x + 2, "Enter — сохранить · Esc — отмена", self._attr("dim"))
            try:
                curses.curs_set(1)
                self.stdscr.move(y + 2, min(x + bw - 2, x + 2 + display_width(shown)))
            except curses.error:
                pass
            return
        if mtype == "settings":
            items = self._settings_items()
            x, y, bw, bh = self._modal_geom(h, w, 64, len(items) + 5)
            self._box(y, x, bh, bw, "Настройки")
            for i, (label, value) in enumerate(items):
                sel = i == modal.get("index", 0)
                attr = self._attr("hl") if sel else self._attr("fg")
                line = f"{'❯' if sel else ' '} {label:<22} {value}"
                self._put(y + 2 + i, x + 2, cell_slice(line, 0, bw - 4), attr)
                self._modal_clicks.append((y + 2 + i, y + 2 + i, x + 1, x + bw - 2, f"pick:{i}"))
            self._put(y + bh - 2, x + 2, "↑↓ выбор · Enter изменить · Esc закрыть", self._attr("dim"))
            return
        if mtype in ("models", "chats"):
            items = self._modal_list(mtype)
            title = "Выбор модели" if mtype == "models" else "История чатов"
            x, y, bw, bh = self._modal_geom(h, w, 72, 16)
            self._box(y, x, bh, bw, title)
            if mtype == "models" and not modal.get("loaded"):
                self._put(y + 2, x + 2, SPINNER[self._frame % len(SPINNER)] + " Загружаю модели…", self._attr("warn"))
            elif not items:
                self._put(y + 2, x + 2, "Список пуст", self._attr("dim"))
            else:
                list_h = bh - 4
                scroll = modal.get("scroll", 0)
                idx = modal.get("index", 0)
                if idx < scroll:
                    scroll = idx
                elif idx >= scroll + list_h:
                    scroll = idx - list_h + 1
                modal["scroll"] = scroll
                for i in range(list_h):
                    n = scroll + i
                    if n >= len(items):
                        break
                    sel = n == idx
                    if mtype == "models":
                        key, label = items[n]
                        current = (key == "auto" and not self.cfg.selected_model) or key == self.cfg.selected_model
                        line = f"{'●' if current else '○'} {label}"
                    else:
                        chat = items[n]
                        current = chat["id"] == self.current_id
                        line = f"{'●' if current else '○'} {chat.get('title', 'Чат')}  ({len(chat['messages'])} сообщ.)"
                    attr = self._attr("hl") if sel else self._attr("fg")
                    self._put(y + 2 + i, x + 2, cell_slice(line, 0, bw - 4), attr)
                    self._modal_clicks.append((y + 2 + i, y + 2 + i, x + 1, x + bw - 2, f"pick:{n}"))
            hint = "↑↓ · Enter выбрать · Esc закрыть"
            if mtype == "chats":
                hint += " · Ctrl+N новый · d удалить"
            if mtype == "models" and modal.get("notes"):
                hint = (modal["notes"][0] + " · " + hint)[:bw - 4]
            self._put(y + bh - 2, x + 2, cell_slice(hint, 0, bw - 4), self._attr("dim"))
            return

    def _render_details(self, h: int, w: int) -> None:
        modal = self.modal
        key = modal.get("key", "model")
        info = self.sysinfo
        used = self._tokens_used()
        ctx = self.context_window
        if key == "model":
            title = "Модель и подключение"
            lines = [
                f"Модель:      {self.model_name or 'N/A'}",
                f"Провайдер:   {self.model_provider or 'N/A'}",
                f"Статус:      {self.pool_state}",
                f"Режим:       {self.mode}",
                f"API URL:     {self.cfg.openrouter_base}",
                f"Ключ:        {'задан (600)' if self.cfg.openrouter_api_key else 'не задан'}",
                f"Контекст:    {ctx if ctx else 'N/A'}",
                f"Ollama:      {self.cfg.ollama_base}",
                f"Поиск:       {self.cfg.search_provider}",
            ]
            if self.pool is not None:
                lines.append("")
                lines.append("Доступные маршруты пула:")
                for wk in self.pool.workers:
                    lines.append(f"  AI-{wk.slot + 1} {wk.title}: {wk.route.provider}:{wk.route.model}")
        elif key == "providers":
            title = "Дополнительные ИИ и GitHub"
            lines = [
                "Ключи (сохраняются в конфиг с правами 600):",
                f"  OpenRouter:  {'задан' if self.cfg.openrouter_api_key else 'нет'}",
                f"  Pollinations:{' задан' if self.cfg.pollinations_api_key else ' нет'}",
                f"  Groq:        {'задан' if self.cfg.groq_api_key else 'нет'}",
                f"  Gemini:      {'задан' if self.cfg.gemini_api_key else 'нет'}",
                f"  Mistral:     {'задан' if self.cfg.mistral_api_key else 'нет'}",
                f"  Cerebras:    {'задан' if self.cfg.cerebras_api_key else 'нет'}",
                f"  GitHub:      {'задан' if self.cfg.github_token else 'нет'}",
                "",
                "Подключить из терминала:",
                "  nanocode key openrouter | pollinations | groq | gemini | mistral | cerebras | github",
                "  GitHub-токен также включает GitHub Models.",
                "",
                "Пул: 10 ИИ-ролей, до 10 разных бесплатных моделей.",
                "Локальный Ollama и Pollinations без ключа включаются сами.",
            ]
        elif key == "tokens":
            title = "TOKENS LEFT · контекстное окно"
            left = max(0, ctx - used) if ctx else None
            lines = [
                "Оценка по текущему диалогу (1 токен ≈ 4 символа).",
                f"Использовано:  {used} токенов",
                f"Лимит модели:  {ctx if ctx else 'N/A'}",
                f"Осталось:      {left if left is not None else 'N/A'}",
            ]
            if ctx and used:
                lines.append(f"Заполнено:     {min(100, int(used / ctx * 100))}%")
            if not ctx:
                lines.append("")
                lines.append("Лимит недоступен: данные о модели не получены.")
        elif key == "ram":
            title = "RAM · оперативная память"
            lines = [
                f"Использовано: {info['ram_used']}",
                f"Свободно:     {info['ram_free']}",
                f"Всего:        {info['ram_total']}",
                f"Загрузка:     {info['ram_percent']}",
            ]
        elif key == "cpu":
            title = "CPU · процессор"
            lines = [
                f"Процессор: {info['cpu_name']}",
                f"Загрузка:  {info['cpu_percent']} (load {info['cpu_load']})",
                f"Ядра:      {info['cpu_cores']}",
                f"Потоки:    {info['cpu_threads']}",
                f"Частота:   {info['cpu_freq']}",
            ]
        elif key == "gpu":
            title = "GPU · видеокарта"
            lines = [
                f"Видеокарта: {info['gpu_name']}",
                f"Загрузка:   {info['gpu_util']}",
                f"VRAM:       {info['gpu_vram']}",
                f"Температура:{info['gpu_temp']}",
            ]
            if info["gpu_name"] == "N/A":
                lines.append("")
                lines.append("nvidia-smi не найден или GPU недоступен.")
        elif key == "disk":
            title = "DISK · диск"
            lines = [
                f"Точка:     {info['disk_mount']}",
                f"Занято:    {info['disk_used']}",
                f"Свободно:  {info['disk_free']}",
                f"Всего:     {info['disk_total']}",
                f"Заполнено: {info['disk_percent']}",
                "",
                f"Система: {info['os']} · {info['host']} · {info['kernel']}",
            ]
        elif key == "hotkeys":
            title = "Горячие клавиши"
            lines = [
                "Enter        отправить сообщение",
                "Shift+Enter  новая строка (также Ctrl+J)",
                "Tab          переключить фокус чат/ввод",
                "↑↓ PgUp PgDn прокрутка чата (вне ввода)",
                "Ctrl+C       остановить операцию / выход",
                "Ctrl+Y       копировать последний блок кода",
                "Ctrl+N       новый чат",
                "Ctrl+F       настройки",
                "Ctrl+H       скрытые файлы в меню выбора",
                "Ctrl+L       перейти к корню / в меню выбора",
                "F5           STOP генерации",
                "F10          выход",
                "Ctrl+D       выход",
            ]
        else:
            title = "Подробности"
            lines = ["N/A"]
        max_lines = max(4, h - 8)
        total = len(lines)
        scroll = min(modal.get("scroll", 0), max(0, total - max_lines))
        modal["scroll"] = scroll
        x, y, bw, bh = self._modal_geom(h, w, 72, max_lines + 4)
        max_lines = max(1, bh - 4)
        self._box(y, x, bh, bw, title)
        for i, line in enumerate(lines[scroll:scroll + max_lines]):
            self._put(y + 2 + i, x + 2, cell_slice(line, 0, bw - 4), self._attr("fg"))
        self._put(y + bh - 2, x + 2, "Esc / Enter / клик — закрыть · ↑↓ прокрутка", self._attr("dim"))
        self._modal_clicks = [(y, y + bh - 1, x, x + bw - 1, "close")]

    def _render_picker(self, h: int, w: int) -> None:
        modal = self.modal
        if modal.get("entries") is None:
            modal["entries"] = self._picker_entries(modal)
        entries = modal["entries"]
        path = modal.get("path", Path("/"))
        x, y, bw, bh = self._modal_geom(h, w, 76, max(10, h - 4))
        title = "Выбор папки проекта" if modal["type"] == "picker" else "Диски и накопители"
        self._box(y, x, bh, bw, title)
        last = modal.get("offer_last")
        if modal["type"] == "picker":
            self._put(y + 1, x + 2, cell_slice(f" {path}", 0, bw - 4), self._attr("accent"))
        list_y0 = y + 2
        list_h = bh - 6
        modal["_list_y0"] = list_y0
        modal["_list_y1"] = list_y0 + list_h - 1
        idx = modal.get("index", 0)
        if entries:
            idx = max(0, min(idx, len(entries) - 1))
        modal["index"] = idx
        scroll = modal.get("scroll", 0)
        if idx < scroll:
            scroll = idx
        elif idx >= scroll + list_h:
            scroll = idx - list_h + 1
        modal["scroll"] = scroll
        for i in range(list_h):
            n = scroll + i
            if n >= len(entries):
                break
            kind, label, _value = entries[n]
            sel = n == idx
            prefix = {"dir": "▸ ", "file": "  ", "up": "↑ ", "root": "⌂ ", "mount": "⛁ ",
                      "select": "✓ ", "last": "↻ ", "selectfile": "✓ "}.get(kind, "  ")
            attr = self._attr("hl") if sel else (self._attr("accent") if kind in ("dir", "select", "last", "mount") else self._attr("fg"))
            self._put(list_y0 + i, x + 2, cell_slice(prefix + label, 0, bw - 4), attr)
        if len(entries) > list_h:
            self._put(list_y0 + list_h - 1, x + bw - 14, f"{idx + 1}/{len(entries)}", self._attr("dim"))
        hint = "↑↓ выбор · → открыть · ← назад · Enter выбрать · Ctrl+L корень · Ctrl+H скрытые · Esc"
        self._put(y + bh - 2, x + 2, cell_slice(hint, 0, bw - 4), self._attr("dim"))

    def _render_files(self, h: int, w: int) -> None:
        modal = self.modal
        if modal.get("entries") is None:
            modal["entries"] = self._picker_entries(modal)
        entries = modal["entries"]
        x, y, bw, bh = self._modal_geom(h, w, 70, 16)
        self._box(y, x, bh, bw, f"Файлы проекта: {self.workspace.root}")
        list_h = bh - 4
        modal["_list_y0"] = y + 2
        modal["_list_y1"] = y + 2 + list_h - 1
        idx = max(0, min(modal.get("index", 0), max(0, len(entries) - 1)))
        modal["index"] = idx
        scroll = modal.get("scroll", 0)
        if idx < scroll:
            scroll = idx
        elif idx >= scroll + list_h:
            scroll = idx - list_h + 1
        modal["scroll"] = scroll
        for i in range(list_h):
            n = scroll + i
            if n >= len(entries):
                break
            kind, label, _value = entries[n]
            marker = "▸ " if kind == "dir" else "  "
            attr = self._attr("hl") if n == idx else self._attr("fg")
            self._put(y + 2 + i, x + 2, cell_slice(marker + label, 0, bw - 4), attr)
        self._put(y + bh - 2, x + 2, "↑↓ · → открыть · ← назад · Enter вставить /read · Esc закрыть", self._attr("dim"))


HELP_TEXT = """**Команды NanoCode**

- `/new`, `/chats`, `/rename <имя>`, `/del`, `/clear` — чаты
- `/model` — выбрать модель и провайдера, `/settings` — настройки (включая токены)
- `/search <запрос>` — веб-поиск с источниками
- Просто напишите обычными словами «создай игру змейка» — ИИ создаст файлы в папке проекта
- `/build <запрос>` — то же явно: создать или изменить проект через ИИ
- `/ls [папка]`, `/tree [глубина]`, `/read <файл>`, `/find <текст>` — файлы проекта
- `/create <файл> <описание>`, `/edit <файл> <инструкция>` — создать/изменить файл через ИИ
- `/mkdir <папка>`, `/mv <файл> <новое>`, `/rm <файл>` — папки, переименование, удаление
- `/run <команда>` — выполнить команду Linux (опасные — с подтверждением)
- `/test` — запустить тесты проекта
- `/pkg <имя>` — скачать и установить пакет (pacman, pkg в Termux, apt, dnf…); `/pkg pip <имя>`, `/pkg npm <имя>`
- `/gh` — GitHub: `/gh token`, `/gh status`, `/gh repos`, `/gh commits <репо>`, `/gh push <репо> <сообщение>`, `/gh branch`, `/gh pr`, `/gh create-repo`
- `/copy` — скопировать последний блок кода
- `/status`, `/exit`

**Файлы проекта:** при выборе папки ИИ может читать, создавать, изменять и удалять файлы только внутри неё. Созданные файлы видны в чате и в папке.

**Клавиши:** Enter — отправить · Shift+Enter — строка · Tab — чат/ввод · Ctrl+C — стоп · Ctrl+Y — копировать код · Ctrl+N — новый чат · Ctrl+F — настройки · F5 — STOP.

**Лог:** клик по EXECUTION LOG сворачивает/разворачивает журнал.
"""


def run_tui(cfg: Config | None = None, workspace: str | None = None) -> int:
    cfg = cfg or load_config()
    return NanoTUI(cfg, workspace).run()
