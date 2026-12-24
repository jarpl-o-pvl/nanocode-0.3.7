"""Safe package installation: pacman, AUR helpers, makepkg and curl downloads.

AI models never generate shell commands. This module builds argv arrays from
validated package names and fixed source templates, then runs them without a
shell. The user must confirm before execution.

NanoCode has 17 install methods. It picks the first method that works on this
machine and automatically tries the next available method when rights or
tools are missing, or when a method fails.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import quote

from .package_search import Candidate
from .utils import validate_package_name
from .distros import detect_distro, install_command

ARCH_MIRROR = "https://geo.mirror.pkgbuild.com"
AUR_WEB = "https://aur.archlinux.org"
AUR_SNAPSHOT = f"{AUR_WEB}/cgit/aur.git/snapshot"
_REPO_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_ARCH_RE = re.compile(r"^[a-z0-9_]{1,20}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9._+~:-]{1,80}$")
_MAX_SNAPSHOT_BYTES = 50_000_000
_ESCALATORS = ("sudo", "doas", "pkexec")


@dataclass(frozen=True)
class InstallMethod:
    """One fixed way to install a package."""

    id: str
    title: str
    kind: str
    sources: tuple[str, ...]
    tool: str = ""
    root: str = "any"  # any | root | user


@dataclass(frozen=True)
class Step:
    """One argv call in an install plan. No shell is used."""

    argv: tuple[str, ...]
    cwd: str | None = None

    def display(self) -> str:
        text = shlex.join(self.argv)
        if self.cwd:
            return f"cd {shlex.quote(self.cwd)} && {text}"
        return text


@dataclass
class InstallResult:
    ok: bool
    command: list[str]
    returncode: int | None
    message: str
    verified: bool | None = None
    method: str = ""
    attempts: list[str] = field(default_factory=list)


# Order matters: the first available method is the default.
INSTALL_METHODS: tuple[InstallMethod, ...] = (
    InstallMethod("pacman-root", "pacman от root", "pacman", ("official",), "pacman", "root"),
    InstallMethod("pacman-sudo", "pacman через sudo", "pacman", ("official",), "sudo", "user"),
    InstallMethod("pacman-doas", "pacman через doas", "pacman", ("official",), "doas", "user"),
    InstallMethod("pacman-pkexec", "pacman через pkexec", "pacman", ("official",), "pkexec", "user"),
    InstallMethod("helper-yay", "AUR-помощник yay", "helper", ("official", "aur"), "yay", "user"),
    InstallMethod("helper-paru", "AUR-помощник paru", "helper", ("official", "aur"), "paru", "user"),
    InstallMethod("helper-pikaur", "AUR-помощник pikaur", "helper", ("official", "aur"), "pikaur", "user"),
    InstallMethod("helper-trizen", "AUR-помощник trizen", "helper", ("official", "aur"), "trizen", "user"),
    InstallMethod("helper-pacaur", "AUR-помощник pacaur", "helper", ("official", "aur"), "pacaur", "user"),
    InstallMethod(
        "curl-pacman",
        "Скачать пакет через curl и установить через pacman -U",
        "curl-pacman",
        ("official",),
    ),
    InstallMethod(
        "curl-extract",
        "Скачать пакет через curl и распаковать в ~/.local без root",
        "curl-extract",
        ("official",),
    ),
    InstallMethod(
        "git-makepkg-sudo",
        "git clone AUR и makepkg -si",
        "git-makepkg-sudo",
        ("aur",),
        "git",
        "user",
    ),
    InstallMethod(
        "curl-makepkg-sudo",
        "Снимок AUR через curl и makepkg -si",
        "curl-makepkg-sudo",
        ("aur",),
        root="user",
    ),
    InstallMethod(
        "git-makepkg-pacman",
        "git clone AUR, makepkg -d и pacman -U",
        "git-makepkg-pacman",
        ("aur",),
        "git",
        "user",
    ),
    InstallMethod(
        "curl-makepkg-pacman",
        "Снимок AUR через curl, makepkg -d и pacman -U",
        "curl-makepkg-pacman",
        ("aur",),
        root="user",
    ),
    InstallMethod(
        "git-makepkg-local",
        "git clone AUR, makepkg -d и распаковка в ~/.local без root",
        "git-makepkg-local",
        ("aur",),
        "git",
        "user",
    ),
    InstallMethod(
        "curl-makepkg-local",
        "Снимок AUR через curl, makepkg -d и распаковка в ~/.local без root",
        "curl-makepkg-local",
        ("aur",),
        root="user",
    ),
)

HELPER_NAMES: tuple[str, ...] = tuple(
    method.tool for method in INSTALL_METHODS if method.kind == "helper"
)


def methods_for(source: str) -> list[InstallMethod]:
    """Return the methods for one package source in priority order."""
    return [method for method in INSTALL_METHODS if source in method.sources]


class Installer:
    """Build, check and execute install commands for Arch Linux."""

    def __init__(
        self,
        *,
        run: Callable[..., object] | None = None,
        which: Callable[[str], str | None] | None = None,
        geteuid: Callable[[], int] | None = None,
        verify: Callable[[str], bool | None] | None = None,
        fetch: Callable[[str, Path], tuple[bool, str]] | None = None,
        pacman: str = "pacman",
        local_prefix: str | Path | None = None,
        cache_dir: str | Path | None = None,
    ) -> None:
        self._run = run or subprocess.run
        self._which = which or shutil.which
        self._geteuid = geteuid or (lambda: os.geteuid() if hasattr(os, "geteuid") else 1)
        self._verify = verify or self._verify_pacman
        self._fetch_custom = fetch
        self.pacman = pacman
        self._local_prefix = local_prefix
        self._cache_dir = cache_dir

    # ----------------------------------------------------------- environment
    def _is_root(self) -> bool:
        try:
            return self._geteuid() == 0
        except OSError:
            return False

    def _downloader(self) -> str | None:
        for tool in ("curl", "wget"):
            if self._which(tool):
                return tool
        return None

    def _escalators(self) -> list[str]:
        if self._is_root():
            return ["root"]
        return [tool for tool in _ESCALATORS if self._which(tool)]

    def _escalator_prefix(self) -> list[str]:
        tools = self._escalators()
        if not tools:
            return ["sudo"]  # preview only; real execution checks availability
        if tools[0] == "root":
            return []
        return [tools[0]]

    def find_helper(self) -> str | None:
        for helper in HELPER_NAMES:
            if self._which(helper):
                return helper
        return None

    def local_prefix(self) -> Path:
        if self._local_prefix is not None:
            return Path(self._local_prefix)
        env = os.environ.get("NANOCODE_LOCAL_PREFIX")
        if env and env.strip():
            return Path(env.strip())
        return Path.home() / ".local"

    def _cache_path(self) -> Path:
        if self._cache_dir is not None:
            base = Path(self._cache_dir)
        else:
            env = os.environ.get("NANOCODE_CACHE_DIR")
            if env and env.strip():
                base = Path(env.strip())
            else:
                base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "nanocode"
        base.mkdir(parents=True, exist_ok=True)
        return base

    # ------------------------------------------------------------- validation
    def _validate(self, candidate: Candidate) -> None:
        if candidate.source not in ("official", "aur"):
            raise ValueError("неизвестный источник пакета")
        if not validate_package_name(candidate.name):
            raise ValueError("недопустимое имя пакета")

    def _official_filename(self, candidate: Candidate) -> str:
        version = str(candidate.version or "").split(":", 1)[-1]
        if not (
            _REPO_RE.fullmatch(str(candidate.repo or ""))
            and _ARCH_RE.fullmatch(str(candidate.arch or ""))
            and _VERSION_RE.fullmatch(version)
        ):
            raise ValueError("недопустимые данные пакета для скачивания")
        return f"{candidate.name}-{version}-{candidate.arch}.pkg.tar.zst"

    def _official_url(self, candidate: Candidate) -> str:
        filename = self._official_filename(candidate)
        return (
            f"{ARCH_MIRROR}/{candidate.repo}/os/{candidate.arch}/"
            f"{quote(filename, safe='._+-~')}"
        )

    def _snapshot_url(self, candidate: Candidate) -> str:
        return f"{AUR_SNAPSHOT}/{quote(candidate.name, safe='')}.tar.gz"

    def _git_url(self, candidate: Candidate) -> str:
        return f"{AUR_WEB}/{quote(candidate.name, safe='')}.git"

    # ------------------------------------------------------------ availability
    def _method_status(self, candidate: Candidate, method: InstallMethod) -> tuple[bool, str]:
        """Check one method without changing the system."""
        if candidate.source not in method.sources:
            return False, "источник не подходит"

        if method.kind == "pacman":
            if method.root == "root" and not self._is_root():
                return False, "нужен root"
            if method.root == "user" and self._is_root():
                return False, "нужен обычный пользователь, не root"
            if not self._which(self.pacman):
                return False, "не найден pacman"
            if method.tool != "pacman":
                if not self._which(method.tool):
                    return False, f"не найден {method.tool}"
                return True, f"pacman и {method.tool} готовы"
            return True, "pacman готов"

        if method.kind == "helper":
            if self._is_root():
                return False, "AUR-помощник нельзя запускать от root"
            if not self._which(method.tool):
                return False, f"не найден {method.tool}"
            return True, f"{method.tool} готов"

        if method.kind == "curl-pacman":
            downloader = self._downloader()
            if not downloader:
                return False, "не найден curl или wget"
            if not self._which(self.pacman):
                return False, "не найден pacman"
            if not self._escalators():
                return False, "не найден sudo, doas или pkexec"
            return True, f"{downloader} и pacman готовы"

        if method.kind == "curl-extract":
            downloader = self._downloader()
            if not downloader:
                return False, "не найден curl или wget"
            if not self._which("bsdtar"):
                return False, "не найден bsdtar (пакет libarchive)"
            return True, f"{downloader} и bsdtar готовы"

        if method.kind.startswith(("git-makepkg-", "curl-makepkg-")):
            if self._is_root():
                return False, "makepkg нельзя запускать от root"
            if not self._which("makepkg"):
                return False, "не найден makepkg (пакет base-devel)"
            if method.kind.startswith("git-"):
                if not self._which("git"):
                    return False, "не найден git"
            else:
                downloader = self._downloader()
                if not downloader:
                    return False, "не найден curl или wget"
            suffix = method.kind.rsplit("-", 1)[-1]
            if suffix == "sudo":
                if not self._which("sudo"):
                    return False, "не найден sudo"
            elif suffix == "pacman":
                if not self._which(self.pacman):
                    return False, "не найден pacman"
                if not self._escalators():
                    return False, "не найден sudo, doas или pkexec"
            elif suffix == "local":
                if not self._which("bsdtar"):
                    return False, "не найден bsdtar (пакет libarchive)"
            return True, "инструменты makepkg готовы"

        return False, "неизвестный способ установки"

    def available_methods(self, candidate: Candidate) -> list[InstallMethod]:
        """Methods that can run on this machine right now, best first."""
        return [
            method
            for method in methods_for(candidate.source)
            if self._method_status(candidate, method)[0]
        ]

    def _default_method(self, candidate: Candidate) -> InstallMethod:
        """Preview method used when no tool is available (dry-run)."""
        table = {method.id: method for method in INSTALL_METHODS}
        if candidate.source == "official":
            return table["pacman-root" if self._is_root() else "pacman-sudo"]
        return table["helper-yay"]

    def describe_methods(self, source: str) -> list[tuple[InstallMethod, bool, str]]:
        """Return (method, available, reason) for diagnostics."""
        probe = Candidate(
            name="nanocode",
            source="official" if source == "official" else "aur",
            repo="extra" if source == "official" else "aur",
            version="1.0-1",
            description="",
            url="",
            arch="x86_64",
        )
        report = []
        for method in methods_for(source):
            ok, reason = self._method_status(probe, method)
            report.append((method, ok, reason))
        return report

    # ---------------------------------------------------------------- planning
    def _download_argv(self, url: str, dest: Path) -> list[str]:
        downloader = self._downloader() or "curl"
        if downloader == "wget":
            return ["wget", "-q", "-O", str(dest), url]
        return ["curl", "-fL", "--retry", "2", "-o", str(dest), url]

    def _snapshot_dest(self, candidate: Candidate) -> Path:
        return self._cache_path() / "downloads" / f"{candidate.name}.tar.gz"

    def _package_dest(self, candidate: Candidate) -> Path:
        return self._cache_path() / "downloads" / self._official_filename(candidate)

    def _snapshot_dir(self, candidate: Candidate) -> Path:
        return self._cache_path() / f"build-curl-{candidate.name}"

    def _git_dir(self, candidate: Candidate) -> Path:
        return self._cache_path() / f"build-git-{candidate.name}"

    def _plan_steps(self, candidate: Candidate, method: InstallMethod) -> list[Step]:
        """Exact argv plan for display and dry-run. No side effects."""
        self._validate(candidate)
        name = candidate.name
        if method.kind == "pacman":
            prefix = [] if method.root == "root" else [method.tool]
            return [
                Step(
                    tuple(
                        [*prefix, self.pacman, "-S", "--needed", "--noconfirm", name]
                    )
                )
            ]
        if method.kind == "helper":
            return [Step((method.tool, "-S", "--needed", name))]
        if method.kind == "curl-pacman":
            dest = self._package_dest(candidate)
            url = self._official_url(candidate)
            return [
                Step(tuple(self._download_argv(url, dest))),
                Step(
                    tuple(
                        [
                            *self._escalator_prefix(),
                            self.pacman,
                            "-U",
                            "--noconfirm",
                            str(dest),
                        ]
                    )
                ),
            ]
        if method.kind == "curl-extract":
            dest = self._package_dest(candidate)
            url = self._official_url(candidate)
            prefix = str(self.local_prefix())
            return [
                Step(tuple(self._download_argv(url, dest))),
                Step(("bsdtar", "-xf", str(dest), "-C", prefix, "--strip-components", "1")),
            ]
        if method.kind.startswith(("git-makepkg-", "curl-makepkg-")):
            suffix = method.kind.rsplit("-", 1)[-1]
            steps: list[Step] = []
            if method.kind.startswith("git-"):
                build_dir = self._git_dir(candidate)
                steps.append(
                    Step(
                        (
                            "git",
                            "clone",
                            "--depth",
                            "1",
                            self._git_url(candidate),
                            str(build_dir),
                        )
                    )
                )
            else:
                dest = self._snapshot_dest(candidate)
                build_dir = self._snapshot_dir(candidate)
                steps.append(Step(tuple(self._download_argv(self._snapshot_url(candidate), dest))))
            if suffix == "local":
                package_path = str(build_dir / "*.pkg.tar.zst")
            else:
                package_path = str(build_dir / "*.pkg.tar.zst")
            if suffix == "sudo":
                steps.append(Step(("makepkg", "-si", "--noconfirm"), str(build_dir)))
            elif suffix == "pacman":
                steps.append(Step(("makepkg", "-d", "--noconfirm"), str(build_dir)))
                steps.append(
                    Step(
                        tuple(
                            [
                                *self._escalator_prefix(),
                                self.pacman,
                                "-U",
                                "--noconfirm",
                                package_path,
                            ]
                        )
                    )
                )
            else:
                steps.append(Step(("makepkg", "-d", "--noconfirm"), str(build_dir)))
                steps.append(
                    Step(
                        (
                            "bsdtar",
                            "-xf",
                            package_path,
                            "-C",
                            str(self.local_prefix()),
                            "--strip-components",
                            "1",
                        )
                    )
                )
            return steps
        raise ValueError("неизвестный способ установки")

    def command(self, candidate: Candidate) -> list[str]:
        """Return the primary argv for a candidate. Raises ValueError if unsafe."""
        self._validate(candidate)
        available = self.available_methods(candidate)
        method = available[0] if available else self._default_method(candidate)
        return list(self._plan_steps(candidate, method)[0].argv)

    def preview(self, candidate: Candidate) -> str:
        try:
            self._validate(candidate)
            available = self.available_methods(candidate)
            method = available[0] if available else self._default_method(candidate)
            steps = self._plan_steps(candidate, method)
        except ValueError as exc:
            return f"<недопустимая команда: {exc}>"
        return " && ".join(step.display() for step in steps)

    def preflight(self, candidate: Candidate, *, require_tools: bool = True) -> tuple[bool, str]:
        """Check the install method without changing the system."""
        if candidate.source not in ("official", "aur"):
            return False, "неизвестный источник пакета"
        if not validate_package_name(candidate.name):
            return False, "недопустимое имя пакета"
        if not require_tools:
            method = self._default_method(candidate)
            return True, f"проверка без инструментов (dry-run): {method.title}"

        for method in methods_for(candidate.source):
            ok, reason = self._method_status(candidate, method)
            if ok:
                return True, f"{method.title}: {reason}"

        reasons: list[str] = []
        for method in methods_for(candidate.source):
            _ok, reason = self._method_status(candidate, method)
            if reason not in reasons:
                reasons.append(reason)
        if candidate.source == "aur" and not self.find_helper():
            head = "не найден AUR-помощник yay или paru, а сборка из AUR недоступна"
            body = "; ".join(reasons[:6])
            return False, f"{head}. Причины: {body}. Запустите NanoCode как обычный пользователь и установите yay, paru или base-devel."
        visible = "; ".join(reasons[:8])
        return False, (
            "нет доступного способа установки. Причины: "
            f"{visible}. Доступно способов в каталоге: {len(methods_for(candidate.source))}."
        )

    # --------------------------------------------------------------- execution
    def _run_step(self, argv: list[str], cwd: str | None = None) -> InstallResult | None:
        """Run one argv step. Returns None on success or a failure result."""
        try:
            if cwd is None:
                process = self._run(argv)
            else:
                process = self._run(argv, cwd=cwd)
        except FileNotFoundError:
            return InstallResult(False, argv, 127, f"команда не найдена: {argv[0]}")
        except KeyboardInterrupt:
            return InstallResult(False, argv, 130, "установка прервана пользователем")
        except OSError as exc:
            return InstallResult(False, argv, None, f"не удалось запустить команду: {exc}")
        returncode = getattr(process, "returncode", 1)
        try:
            returncode = int(returncode)
        except (TypeError, ValueError):
            returncode = 1
        if returncode != 0:
            return InstallResult(
                False,
                argv,
                returncode,
                f"команда завершилась с кодом {returncode}",
            )
        return None

    def execute(self, candidate: Candidate) -> InstallResult:
        """Run the confirmed install command, with automatic method fallback."""
        if candidate.source not in ("official", "aur"):
            return InstallResult(False, [], None, "неизвестный источник пакета")
        if not validate_package_name(candidate.name):
            return InstallResult(False, [], None, "недопустимое имя пакета")

        available = self.available_methods(candidate)
        if not available:
            _ok, message = self.preflight(candidate)
            return InstallResult(False, [], None, message)

        attempts: list[str] = []
        last: InstallResult | None = None
        for method in available:
            attempts.append(method.title)
            try:
                result = self._execute_method(candidate, method)
            except ValueError as exc:
                result = InstallResult(False, [], None, str(exc))
            except OSError as exc:
                result = InstallResult(False, [], None, f"ошибка установки: {exc}")
            result.method = method.title
            result.attempts = list(attempts)
            if result.ok:
                return result
            if result.returncode == 130:
                return result
            last = result
        assert last is not None
        if len(attempts) > 1:
            last.message = (
                f"{last.message}; испробовано способов: {len(attempts)} "
                f"({', '.join(attempts)})"
            )
        return last

    def install_generic(self, name: str) -> InstallResult:
        """Install a package by name on any supported distro/manager."""
        name = (name or "").strip()
        if not name or not validate_package_name(name):
            return InstallResult(False, [], None, "недопустимое имя пакета")
        distro_key, distro_name, manager = detect_distro()
        if not manager:
            # try to find any available manager
            from .distros import available_managers
            managers = available_managers()
            if not managers:
                return InstallResult(False, [], None, "пакетный менеджер не найден")
            manager = managers[0]
        argv = install_command(manager, name)
        if not argv:
            return InstallResult(False, [], None, f"нет команды для менеджера {manager}")
        # add sudo if needed and not root
        if manager not in ("pkg",) and not self._is_root():
            escalators = self._escalators()
            if escalators and escalators[0] != "root":
                argv = [escalators[0]] + argv
        try:
            process = self._run(argv)
        except FileNotFoundError:
            return InstallResult(False, argv, 127, f"команда не найдена: {argv[0]}")
        except KeyboardInterrupt:
            return InstallResult(False, argv, 130, "установка прервана пользователем")
        except OSError as exc:
            return InstallResult(False, argv, None, f"не удалось запустить команду: {exc}")
        returncode = getattr(process, "returncode", 1)
        try:
            returncode = int(returncode)
        except (TypeError, ValueError):
            returncode = 1
        if returncode != 0:
            return InstallResult(False, argv, returncode, f"команда завершилась с кодом {returncode}")
        return InstallResult(True, argv, 0, f"пакет {name} установлен через {manager} ({distro_name})")

    def _execute_method(self, candidate: Candidate, method: InstallMethod) -> InstallResult:
        if method.kind == "pacman":
            prefix = [] if method.root == "root" else [method.tool]
            argv = [*prefix, self.pacman, "-S", "--needed", "--noconfirm", candidate.name]
            failure = self._run_step(argv)
            if failure:
                return failure
            return self._finish(candidate, method, argv)

        if method.kind == "helper":
            argv = [method.tool, "-S", "--needed", candidate.name]
            failure = self._run_step(argv)
            if failure:
                return failure
            return self._finish(candidate, method, argv)

        if method.kind == "curl-pacman":
            dest = self._package_dest(candidate)
            downloaded = self._download(self._official_url(candidate), dest)
            if isinstance(downloaded, InstallResult):
                return downloaded
            argv = [*self._escalator_prefix(), self.pacman, "-U", "--noconfirm", str(dest)]
            failure = self._run_step(argv)
            if failure:
                return failure
            return self._finish(candidate, method, argv)

        if method.kind == "curl-extract":
            dest = self._package_dest(candidate)
            downloaded = self._download(self._official_url(candidate), dest)
            if isinstance(downloaded, InstallResult):
                return downloaded
            prefix = self.local_prefix()
            prefix.mkdir(parents=True, exist_ok=True)
            argv = ["bsdtar", "-xf", str(dest), "-C", str(prefix), "--strip-components", "1"]
            failure = self._run_step(argv)
            if failure:
                return failure
            return self._finish(candidate, method, argv)

        if method.kind.startswith(("git-makepkg-", "curl-makepkg-")):
            return self._execute_makepkg(candidate, method)

        return InstallResult(False, [], None, "неизвестный способ установки")

    def _download(self, url: str, dest: Path) -> InstallResult | None:
        """Download one trusted file. Returns None on success or a failure."""
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return InstallResult(False, [], None, f"не удалось создать каталог загрузки: {exc}")
        if self._fetch_custom is not None:
            try:
                ok, message = self._fetch_custom(url, dest)
            except Exception as exc:
                return InstallResult(False, [], None, f"ошибка скачивания: {exc}")
            if not ok:
                return InstallResult(False, [], None, message or "не удалось скачать файл")
            return None
        argv = self._download_argv(url, dest)
        failure = self._run_step(argv)
        if failure:
            return failure
        try:
            if not dest.is_file() or dest.stat().st_size == 0:
                return InstallResult(False, argv, None, f"файл не скачан: {dest.name}")
        except OSError as exc:
            return InstallResult(False, argv, None, f"не удалось проверить файл: {exc}")
        return None

    @staticmethod
    def _safe_extract_tar(archive: Path, dest: Path) -> None:
        """Extract a tar.gz with plain files and dirs only, no path tricks."""
        dest.mkdir(parents=True, exist_ok=True)
        root = dest.resolve()
        total = 0
        with tarfile.open(archive, "r:gz") as tar:
            members = tar.getmembers()
            for member in members:
                if not (member.isfile() or member.isdir()):
                    continue
                pure = Path(member.name)
                if pure.is_absolute() or ".." in pure.parts:
                    raise ValueError("небезопасный путь в архиве AUR")
                target = (dest / pure).resolve()
                if target != root and root not in target.parents:
                    raise ValueError("небезопасный путь в архиве AUR")
                total += int(member.size)
                if total > _MAX_SNAPSHOT_BYTES:
                    raise ValueError("архив AUR слишком большой")
            for member in members:
                if not (member.isfile() or member.isdir()):
                    continue
                target = dest / Path(member.name)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                source = tar.extractfile(member)
                if source is None:
                    raise ValueError("не удалось прочитать файл из архива AUR")
                with open(target, "wb") as handle:
                    shutil.copyfileobj(source, handle, 1024 * 64)

    @staticmethod
    def _find_pkgbuild(root: Path) -> Path | None:
        direct = root / "PKGBUILD"
        if direct.is_file():
            return root
        for path in sorted(root.rglob("PKGBUILD")):
            if path.is_file():
                return path.parent
        return None

    @staticmethod
    def _find_built_package(build_dir: Path) -> Path | None:
        candidates: list[Path] = []
        for pattern in ("*.pkg.tar.zst", "*.pkg.tar.xz", "*.pkg.tar.gz"):
            candidates.extend(path for path in build_dir.glob(pattern) if path.is_file())
        candidates = [path for path in candidates if not path.name.endswith(".sig")]
        if not candidates:
            return None
        candidates.sort(key=lambda path: path.stat().st_mtime, reverse=True)
        return candidates[0]

    def _build_dir(self, candidate: Candidate, prefix: str) -> Path:
        cache = self._cache_path()
        return Path(tempfile.mkdtemp(prefix=f"nanocode-{prefix}-{candidate.name}-", dir=cache))

    def _execute_makepkg(self, candidate: Candidate, method: InstallMethod) -> InstallResult:
        suffix = method.kind.rsplit("-", 1)[-1]
        build_dir: Path | None = None
        try:
            if method.kind.startswith("git-"):
                build_dir = self._build_dir(candidate, "git")
                argv = [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    self._git_url(candidate),
                    str(build_dir),
                ]
                failure = self._run_step(argv)
                if failure:
                    return failure
                pkgbuild_dir = self._find_pkgbuild(build_dir) or build_dir
            else:
                archive = self._snapshot_dest(candidate)
                downloaded = self._download(self._snapshot_url(candidate), archive)
                if isinstance(downloaded, InstallResult):
                    return downloaded
                build_dir = self._build_dir(candidate, "curl")
                try:
                    self._safe_extract_tar(archive, build_dir)
                except (OSError, tarfile.TarError, ValueError) as exc:
                    return InstallResult(
                        False,
                        [],
                        None,
                        f"не удалось распаковать снимок AUR: {exc}",
                    )
                pkgbuild_dir = self._find_pkgbuild(build_dir)
                if pkgbuild_dir is None:
                    return InstallResult(False, [], None, "в снимке AUR нет PKGBUILD")

            if suffix == "sudo":
                argv = ["makepkg", "-si", "--noconfirm"]
                failure = self._run_step(argv, cwd=str(pkgbuild_dir))
                if failure:
                    return failure
                return self._finish(candidate, method, argv)

            argv = ["makepkg", "-d", "--noconfirm"]
            failure = self._run_step(argv, cwd=str(pkgbuild_dir))
            if failure:
                return failure
            package = self._find_built_package(pkgbuild_dir)
            if package is None:
                return InstallResult(
                    False,
                    argv,
                    None,
                    "makepkg завершился, но собранный пакет не найден",
                )
            if suffix == "pacman":
                argv = [
                    *self._escalator_prefix(),
                    self.pacman,
                    "-U",
                    "--noconfirm",
                    str(package),
                ]
                failure = self._run_step(argv)
                if failure:
                    return failure
                return self._finish(candidate, method, argv)

            prefix = self.local_prefix()
            prefix.mkdir(parents=True, exist_ok=True)
            argv = [
                "bsdtar",
                "-xf",
                str(package),
                "-C",
                str(prefix),
                "--strip-components",
                "1",
            ]
            failure = self._run_step(argv)
            if failure:
                return failure
            return self._finish(candidate, method, argv)
        finally:
            if build_dir is not None:
                shutil.rmtree(build_dir, ignore_errors=True)

    def _finish(
        self, candidate: Candidate, method: InstallMethod, argv: list[str]
    ) -> InstallResult:
        if method.kind == "curl-extract" or method.kind.endswith("-local"):
            return InstallResult(
                True,
                argv,
                0,
                f"пакет {candidate.name} распакован в {self.local_prefix()} без root",
                None,
                method.title,
            )

        try:
            verified = self._verify(candidate.name)
        except Exception:
            verified = None
        if verified is True:
            message = f"пакет {candidate.name} установлен и найден в базе pacman"
        elif verified is False:
            message = (
                f"команда завершилась успешно, но pacman -Q не нашёл пакет {candidate.name}"
            )
        else:
            message = "команда завершилась успешно; проверить пакет не удалось"
        return InstallResult(True, argv, 0, message, verified, method.title)

    def _verify_pacman(self, name: str) -> bool | None:
        if not validate_package_name(name):
            return False
        if not self._which(self.pacman):
            return None
        try:
            process = subprocess.run(
                [self.pacman, "-Q", name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return process.returncode == 0


__all__ = [
    "ARCH_MIRROR",
    "AUR_WEB",
    "HELPER_NAMES",
    "INSTALL_METHODS",
    "InstallMethod",
    "InstallResult",
    "Installer",
    "Step",
    "methods_for",
]
