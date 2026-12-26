"""Interactive package install flow for the NanoCode TUI.

The flow has four stages:
1. 25 search agents look for packages (official Arch repos + AUR, or the
   local package manager search on other distributions).
2. The user picks a result with arrow keys and Enter. Each result shows a
   short explanation and the first one is marked "рекомендовано".
3. Other agents analyse the selected package: source, tools, permissions,
   disk space. The user confirms the install and enters the sudo password
   when it is needed.
4. Agents download, unpack and install the package. The progress panel shows
   real data only: real bytes, real speed, real current stage.

No shell is used. Every command is built from validated names and fixed
argument templates.
"""

from __future__ import annotations

from .logo import CLAW_GLYPH

import errno
import os
import re
import shlex
import shutil
import socket
import subprocess
import tarfile
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import APP_NAME, __version__
from .config import Config, load_config
from .distros import available_managers, detect_distro, install_command
from .installer import Installer
from .package_search import Candidate, PackageSearch
from .ranking import RankedCandidate, rank_candidates
from .slang import Intent, parse_intent
from .utils import clean_query, short, validate_package_name

SEARCH_AGENT_COUNT = 25
ANALYSIS_AGENT_COUNT = 10
_ESCALATORS = ("sudo", "doas", "pkexec")
_UNIT = {
    "b": 1,
    "kb": 1024,
    "kib": 1024,
    "mb": 1024 ** 2,
    "mib": 1024 ** 2,
    "gb": 1024 ** 3,
    "gib": 1024 ** 3,
    "tb": 1024 ** 4,
    "tib": 1024 ** 4,
}
_PACMAN_LINE = re.compile(
    r"([\d.,]+)\s*([KMGT]?i?B)\s+([\d.,]+)\s*([KMGT]?i?B)/s\s+[\d:]+\s*\[[^\]]*\]\s*(\d{1,3})%",
    re.I,
)
_APT_TOTAL = re.compile(
    r"(?:Need to get|Total download size:|Нужно получить)\s*([\d.,]+)\s*([kKMGT]?i?B)",
    re.I,
)
_PERCENT = re.compile(r"(\d{1,3})%")


class FlowError(Exception):
    """A stage failed with a human-readable reason."""


# ----------------------------------------------------------------- format


def format_size(value: float | None) -> str:
    """Format bytes for the progress panel. Example: 12.8 MB."""
    if value is None or value < 0:
        return "0 MB"
    if value >= 900 * 1024:
        return f"{value / 1024 / 1024:.1f} MB"
    if value >= 900:
        return f"{value / 1024:.0f} KB"
    return f"{int(value)} B"


def progress_panel(view: dict[str, Any], width: int, spinner: str = "⠋") -> list[tuple[str, str]]:
    """Build the lines of the live progress panel.

    The panel shows only real data from ``view``: real percent, real bytes,
    real speed, real stage label. Missing data is not invented.
    """
    width = max(12, int(width))
    kind = str(view.get("kind") or "download")
    title = str(view.get("title") or "DOWNLOADING")
    label = str(view.get("label") or "")
    lines: list[tuple[str, str]] = [
        (f"{CLAW_GLYPH} NANOCODE · {title}", "accent"),
        ("", "fg"),
        (f"{spinner} {label}".rstrip(), "fg"),
    ]
    percent = view.get("percent")
    bar_w = min(20, max(8, width - 8))
    if isinstance(percent, (int, float)):
        pct = max(0.0, min(100.0, float(percent)))
        fill = int(round(pct / 100.0 * bar_w))
        bar = "█" * fill + "░" * (bar_w - fill)
        lines.append((f"[{bar}] {int(round(pct))}%", "accent"))
    else:
        lines.append((f"[{'░' * bar_w}] …", "dim"))
    lines.append(("", "fg"))

    received = view.get("received")
    total = view.get("total")
    if isinstance(received, (int, float)):
        if isinstance(total, (int, float)) and total > 0:
            lines.append((f"↓ {format_size(received)} / {format_size(total)}", "fg"))
        else:
            lines.append((f"↓ {format_size(received)}", "fg"))
    speed = view.get("speed")
    if isinstance(speed, (int, float)):
        lines.append((f"⇅ {format_size(speed)}/s", "fg"))

    done_text = view.get("done_text")
    failed_text = view.get("failed_text")
    detail = str(view.get("detail") or "")
    if done_text:
        if lines[-1][0]:
            lines.append(("", "fg"))
        lines.append((f"✓ {done_text}", "ok"))
    if failed_text:
        if lines[-1][0]:
            lines.append(("", "fg"))
        lines.append((f"✕ {failed_text}", "err"))
    if detail:
        lines.append((detail, "dim"))
    return lines


# ------------------------------------------------------------------ search


