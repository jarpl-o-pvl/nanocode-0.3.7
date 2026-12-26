"""Command-line entry point and non-interactive commands for NanoCode.

Every function has its own command: ask, chat, install, create, edit, build,
files, read, write, find, mv, rm, run, search, pkg, github, key, agents,
providers, setup, doctor, repl, tui.
"""

from __future__ import annotations

import argparse
import getpass
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import APP_NAME, __version__
from .ai import (
    AIError,
    EXTRA_PROVIDER_SPECS,
    OpenRouterProvider,
    provider_label,
)
from .builder import (
    describe_result,
    edit_file_content,
    generate_file_content,
    run_build,
)
from .config import (
    Config,
    ConfigError,
    config_path,
    config_permissions_warning,
    load_config,
    save_config,
)
from .distros import detect_distro, install_command
from .files import Workspace, WorkspaceError
from .github import GitHubClient, GitHubError, collect_workspace_files
from .installer import Installer
from .repl import (
    ASK_SYSTEM_PROMPT,
    CLEAR_WORDS,
    EXIT_WORDS,
    MODEL_WORDS,
    NanoCodeREPL,
    answer_once,
    create_pool,
    print_agents_overview,
    print_pool,
)
from .ui import Console, Thinking
from .utils import short
from .websearch import SearchError, search_web_checked
from .workflow import InstallWorkflow

KEY_FIELDS = {
    "openrouter": "openrouter_api_key",
    "pollinations": "pollinations_api_key",
    "groq": "groq_api_key",
    "gemini": "gemini_api_key",
    "mistral": "mistral_api_key",
    "cerebras": "cerebras_api_key",
    "github": "github_token",
}
KEY_HINTS = {
    "openrouter": "https://openrouter.ai/settings/keys (бесплатные модели :free)",
    "pollinations": "https://enter.pollinations.ai/keys (если Classic API закрыт в вашем регионе)",
    "groq": "https://console.groq.com/keys (бесплатный тариф)",
    "gemini": "https://aistudio.google.com/apikey (бесплатный тариф)",
    "mistral": "https://console.mistral.ai/api-keys (бесплатный тариф)",
    "cerebras": "https://cloud.cerebras.ai (бесплатный тариф)",
    "github": "https://github.com/settings/tokens (права repo) — нужен для GitHub и GitHub Models",
}
_PIP_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,79}$")
_NPM_NAME_RE = re.compile(r"^(@[a-z0-9][a-z0-9._-]{0,40}/)?[a-z0-9][a-z0-9._-]{0,79}$")
_PRX_RE = re.compile(r"^[a-z0-9][a-z0-9+_-]{0,30}$")


def _workspace(args: argparse.Namespace) -> Workspace:
    return Workspace(getattr(args, "workspace", None) or os.getcwd())


def _pool_or_error(con: Console, cfg: Config):
    pool = create_pool(con, cfg)
    if pool is None:
        raise SystemExit(1)
    return pool


def _ask_loop(con: Console, pool) -> int:
    con.header("NanoCode · Режим вопросов")
    con.dim("Команды: /clear — новый контекст, /models — модели, /exit — выход.")
    history: list[dict[str, str]] = [{"role": "system", "content": ASK_SYSTEM_PROMPT}]
    while True:
        try:
            question = con.ask("\nВы: ").strip()
        except (EOFError, KeyboardInterrupt):
            con.line()
            return 0
        if not question:
            continue
        lowered = question.lower()
        if lowered in EXIT_WORDS:
            con.info("До встречи.")
            return 0
        if lowered in CLEAR_WORDS:
            history = [{"role": "system", "content": ASK_SYSTEM_PROMPT}]
            con.info("Контекст очищен.")
            continue
        if lowered in MODEL_WORDS:
            print_pool(con, pool)
            continue
        con.log(f"Вопрос ИИ: «{short(question, 120)}»")
        try:
            with Thinking(con):
                answer, route = pool.ask(
                    [*history, {"role": "user", "content": question}],
                    preferred_slot=0,
                    max_tokens=1000,
                    temperature=0.4,
                )
        except AIError as exc:
            con.log(f"Ошибка ИИ: {short(str(exc), 120)}")
            con.error(str(exc))
            continue
        con.log(f"Ответ от {route.provider}:{route.model} — {len(answer)} симв.")
        con.line()
        con.line("NanoCode:", "bold")
        con.line(answer)
        history.append({"role": "user", "content": question})
        history.append({"role": "assistant", "content": answer})
        if len(history) > 13:
            history = [history[0], *history[-12:]]


def _cmd_repl(cfg: Config, workspace: str | None = None) -> int:
    from .tui import run_tui
    return run_tui(cfg, workspace)


def _cmd_classic(cfg: Config, workspace: str | None = None) -> int:
    return NanoCodeREPL(cfg, Console(), workspace=workspace).run()


def _cmd_ask(args: argparse.Namespace, cfg: Config) -> int:
    con = Console()
    pool = create_pool(con, cfg)
    if pool is None:
        return 1
    question = " ".join(getattr(args, "question", []) or []).strip()
    if question:
        return answer_once(con, pool, question)
    return _ask_loop(con, pool)


