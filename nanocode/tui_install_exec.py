"""Install session for the TUI: choice, permissions, real progress, install."""

from __future__ import annotations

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
from pathlib import Path
from typing import Any, Callable

from . import APP_NAME, __version__
from .config import Config, load_config
from .distros import available_managers, detect_distro, install_command
from .installer import Installer
from .package_search import Candidate, PackageSearch
from .slang import Intent, parse_intent
from .utils import clean_query, short, validate_package_name
from .tui_install_core import (
    ANALYSIS_AGENT_COUNT,
    SEARCH_AGENT_COUNT,
    ExecPlan,
    FlowError,
    RankedCandidate,
    _LocalSearch,
    rank_candidates,
    analyze_package,
    authenticate_sudo,
    build_plan,
    build_search_jobs,
    format_size,
    sudo_without_password,
)
from .tui_install_parse import classify_stream_error, explain_failure, parse_stream_progress


class InstallSession:
    """One install request. Runs in a worker thread, asks the TUI for input."""

    def __init__(
        self,
        cfg: Config | None = None,
        q: Any = None,
        *,
        search: Any = None,
        installer: Installer | None = None,
        opener: Callable[..., Any] | None = None,
        runner: Callable[..., tuple[int, str]] | None = None,
        distro: tuple[str, str, str] | None = None,
        sudo_nopasswd: bool | None = None,
        auth_sudo: Callable[[str], tuple[bool, str]] | None = None,
    ) -> None:
        self.cfg = cfg or load_config()
        self.q = q
        self._search = search
        self.installer = installer or Installer()
        self._opener = opener
        self._runner = runner
        self._distro = distro
        self._sudo_nopasswd = sudo_nopasswd
        self._auth_sudo = auth_sudo or authenticate_sudo
        self._answer: Any = None
        self._answered = threading.Event()
        self._cancel: threading.Event | None = None

    # ----------------------------------------------------------- UI bridge
    def _put(self, event: tuple) -> None:
        if self.q is not None:
            self.q.put(event)

    def _view(self, **fields: Any) -> None:
        view = {
            "kind": "download",
            "title": "DOWNLOADING",
            "label": "",
            "percent": None,
            "received": None,
            "total": None,
            "speed": None,
            "done_text": None,
            "failed_text": None,
            "detail": "",
        }
        view.update(fields)
        self._put(("pkg_view", view))

    def answer(self, value: Any) -> None:
        self._answer = value
        self._answered.set()

    def _ask(self, kind: str, payload: dict[str, Any]) -> Any:
        self._answer = None
        self._answered.clear()
        self._put((kind, payload, self))
        while not self._answered.wait(0.2):
            if self._cancel is not None and self._cancel.is_set():
                return None
        return self._answer

    def _cancelled(self) -> bool:
        return self._cancel is not None and self._cancel.is_set()

    def _finish(self, status: str, message: str, op_text: str) -> None:
        self._put(("pkg_final", status, message, op_text))

    # ---------------------------------------------------------------- run
    def run(self, text: str, intent: Intent | None = None, cancel: threading.Event | None = None) -> None:
        self._cancel = cancel
        intent = intent or parse_intent(text, assume_install=True)
        jobs = build_search_jobs(intent)
        if not jobs:
            self._finish(
                "error",
                "**Не понял, какую программу установить.**\n\n"
                "Напишите название программы, например: «установи firefox» "
                "или «скачай и установи blender».",
                "Не понял название программы",
            )
            return

        distro_info = self._distro or detect_distro()
        distro_key, distro_name, manager = distro_info
        arch_search = (
            self._search is not None
            or (distro_key == "arch" or self.installer._which("pacman") is not None
                or bool(os.environ.get("NANOCODE_ARCH_API")))
        )

        options, search_stats = self._search_packages(intent, jobs, arch_search, manager)
        if self._cancelled():
            self._finish("cancel", "Установка отменена.", "Отменено")
            return
        if not options:
            self._finish("error", search_stats, "Ничего не найдено")
            return

        choice = self._ask(
            "pkg_choice",
            {
                "prompt": intent.display_name or intent.app_query or intent.raw.strip(),
                "options": options,
            },
        )
        if choice is None or not isinstance(choice, int) or not (0 <= choice < len(options)):
            self._finish("cancel", "Установка отменена.", "Отменено пользователем")
            return

        chosen = options[choice]
        candidate = self._candidate_from_option(chosen)
        plan = build_plan(
            candidate,
            self.installer,
            distro_info,
            sudo_nopasswd=self._sudo_nopasswd,
        )
        checks = analyze_package(candidate, self.installer, plan, distro_name)

        self._view(
            kind="analyze",
            title="ANALYZING",
            label=f"10 агентов проверяют пакет {candidate.name}…",
            percent=100.0,
            done_text="Анализ завершён",
            detail=", ".join(f"{symbol} {text}" for symbol, text in checks[:2]),
        )

        lines = [f"{symbol} {txt}" for symbol, txt in checks]
        lines.append("")
        lines.append(f"Команда: {plan.preview}")
        if plan.kind == "arch_official":
            lines.append("Агенты скачают пакет, покажут прогресс и установят его через pacman.")
        if plan.kind == "generic":
            lines.append(f"Агенты скачают и установят пакет через {plan.manager}.")
        if plan.needs_password:
            lines.append("Потребуются права администратора: агенты попросят пароль sudo.")
        else:
            lines.append("Пароль администратора не требуется.")
        allowed = self._ask(
            "pkg_confirm",
            {"title": f"Установить {candidate.name}?", "lines": lines},
        )
        if not allowed:
            self._finish("cancel", "Установка отменена пользователем.", "Отменено пользователем")
            return

        if plan.needs_password and not self._ensure_sudo():
            if self._cancelled():
                self._finish("cancel", "Установка отменена.", "Отменено")
            else:
                self._finish(
                    "error",
                    "**Не удалось получить права администратора.**\n\n"
                    "Пароль sudo не подошёл или ввод отменён. Установка не выполнена.",
                    "Нет прав администратора",
                )
            return

        try:
            status, markdown, op_text = self._execute(candidate, plan)
        except FlowError as exc:
            status = "error"
            markdown = explain_failure(candidate.name, str(exc))
            op_text = f"Ошибка: {short(str(exc), 60)}"
        except Exception as exc:  # defensive: show a real reason, never hang
            status = "error"
            markdown = explain_failure(candidate.name, f"{type(exc).__name__}: {exc}")
            op_text = f"Ошибка: {short(str(exc), 60)}"
        self._finish(status, markdown, op_text)

    # ------------------------------------------------------------- search
    def _search_packages(
        self,
        intent: Intent,
        jobs: list[dict[str, Any]],
        arch_search: bool,
        manager: str,
    ) -> tuple[list[dict[str, Any]], str]:
        if self._search is not None:
            searcher = self._search
        elif arch_search:
            searcher = PackageSearch(self.cfg)
        else:
            searcher = _LocalSearch(manager or "")

        query_label = intent.display_name or intent.app_query or intent.raw.strip()
        self._view(
            kind="search",
            title="SEARCHING",
            label=f"25 агентов ищут пакеты: «{short(query_label, 40)}»",
            percent=0.0,
            detail=f"Агентов: 0 / {SEARCH_AGENT_COUNT} · найдено пакетов: 0",
        )

        found: list[Candidate] = []
        done = 0
        errors: list[str] = []
        lock = threading.Lock()

        def run_job(job: dict[str, Any]) -> None:
            nonlocal done
            try:
                items = searcher.search(job["source"], job["query"])
                job["status"] = "done"
                job["found"] = len(items)
                with lock:
                    found.extend(items)
            except Exception as exc:
                job["status"] = "error"
                with lock:
                    errors.append(short(str(exc), 160))
            finally:
                with lock:
                    done += 1
                    current_done = done
                    unique_count = len({c.key for c in found})
                if not self._cancelled():
                    self._view(
                        kind="search",
                        title="SEARCHING",
                        label=f"25 агентов ищут пакеты: «{short(query_label, 40)}»",
                        percent=current_done / SEARCH_AGENT_COUNT * 100.0,
                        detail=f"Агентов: {current_done} / {SEARCH_AGENT_COUNT} · найдено пакетов: {unique_count}",
                    )

        with ThreadPoolExecutor(max_workers=8) as executor:
            futures = [executor.submit(run_job, job) for job in jobs]
            for future in as_completed(futures):
                future.result()

        unique: dict[tuple[str, str], Candidate] = {}
        for candidate in found:
            unique.setdefault(candidate.key, candidate)

        # Direct guesses from the request: let the user still install a
        # known package when search returned no textual match.
        for name in (*intent.hints, intent.app_query):
            if not validate_package_name(name):
                continue
            source = "official"
            if (source, name) in unique:
                continue
            for candidate in unique.values():
                if candidate.name == name:
                    break
            else:
                if arch_search:
                    unique[(source, name)] = Candidate(
                        name=name,
                        source=source,
                        repo="по запросу",
                        version="—",
                        description=f"Пакет по вашему запросу «{query_label}»",
                        url="",
                        arch="any",
                    )

        ranked = rank_candidates(unique.values(), intent, limit=8)
        if not ranked and unique:
            # Keep the best local candidates even if relevance filtering was strict.
            ranked = [
                RankedCandidate(candidate=item, score=0.0, reasons=["найден по вашему запросу"])
                for item in list(unique.values())[:5]
            ]

        self._view_search_done(ranked)

        if not ranked:
            failed = sum(1 for job in jobs if job["status"] == "error")
            reason = errors[0] if errors else "пакетов с таким названием нет"
            message = (
                f"**Ничего надёжного не найдено по запросу «{short(query_label, 60)}».**\n\n"
                f"25 агентов проверили {'официальные репозитории Arch и AUR' if arch_search else 'репозитории пакетного менеджера'}.\n"
                f"Ошибок поиска: {failed} из {SEARCH_AGENT_COUNT}. Причина: {reason}.\n\n"
                "Попробуйте другое название программы или проверьте подключение к интернету."
            )
            return [], message

        options: list[dict[str, Any]] = []
        for index, item in enumerate(ranked[:6]):
            candidate = item.candidate
            options.append(
                {
                    "name": candidate.name,
                    "version": candidate.version,
                    "source": candidate.source,
                    "repo": candidate.repo,
                    "description": short(candidate.description, 240),
                    "reasons": list(item.reasons),
                    "warnings": list(item.warnings),
                    "url": candidate.url,
                    "recommended": index == 0,
                    "summary": short(candidate.description, 90),
                }
            )
        return options, ""

    def _view_search_done(self, ranked: list[RankedCandidate]) -> bool:
        self._view(
            kind="search",
            title="SEARCHING",
            label="Поиск пакетов завершён",
            percent=100.0,
            done_text="Поиск завершён",
            detail=f"Агентов: {SEARCH_AGENT_COUNT} / {SEARCH_AGENT_COUNT} · надёжных вариантов: {len(ranked)}",
        )
        return True

    def _candidate_from_option(self, option: dict[str, Any]) -> Candidate:
        return Candidate(
            name=str(option["name"]),
            source=str(option.get("source") or "official"),
            repo=str(option.get("repo") or ""),
            version=str(option.get("version") or "—"),
            description=str(option.get("description") or ""),
            url=str(option.get("url") or ""),
            arch="any",
        )

    # --------------------------------------------------------- sudo/auth
    def _ensure_sudo(self) -> bool:
        for attempt in range(3):
            title = "Пароль администратора (sudo)"
            if attempt:
                title = f"Пароль не подошёл. Введите пароль sudo ещё раз ({attempt + 1}/3)"
            payload = {
                "title": title,
                "text": "Пароль не сохраняется и нужен только для установки.",
            }
            password = self._ask("pkg_password", payload)
            if password is None:
                return False
            if not isinstance(password, str) or not password:
                continue
            ok, err = self._auth_sudo(password)
            if ok:
                return True
            if err and "not in the sudoers" in err.lower():
                raise FlowError("пользователь не имеет прав sudo: " + short(err, 160))
        return False

    # ---------------------------------------------------------- execution
    def _execute(self, candidate: Candidate, plan: ExecPlan) -> tuple[str, str, str]:
        if plan.kind == "arch_official":
            return self._execute_arch_official(candidate, plan)
        if plan.kind == "aur_helper":
            return self._execute_aur_helper(candidate, plan)
        if plan.kind == "aur_build":
            return self._execute_aur_build(candidate, plan)
        if plan.kind == "generic":
            return self._execute_generic(candidate, plan)
        return self._execute_fallback(candidate)

    def _prefix(self, plan: ExecPlan) -> list[str]:
        if plan.escalation in ("", "root"):
            return []
        return [plan.escalation]

    def _execute_arch_official(self, candidate: Candidate, plan: ExecPlan) -> tuple[str, str, str]:
        installer = self.installer
        try:
            dest = installer._package_dest(candidate)
            url = installer._official_url(candidate)
        except ValueError as exc:
            raise FlowError(f"недопустимые данные пакета: {exc}") from None
        label = f"Скачиваю пакет: {candidate.name} {candidate.version}"
        try:
            self._download(url, dest, label)
        except FlowError as exc:
            # The mirror file name did not match or the mirror is down.
            # Fall back to pacman -S, which resolves the file and deps itself.
            self._view(
                kind="download",
                title="DOWNLOADING",
                label=f"Прямое скачивание не удалось ({short(str(exc), 60)}). Устанавливаю через pacman…",
                detail="Агенты используют запасной способ: pacman -S",
            )
            rc, output = self._run_stream(
                [*self._prefix(plan), "pacman", "-S", "--needed", "--noconfirm", candidate.name],
                title="DOWNLOADING",
                stage=f"Скачивание и установка пакета {candidate.name} через pacman…",
            )
            if rc != 0:
                raise FlowError(classify_stream_error(output, f"pacman завершился с кодом {rc}", output))
            return self._arch_success(candidate, "pacman -S (запасной способ)")

        self._view(
            kind="download",
            title="DOWNLOADING",
            label=f"Скачивание пакета завершено: {dest.name}",
            percent=100.0,
            done_text="Загрузка завершена",
            detail="Следующий шаг: установка через pacman",
        )
        time.sleep(0.25)
        argv = [*self._prefix(plan), "pacman", "-U", "--noconfirm", str(dest)]
        rc, output = self._run_stream(
            argv,
            title="INSTALLING",
            stage=f"Установка пакета {candidate.name} (pacman -U)…",
        )
        if rc != 0:
            # Local file install can fail on dependencies. pacman -S resolves
            # them from the repositories, so try it before giving up.
            rc2, output2 = self._run_stream(
                [*self._prefix(plan), "pacman", "-S", "--needed", "--noconfirm", candidate.name],
                title="INSTALLING",
                stage=f"Установка пакета {candidate.name} через pacman -S (запасной способ)…",
            )
            if rc2 != 0:
                combined = f"{output}\n{output2}"
                raise FlowError(
                    classify_stream_error(combined, f"pacman завершился с кодом {rc2}", combined)
                )
        return self._arch_success(candidate, plan.method_title)

    def _execute_aur_helper(self, candidate: Candidate, plan: ExecPlan) -> tuple[str, str, str]:
        argv = [plan.helper, "-S", "--needed", candidate.name]
        rc, output = self._run_stream(
            argv,
            title="DOWNLOADING",
            stage=f"Скачивание и сборка из AUR ({plan.helper}): {candidate.name}…",
        )
        if rc != 0:
            raise FlowError(classify_stream_error(output, f"{plan.helper} завершился с кодом {rc}", output))
        return self._arch_success(candidate, plan.method_title)

    def _execute_aur_build(self, candidate: Candidate, plan: ExecPlan) -> tuple[str, str, str]:
        installer = self.installer
        build_dir: Path | None = None
        try:
            archive = installer._snapshot_dest(candidate)
            url = installer._snapshot_url(candidate)
            self._download(url, archive, f"Скачиваю снимок AUR: {candidate.name}")
            self._view(
                kind="download",
                title="DOWNLOADING",
                label=f"Загрузка завершена: {archive.name}",
                percent=100.0,
                done_text="Загрузка завершена",
                detail="Следующий шаг: распаковка архива",
            )
            time.sleep(0.2)
            build_dir = installer._build_dir(candidate, "curl")
            self._extract_archive(archive, build_dir)
            pkgbuild_dir = installer._find_pkgbuild(build_dir)
            if pkgbuild_dir is None:
                raise FlowError("в снимке AUR нет PKGBUILD")
            self._view(
                kind="download",
                title="DOWNLOADING",
                label=f"Сборка пакета из AUR (makepkg): {candidate.name}…",
                detail="makepkg собирает пакет из исходников, это может занять время",
            )
            rc, output = self._run_stream(
                ["makepkg", "-d", "--noconfirm"],
                cwd=str(pkgbuild_dir),
                title="DOWNLOADING",
                stage=f"Сборка пакета (makepkg): {candidate.name}…",
            )
            if rc != 0:
                raise FlowError(classify_stream_error(output, f"makepkg завершился с кодом {rc}", output))
            package = installer._find_built_package(pkgbuild_dir)
            if package is None:
                raise FlowError("makepkg завершился, но собранный пакет не найден")
            if plan.escalation:
                argv = [*self._prefix(plan), "pacman", "-U", "--noconfirm", str(package)]
                rc, output = self._run_stream(
                    argv,
                    title="INSTALLING",
                    stage=f"Установка собранного пакета {candidate.name}…",
                )
                if rc != 0:
                    raise FlowError(classify_stream_error(output, f"pacman -U завершился с кодом {rc}", output))
                return self._arch_success(candidate, plan.method_title)

            prefix = installer.local_prefix()
            prefix.mkdir(parents=True, exist_ok=True)
            rc, output = self._run_stream(
                ["bsdtar", "-xf", str(package), "-C", str(prefix), "--strip-components", "1"],
                title="INSTALLING",
                stage=f"Распаковка пакета в {prefix}…",
            )
            if rc != 0:
                raise FlowError(classify_stream_error(output, f"bsdtar завершился с кодом {rc}", output))
            self._done_view("Распаковка завершена")
            return (
                "ok",
                f"**Готово: {candidate.name}**\n\n"
                f"Пакет собран из AUR и распакован в `{prefix}` без root.\n"
                f"Способ: {plan.method_title}.\n"
                "Проверка: пакет установлен в домашний каталог, а не в базу pacman.",
                f"Пакет {candidate.name} установлен",
            )
        finally:
            if build_dir is not None:
                shutil.rmtree(build_dir, ignore_errors=True)

    def _execute_generic(self, candidate: Candidate, plan: ExecPlan) -> tuple[str, str, str]:
        argv = install_command(plan.manager, candidate.name)
        if not argv:
            raise FlowError(f"нет команды для менеджера {plan.manager}")
        if plan.escalation and plan.escalation != "root":
            argv = [plan.escalation, *argv]
        rc, output = self._run_stream(
            argv,
            title="DOWNLOADING",
            stage=f"Скачивание пакетов ({plan.manager} install {candidate.name})…",
            auto_stage=True,
        )
        if rc != 0:
            raise FlowError(classify_stream_error(output, f"{plan.manager} завершился с кодом {rc}", output))
        self._done_view("Установка завершена")
        return (
            "ok",
            f"**Готово: {candidate.name}**\n\n"
            f"Пакет установлен через `{plan.manager}` ({plan.method_title}).\n"
            "Проверка: команда установки завершилась успешно. "
            "Если программа не появилась, откройте новый терминал или проверьте имя пакета.",
            f"Пакет {candidate.name} установлен",
        )

    def _execute_fallback(self, candidate: Candidate) -> tuple[str, str, str]:
        self._view(
            kind="install",
            title="INSTALLING",
            label=f"Агенты устанавливают пакет {candidate.name}…",
            detail="NanoCode проверяет доступные способы и пробует их по очереди",
        )
        result = self.installer.execute(candidate)
        if not result.ok:
            raise FlowError(result.message or "установка не удалась")
        self._done_view("Установка завершена")
        verified = ""
        if result.verified is True:
            verified = "\nПроверка: пакет найден в базе pacman."
        elif result.verified is False:
            verified = "\nПроверка: pacman -Q не нашёл пакет, хотя команда завершилась успешно."
        return (
            "ok",
            f"**Готово: {candidate.name}**\n\n"
            f"Способ: {result.method or 'автоматический'}.\n"
            f"{result.message}.{verified}",
            f"Пакет {candidate.name} установлен",
        )

    def _arch_success(self, candidate: Candidate, method: str) -> tuple[str, str, str]:
        try:
            verified = self.installer._verify(candidate.name)
        except Exception:
            verified = None
        if verified is True:
            check = "пакет установлен и найден в базе pacman"
        elif verified is False:
            check = "команда завершилась успешно, но pacman -Q не нашёл пакет"
        else:
            check = "команда завершилась успешно, проверить пакет не удалось"
        self._done_view("Установка завершена")
        return (
            "ok",
            f"**Готово: {candidate.name}**\n\n"
            f"Пакет: {candidate.name} {candidate.version} [{candidate.repo or '—'}]\n"
            f"Способ: {method}.\n"
            f"Проверка: {check}.",
            f"Пакет {candidate.name} установлен",
        )

    def _done_view(self, text: str) -> None:
        self._view(
            kind="install",
            title="INSTALLING",
            label=f"Готово: {text}",
            percent=100.0,
            done_text=text,
        )

    # -------------------------------------------------------- downloading
    def _download(self, url: str, dest: Path, label: str) -> None:
        """Download one trusted file and report real bytes and speed."""
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise FlowError(f"не удалось создать каталог загрузки: {exc}") from None
        request = urllib.request.Request(
            url,
            headers={"User-Agent": f"{APP_NAME}/{__version__}", "Accept": "*/*"},
        )
        opener = self._opener or urllib.request.urlopen
        try:
            response = opener(request, timeout=30)
        except urllib.error.HTTPError as exc:
            raise FlowError(f"сервер ответил HTTP {exc.code} на {url}") from None
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise FlowError(f"нет связи с сервером: {short(reason, 140)}") from None

        total: int | None = None
        try:
            headers = getattr(response, "headers", None)
            raw_length = headers.get("Content-Length") if headers is not None else None
            if raw_length:
                total = int(raw_length)
                if total <= 0:
                    total = None
        except (TypeError, ValueError):
            total = None

        received = 0
        speed: float | None = None
        started = time.monotonic()
        last_time = started
        last_bytes = 0
        last_emit = 0.0
        self._view(
            kind="download",
            title="DOWNLOADING",
            label=label,
            percent=0.0 if total else None,
            received=0,
            total=total,
            detail=f"Файл: {dest.name}",
        )
        try:
            with closing(response), open(dest, "wb") as handle:
                while True:
                    if self._cancelled():
                        raise FlowError("скачивание отменено пользователем")
                    try:
                        chunk = response.read(65536)
                    except (TimeoutError, socket.timeout, OSError) as exc:
                        raise FlowError(f"обрыв связи при скачивании: {short(exc, 140)}") from None
                    if not chunk:
                        break
                    handle.write(chunk)
                    received += len(chunk)
                    now = time.monotonic()
                    if now - last_time >= 0.1:
                        speed = (received - last_bytes) / max(0.001, now - last_time)
                        last_time = now
                        last_bytes = received
                    if now - last_emit >= 0.1 or (total and received >= total):
                        last_emit = now
                        self._view(
                            kind="download",
                            title="DOWNLOADING",
                            label=label,
                            percent=(received / total * 100.0) if total else None,
                            received=received,
                            total=total,
                            speed=speed,
                            detail=f"Файл: {dest.name}",
                        )
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise FlowError("недостаточно места на диске для скачивания") from None
            raise FlowError(f"ошибка записи файла: {short(exc, 140)}") from None
        finally:
            try:
                size = dest.stat().st_size if dest.exists() else 0
            except OSError:
                size = 0
        if received == 0 or size == 0:
            raise FlowError(f"файл не скачан: {dest.name}")
        if total and received < total:
            raise FlowError(
                f"скачивание прервалось: получено {format_size(received)} из {format_size(total)}"
            )
        elapsed = max(0.001, time.monotonic() - started)
        speed = received / elapsed if speed is None else speed
        self._view(
            kind="download",
            title="DOWNLOADING",
            label=label,
            percent=100.0 if total else None,
            received=received,
            total=total or received,
            speed=speed,
            done_text="Загрузка завершена",
            detail=f"Файл: {dest.name}",
        )

    def _extract_archive(self, archive: Path, dest: Path) -> None:
        """Unpack a .tar.gz snapshot with real extraction progress."""
        label = "Распаковка архива AUR…"
        try:
            dest.mkdir(parents=True, exist_ok=True)
            root = dest.resolve()
            with tarfile.open(archive, "r:gz") as tar:
                members = [m for m in tar.getmembers() if m.isfile() or m.isdir()]
                for member in members:
                    pure = Path(member.name)
                    if pure.is_absolute() or ".." in pure.parts:
                        raise FlowError("небезопасный путь в архиве AUR")
                    target = (dest / pure).resolve()
                    if target != root and root not in target.parents:
                        raise FlowError("небезопасный путь в архиве AUR")
                total = sum(int(m.size) for m in members) or 1
                processed = 0
                started = time.monotonic()
                last_emit = 0.0
                self._view(
                    kind="download",
                    title="DOWNLOADING",
                    label=label,
                    percent=0.0,
                    received=0,
                    total=total,
                    detail=f"Архив: {archive.name}",
                )
                for member in members:
                    target = dest / Path(member.name)
                    if member.isdir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    source = tar.extractfile(member)
                    if source is None:
                        raise FlowError("не удалось прочитать файл из архива AUR")
                    with open(target, "wb") as handle:
                        while True:
                            chunk = source.read(65536)
                            if not chunk:
                                break
                            handle.write(chunk)
                            processed += len(chunk)
                            now = time.monotonic()
                            if now - last_emit >= 0.1:
                                last_emit = now
                                elapsed = max(0.001, now - started)
                                self._view(
                                    kind="download",
                                    title="DOWNLOADING",
                                    label=label,
                                    percent=processed / total * 100.0,
                                    received=processed,
                                    total=total,
                                    speed=processed / elapsed,
                                    detail=f"Архив: {archive.name}",
                                )
                elapsed = max(0.001, time.monotonic() - started)
                self._view(
                    kind="download",
                    title="DOWNLOADING",
                    label=label,
                    percent=100.0,
                    received=processed,
                    total=total,
                    speed=processed / elapsed,
                    done_text="Распаковка завершена",
                    detail=f"Архив: {archive.name}",
                )
        except tarfile.TarError as exc:
            raise FlowError(f"не удалось распаковать архив AUR: {exc}") from None
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise FlowError("недостаточно места на диске для распаковки") from None
            raise FlowError(f"ошибка распаковки: {short(exc, 140)}") from None

    # ---------------------------------------------------------- streaming
    def _run_stream(
        self,
        argv: list[str],
        *,
        cwd: str | None = None,
        title: str,
        stage: str,
        auto_stage: bool = False,
        timeout: float = 1800.0,
    ) -> tuple[int, str]:
        """Run one argv step, stream its output and report real progress."""
        self._view(kind="install", title=title, label=stage)
        if self._runner is not None:
            rc, output = self._runner(argv, cwd)
            update = parse_stream_progress(output or "", stage, auto_stage=auto_stage)
            self._view(
                kind="install",
                title=title,
                label=update["label"],
                percent=100.0 if rc == 0 else update["percent"],
                received=update["received"],
                total=update["total"],
                speed=update["speed"],
                done_text="Установка завершена" if rc == 0 else None,
                failed_text=None if rc == 0 else f"команда завершилась с кодом {rc}",
            )
            return rc, output

        try:
            proc = subprocess.Popen(
                argv,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
            )
        except FileNotFoundError:
            raise FlowError(f"команда не найдена: {argv[0]}") from None
        except OSError as exc:
            raise FlowError(f"не удалось запустить команду: {exc}") from None

        chunks: list[bytes] = []
        finished = threading.Event()

        def reader() -> None:
            stream = proc.stdout
            try:
                while stream is not None:
                    data = os.read(stream.fileno(), 65536)
                    if not data:
                        break
                    chunks.append(data)
            except OSError:
                pass
            finally:
                finished.set()

        threading.Thread(target=reader, daemon=True).start()
        started = time.monotonic()
        last_emit = 0.0
        last_percent: float | None = None
        last_total: int | None = None
        last_received: int | None = None
        last_speed: float | None = None
        last_tick = started
        last_tick_received = 0
        while not finished.wait(0.1):
            if self._cancelled():
                try:
                    proc.terminate()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=5)
                except subprocess.SubprocessError:
                    proc.kill()
                raise FlowError("установка отменена пользователем")
            now = time.monotonic()
            if now - started > timeout:
                proc.kill()
                raise FlowError(f"команда выполнялась дольше {int(timeout)} секунд и была остановлена")
            if now - last_emit < 0.12:
                continue
            last_emit = now
            text = b"".join(chunks[-40:]).decode("utf-8", "replace")
            update = parse_stream_progress(text, stage, auto_stage=auto_stage)
            if update["percent"] is not None:
                last_percent = update["percent"]
            if update["total"] is not None:
                last_total = update["total"]
            if update["received"] is not None:
                last_received = update["received"]
            if update["speed"] is not None:
                last_speed = update["speed"]
            if last_total and last_percent is not None:
                last_received = int(last_total * last_percent / 100.0)
            if last_received is not None and now - last_tick >= 0.3:
                inst = max(0.0, last_received - last_tick_received) / max(0.001, now - last_tick)
                if inst > 0 or last_speed is None:
                    last_speed = inst
                last_tick = now
                last_tick_received = last_received
            self._view(
                kind="install",
                title=title,
                label=update["label"],
                percent=last_percent,
                received=last_received,
                total=last_total,
                speed=last_speed,
                detail=short(update["last_line"], 120) if update["last_line"] else "",
            )
        try:
            proc.wait(timeout=10)
        except subprocess.SubprocessError:
            proc.kill()
        rc = int(proc.returncode or 0)
        output = b"".join(chunks).decode("utf-8", "replace")
        if rc == 0:
            self._view(
                kind="install",
                title=title,
                label=stage,
                percent=100.0,
                done_text="Установка завершена",
            )
        else:
            self._view(
                kind="install",
                title=title,
                label=stage,
                failed_text=f"команда завершилась с кодом {rc}",
            )
        return rc, output