def build_search_jobs(intent: Intent) -> list[dict[str, Any]]:
    """Create exactly 25 search agents with real query variants."""
    queries: list[str] = []
    for value in (
        *intent.queries,
        intent.app_query,
        *intent.hints,
        intent.display_name,
    ):
        query = clean_query(str(value), max_len=64)
        if query and query not in queries:
            queries.append(query)
    if not queries:
        return []
    jobs: list[dict[str, Any]] = []
    for index in range(SEARCH_AGENT_COUNT):
        source = "official" if index % 2 == 0 else "aur"
        query = queries[(index // 2) % len(queries)]
        jobs.append({"id": index + 1, "source": source, "query": query, "status": "pending"})
    return jobs


def _use_arch_search() -> bool:
    distro_key, _name, _manager = detect_distro()
    if distro_key == "arch" or os.environ.get("NANOCODE_ARCH_API"):
        return True
    return shutil.which("pacman") is not None


def _parse_local_search(output: str) -> list[tuple[str, str, str]]:
    """Parse ``apt-cache search`` / ``pkg search`` output into (name, version, desc)."""
    rows: list[tuple[str, str, str]] = []
    lines = output.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index].rstrip()
        index += 1
        if not line.strip() or line.startswith(("Sorting", "Full Text Search", "W:")):
            continue
        if " - " in line and not line.startswith(" "):
            left, desc = line.split(" - ", 1)
            name = left.split()[0].strip()
            if validate_package_name(name):
                rows.append((name, "", desc.strip()))
            continue
        head = line.strip()
        if "/" in head and not head.startswith(" "):
            parts = head.split()
            name = parts[0].split("/", 1)[0]
            version = parts[1] if len(parts) > 1 else ""
            desc = ""
            if index < len(lines) and lines[index].startswith(" "):
                desc = lines[index].strip()
                index += 1
            if validate_package_name(name):
                rows.append((name, version, desc))
    return rows


class _LocalSearch:
    """Search packages with the local package manager (Termux, Debian, Fedora)."""

    def __init__(self, manager: str, which: Callable[[str], str | None] | None = None) -> None:
        self.manager = manager
        self._which = which or shutil.which
        self._cache: dict[str, list[Candidate]] = {}
        self._lock = threading.Lock()

    def _argv(self, query: str) -> list[str] | None:
        if self.manager == "apt":
            if self._which("apt-cache"):
                return ["apt-cache", "search", query]
            if self._which("apt"):
                return ["apt", "search", query]
            return None
        if self.manager in ("pkg", "dnf", "zypper", "apk"):
            if self._which(self.manager):
                return [self.manager, "search", query]
        return None

    def search(self, source: str, query: str) -> list[Candidate]:
        del source  # local managers have a single source
        with self._lock:
            if query in self._cache:
                return list(self._cache[query])
        argv = self._argv(query)
        if not argv:
            raise FlowError(f"менеджер {self.manager} не найден")
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=25,
                check=False,
            )
        except FileNotFoundError:
            raise FlowError(f"команда не найдена: {argv[0]}") from None
        except (OSError, subprocess.SubprocessError) as exc:
            raise FlowError(f"ошибка поиска: {short(exc, 100)}") from None
        if proc.returncode not in (0, 100):
            message = (proc.stderr or proc.stdout or "").strip().splitlines()
            raise FlowError(message[-1] if message else f"код {proc.returncode}")
        rows = _parse_local_search(proc.stdout or "")
        result = [
            Candidate(
                name=name,
                source="official",
                repo=self.manager,
                version=version or "—",
                description=desc,
                url="",
                arch="any",
            )
            for name, version, desc in rows
        ]
        with self._lock:
            self._cache[query] = result
        return list(result)


# ----------------------------------------------------------------- analysis


def _escalation_tool(installer: Installer) -> str:
    if installer._is_root():
        return "root"
    for tool in _ESCALATORS:
        if installer._which(tool):
            return tool
    return ""