def _cmd_install(args: argparse.Namespace, cfg: Config) -> int:
    con = Console()
    request = " ".join(args.request or []).strip()
    if not request:
        if not sys.stdin.isatty():
            con.error('Укажите запрос: nanocode install "Скачай мне Майнкрафт"')
            return 2
        try:
            request = con.ask("Что установить? ").strip()
        except (EOFError, KeyboardInterrupt):
            con.line()
            return 0
    if not request:
        con.error("Пустой запрос.")
        return 2
    if request.lower() in EXIT_WORDS:
        return 0

    pool = create_pool(con, cfg)
    if pool is None:
        return 1
    workflow = InstallWorkflow(
        config=cfg,
        pool=pool,
        console=con,
        assume_yes=bool(args.yes),
        dry_run=bool(args.dry_run),
        verbose=bool(args.verbose),
        non_interactive=not sys.stdin.isatty(),
    )
    try:
        return workflow.run(request, choice=args.choice)
    except KeyboardInterrupt:
        con.line()
        con.warn("Операция прервана.")
        return 130


def _cmd_agents(_args: argparse.Namespace) -> int:
    print_agents_overview(Console())
    return 0


def _cmd_providers(_args: argparse.Namespace, cfg: Config) -> int:
    con = Console()
    con.header(f"NanoCode · бесплатные ИИ-модели (10 ИИ-ролей)")
    pool = create_pool(con, cfg)
    if pool is None:
        return 1
    print_pool(con, pool)
    con.line()
    con.line("Как подключить 5 дополнительных ИИ и 10 разных моделей:", "bold")
    con.line("  nanocode key openrouter  — бесплатный ключ OpenRouter (до 10 моделей :free)")
    con.line("  nanocode key pollinations — ключ Pollinations, если Classic API закрыт в регионе")
    con.line("  nanocode key groq        — Groq (бесплатный тариф)")
    con.line("  nanocode key gemini      — Google Gemini (бесплатный тариф)")
    con.line("  nanocode key mistral     — Mistral (бесплатный тариф)")
    con.line("  nanocode key cerebras    — Cerebras (бесплатный тариф)")
    con.line("  nanocode key github      — GitHub токен (GitHub Models и доступ к GitHub)")
    con.line("  Ollama на 127.0.0.1:11434 — локальные бесплатные модели")
    con.line("  Без ключа — одна анонимная бесплатная модель Pollinations")
    states = []
    for name, field in (
        ("OpenRouter", "openrouter_api_key"),
        ("Groq", "groq_api_key"),
        ("Gemini", "gemini_api_key"),
        ("Mistral", "mistral_api_key"),
        ("Cerebras", "cerebras_api_key"),
        ("GitHub", "github_token"),
    ):
        states.append(f"{name}: {'задан' if getattr(cfg, field, None) else 'нет'}")
    con.dim(" · ".join(states))
    con.dim(f"Конфиг: {config_path()}")
    warning = config_permissions_warning()
    if warning:
        con.warn(warning)
    return 0


def _cmd_setup(_args: argparse.Namespace, cfg: Config) -> int:
    con = Console()
    con.header("NanoCode · бесплатные модели без оплаты")
    con.line("Без ключа NanoCode уже работает на одной анонимной бесплатной модели.")
    con.line("Для бесплатного ключа OpenRouter:")
    con.line("  1. Откройте https://openrouter.ai/settings/keys")
    con.line("  2. Создайте ключ. Карта и пополнение не нужны.")
    con.line("  3. Вставьте ключ ниже. Он сохранится только на этом компьютере.")
    con.dim("NanoCode использует только модели с суффиксом :free и нулевой ценой.")
    con.dim("Другие ИИ (Groq, Gemini, Mistral, Cerebras, GitHub): nanocode key <провайдер>.")
    warning = config_permissions_warning()
    if warning:
        con.warn(warning)
    if not sys.stdin.isatty():
        con.error("Для ввода ключа нужен интерактивный терминал.")
        return 1
    try:
        key = getpass.getpass("Ключ OpenRouter (Enter — пропустить): ").strip()
    except (EOFError, KeyboardInterrupt):
        con.line()
        return 130
    if not key:
        con.info("Ключ не изменён.")
        return 0

    provider = OpenRouterProvider(cfg.openrouter_base, key, timeout=cfg.request_timeout)
    con.step("Проверяю ключ и бесплатные модели…")
    try:
        provider.key_info()
        models = provider.list_free_models()
    except AIError as exc:
        con.error(f"Ключ не сохранён: {exc}")
        return 1
    if not models:
        con.warn(
            "Ключ принят, но бесплатные :free модели с нулевой ценой сейчас не найдены. "
            "Ключ не сохранён."
        )
        return 1

    cfg.openrouter_api_key = key
    try:
        path = save_config(cfg)
    except ConfigError as exc:
        con.error(str(exc))
        return 1
    con.ok(f"Ключ сохранён в {path} (права 600). Бесплатных моделей: {len(models)}.")
    con.info(f"NanoCode использует эти бесплатные модели среди {len(models)}.")
    return 0


