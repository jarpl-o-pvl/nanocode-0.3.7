"""Claude Code-style single-prompt interface for NanoCode."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import APP_NAME, __version__
from .agents import AI_TITLES, build_agents
from .ai import AIError, AIPool, build_pool
from .config import Config, data_dir
from .slang import parse_intent
from .files import Workspace, WorkspaceError
from .websearch import search_web, format_results, _needs_web_search
from .logo import CLAW_GLYPH
from .splash import show_splash
from .ui import Console, Thinking, select, system_status
from .utils import short
from .workflow import InstallWorkflow

ASK_SYSTEM_PROMPT = """Ты — NanoCode, дружелюбный ИИ-помощник в терминале Linux.
Отвечай на языке пользователя. Пиши кратко и по делу, без лишнего вступления.
Ты умеешь объяснять, советовать и помогать с Linux, программами и командами.
В этом режиме у тебя нет доступа к терминалу: не утверждай, что что-то установил или выполнил.
Если пользователь просит установить программу, он может просто написать в строку запроса,
например: «Скачай мне Майнкрафт».
"""

EXIT_WORDS = {"/exit", "/quit", "exit", "quit", "выход", "q"}
CLEAR_WORDS = {"/clear", "clear", "очистить"}
MODEL_WORDS = {"/models", "/model", "модели"}
AGENT_WORDS = {"/agents", "агенты"}
HELP_WORDS = {"/help", "help", "справка", "?"}
INSTALL_PREFIXES = ("/install ", "/nano ", "!install ", "!установи ")


def route_request(text: str) -> str:
    """Choose the mode for one input line: "install" or "ask"."""
    cleaned = (text or "").strip()
    if not cleaned:
        return "ask"
    local = parse_intent(cleaned, assume_install=False)
    if local.question or cleaned.endswith("?"):
        return "ask"
    if local.install or local.recognized:
        return "install"
    return "ask"


def create_pool(con: Console, cfg: Config, *, quiet: bool = False) -> AIPool | None:
    if not quiet:
        con.step("Проверяю бесплатные ИИ-модели…")
        con.log("Проверяю доступные бесплатные ИИ-модели")
    try:
        with Thinking(con):
            pool = build_pool(cfg)
    except AIError as exc:
        con.error(str(exc))
        return None
    if not quiet:
        print_pool_status(con, pool)
    return pool


def print_pool_status(con: Console, pool: AIPool) -> None:
    con.info(
        f"ИИ готов: {pool.unique_model_count} уникальных бесплатных моделей "
        f"на {len(pool.workers)} ИИ-ролей."
    )
    for note in pool.discovery_notes:
        con.dim(f"  {note}")


def print_pool(con: Console, pool: AIPool) -> None:
    con.line("ИИ-роли NanoCode:", "bold")
    for worker in pool.workers:
        con.line(
            f"  AI-{worker.slot + 1} {worker.title:<13} "
            f"{worker.route.provider}:{worker.route.model}"
        )
    total = len(pool.workers)
    con.info(f"Уникальных бесплатных моделей: {pool.unique_model_count} из {total}.")
    if pool.unique_model_count < total:
        con.dim(
            f"  Чтобы все {total} ИИ были разными, выполните «nanocode setup» "
            "(бесплатный ключ OpenRouter), «nanocode key groq|gemini|mistral|cerebras|github» "
            "или запустите Ollama с локальными моделями."
        )


def print_agents_overview(con: Console) -> None:
    agents = build_agents()
    con.header(f"NanoCode · {len(AI_TITLES)} ИИ и {len(agents)} агентов")
    for sup in range(len(AI_TITLES)):
        group = [agent for agent in agents if agent.supervisor == sup]
        scouts = sum(1 for a in group if a.kind == "scout")
        thinkers = sum(1 for a in group if a.kind == "thinker")
        runners = sum(1 for a in group if a.kind == "runner")
        con.line(f"AI-{sup + 1} {AI_TITLES[sup]} — {len(group)} агентов", "bold")
        con.dim(
            f"    поисковиков: {scouts}, аналитиков: {thinkers}, исполнителей: {runners} · "
            f"id: ai{sup + 1}-*"
        )
    counts = {"scout": 0, "thinker": 0, "runner": 0}
    for agent in agents:
        counts[agent.kind] = counts.get(agent.kind, 0) + 1
    con.line()
    con.line(f"Итого: {len(AI_TITLES)} ИИ × 10 = {len(agents)} агентов.", "green")
    con.info(f"{counts['scout']} поисковиков — ищут пакеты и команды в официальных репозиториях Arch и AUR.")
    con.info(
        f"{counts['thinker']} аналитиков — {len(AI_TITLES)} ИИ-аналитиков, "
        f"{len(AI_TITLES)} оценщиков и {len(AI_TITLES)} аудиторов безопасности."
    )
    con.info(
        f"{counts['runner']} исполнителей — {len(AI_TITLES)} проверяющих окружение "
        f"и {len(AI_TITLES)} запускающих выбранный вариант."
    )
    con.dim("Только один подтверждённый вариант запускается; ИИ не генерирует shell-команды.")


def answer_once(con: Console, pool: AIPool, question: str) -> int:
    messages = [
        {"role": "system", "content": ASK_SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]
    con.log(f"Вопрос ИИ: «{short(question, 120)}»")
    try:
        with Thinking(con):
            answer, route = pool.ask(
                messages, preferred_slot=0, max_tokens=1000, temperature=0.4
            )
    except AIError as exc:
        con.log(f"Ошибка ИИ: {short(str(exc), 120)}")
        con.error(str(exc))
        return 1
    con.log(f"Ответ от {route.provider}:{route.model} — {len(answer)} симв.")
    con.line(answer)
    return 0


class NanoCodeREPL:
    """One prompt line at the bottom; answers and install logs appear above it."""

    PROMPT = "❯ "

    def __init__(
        self,
        config: Config,
        console: Console | None = None,
        *,
        pool: AIPool | None = None,
        workflow: InstallWorkflow | None = None,
        workspace: str | None = None,
    ) -> None:
        self.config = config
        self.console = console or Console()
        self.pool = pool
        self._fixed_workflow = workflow
        self.workspace_explicit = workspace is not None
        self.workspace = Workspace(workspace or os.getcwd())
        self.workflow: InstallWorkflow | None = None
        self.history: list[dict[str, str]] = [{"role": "system", "content": ASK_SYSTEM_PROMPT}]
        self._readline = None
        self._history_file = None

    # ------------------------------------------------------------------ run
    def run(self) -> int:
        con = self.console
        self._print_banner()
        self._setup_readline()
        if not self.workspace_explicit:
            self._select_workspace()
        if self.pool is None:
            self.pool = create_pool(con, self.config)
            if self.pool is None:
                return 1
        else:
            print_pool_status(con, self.pool)
        if self._fixed_workflow is not None:
            self.workflow = self._fixed_workflow
        else:
            self.workflow = InstallWorkflow(
                config=self.config, pool=self.pool, console=con
            )
        while True:
            self._draw_prompt()
            try:
                text = con.ask("").strip()
            except EOFError:
                con.line()
                self._save_history()
                return 0
            except KeyboardInterrupt:
                con.line()
                self._save_history()
                return 0
            if not text:
                continue
            self._add_readline_history(text)
            if self._handle_line(text):
                self._save_history()
                return 0

    # -------------------------------------------------------------- routing
    def _handle_line(self, text: str) -> bool:
        con = self.console
        lowered = text.strip().lower()
        if lowered in EXIT_WORDS:
            con.info("До встречи.")
            return True
        if lowered in CLEAR_WORDS:
            self.history = [{"role": "system", "content": ASK_SYSTEM_PROMPT}]
            con.info("Контекст очищен.")
            return False
        if lowered in MODEL_WORDS:
            print_pool(con, self.pool)
            return False
        if lowered in AGENT_WORDS:
            print_agents_overview(con)
            return False
        if lowered in HELP_WORDS:
            self._print_help()
            return False
        if lowered.startswith("/workspace"):
            self._cmd_workspace(text)
            return False
        if lowered in ("/files", "/ls"):
            self._cmd_files()
            return False
        if lowered in ("/status", "/info", "/system"):
            self._cmd_status()
            return False
        if lowered.startswith("/download "):
            self._cmd_download(text)
            return False
        if lowered.startswith("/create "):
            self._cmd_create(text)
            return False
        if lowered.startswith("/edit "):
            self._cmd_edit(text)
            return False
        if lowered.startswith("/presentation ") or lowered.startswith("/present "):
            self._cmd_presentation(text)
            return False
        if lowered.startswith("/search ") or lowered.startswith("/поиск "):
            self._cmd_search(text)
            return False
        for prefix in INSTALL_PREFIXES:
            if lowered.startswith(prefix):
                request = text.strip()[len(prefix) :].strip()
                if not request:
                    con.warn("Напишите название программы: /install blender")
                    return False
                self._run_install(request)
                return False
        if text.startswith("/"):
            con.warn(f"Неизвестная команда {text.split()[0]}. Введите /help.")
            return False
        lowered_for_files = lowered
        file_triggers = (
            "создай файл ",
            "создать файл ",
            "новый файл ",
        )
        for trigger in file_triggers:
            if lowered_for_files.startswith(trigger):
                rest = text[len(trigger):].strip().replace(": ", " ", 1)
                self._cmd_create("/create " + rest)
                return False
        edit_triggers = ("измени файл ", "отредактируй файл ", "добавь в файл ")
        for trigger in edit_triggers:
            if lowered_for_files.startswith(trigger):
                rest = text[len(trigger):].strip().replace(": ", " ", 1)
                self._cmd_edit("/edit " + rest)
                return False
        if lowered_for_files.startswith("создай презентацию ") or lowered_for_files.startswith(
            "презентация "
        ):
            trigger = "создай презентацию " if lowered_for_files.startswith("создай презентацию ") else "презентация "
            rest = text[len(trigger):].strip()
            self._cmd_presentation("/presentation " + rest)
            return False
        if lowered_for_files in ("покажи файлы", "список файлов", "файлы"):
            self._cmd_files()
            return False
        if lowered_for_files.startswith("найди в интернете ") or lowered_for_files.startswith("поищи ") or lowered_for_files.startswith("поиск "):
            trigger = "найди в интернете " if lowered_for_files.startswith("найди в интернете ") else ("поищи " if lowered_for_files.startswith("поищи ") else "поиск ")
            rest = text[len(trigger):].strip()
            self._cmd_search("/search " + rest)
            return False
        if lowered_for_files.startswith("/workspace") is False and lowered_for_files.startswith("рабочая папка "):
            rest = text[len("рабочая папка "):].strip()
            self._cmd_workspace("/workspace " + rest)
            return False

        if route_request(text) == "install":
            self._run_install(text)
            return False
        self._answer(text)
        return False

    def _run_install(self, request: str) -> None:
        con = self.console
        lowered = request.lower()
        if "торрент" in lowered or "torrent" in lowered:
            con.step("Уточнение загрузки")
            con.line("Уточните, что именно нужно скачать с торрента.")
            try:
                clarification = con.ask("Что именно скачать? ").strip()
            except (EOFError, KeyboardInterrupt):
                clarification = ""
            if clarification:
                request = clarification
        con.log(f"Установка: «{short(request, 100)}»")
        try:
            self.workflow.run(request)
        except KeyboardInterrupt:
            con.line()
            con.warn("Операция прервана.")
        except AIError as exc:
            con.log(f"Ошибка ИИ: {short(str(exc), 120)}")
            con.error(str(exc))

    def _answer(self, question: str) -> None:
        con = self.console
        con.log(f"Вопрос ИИ: «{short(question, 120)}»")
        # Decide if web search is needed (local heuristic)
        search_context = ""
        if _needs_web_search(question):
            q = question
            con.step(f"Ищу в интернете: {q}…")
            with Thinking(con):
                results = search_web(q)
            search_context = "\n".join(
                f"- {r['title']}: {r['snippet']} ({r['url']})" for r in results
            )
        messages = [*self.history, {"role": "user", "content": question}]
        if search_context:
            messages.append({"role": "system", "content": f"Результаты поиска:\n{search_context}"})
        try:
            with Thinking(con):
                answer, route = self.pool.ask(
                    messages,
                    preferred_slot=0,
                    max_tokens=1000,
                    temperature=0.4,
                )
        except AIError as exc:
            con.log(f"Ошибка ИИ: {short(str(exc), 120)}")
            con.error(str(exc))
            return
        con.log(f"Ответ от {route.provider}:{route.model} — {len(answer)} симв.")
        con.line()
        con.line(f"{CLAW_GLYPH} NanoCode", "bold")
        con.line(answer)
        con.line()
        self.history.append({"role": "user", "content": question})
        self.history.append({"role": "assistant", "content": answer})
        if len(self.history) > 13:
            self.history = [self.history[0], *self.history[-12:]]

    # -------------------------------------------------------- workspace select
    def _select_workspace(self) -> None:
        con = self.console
        con.line()
        con.line("Выберите рабочую папку", "bold")
        con.dim("Стрелками выберите папку в хранилище; Enter — открыть/выбрать.")
        if not (self.console.inp is sys.stdin and sys.stdin.isatty()):
            try:
                answer = con.ask("Рабочая папка (Enter — текущая): ").strip()
            except (EOFError, KeyboardInterrupt):
                answer = ""
            if answer:
                try:
                    self.workspace = Workspace(answer)
                except WorkspaceError as exc:
                    con.warn(str(exc))
            con.ok(f"Рабочая папка: {self.workspace.root}")
            return
        path = Path(os.getcwd())
        while True:
            try:
                entries = [".."] + sorted(
                    p.name for p in path.iterdir() if p.is_dir()
                )
            except OSError:
                entries = [".."]
            entries = entries + ["[Выбрать эту папку]"]
            idx = select(con, f"Хранилище: {path}", entries)
            if idx is None:
                self.workspace = Workspace(path)
                con.ok(f"Рабочая папка: {self.workspace.root}")
                return
            choice = entries[idx]
            if choice == "[Выбрать эту папку]":
                self.workspace = Workspace(path)
                con.ok(f"Рабочая папка: {self.workspace.root}")
                return
            if choice == "..":
                path = path.parent
            else:
                path = path / choice

    # ---------------------------------------------------------------- output
    def _print_banner(self) -> None:
        con = self.console
        con.line()
        show_splash(con, __version__)
        con.line()
        con.line(f"{CLAW_GLYPH} {APP_NAME} {__version__}", "bold")
        con.dim("  Терминальный ИИ: вопросы и установка программ в Arch Linux.")
        con.dim("  Пишите запрос одной строкой: «Скачай мне Майнкрафт» или вопрос.")
        con.dim(
            "  /help — команды · /models — ИИ · /agents — 100 агентов · "
            "/clear — новый диалог · /exit — выход"
        )
        con.dim("  Мини-лог: время │ действие — всё, что делает NanoCode.")

    def _print_help(self) -> None:
        con = self.console
        con.line("Команды", "bold")
        con.line("  просто текст       вопрос к ИИ или установка: «Скачай мне Майнкрафт»")
        con.line("  /install <текст>   принудительно запустить установку")
        con.line("  /models            показать 10 ИИ-ролей и бесплатные модели")
        con.line("  /agents            показать 10 ИИ и 100 агентов")
        con.line("  /clear             очистить контекст диалога")
        con.line("  /exit              выход (также Ctrl+D или Ctrl+C)")
        con.dim(
            "  Мини-лог «время │ действие» показывает, что NanoCode делает сейчас; "
            "«thinking ⠋» — ожидание ответа ИИ (терминальный спиннер)."
        )
        con.dim(
            "  Служебные команды оболочки: nanocode setup, nanocode doctor, "
            "nanocode agents, nanocode --help"
        )
        con.dim(
            "  Файлы: /workspace <путь>, /files, /create <путь> <описание>, "
            "/edit <путь> <инструкция>, /presentation <тема>"
        )
        con.dim("  Статус: /status — модель, токены, RAM, CPU, GPU, диск")
        con.dim("  Поиск: /search <запрос> — поиск в интернете")

    # -------------------------------------------------------------- files
    def _cmd_workspace(self, text: str) -> None:
        con = self.console
        parts = text.strip().split(maxsplit=1)
        if len(parts) == 1:
            con.info(f"Рабочая папка: {self.workspace.root}")
            return
        try:
            self.workspace = Workspace(parts[1].strip())
        except WorkspaceError as exc:
            con.error(str(exc))
            return
        con.ok(f"Рабочая папка: {self.workspace.root}")

    def _cmd_download(self, text: str) -> None:
        con = self.console
        parts = text.strip().split(maxsplit=2)
        if len(parts) < 2:
            con.warn("Использование: /download <url> [имя_файла]")
            return
        url = parts[1]
        filename = parts[2].strip() if len(parts) > 2 else (url.rstrip("/").split("/")[-1] or "downloaded")
        if not shutil.which("curl"):
            con.error("curl не найден.")
            return
        con.step(f"Скачиваю {url}…")
        try:
            dest = self.workspace.resolve(filename)
        except WorkspaceError as exc:
            con.error(str(exc))
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            result = subprocess.run(
                ["curl", "-fL", "--retry", "2", "-o", str(dest), url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            con.error(f"не удалось запустить curl: {exc}")
            return
        if result.returncode == 0 and dest.is_file():
            con.ok(f"Файл скачан: {dest}")
        else:
            con.error(f"Не удалось скачать файл (код {result.returncode}).")

    def _cmd_files(self) -> None:
        con = self.console
        files = self.workspace.list_files()
        if not files:
            con.info("Файлов нет.")
            return
        con.line("Файлы в рабочей папке:", "bold")
        for name in files:
            con.line(f"  {name}")

    def _cmd_status(self) -> None:
        con = self.console
        info = system_status()
        con.line(f"{CLAW_GLYPH} NanoCode · Статус системы", "bold")
        con.line("─" * 40, "dim")
        con.line("MODEL", "bold")
        if self.pool is not None:
            worker = self.pool.workers[0]
            con.line(f"  {worker.route.model}")
            con.line(f"  {worker.route.provider}")
            con.line("  ● Online")
        else:
            con.line("  N/A")
        con.line("TOKENS LEFT", "bold")
        con.line("  N/A")
        con.line("SYSTEM", "bold")
        con.line(f"  RAM    {info['ram_used']} / {info['ram_total']} ({info['ram_percent']})")
        con.line(f"  CPU    {info['cpu']}")
        con.line(f"  GPU    {info['gpu']}")
        con.line(f"  DISK   {info['disk_used']} / {info['disk_total']} ({info['disk_percent']})")

    def _cmd_create(self, text: str) -> None:
        con = self.console
        parts = text.strip().split(maxsplit=2)
        if len(parts) < 2:
            con.warn("Использование: /create <путь> <описание>")
            return
        relative = parts[1]
        description = parts[2] if len(parts) > 2 else ""
        if not description:
            con.warn("Добавьте описание файла после пути.")
            return
        con.step(f"Создаю файл {relative}…")
        content = self._ai_file_content(
            f"Создай содержимое файла '{relative}' по запросу: {description}. "
            "Верни только содержимое файла, без пояснений и без markdown-ограждений."
        )
        if content is None:
            return
        try:
            path = self.workspace.write_text(relative, content)
        except WorkspaceError as exc:
            con.error(str(exc))
            return
        con.ok(f"Файл создан: {path}")

    def _cmd_edit(self, text: str) -> None:
        con = self.console
        parts = text.strip().split(maxsplit=2)
        if len(parts) < 3:
            con.warn("Использование: /edit <путь> <инструкция>")
            return
        relative = parts[1]
        instruction = parts[2]
        try:
            current = self.workspace.read_text(relative)
        except WorkspaceError as exc:
            con.error(str(exc))
            return
        con.step(f"Изменяю файл {relative}…")
        content = self._ai_file_content(
            f"Измени файл '{relative}' по инструкции: {instruction}.\n"
            f"Текущее содержимое:\n{current}\n"
            "Верни полное новое содержимое файла, без пояснений и без markdown-ограждений."
        )
        if content is None:
            return
        try:
            path = self.workspace.write_text(relative, content)
        except WorkspaceError as exc:
            con.error(str(exc))
            return
        con.ok(f"Файл обновлён: {path}")

    def _cmd_presentation(self, text: str) -> None:
        con = self.console
        topic = text.strip().split(maxsplit=1)
        topic = topic[1] if len(topic) > 1 else ""
        if not topic:
            con.warn("Использование: /presentation <тема>")
            return
        con.step(f"Создаю презентацию «{topic}»…")
        raw = self._ai_file_content(
            f"Создай структуру презентации по теме: {topic}.\n"
            "Верни только JSON-массив объектов с полями title и bullets (массив строк). "
            "Без пояснений и без markdown-ограждений."
        )
        if raw is None:
            return
        try:
            slides = json.loads(raw)
            if not isinstance(slides, list):
                raise ValueError("Ожидался массив слайдов")
        except (json.JSONDecodeError, ValueError):
            con.error("ИИ вернул неверный формат презентации.")
            return
        filename = "presentation.html"
        try:
            path = self.workspace.create_presentation(filename, topic, slides)
        except WorkspaceError as exc:
            con.error(str(exc))
            return
        con.ok(f"Презентация создана: {path}")

    def _cmd_search(self, text: str) -> None:
        con = self.console
        parts = text.strip().split(maxsplit=1)
        query = parts[1] if len(parts) > 1 else ""
        if not query:
            con.warn("Использование: /search <запрос>")
            return
        con.step(f"Ищу в интернете: {query}…")
        with Thinking(con):
            results = search_web(query)
        con.line(format_results(results))

    def _ai_file_content(self, prompt: str) -> str | None:
        con = self.console
        if self.pool is None:
            self.pool = create_pool(con, self.config)
            if self.pool is None:
                return None
        try:
            with Thinking(con):
                answer, _route = self.pool.ask(
                    [{"role": "system", "content": "Ты помощник по файлам. Отвечай только содержимым, без пояснений."},
                     {"role": "user", "content": prompt}],
                    preferred_slot=0,
                    max_tokens=2000,
                    temperature=0.3,
                )
        except AIError as exc:
            con.error(str(exc))
            return None
        # strip markdown code fences if present
        text = answer.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if len(lines) >= 2:
                text = "\n".join(lines[1:])
            if text.endswith("```"):
                text = text[: -3].rstrip()
        return text

    def _draw_prompt(self) -> None:
        con = self.console
        width = shutil.get_terminal_size((80, 24)).columns
        width = max(24, min(width, 100))
        con.line("─" * width, "dim")
        label = self.PROMPT
        try:
            label.encode(getattr(con.out, "encoding", None) or "utf-8")
        except (UnicodeEncodeError, LookupError):
            label = "> "
        if con.color:
            label = con._c(label.strip(), "1;36") + " "
        con.raw(label)

    # ------------------------------------------------------------- readline
    def _setup_readline(self) -> None:
        if self.console.inp is not sys.stdin or not sys.stdin.isatty():
            return
        try:
            import readline
        except ImportError:
            return
        self._readline = readline
        try:
            path = data_dir() / "history"
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                readline.read_history_file(str(path))
            readline.set_history_length(500)
            try:
                readline.parse_and_bind("set enable-bracketed-paste on")
            except Exception:
                pass
            self._history_file = path
        except OSError:
            self._readline = None
            self._history_file = None

    def _add_readline_history(self, text: str) -> None:
        if self._readline is None:
            return
        try:
            self._readline.add_history(text)
        except Exception:
            pass

    def _save_history(self) -> None:
        if self._readline is None or self._history_file is None:
            return
        try:
            self._readline.write_history_file(str(self._history_file))
        except OSError:
            pass


__all__ = [
    "ASK_SYSTEM_PROMPT",
    "CLEAR_WORDS",
    "EXIT_WORDS",
    "MODEL_WORDS",
    "NanoCodeREPL",
    "answer_once",
    "create_pool",
    "print_agents_overview",
    "print_pool",
    "print_pool_status",
    "route_request",
]