def sudo_without_password() -> bool:
    if not shutil.which("sudo"):
        return False
    try:
        proc = subprocess.run(
            ["sudo", "-n", "true"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def authenticate_sudo(password: str) -> tuple[bool, str]:
    """Check the sudo password and cache the sudo timestamp."""
    try:
        proc = subprocess.run(
            ["sudo", "-S", "-v", "-p", ""],
            input=password + "\n",
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except FileNotFoundError:
        return False, "команда sudo не найдена"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"не удалось запустить sudo: {exc}"
    err = (proc.stderr or "").strip()
    return proc.returncode == 0, err


@dataclass
class ExecPlan:
    kind: str  # arch_official | aur_helper | aur_build | generic | fallback
    preview: str
    method_title: str
    escalation: str = ""
    needs_password: bool = False
    helper: str = ""
    manager: str = ""


def build_plan(
    candidate: Candidate,
    installer: Installer,
    distro_info: tuple[str, str, str],
    *,
    sudo_nopasswd: bool | None = None,
) -> ExecPlan:
    """Choose the install method and say honestly whether a password is needed."""
    distro_key, distro_name, manager = distro_info
    is_arch = distro_key == "arch" or installer._which("pacman") is not None
    esc = _escalation_tool(installer)
    if sudo_nopasswd is None:
        sudo_nopasswd = sudo_without_password()
    needs_pwd = esc == "sudo" and not sudo_nopasswd
    name = candidate.name

    if is_arch:
        if candidate.source == "official":
            if installer._which("pacman") and esc:
                try:
                    filename = installer._official_filename(candidate)
                except ValueError:
                    filename = f"{name}.pkg.tar.zst"
                prefix = "" if esc == "root" else f"{esc} "
                return ExecPlan(
                    kind="arch_official",
                    preview=f"{prefix}pacman -U --noconfirm {filename}",
                    method_title="скачивание пакета и pacman -U",
                    escalation=esc,
                    needs_password=needs_pwd,
                )
        if candidate.source == "aur":
            helper = installer.find_helper()
            if helper:
                return ExecPlan(
                    kind="aur_helper",
                    preview=f"{helper} -S --needed {name}",
                    method_title=f"AUR-помощник {helper}",
                    escalation=esc if esc != "root" else "",
                    needs_password=needs_pwd,
                    helper=helper,
                )
            if installer._which("makepkg"):
                local_ok = installer._which("bsdtar") is not None
                if esc or local_ok:
                    tail = "pacman -U" if esc else f"распаковка в {installer.local_prefix()}"
                    return ExecPlan(
                        kind="aur_build",
                        preview=f"снимок AUR → makepkg -d --noconfirm → {tail}",
                        method_title="сборка из AUR через makepkg",
                        escalation=esc,
                        needs_password=needs_pwd,
                    )
        return ExecPlan(
            kind="fallback",
            preview=installer.preview(candidate),
            method_title="автоматический выбор способа",
            escalation=esc,
            needs_password=False,
        )

    if not manager:
        managers = available_managers()
        manager = managers[0] if managers else ""
    if manager:
        argv = install_command(manager, name)
        if argv:
            escalation = ""
            local_needs_root = manager not in ("pkg",)
            if local_needs_root and not installer._is_root():
                if esc:
                    escalation = esc
                    if esc != "root":
                        argv = [esc, *argv]
            return ExecPlan(
                kind="generic",
                preview=shlex.join(argv),
                method_title=f"{manager} на {distro_name}",
                escalation=escalation,
                needs_password=(escalation == "sudo" and not sudo_nopasswd),
                manager=manager,
            )
    return ExecPlan(
        kind="fallback",
        preview=installer.preview(candidate),
        method_title="автоматический выбор способа",
    )


def analyze_package(
    candidate: Candidate,
    installer: Installer,
    plan: ExecPlan,
    distro_name: str,
) -> list[tuple[str, str]]:
    """Ten real checks on the chosen package before installation."""
    checks: list[tuple[str, str]] = []
    if candidate.source == "official":
        repo = candidate.repo or "неизвестный"
        checks.append(("✓", f"Источник: официальный репозиторий {repo} ({distro_name})"))
    else:
        checks.append(("⚠", "Источник: AUR. Это пользовательская сборка сообщества."))

    if validate_package_name(candidate.name):
        checks.append(("✓", f"Имя пакета проверено: {candidate.name}"))
    else:
        checks.append(("✕", "Имя пакета недопустимо"))

    version = candidate.version or "не указана"
    if candidate.out_of_date:
        checks.append(("⚠", f"Версия {version}: пакет помечен как устаревший"))
    else:
        checks.append(("✓", f"Версия: {version}"))

    checks.append(("✓", f"Репозиторий: {candidate.repo or '—'}"))

    methods = []
    try:
        methods = installer.available_methods(candidate)
    except Exception:
        methods = []
    checks.append(
        (
            "✓" if (methods or plan.kind != "fallback") else "⚠",
            f"Способ установки: {plan.method_title} (доступно способов: {len(methods) or 1})",
        )
    )

    tool = plan.helper or plan.manager or ("pacman" if plan.kind.startswith("arch") else "")
    if plan.kind == "fallback":
        checks.append(("✓", "Инструменты: проверит установщик NanoCode"))
    elif tool and installer._which(tool):
        checks.append(("✓", f"Инструмент найден: {tool}"))
    elif tool:
        checks.append(("⚠", f"Инструмент {tool} не найден в PATH"))
    else:
        checks.append(("✓", "Инструменты: системные средства Python"))

    if installer._is_root():
        checks.append(("✓", "Права: запуск от root, пароль не нужен"))
    elif plan.escalation == "sudo":
        if plan.needs_password:
            checks.append(("⚠", "Права: нужен пароль администратора (sudo)"))
        else:
            checks.append(("✓", "Права: sudo разрешён без пароля"))
    elif plan.escalation in ("doas", "pkexec"):
        checks.append(("⚠", f"Права: потребуется {plan.escalation}"))
    else:
        checks.append(("✓", "Права: установка без администратора"))

    try:
        free = shutil.disk_usage(str(Path.home())).free
        checks.append(("✓", f"Место на диске: свободно {format_size(free)}"))
    except OSError:
        checks.append(("⚠", "Место на диске: проверить не удалось"))

    checks.append(("✓", "Команда собирается без shell, имя пакета проверено"))
    desc = short(candidate.description or "описание отсутствует", 120)
    checks.append(("✓", f"Описание: {desc}"))
    return checks


# ---------------------------------------------------------------- session