def _cmd_key(args: argparse.Namespace, cfg: Config) -> int:
    con = Console()
    provider_name = (args.provider or "").strip().lower()
    if provider_name == "openrouter":
        if args.value is None and sys.stdin.isatty():
            # Reuse the full OpenRouter setup flow.
            return _cmd_setup(args, cfg)
    field = KEY_FIELDS.get(provider_name)
    if not field:
        con.error("Неизвестный провайдер. Доступно: " + ", ".join(KEY_FIELDS))
        return 2
    value = args.value
    if not value:
        if not sys.stdin.isatty():
            con.error("Укажите ключ или запустите команду в терминале: nanocode key " + provider_name)
            return 2
        con.info(f"Где взять ключ: {KEY_HINTS[provider_name]}")
        try:
            value = getpass.getpass(f"Ключ {provider_label(provider_name)} (Enter — пропустить): ").strip()
        except (EOFError, KeyboardInterrupt):
            con.line()
            return 130
    if not value:
        con.info("Ключ не изменён.")
        return 0
    setattr(cfg, field, value.strip())
    try:
        path = save_config(cfg)
    except ConfigError as exc:
        con.error(str(exc))
        return 1
    con.ok(f"Ключ {provider_label(provider_name)} сохранён в {path} (права 600).")
    if provider_name == "github":
        con.info("Этот токен включает GitHub-команды и модель GitHub Models.")
    return 0


