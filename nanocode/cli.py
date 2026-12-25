"""Command-line entry point and non-interactive commands for NanoCode."""

from __future__ import annotations

import argparse
import getpass
import os
import platform
import shutil
import sys

from . import APP_NAME, __version__
from .ai import AIError, OpenRouterProvider
from .config import (
    Config,
    ConfigError,
    config_path,
    config_permissions_warning,
    load_config,
    save_config,
)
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
from .installer import Installer
from .ui import Console, Thinking
from .utils import short
from .workflow import InstallWorkflow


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
    con.header("NanoCode · бесплатные ИИ-модели")
    pool = create_pool(con, cfg)
    if pool is None:
        return 1
    print_pool(con, pool)
    con.line()
    con.line("Как получить 5 разных бесплатных ИИ:", "bold")
    con.line("  1. nanocode setup — бесплатный ключ OpenRouter (оплата и карта не нужны).")
    con.line("  2. Ollama — локальные бесплатные модели на 127.0.0.1:11434.")
    con.line("  3. Без ключа — одна анонимная бесплатная модель Pollinations.")
    con.dim(
        f"Ключ OpenRouter: {'задан' if cfg.openrouter_api_key else 'не задан'} · "
        f"конфиг: {config_path()}"
    )
    warning = config_permissions_warning()
    if warning:
        con.warn(warning)
    return 0


def _cmd_setup(_args: argparse.Namespace, cfg: Config) -> int:
    con = Console()
    con.header("NanoCode · бесплатные модели без оплаты")
    con.line("Без ключа NanoCode уже работает на одной анонимной бесплатной модели.")
    con.line("Для 5 разных ИИ нужен бесплатный ключ OpenRouter:")
    con.line("  1. Откройте https://openrouter.ai/settings/keys")
    con.line("  2. Создайте ключ. Карта и пополнение не нужны.")
    con.line("  3. Вставьте ключ ниже. Он сохранится только на этом компьютере.")
    con.dim("NanoCode использует только модели с суффиксом :free и нулевой ценой.")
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
    if len(models) >= 5:
        con.info("NanoCode будет использовать 5 разных бесплатных моделей — по одной на ИИ.")
    else:
        con.warn(
            f"Сейчас доступно {len(models)} бесплатных моделей; остальные ИИ-роли "
            "займёт резервная модель."
        )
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
    con.info(f"Система: {pretty or platform.platform()}")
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
        "curl",
        "wget",
        "git",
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
    if not shutil.which("pacman"):
        con.warn(
            "pacman не найден: сработают только способы без pacman "
            "(curl + bsdtar в ~/.local). Полная установка рассчитана на Arch Linux."
        )

    pool = create_pool(con, cfg)
    if pool is None:
        return 1
    print_pool(con, pool)
    for note in pool.discovery_notes:
        con.dim(f"  {note}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nanocode",
        description=(
            "NanoCode — терминальный ИИ: вопросы и установка программ в Arch Linux "
            "с 5 ИИ и 50 агентами. Использует бесплатные модели. "
            "Запустите «nanocode» без аргументов: одна строка ввода, ответы сверху."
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

    install = sub.add_parser(
        "install",
        aliases=["nano"],
        help="режим NanoCode: установить программу",
        description=(
            "Опишите программу обычными словами или сленгом. NanoCode найдёт пакеты "
            "в официальных репозиториях Arch и AUR, спросит выбор и подтверждение, затем установит."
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
        help="показать журнал всех 50 агентов",
    )

    sub.add_parser("repl", help="старый однострочный интерфейс").add_argument(
        "workspace", nargs="?", help="рабочая папка"
    )
    sub.add_parser("agents", help="показать 5 ИИ и 50 агентов")
    sub.add_parser("providers", help="показать бесплатные ИИ-модели и настройку")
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
        if args.command is None:
            if sys.stdin.isatty() and sys.stdout.isatty():
                if getattr(args, "classic", False):
                    return _cmd_classic(cfg, getattr(args, "workspace", None))
                return _cmd_repl(cfg, getattr(args, "workspace", None))
            parser.print_help()
            return 0
        if args.command == "repl":
            if sys.stdin.isatty() and sys.stdout.isatty():
                return _cmd_classic(cfg, getattr(args, "workspace", None) or getattr(args, "repl_workspace", None))
            parser.print_help()
            return 0
        if args.command == "ask":
            return _cmd_ask(args, cfg)
        if args.command == "chat":
            args.question = []
            return _cmd_ask(args, cfg)
        if args.command in ("install", "nano"):
            return _cmd_install(args, cfg)
        if args.command == "agents":
            return _cmd_agents(args)
        if args.command == "providers":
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
