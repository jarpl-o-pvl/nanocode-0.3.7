"""NanoCode mode: 5 AI supervisors, 50 agents, trusted install."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from .agents import (
    AI_DUTIES,
    AI_TITLES,
    Agent,
    assign_scout_queries,
    build_agents,
    skip_pending,
    summarize_agents,
)
from .ai import AIError, AIPool, ModelRoute, build_pool
from .config import Config, load_config
from .installer import Installer
from .package_search import Candidate, PackageSearch, package_details
from .distros import detect_distro
from .ranking import (
    RankedCandidate,
    apply_ai_votes,
    blocked_candidates,
    match_choice,
    rank_candidates,
)
from .slang import Intent, merge_intent, parse_intent
from .ui import Console, Thinking
from .utils import extract_json_object, short

INTERPRETER_PROMPT = """Ты — интерпретатор запросов программы NanoCode для Arch Linux.
Пользователь просит установить программу, иногда сленгом или с опечатками.
Верни ТОЛЬКО JSON без пояснений и без Markdown:
{"query":"короткий запрос на английском для поиска пакета","display_name":"название программы","queries":["1-3 поисковых запроса"],"hints":["точные имена пакетов, если уверен"],"needs_choice":true}
Правила:
- query: только буквы, цифры, пробелы и дефис; не пиши команды терминала.
- hints: только точные имена пакетов Arch/AUR, в которых уверен; иначе пустой список.
- Для Minecraft: query "minecraft", hints ["prismlauncher"], needs_choice true.
- Для Photoshop на Linux предложи GIMP: query "gimp", hints ["gimp"].
- Если пользователь просит браузер, предложи Firefox.
- needs_choice true, если есть несколько разумных вариантов.
"""

ANALYST_PROMPT = """Ты — AI-{number} «{title}» в NanoCode. Твоя задача: {duty}.
Ты помогаешь выбрать ОДИН пакет для установки на Arch Linux. Ты не выполняешь команды и не придумываешь имена пакетов.
Правила выбора:
- Официальные репозитории Arch (source="official") надёжнее, чем AUR (source="aur", пользовательские PKGBUILD).
- Устаревшие AUR-пакеты не выбирай.
- Для Minecraft рекомендуй Prism Launcher (prismlauncher, official): открытый код, аккаунт Microsoft, моды. Официальный лаунчер из AUR — только альтернатива.
- Выбирай только из списка candidates по точному name и source.
Верни ТОЛЬКО JSON без Markdown:
{{"choice":"точное имя пакета из списка","source":"official или aur","confidence":0.0,"reason":"кратко по-русски","warnings":["если есть"]}}
"""


def _parse_confidence(value: Any, default: float = 0.5) -> float:
    if isinstance(value, bool):
        return default
    try:
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.endswith("%"):
                number = float(stripped[:-1]) / 100.0
            else:
                number = float(stripped)
        elif isinstance(value, (int, float)):
            number = float(value)
        else:
            return default
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    if number > 1.0 and number <= 100.0:
        number /= 100.0
    return max(0.0, min(1.0, number))


def _parse_opinion(
    raw: str,
    slot: int,
    route: ModelRoute,
    ranked: list[RankedCandidate],
) -> dict[str, Any]:
    data = extract_json_object(raw)
    candidates = [item.candidate for item in ranked]
    index = match_choice(data.get("choice"), data.get("source"), candidates)
    if index is None:
        raise ValueError("ИИ выбрал пакет вне списка кандидатов")
    chosen = candidates[index]
    raw_warnings = data.get("warnings")
    warnings: list[str] = []
    if isinstance(raw_warnings, list):
        for item in raw_warnings[:3]:
            if isinstance(item, str) and item.strip():
                warnings.append(short(item, 160))
    return {
        "ok": True,
        "slot": slot,
        "choice": chosen.name,
        "source": chosen.source,
        "confidence": _parse_confidence(data.get("confidence"), 0.5),
        "reason": short(data.get("reason") or "", 300),
        "warnings": warnings,
        "model": route.model,
        "provider": route.provider,
    }


def _source_label(candidate: Candidate) -> str:
    return candidate.repo if candidate.source == "official" else "AUR"


class InstallWorkflow:
    """Interactive or scripted NanoCode installation workflow."""

    def __init__(
        self,
        config: Config | None = None,
        pool: AIPool | None = None,
        search: PackageSearch | None = None,
        installer: Installer | None = None,
        console: Console | None = None,
        *,
        assume_yes: bool = False,
        dry_run: bool = False,
        verbose: bool = False,
        non_interactive: bool = False,
    ) -> None:
        self.config = config or load_config()
        self.console = console or Console()
        self.pool = pool or build_pool(self.config)
        self.search = search or PackageSearch(self.config)
        self.installer = installer or Installer()
        self.assume_yes = assume_yes
        self.dry_run = dry_run
        self.verbose = verbose
        self.non_interactive = non_interactive

    # ------------------------------------------------------------------ run
    def run(self, text: str, choice: str | int | None = None) -> int:
        con = self.console
        distro_key, distro_name, manager = detect_distro()
        import shutil as _shutil
        if distro_key != "arch" and not hasattr(self.installer, "tools") and _shutil.which("pacman") is None:
            return self._run_generic(text, distro_name, manager)
        agents = build_agents()
        con.header("NanoCode")
        con.log(f"Запрос на установку: «{short(text, 100)}»")
        local = parse_intent(text, assume_install=True)
        if not local.install:
            if local.question:
                con.warn(
                    "Это похоже на вопрос, а не на просьбу установить программу. "
                    "Для вопросов используйте: nanocode ask"
                )
            else:
                con.error("Пустой запрос. Опишите, какую программу установить.")
            skip_pending(agents, "запрос не на установку")
            self._summary(agents)
            return 2

        used_routes: set[str] = set()
        if local.recognized:
            intent = local
            slang = f" («{local.slang_hits[0]}»)" if local.slang_hits else ""
            con.info(f"Сленг распознан{slang}: {intent.display_name}")
            con.log(f"Сленг распознан: «{local.slang_hits[0]}» → {intent.display_name}" if local.slang_hits else f"Запрос распознан без ИИ: {intent.display_name}")
            if intent.note:
                con.dim(f"  {intent.note}")
        else:
            con.step("Распознаю запрос через ИИ…")
            con.log("ИИ-интерпретатор: отправляю запрос на распознавание")
            ai_data, route, error = self._interpret_with_ai(text, local)
            if route is not None:
                used_routes.add(route.id)
                con.log(f"ИИ-интерпретатор ответил: {route.provider}:{route.model}")
            intent = merge_intent(local, ai_data)
            if not intent.queries and not intent.app_query:
                con.error(
                    "Не удалось понять, какую программу установить."
                    + (f" {error}" if error else " Попробуйте другое название.")
                )
                skip_pending(agents, "запрос не распознан")
                self._summary(agents)
                return 2
            con.info(f"Цель: {intent.display_name or intent.app_query}")
            if error:
                con.dim(f"  ИИ-интерпретатор недоступен, использую локальный разбор: {short(error, 120)}")

        # ---------------------------------------------------------- scouts
        scouts = assign_scout_queries(agents, intent)
        con.step(f"Поиск: {len(scouts)} агентов ищут пакеты в официальных репозиториях Arch и AUR…")
        con.log(f"Поиск: {len(scouts)} агентов, запрос «{intent.app_query}»")
        found: list[Candidate] = []

        def scout_job(agent: Agent) -> list[Candidate]:
            query = agent.query or intent.app_query
            source_label = "официальные репозитории" if agent.source == "official" else "AUR"
            try:
                items = self.search.search(agent.source or "official", query)
                agent.finish("done", f"{source_label}, «{query}»: {len(items)} совпадений")
                return items
            except Exception as exc:
                agent.finish("error", short(exc, 180))
                return []

        with Thinking(con):
            with ThreadPoolExecutor(max_workers=8) as executor:
                for items in executor.map(scout_job, scouts):
                    found.extend(items)

        if self.verbose:
            for agent in scouts:
                con.dim(f"  {agent.id}: {agent.status} — {agent.detail}")

        unique: dict[tuple[str, str], Candidate] = {}
        for candidate in found:
            unique.setdefault(candidate.key, candidate)
        candidates = list(unique.values())
        con.info(
            f"Поиск завершён: {sum(1 for a in scouts if a.status == 'done')}/{len(scouts)} агентов, "
            f"{len(candidates)} уникальных пакетов."
        )
        con.log(
            f"Поиск завершён: {sum(1 for a in scouts if a.status == 'done')}/{len(scouts)} агентов, "
            f"{len(candidates)} уникальных пакетов"
        )

        pre_ranked = rank_candidates(candidates, intent, limit=25)
        pre_blocked = blocked_candidates([item.candidate for item in pre_ranked])
        safe = [item for item in pre_ranked if item.candidate.key not in pre_blocked]
        top = safe[:5]
        if not top:
            con.error(
                "Ничего надёжного не найдено. Попробуйте другое название программы "
                "или проверьте подключение к интернету."
            )
            skip_pending(agents, "кандидаты не найдены")
            self._summary(agents)
            return 2

        # --------------------------------------------------------- thinkers
        thinker_total = sum(1 for agent in agents if agent.kind == "thinker")
        con.step(
            f"Анализ: {thinker_total} агентов и {len(self.pool.workers)} ИИ-ролей оценивают варианты…"
        )
        route_owner = self.pool.route_owner()
        unique_count = self.pool.unique_model_count
        skip_reasons: dict[int, str] = {}
        for worker in self.pool.workers:
            owner = route_owner[worker.route.id]
            if owner != worker.slot:
                skip_reasons[worker.slot] = f"та же модель, что у AI-{owner + 1}, голос не дублируется"
            elif getattr(worker.provider, "anonymous", False) and worker.route.id in used_routes:
                skip_reasons[worker.slot] = "бесплатная анонимная модель уже ответила на этот запрос"
        thinkers = [agent for agent in agents if agent.kind == "thinker"]
        voters = sum(
            1
            for agent in thinkers
            if agent.role == "analyst" and agent.supervisor not in skip_reasons
        )
        con.log(
            f"Анализ: отправляю {len(top)} кандидатов ИИ-аналитикам, голосов: {voters}"
        )
        candidate_payload = [package_details(item.candidate) for item in top]

        def think_job(agent: Agent) -> tuple[dict[str, Any] | None, dict | None]:
            try:
                if agent.role == "ranker":
                    local = rank_candidates([item.candidate for item in top], intent, limit=5)
                    leader = local[0].candidate.name if local else "нет"
                    agent.finish("done", f"лидер по оценке: {leader}")
                    return None, None

                if agent.role == "auditor":
                    blocked = blocked_candidates([item.candidate for item in top])
                    agent.finish("done", f"проверено {len(top)}; запрещено {len(blocked)}")
                    return None, blocked

                # analyst: one real AI call per distinct free model
                if agent.supervisor in skip_reasons:
                    agent.finish("skipped", skip_reasons[agent.supervisor])
                    return None, None
                worker = self.pool.workers[agent.supervisor]
                prompt = ANALYST_PROMPT.format(
                    number=agent.supervisor + 1,
                    title=AI_TITLES[agent.supervisor],
                    duty=AI_DUTIES[agent.supervisor],
                )
                user_payload = {
                    "request": intent.raw,
                    "app": intent.display_name or intent.app_query,
                    "hints": list(intent.hints),
                    "candidates": candidate_payload,
                }
                messages = [
                    {"role": "system", "content": prompt},
                    {
                        "role": "user",
                        "content": json.dumps(user_payload, ensure_ascii=False),
                    },
                ]
                raw = self.pool.chat_as(
                    agent.supervisor, messages, max_tokens=700, temperature=0.1
                )
                opinion = _parse_opinion(raw, agent.supervisor, worker.route, top)
                agent.finish("done", f"{opinion['choice']} · уверенность {opinion['confidence']:.0%}")
                return opinion, None
            except Exception as exc:
                agent.finish("error", short(exc, 190))
                return None, None

        opinions: dict[int, dict[str, Any]] = {}
        audit_blocked: dict[tuple[str, str], list[str]] = {}
        with Thinking(con):
            with ThreadPoolExecutor(max_workers=10) as executor:
                futures = [executor.submit(think_job, agent) for agent in thinkers]
                for future in as_completed(futures):
                    try:
                        opinion, blocked = future.result()
                    except Exception as exc:  # defensive: think_job catches its own errors
                        opinion, blocked = None, None
                        con.dim(f"  Внутренняя ошибка аналитика: {short(exc, 120)}")
                    if opinion is not None:
                        opinions[opinion["slot"]] = opinion
                    if blocked:
                        audit_blocked.update(blocked)

        opinion_list = [opinions[slot] for slot in sorted(opinions)]
        con.log(
            f"Анализ завершён: голосов ИИ {len(opinion_list)}, "
            f"уникальных моделей {unique_count} из {len(self.pool.workers)}"
        )
        con.info(
            f"Анализ завершён: {sum(1 for a in thinkers if a.status == 'done')}/{len(thinkers)} агентов; "
            f"голосов ИИ: {len(opinion_list)}; уникальных моделей: {unique_count} из {len(self.pool.workers)}."
        )
        analyst_errors = {
            agent.supervisor: agent.detail
            for agent in thinkers
            if agent.role == "analyst" and agent.status == "error"
        }
        for worker in self.pool.workers:
            slot = worker.slot
            opinion = opinions.get(slot)
            label = f"AI-{slot + 1} {worker.title} [{worker.route.model}]"
            if opinion is not None:
                con.line(
                    f"  {label} → {opinion['choice']} ({opinion['confidence']:.0%})",
                    "bold" if slot == 0 else None,
                )
            elif slot in skip_reasons:
                con.dim(f"  {label} — без отдельного голоса: {skip_reasons[slot]}")
            elif slot in analyst_errors:
                con.dim(f"  {label} — ошибка: {analyst_errors[slot]}")
            else:
                con.dim(f"  {label} — голос не получен")
        if unique_count < len(self.pool.workers):
            con.dim(
                f"  Подсказка: {len(self.pool.workers)} ИИ-ролей работают, но уникальных бесплатных моделей сейчас "
                f"{unique_count}. Для {len(self.pool.workers)} разных ИИ выполните «nanocode setup» (бесплатный ключ "
                "OpenRouter), «nanocode key <провайдер>» (Groq, Gemini, Mistral, Cerebras, GitHub) "
                "или запустите Ollama с моделями."
            )

        ranked = apply_ai_votes(top, opinion_list)
        final_blocked = dict(pre_blocked)
        final_blocked.update(audit_blocked)
        final_blocked.update(blocked_candidates([item.candidate for item in ranked]))
        options = [item for item in ranked if item.candidate.key not in final_blocked][:5]
        if not options:
            con.error("Все найденные варианты не прошли проверку безопасности.")
            skip_pending(agents, "варианты запрещены аудитом")
            self._summary(agents)
            return 2

        self._print_options(options, intent)

        status, selected_idx = self._choose_option(options, intent, choice)
        if status == "cancel":
            con.info("Установка отменена.")
            skip_pending(agents, "отменено пользователем")
            self._summary(agents)
            return 0
        if status != "ok" or selected_idx is None:
            skip_pending(agents, "вариант не выбран")
            self._summary(agents)
            return 2

        selected = options[selected_idx]
        candidate = selected.candidate
        if candidate.source == "aur":
            con.warn(
                "Выбран пакет из AUR. Это пользовательская сборка: AUR-помощник покажет "
                "PKGBUILD, проверьте его перед продолжением."
            )
        con.line()
        con.line(
            f"Выбрано: {candidate.name} {candidate.version} [{_source_label(candidate)}]",
            "bold",
        )
        con.log(f"Выбран вариант {selected_idx + 1}: {candidate.name} [{_source_label(candidate)}]")
        preview = self.installer.preview(candidate)
        con.dim(f"Команда: {preview}")
        con.log(f"Команда установки: {preview}")
        methods = self.installer.available_methods(candidate)
        if methods:
            con.dim(
                f"Способов установки доступно: {len(methods)}. "
                f"Основной: {methods[0].title}."
            )
            con.log(
                f"Способов установки доступно: {len(methods)}; основной: {methods[0].title}"
            )
            for fallback in methods[1:4]:
                con.dim(f"  Запасной: {fallback.title}")
        else:
            con.log("Способов установки доступно: 0")

        if not self.dry_run and not self.assume_yes:
            if self.non_interactive:
                con.error("Нужно подтверждение установки. Запустите в терминале или добавьте --yes.")
                skip_pending(agents, "нет подтверждения")
                self._summary(agents)
                return 2
            if not con.confirm("Выполнить установку?", default=True):
                con.info("Установка отменена.")
                skip_pending(agents, "отменено пользователем")
                self._summary(agents)
                return 0

        # ---------------------------------------------------------- runners
        con.step("Установка: 10 агентов проверяют команду и запускают выбранный вариант…")
        runners = [agent for agent in agents if agent.kind == "runner"]
        preflight_agents = [agent for agent in runners if agent.role == "preflight"]
        executor_agents = [agent for agent in runners if agent.role == "executor"]

        preflight_results: dict[int, tuple[bool, str]] = {}

        def preflight_job(agent: Agent) -> None:
            index = agent.supervisor
            if index >= len(options):
                agent.finish("skipped", "для этого ИИ нет отдельного варианта")
                return
            ok, message = self.installer.preflight(
                options[index].candidate, require_tools=not self.dry_run
            )
            agent.finish("done" if ok else "error", message)
            preflight_results[index] = (ok, message)

        con.log("Проверка окружения: 10 агентов перед установкой")
        with Thinking(con):
            with ThreadPoolExecutor(max_workers=5) as executor:
                list(executor.map(preflight_job, preflight_agents))

        selected_executor = next(
            agent for agent in executor_agents if agent.supervisor == selected_idx
        )
        for agent in executor_agents:
            if agent is selected_executor:
                continue
            if agent.supervisor >= len(options):
                agent.finish("skipped", "для этого ИИ нет отдельного варианта")
            else:
                agent.finish("skipped", f"выбран вариант {selected_idx + 1}")

        selected_ok, preflight_message = preflight_results.get(selected_idx, (False, "проверка не выполнена"))
        con.log(f"Проверка окружения: {preflight_message}")
        if not selected_ok:
            selected_executor.finish("error", f"проверка не пройдена: {preflight_message}")
            con.error(f"Установка невозможна: {preflight_message}")
            self._summary(agents)
            return 3

        if self.dry_run:
            selected_executor.finish("done", "dry-run: команда не выполнялась")
            con.ok("Dry-run: план готов, система не изменялась.")
            self._summary(agents)
            return 0

        con.log(f"Запускаю установку: {preview}")
        with Thinking(con):
            result = self.installer.execute(candidate)
        con.log(
            f"Установка {'завершена' if result.ok else 'не удалась'}: {short(result.message, 120)}"
        )
        if result.attempts and len(result.attempts) > 1:
            con.info(
                "Основной способ не сработал. Использован запасной: "
                f"{result.method} (попытка {len(result.attempts)})."
            )
            con.log(f"Запасной способ установки: {result.method}")
        if result.ok:
            if result.method:
                con.log(f"Способ установки: {result.method}")
            detail = result.message
            if result.verified is False:
                detail += " (проверка не подтвердила установку)"
            selected_executor.finish("done", detail)
            if result.verified is True:
                con.ok(f"Готово: {candidate.name}. Пакет установлен и найден в базе pacman.")
            elif result.verified is False:
                con.ok(
                    f"Готово: {candidate.name}. Команда завершилась успешно, "
                    "но проверка не подтвердила установку."
                )
                con.warn(f"Проверка не подтвердила установку: {result.message}.")
            else:
                message = result.message
                message = message[:1].upper() + message[1:]
                con.ok(f"Готово: {candidate.name}. {message}.")
            self._summary(agents)
            return 0

        selected_executor.finish("error", short(result.message, 180))
        con.error(
            f"Установка не завершена: {result.message}. "
            "Проверьте вывод терминала выше и повторите попытку."
        )
        self._summary(agents)
        return 4

    def _run_generic(self, text: str, distro_name: str, manager: str) -> int:
        con = self.console
        con.header("NanoCode")
        con.info(f"Дистрибутив: {distro_name}, менеджер: {manager}")
        con.log(f"Универсальная установка: «{short(text, 100)}»")
        # ask AI for package name
        prompt = (
            f"Ты помощник по установке программ. Пользователь просит установить программу. "
            f"Дистрибутив: {distro_name}, пакетный менеджер: {manager}. "
            "Верни ТОЛЬКО JSON без Markdown: {\"package\":\"имя пакета\"}. "
            "Если программа недоступна в репозиториях, предложи ближайший аналог."
        )
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": text},
        ]
        package = None
        try:
            with Thinking(con):
                raw, _route = self.pool.ask(messages, preferred_slot=0, max_tokens=200, temperature=0.0)
            data = extract_json_object(raw)
            package = str(data.get("package") or "").strip()
        except Exception as exc:
            con.dim(f"ИИ недоступен, пробую распознать локально: {short(str(exc), 120)}")
        if not package:
            # fallback: use text as package name guess
            package = text.strip().split()[-1] if text.strip() else ""
        if not package:
            con.error("Не удалось определить имя пакета.")
            return 2
        con.info(f"Пакет для установки: {package}")
        from .distros import install_command
        argv = install_command(manager, package)
        con.dim(f"Команда: {' '.join(argv)}")
        if not self.dry_run and not self.assume_yes:
            if self.non_interactive:
                con.error("Нужно подтверждение установки. Запустите в терминале или добавьте --yes.")
                return 2
            if not con.confirm("Выполнить установку?", default=True):
                con.info("Установка отменена.")
                return 0
        if self.dry_run:
            con.ok("Dry-run: план готов, система не изменялась.")
            return 0
        with Thinking(con):
            result = self.installer.install_generic(package)
        if result.ok:
            con.ok(result.message)
            return 0
        con.error(result.message)
        return 4

    # -------------------------------------------------------------- helpers
    def _interpret_with_ai(
        self, text: str, local: Intent
    ) -> tuple[dict | None, ModelRoute | None, str | None]:
        messages = [
            {"role": "system", "content": INTERPRETER_PROMPT},
            {
                "role": "user",
                "content": f"Запрос: {text}\nЛокальная догадка: {local.app_query or 'нет'}",
            },
        ]
        try:
            with Thinking(self.console):
                raw, route = self.pool.ask(
                    messages, preferred_slot=0, max_tokens=450, temperature=0.0
                )
        except AIError as exc:
            self.console.log(f"ИИ-интерпретатор недоступен: {short(str(exc), 120)}")
            return None, None, str(exc)
        try:
            data = extract_json_object(raw)
        except ValueError as exc:
            return None, route, f"ИИ вернул ответ без JSON: {exc}"
        return data, route, None

    def _print_options(self, options: list[RankedCandidate], intent: Intent) -> None:
        con = self.console
        con.line()
        con.line(
            f"Варианты для «{intent.display_name or intent.app_query or intent.raw.strip()}»:",
            "bold",
        )
        for index, item in enumerate(options, 1):
            candidate = item.candidate
            recommended = "  ★ рекомендуется" if index == 1 else ""
            con.line(
                f"  {index}. {candidate.name} {candidate.version} "
                f"[{_source_label(candidate)}]{recommended}",
                "green" if index == 1 else None,
            )
            if candidate.description:
                con.line(f"     {short(candidate.description, 150)}")
            if item.reasons:
                con.line("     Причины: " + "; ".join(item.reasons[:3]))
            if item.warnings:
                con.line("     Важно: " + "; ".join(item.warnings[:2]), "yellow")
            if item.ai_support:
                con.dim(
                    "     Поддержали: " + ", ".join(f"AI-{slot}" for slot in sorted(item.ai_support))
                )
            con.dim(f"     {candidate.url}")
        con.dim("  Пакеты ставятся только из официальных репозиториев Arch и AUR.")

    def _choose_option(
        self,
        options: list[RankedCandidate],
        intent: Intent,
        choice: str | int | None,
    ) -> tuple[str, int | None]:
        con = self.console
        if choice is not None:
            if isinstance(choice, int):
                index = choice - 1
                if 0 <= index < len(options):
                    return "ok", index
                con.error(f"Нет варианта №{choice}. Доступно вариантов: {len(options)}.")
                return "error", None
            raw = str(choice).strip()
            if raw.isdigit():
                return self._choose_option(options, intent, int(raw))
            index = match_choice(raw, None, [item.candidate for item in options])
            if index is not None:
                return "ok", index
            con.error(f"Пакет «{raw}» не найден среди вариантов.")
            return "error", None

        if len(options) == 1 and not intent.needs_choice:
            con.info(f"Найден один подходящий вариант: {options[0].candidate.name}.")
            return "ok", 0

        if self.non_interactive:
            if self.assume_yes:
                return "ok", 0
            con.error("В неинтерактивном режиме укажите --choice N или --yes.")
            return "error", None

        while True:
            try:
                answer = con.ask(
                    f"Выберите вариант [1-{len(options)}, Enter=1 — рекомендуется, q — отмена]: "
                ).strip().lower()
            except EOFError:
                return "cancel", None
            if answer in {"q", "quit", "отмена", "выход"}:
                return "cancel", None
            if answer == "":
                return "ok", 0
            if answer.isdigit():
                index = int(answer) - 1
                if 0 <= index < len(options):
                    return "ok", index
            con.warn(f"Введите число от 1 до {len(options)} или q для отмены.")

    def _summary(self, agents: list[Agent]) -> None:
        con = self.console
        counts = summarize_agents(agents)
        if self.verbose:
            con.line()
            con.line(f"Журнал {len(agents)} агентов:", "bold")
            for agent in agents:
                con.line(f"  {agent.id}: {agent.status} — {agent.detail or '—'}")
        by_kind = counts["by_kind"]
        con.line()
        con.line(
            "Агенты: "
            f"{counts['total']} ({len(self.pool.workers)} ИИ × 10) · "
            f"поиск {by_kind['scout']['done']}/{by_kind['scout']['total']}, "
            f"анализ {by_kind['thinker']['done']}/{by_kind['thinker']['total']}, "
            f"установка {by_kind['runner']['done']}/{by_kind['runner']['total']} · "
            f"ошибок {counts['error']}, пропущено {counts['skipped']}",
            "dim",
        )
        con.dim(
            f"ИИ-роли: {len(self.pool.workers)} · уникальных бесплатных моделей: "
            f"{self.pool.unique_model_count} из {len(self.pool.workers)}"
        )


__all__ = ["InstallWorkflow"]