def _cmd_doctor(_args: argparse.Namespace, cfg: Config) -> int:
    con = Console()
    con.header("NanoCode · диагностика")
    con.info(f"Python: {platform.python_version()} ({sys.executable})")
    pretty = ""
    try:
        with open("/etc/os-release", "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("PRETTY_NAME="):
                    pretty = line.split("=", 1)[1].strip().strip('"')
                    break
    except OSError:
        pass
    distro_key, distro_name, manager = detect_distro()
    con.info(f"Система: {pretty or distro_name or platform.platform()} · менеджер пакетов: {manager or 'нет'}")
    tools = (
        "pacman",
        "sudo",
        "doas",
        "pkexec",
        "yay",
        "paru",
        "pikaur",
        "trizen",
        "pacaur",
        "pkg",
        "apt",
        "dnf",
        "curl",
        "wget",
        "git",
        "pip",
        "npm",
        "makepkg",
        "bsdtar",
        "ollama",
    )
    for name in tools:
        found = shutil.which(name)
        con.line(f"  {name:<7} {'найден: ' + found if found else 'не найден'}")
    installer = Installer()
    for source, label in (("official", "официальные репозитории"), ("aur", "AUR")):
        report = installer.describe_methods(source)
        ready = sum(1 for _method, ok, _reason in report if ok)
        con.info(f"Способы установки ({label}): доступно {ready} из {len(report)}")
    con.info(f"Конфиг: {config_path()} ({'есть' if config_path().exists() else 'нет'})")
    warning = config_permissions_warning()
    if warning:
        con.warn(warning)
    if distro_key == "termux":
        con.info("Обнаружен Termux: пакеты ставятся через pkg, NanoCode установлен в $PREFIX.")
    elif not shutil.which("pacman"):
        con.warn(
            "pacman не найден: установка идёт через менеджер системы "
            "(pkg/apt/dnf/zypper/apk/emerge), а на Arch доступны запасные способы."
        )

    pool = create_pool(con, cfg)
    if pool is None:
        return 1
    print_pool(con, pool)
    for note in pool.discovery_notes:
        con.dim(f"  {note}")
    return 0


# --------------------------------------------------------------- file tools
def _cmd_files(args: argparse.Namespace, _cfg: Config) -> int:
    con = Console()
    ws = _workspace(args)
    try:
        if getattr(args, "tree", False):
            names = ws.list_tree()
            con.line(f"Папка: {ws.root}", "bold")
            for name in names:
                con.line(f"  {name}")
            con.info(f"Файлов: {len(names)}")
            return 0
        dirs, files = ws.list_dir(getattr(args, "dir", "") or ".")
    except WorkspaceError as exc:
        con.error(str(exc))
        return 1
    con.line(f"Папка: {ws.root}", "bold")
    for name in dirs:
        con.line(f"  {name}/")
    for name in files:
        con.line(f"  {name}")
    return 0


def _cmd_read(args: argparse.Namespace, _cfg: Config) -> int:
    con = Console()
    ws = _workspace(args)
    try:
        content = ws.read_text(args.path)
    except WorkspaceError as exc:
        con.error(str(exc))
        return 1
    print(content, end="" if content.endswith("\n") else "\n")
    return 0


def _cmd_write(args: argparse.Namespace, _cfg: Config) -> int:
    con = Console()
    ws = _workspace(args)
    text = " ".join(args.text or [])
    if not text and not sys.stdin.isatty():
        text = sys.stdin.read()
    if not text:
        con.error("Укажите текст: nanocode write <файл> <текст> (или передайте текст через stdin).")
        return 2
    try:
        path = ws.write_text(args.path, text)
    except WorkspaceError as exc:
        con.error(str(exc))
        return 1
    con.ok(f"Файл сохранён: {path}")
    return 0


def _cmd_create(args: argparse.Namespace, cfg: Config) -> int:
    con = Console()
    ws = _workspace(args)
    description = " ".join(args.description or []).strip()
    if not description:
        con.error("Опишите, что должно быть в файле: nanocode create app.py \"игра змейка\"")
        return 2
    pool = _pool_or_error(con, cfg)
    con.step(f"ИИ создаёт файл {args.path}…")
    try:
        with Thinking(con):
            content, route = generate_file_content(pool, ws, args.path, description)
        path = ws.write_text(args.path, content)
    except AIError as exc:
        con.error(str(exc))
        return 1
    except (WorkspaceError, OSError) as exc:
        con.error(str(exc))
        return 1
    con.log(f"Ответ от {route.provider}:{route.model}")
    con.ok(f"Файл создан: {path}")
    return 0


def _cmd_edit(args: argparse.Namespace, cfg: Config) -> int:
    con = Console()
    ws = _workspace(args)
    instruction = " ".join(args.instruction or []).strip()
    if not instruction:
        con.error("Опишите изменение: nanocode edit app.py \"добавь кнопку старта\"")
        return 2
    pool = _pool_or_error(con, cfg)
    con.step(f"ИИ изменяет файл {args.path}…")
    try:
        with Thinking(con):
            content, route = edit_file_content(pool, ws, args.path, instruction)
        path = ws.write_text(args.path, content)
    except AIError as exc:
        con.error(str(exc))
        return 1
    except WorkspaceError as exc:
        con.error(str(exc))
        return 1
    con.log(f"Ответ от {route.provider}:{route.model}")
    con.ok(f"Файл изменён: {path}")
    return 0


def _cmd_build(args: argparse.Namespace, cfg: Config) -> int:
    con = Console()
    ws = _workspace(args)
    request = " ".join(args.request or []).strip()
    if not request:
        con.error('Опишите задачу обычными словами: nanocode build "создай игру змейка"')
        return 2
    pool = _pool_or_error(con, cfg)
    con.step(f"Собираю в {ws.root}: «{short(request, 80)}»")
    try:
        with Thinking(con):
            result = run_build(pool, ws, request, on_step=con.log)
    except AIError as exc:
        con.error(str(exc))
        return 1
    except KeyboardInterrupt:
        con.warn("Операция прервана.")
        return 130
    if result.get("text"):
        con.line()
        con.line(result["text"])
    summary = describe_result(result)
    if summary:
        con.line()
        con.line(summary)
    if result.get("route") is not None:
        con.log(f"Ответ от {result['route'].provider}:{result['route'].model}")
    if result.get("errors") and not (result.get("files") or result.get("deleted")):
        return 1
    if not (result.get("files") or result.get("deleted")):
        con.warn("ИИ не вернул файлы в нужном формате. Попробуйте переформулировать запрос.")
        return 2
    con.ok(f"Готово. Файлов в папке: {len(ws.list_tree())}")
    return 0


def _cmd_find(args: argparse.Namespace, _cfg: Config) -> int:
    con = Console()
    ws = _workspace(args)
    hits = ws.find_text(args.text)
    if not hits:
        con.info(f"Совпадений не найдено: {args.text}")
        return 1
    for line in hits:
        con.line(line)
    con.info(f"Найдено: {len(hits)}")
    return 0


def _cmd_mv(args: argparse.Namespace, _cfg: Config) -> int:
    con = Console()
    ws = _workspace(args)
    try:
        dst = ws.rename(args.src, args.dst)
    except WorkspaceError as exc:
        con.error(str(exc))
        return 1
    con.ok(f"Переименовано: {args.src} → {args.dst}")
    del dst
    return 0


def _cmd_rm(args: argparse.Namespace, _cfg: Config) -> int:
    con = Console()
    ws = _workspace(args)
    try:
        ws.delete(args.path)
    except WorkspaceError as exc:
        con.error(str(exc))
        return 1
    con.ok(f"Файл удалён: {args.path}")
    return 0


def _cmd_run(args: argparse.Namespace, _cfg: Config) -> int:
    con = Console()
    ws = _workspace(args)
    command = " ".join(args.cmdline or []).strip()
    if not command:
        con.error("Укажите команду: nanocode run python3 main.py")
        return 2
    shell = ["bash", "-lc", command] if shutil.which("bash") else ["sh", "-c", command]
    try:
        completed = subprocess.run(shell, cwd=str(ws.root))
    except OSError as exc:
        con.error(f"Не удалось запустить команду: {exc}")
        return 1
    return int(completed.returncode or 0)


def _cmd_search(args: argparse.Namespace, _cfg: Config) -> int:
    con = Console()
    query = " ".join(args.query or []).strip()
    if not query:
        con.error('Укажите запрос: nanocode search "linux kernel"')
        return 2
    con.step(f"Поиск: {query}…")
    try:
        results = search_web_checked(
            query, max_results=args.limit, provider=args.provider, timeout=15
        )
    except SearchError as exc:
        con.error(str(exc))
        return 1
    if not results:
        con.info("Ничего не найдено.")
        return 1
    for index, item in enumerate(results, 1):
        con.line(f"{index}. {item['title']}", "bold")
        con.line(f"   {item['url']}")
        if item.get("snippet"):
            con.dim(f"   {short(item['snippet'], 240)}")
    return 0


def _cmd_pkg(args: argparse.Namespace, _cfg: Config) -> int:
    con = Console()
    name = " ".join(args.name or []).strip()
    if not name:
        con.error("Укажите имя пакета: nanocode pkg firefox (или --pip requests, --npm typescript)")
        return 2
    kind = "system"
    if args.pip:
        kind = "pip"
    elif args.npm:
        kind = "npm"
    distro_key, distro_name, manager = detect_distro()

    if kind == "pip":
        if not _PIP_NAME_RE.fullmatch(name):
            con.error("Недопустимое имя пакета pip.")
            return 2
        argv = [sys.executable, "-m", "pip", "install", name]
        if "com.termux" not in sys.prefix:
            argv.insert(4, "--user")
        label = "pip " + name
    elif kind == "npm":
        if not _NPM_NAME_RE.fullmatch(name):
            con.error("Недопустимое имя пакета npm.")
            return 2
        if not shutil.which("npm"):
            con.error("npm не найден. Установите Node.js (Termux: pkg install nodejs).")
            return 1
        argv = ["npm", "install", "-g", name]
        label = "npm " + name
    else:
        if not _PRX_RE.fullmatch(name):
            con.error("Недопустимое имя пакета.")
            return 2
        if not manager:
            con.error("Пакетный менеджер не найден (pacman/pkg/apt/dnf/zypper/apk/emerge).")
            return 1
        argv = install_command(manager, name)
        if not argv:
            con.error(f"Нет команды установки для менеджера {manager}.")
            return 1
        if manager not in ("pkg", "emerge", "apk") and hasattr(os, "geteuid") and os.geteuid() != 0:
            for tool in ("sudo", "doas", "pkexec"):
                if shutil.which(tool):
                    argv = [tool] + argv
                    break
        label = f"{name} ({distro_name}, {manager})"

    con.info(f"Пакет: {label}")
    con.dim("Команда: " + " ".join(argv))
    if args.dry_run:
        con.ok("Dry-run: пакет не устанавливался.")
        return 0
    if not args.yes:
        if not sys.stdin.isatty():
            con.error("Нужно подтверждение. Добавьте --yes.")
            return 2
        if not con.confirm("Установить пакет?", default=True):
            con.info("Установка отменена.")
            return 0
    if kind == "system":
        installer = Installer()
        with Thinking(con):
            result = installer.install_generic(name)
        if result.ok:
            con.ok(result.message)
            return 0
        con.error(result.message)
        return 4
    con.step("Скачиваю и устанавливаю…")
    try:
        completed = subprocess.run(argv, capture_output=True, text=True)
    except OSError as exc:
        con.error(f"Не удалось запустить {argv[0]}: {exc}")
        return 1
    output = ((completed.stdout or "") + "\n" + (completed.stderr or "")).strip()
    if completed.returncode != 0:
        con.error(f"Команда завершилась с кодом {completed.returncode}.")
        if output:
            con.dim(output[-1500:])
        return 4
    con.ok(f"Пакет установлен: {name}")
    if output:
        con.dim(output[-800:])
    return 0


# ------------------------------------------------------------------- github
def _gh_client(cfg: Config) -> GitHubClient:
    if not cfg.github_token:
        raise GitHubError("Токен GitHub не задан. Выполните: nanocode key github")
    return GitHubClient(cfg.github_token)


def _split_repo(rest: list[str], cfg: Config) -> tuple[str, list[str]]:
    if rest and "/" in rest[0] and not rest[0].startswith(("/", ".")):
        return rest[0], rest[1:]
    if cfg.github_repo:
        return cfg.github_repo, rest
    return "", rest


def _cmd_github(args: argparse.Namespace, cfg: Config) -> int:
    con = Console()
    action = (args.action or "").strip().lower()
    rest = list(args.rest or [])
    if action in ("", "help"):
        con.line("GitHub-команды NanoCode:", "bold")
        con.line("  nanocode key github                    — сохранить токен GitHub")
        con.line("  nanocode github whoami                 — проверить токен и аккаунт")
        con.line("  nanocode github repos                  — список репозиториев")
        con.line("  nanocode github branches [REPO]        — ветки")
        con.line("  nanocode github commits [REPO] [-b B]  — последние коммиты")
        con.line("  nanocode github get REPO PATH [-b B]   — прочитать файл")
        con.line("  nanocode github push REPO -m \"текст\" [пути…] [--branch B] — коммит файлов папки")
        con.line("  nanocode github branch REPO NAME [--from B] — создать ветку")
        con.line("  nanocode github pr REPO \"Заголовок\" HEAD [--base B] — pull request")
        con.line("  nanocode github create-repo NAME [--private] — создать репозиторий")
        con.line("  nanocode github delete REPO PATH -m \"текст\" — удалить файл")
        return 0
    try:
        if action == "token":
            if rest:
                cfg.github_token = rest[0].strip()
                path = save_config(cfg)
                con.ok(f"Токен GitHub сохранён в {path} (права 600).")
                return 0
            if not sys.stdin.isatty():
                con.error("Введите токен в терминале: nanocode github token <ТОКЕН>")
                return 2
            con.info("Где взять токен: " + KEY_HINTS["github"])
            try:
                token = getpass.getpass("Токен GitHub (ввод скрыт): ").strip()
            except (EOFError, KeyboardInterrupt):
                con.line()
                return 130
            if not token:
                con.info("Токен не изменён.")
                return 0
            cfg.github_token = token
            path = save_config(cfg)
            con.ok(f"Токен GitHub сохранён в {path} (права 600).")
            return 0

        client = _gh_client(cfg)
        if action in ("whoami", "status"):
            user = client.whoami()
            con.ok(f"GitHub: {user['login']}" + (f" ({user['name']})" if user["name"] else ""))
            if user.get("html_url"):
                con.dim(f"  {user['html_url']} · публичных репозиториев: {user['public_repos']}")
            return 0
        if action == "repos":
            repos = client.list_repos(limit=args.limit)
            if not repos:
                con.info("Репозиториев не найдено.")
                return 0
            for repo in repos:
                mark = "🔒" if repo["private"] else "  "
                con.line(f"{mark} {repo['full_name']} [{repo['default_branch']}]")
                if repo["description"]:
                    con.dim(f"     {short(repo['description'], 120)}")
            con.info(f"Репозиториев: {len(repos)}")
            return 0
        if action == "create-repo":
            name = rest[0] if rest else ""
            if not name:
                con.error("Укажите имя: nanocode github create-repo my-project")
                return 2
            created = client.create_repo(name, private=bool(args.private), description=args.description or "")
            con.ok(f"Репозиторий создан: {created['full_name']} ({created['html_url']})")
            if not cfg.github_repo:
                cfg.github_repo = created["full_name"]
                save_config(cfg)
            return 0
        if action == "branches":
            repo, _left = _split_repo(rest, cfg)
            if not repo:
                con.error("Укажите репозиторий: nanocode github branches owner/name")
                return 2
            branches = client.list_branches(repo)
            con.line(f"Ветки {repo}:", "bold")
            for branch in branches:
                con.line(f"  {branch}")
            return 0
        if action == "commits":
            repo, _left = _split_repo(rest, cfg)
            if not repo:
                con.error("Укажите репозиторий: nanocode github commits owner/name")
                return 2
            commits = client.list_commits(repo, branch=args.branch, per_page=args.limit, path=args.path)
            if not commits:
                con.info("Коммитов нет (возможно, репозиторий пуст).")
                return 0
            con.line(f"Коммиты {repo}" + (f" [{args.branch}]" if args.branch else "") + ":", "bold")
            for item in commits:
                con.line(f"  {item['sha'][:7]} {item['date'][:10]} {item['author']}: {item['message']}")
            return 0
        if action == "get":
            repo, left = _split_repo(rest, cfg)
            if not repo or not left:
                con.error("Использование: nanocode github get REPO PATH")
                return 2
            content = client.get_file(repo, left[0], ref=args.branch)
            print(content, end="" if content.endswith("\n") else "\n")
            return 0
        if action == "push":
            repo, left = _split_repo(rest, cfg)
            if not repo:
                con.error("Укажите репозиторий: nanocode github push owner/name -m \"сообщение\"")
                return 2
            message = args.message or "Update files from NanoCode"
            if args.dry_run:
                con.info(f"Dry-run: коммит в {repo} ({args.branch or 'ветка по умолчанию'}), файлов: проверил бы папку.")
                return 0
            ws = _workspace(args)
            files = collect_workspace_files(ws)
            if left:
                wanted = [item.strip().lstrip("./") for item in left]
                files = {path: text for path, text in files.items() if path in wanted}
                missing = [path for path in wanted if path not in files]
                if missing:
                    con.warn("Не найдены или двоичные: " + ", ".join(missing))
            if not files:
                con.error("В папке нет текстовых файлов для коммита.")
                return 1
            con.step(f"Отправляю {len(files)} файл(ов) в {repo}…")
            result = client.push_files(repo, files, message, branch=args.branch)
            con.ok(f"Коммит {str(result.get('commit') or '')[:7]} в {result.get('branch')} ({repo})")
            if result.get("url"):
                con.dim(f"  {result['url']}")
            con.info("Файлы: " + ", ".join(result.get("files", [])[:12]))
            return 0
        if action == "delete":
            repo, left = _split_repo(rest, cfg)
            if not repo or not left:
                con.error('Использование: nanocode github delete REPO PATH -m "сообщение"')
                return 2
            result = client.delete_file(repo, left[0], args.message or f"Delete {left[0]}", branch=args.branch)
            con.ok(f"Файл удалён коммитом {str(result.get('commit') or '')[:7]}: {left[0]}")
            return 0
        if action == "branch":
            repo, left = _split_repo(rest, cfg)
            if not repo or not left:
                con.error("Использование: nanocode github branch REPO NAME [--from B]")
                return 2
            result = client.create_branch(repo, left[0], from_branch=args.from_branch or args.base)
            con.ok(f"Ветка создана: {result['branch']} от {result['from']} ({result['sha'][:7]})")
            return 0
        if action == "pr":
            repo, left = _split_repo(rest, cfg)
            if not repo or len(left) < 2:
                con.error('Использование: nanocode github pr REPO "Заголовок" HEAD [--base B]')
                return 2
            result = client.create_pr(repo, left[0], left[1], base=args.base, body=args.body or "")
            con.ok(f"Pull request #{result['number']} создан: {result['url']}")
            return 0
        con.error(f"Неизвестное действие GitHub: {action}. Введите: nanocode github")
        return 2
    except GitHubError as exc:
        con.error(str(exc))
        return 1
    except (ConfigError, OSError) as exc:
        con.error(str(exc))
        return 1


def _cmd_tui(args: argparse.Namespace, cfg: Config) -> int:
    from .tui import run_tui
    return run_tui(cfg, getattr(args, "directory", None) or getattr(args, "workspace", None))


def _cmd_ui(args: argparse.Namespace, cfg: Config) -> int:
    from .webui import run_web
    return run_web(
        cfg,
        getattr(args, "directory", None) or getattr(args, "workspace", None),
        host=getattr(args, "host", None) or "127.0.0.1",
        port=getattr(args, "port", None) or 3000,
    )


# -------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nanocode",
        description=(
            "NanoCode — терминальный ИИ: вопросы, создание файлов обычными словами, "
            "установка программ (Arch, Termux, Linux), GitHub и 10 ИИ с 100 агентами. "
            "Запустите «nanocode» без аргументов: полноэкранный интерфейс."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument(
        "--workspace",
        "-w",
        metavar="DIR",
        help="рабочая папка для файловых операций (по умолчанию текущая)",
    )
    parser.add_argument(
        "--no-animation",
        action="store_true",
        help="отключить анимации и Live-строки",
    )
    parser.add_argument(
        "--classic",
        action="store_true",
        help="запустить старый однострочный интерфейс вместо полноэкранного",
    )
    sub = parser.add_subparsers(dest="command")

    ask = sub.add_parser(
        "ask",
        help="режим вопросов: спросить ИИ",
        description="Задайте вопрос. Без текста откроется диалог с историей и командами /clear, /models, /exit.",
    )
    ask.add_argument("question", nargs="*", help="текст вопроса")

    chat = sub.add_parser(
        "chat",
        help="открыть диалог с ИИ (как ask без текста)",
        description="Диалог с ИИ. Команды: /clear, /models, /exit.",
    )
    chat.add_argument("question", nargs="*", help=argparse.SUPPRESS)

    tui = sub.add_parser("tui", help="полноэкранный интерфейс (две панели, чат, файлы)")
    tui.add_argument("directory", nargs="?", help="рабочая папка")

    ui = sub.add_parser("ui", aliases=["webui"], help="веб-интерфейс NanoCode в браузере")
    ui.add_argument("directory", nargs="?", help="рабочая папка проекта")
    ui.add_argument("--host", default="127.0.0.1", help="адрес сервера (по умолчанию 127.0.0.1)")
    ui.add_argument("--port", type=int, default=3000, help="порт сервера (по умолчанию 3000)")

    install = sub.add_parser(
        "install",
        aliases=["nano"],
        help="установить программу по описанию (Arch: 100 агентов, AUR; Linux/Termux: менеджер пакетов)",
        description=(
            "Опишите программу обычными словами или сленгом. NanoCode найдёт пакеты "
            "в официальных репозиториях Arch и AUR или установит через менеджер пакетов системы, "
            "спросит выбор и подтверждение, затем установит."
        ),
    )
    install.add_argument(
        "request",
        nargs="*",
        help='запрос, например: "Скачай мне Майнкрафт"',
    )
    install.add_argument(
        "--choice",
        "-c",
        metavar="N|ИМЯ",
        help="выбрать вариант по номеру или имени пакета без вопроса",
    )
    install.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="подтвердить установку без вопроса (вариант 1, если не задан --choice)",
    )
    install.add_argument(
        "--dry-run",
        action="store_true",
        help="показать план и команду, но ничего не устанавливать",
    )
    install.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="показать журнал всех 100 агентов",
    )

    build = sub.add_parser(
        "build",
        aliases=["do"],
        help="создать проект или файлы обычными словами через ИИ",
        description='Пример: nanocode build "создай игру змейка" — ИИ создаст файлы в рабочей папке.',
    )
    build.add_argument("request", nargs="*", help="что создать или изменить")

    create = sub.add_parser("create", help="создать один файл через ИИ")
    create.add_argument("path", help="путь файла в рабочей папке")
    create.add_argument("description", nargs="*", help="что должно быть в файле")

    edit = sub.add_parser("edit", help="изменить файл через ИИ")
    edit.add_argument("path", help="путь файла в рабочей папке")
    edit.add_argument("instruction", nargs="*", help="что изменить")

    files = sub.add_parser("files", aliases=["ls"], help="список файлов рабочей папки")
    files.add_argument("dir", nargs="?", help="папка внутри рабочей папки")
    files.add_argument("--tree", "-r", action="store_true", help="все файлы рекурсивно")

    read = sub.add_parser("read", aliases=["cat"], help="прочитать файл")
    read.add_argument("path", help="путь файла в рабочей папке")

    write = sub.add_parser("write", help="записать текст в файл")
    write.add_argument("path", help="путь файла в рабочей папке")
    write.add_argument("text", nargs="*", help="содержимое (или передайте через stdin)")

    find = sub.add_parser("find", aliases=["grep"], help="найти текст в файлах папки")
    find.add_argument("text", help="что искать")

    mv = sub.add_parser("mv", aliases=["rename"], help="переименовать файл")
    mv.add_argument("src")
    mv.add_argument("dst")

    rm = sub.add_parser("rm", aliases=["delete"], help="удалить файл")
    rm.add_argument("path")

    run = sub.add_parser("run", aliases=["exec"], help="выполнить команду в рабочей папке")
    run.add_argument("cmdline", nargs="+", help="команда целиком")

    search = sub.add_parser("search", aliases=["web"], help="поиск в интернете")
    search.add_argument("query", nargs="+", help="поисковый запрос")
    search.add_argument("--provider", choices=["duckduckgo", "wikipedia"], default="duckduckgo")
    search.add_argument("--limit", type=int, default=5)

    pkg = sub.add_parser("pkg", aliases=["download"], help="скачать и установить пакет (pacman/pkg/apt/dnf/pip/npm)")
    pkg.add_argument("name", nargs="+", help="имя пакета")
    pkg.add_argument("--pip", action="store_true", help="установить пакет Python через pip")
    pkg.add_argument("--npm", action="store_true", help="установить пакет Node.js через npm")
    pkg.add_argument("--yes", "-y", action="store_true", help="подтвердить без вопроса")
    pkg.add_argument("--dry-run", action="store_true", help="только показать команду")

    key = sub.add_parser("key", aliases=["connect"], help="сохранить ключ ИИ или GitHub (openrouter, groq, gemini, mistral, cerebras, github)")
    key.add_argument("provider", help="openrouter | groq | gemini | mistral | cerebras | github")
    key.add_argument("value", nargs="?", help="ключ (иначе спросит скрыто)")

    github = sub.add_parser(
        "github",
        aliases=["gh"],
        help="GitHub: аккаунт, репозитории, ветки, коммиты, файлы, pull request",
        description="Примеры: nanocode github whoami; nanocode github repos; nanocode github push owner/repo -m \"обновление\".",
    )
    github.add_argument("action", nargs="?", help="whoami|repos|branches|commits|get|push|branch|pr|create-repo|delete|token")
    github.add_argument("rest", nargs="*", help="аргументы действия")
    github.add_argument("--repo", "-r", help="репозиторий по умолчанию (owner/name)")
    github.add_argument("--branch", "-b", help="ветка")
    github.add_argument("--from", dest="from_branch", help="исходная ветка для новой ветки")
    github.add_argument("--base", help="базовая ветка для pull request")
    github.add_argument("--message", "-m", help="сообщение коммита")
    github.add_argument("--title", help="заголовок pull request")
    github.add_argument("--body", help="описание pull request")
    github.add_argument("--path", help="путь файла для фильтра коммитов")
    github.add_argument("--limit", "-n", type=int, default=10, help="сколько записей показать")
    github.add_argument("--private", action="store_true", help="сделать репозиторий приватным")
    github.add_argument("--description", help="описание нового репозитория")
    github.add_argument("--dry-run", action="store_true", help="ничего не отправлять")
    github.add_argument("--yes", "-y", action="store_true", help=argparse.SUPPRESS)

    sub.add_parser("repl", help="старый однострочный интерфейс").add_argument(
        "workspace", nargs="?", help="рабочая папка"
    )
    sub.add_parser("agents", help="показать 10 ИИ и 100 агентов")
    sub.add_parser("providers", aliases=["models"], help="показать бесплатные ИИ-модели и настройку")
    sub.add_parser("setup", help="подключить бесплатный ключ OpenRouter")
    sub.add_parser("doctor", help="проверить окружение и доступные ИИ")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "no_animation", False):
        os.environ["NANOCODE_NO_ANIMATION"] = "1"
    try:
        cfg = load_config()
        if getattr(args, "repo", None):
            cfg.github_repo = args.repo
        if args.command is None:
            if sys.stdin.isatty() and sys.stdout.isatty():
                if getattr(args, "classic", False):
                    return _cmd_classic(cfg, getattr(args, "workspace", None))
                return _cmd_repl(cfg, getattr(args, "workspace", None))
            parser.print_help()
            return 0
        if args.command == "tui":
            if not (sys.stdin.isatty() and sys.stdout.isatty()):
                parser.print_help()
                return 0
            return _cmd_tui(args, cfg)
        if args.command in ("ui", "webui"):
            return _cmd_ui(args, cfg)
        if args.command == "repl":
            if sys.stdin.isatty() and sys.stdout.isatty():
                return _cmd_classic(
                    cfg,
                    getattr(args, "workspace", None) or getattr(args, "repl_workspace", None),
                )
            parser.print_help()
            return 0
        if args.command == "ask":
            return _cmd_ask(args, cfg)
        if args.command == "chat":
            args.question = []
            return _cmd_ask(args, cfg)
        if args.command in ("install", "nano"):
            return _cmd_install(args, cfg)
        if args.command in ("build", "do"):
            return _cmd_build(args, cfg)
        if args.command == "create":
            return _cmd_create(args, cfg)
        if args.command == "edit":
            return _cmd_edit(args, cfg)
        if args.command in ("files", "ls"):
            return _cmd_files(args, cfg)
        if args.command in ("read", "cat"):
            return _cmd_read(args, cfg)
        if args.command == "write":
            return _cmd_write(args, cfg)
        if args.command in ("find", "grep"):
            return _cmd_find(args, cfg)
        if args.command in ("mv", "rename"):
            return _cmd_mv(args, cfg)
        if args.command in ("rm", "delete"):
            return _cmd_rm(args, cfg)
        if args.command in ("run", "exec"):
            return _cmd_run(args, cfg)
        if args.command in ("search", "web"):
            return _cmd_search(args, cfg)
        if args.command in ("pkg", "download"):
            return _cmd_pkg(args, cfg)
        if args.command in ("key", "connect"):
            return _cmd_key(args, cfg)
        if args.command in ("github", "gh"):
            return _cmd_github(args, cfg)
        if args.command == "agents":
            return _cmd_agents(args)
        if args.command in ("providers", "models"):
            return _cmd_providers(args, cfg)
        if args.command == "setup":
            return _cmd_setup(args, cfg)
        if args.command == "doctor":
            return _cmd_doctor(args, cfg)
        parser.print_help()
        return 0
    except KeyboardInterrupt:
        Console().warn("Отменено.")
        return 130
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
