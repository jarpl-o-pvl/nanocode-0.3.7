"""The ten AI supervisors and one hundred subagents of NanoCode mode."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import AI_COUNT, AGENTS_PER_AI

AI_TITLES: tuple[str, ...] = (
    "Планировщик",
    "Исследователь",
    "Аудитор",
    "Установщик",
    "Проверяющий",
    "Кодер",
    "Тестировщик",
    "Ревьюер",
    "Git-мастер",
    "Документатор",
)

AI_DUTIES: tuple[str, ...] = (
    "понимает цель и выбирает самый прямой надёжный путь",
    "сравнивает пакеты по описанию, репозиторию и отзывам сообщества",
    "проверяет безопасность, источник, AUR и устаревшие пакеты",
    "выбирает надёжный способ установки и проверяет команду",
    "ищет слабое место рекомендации и предлагает запасной вариант",
    "создаёт и изменяет файлы проекта по обычным словам",
    "проверяет результат запуском тестов и команд",
    "находит ошибки в коде и предлагает исправления",
    "готовит коммиты и отправляет файлы в GitHub",
    "пишет краткие инструкции и README для проекта",
)

SCOUT_LANES: tuple[tuple[str, str], ...] = (
    ("official", "официальные репозитории"),
    ("official", "официальные репозитории"),
    ("aur", "AUR"),
    ("aur", "AUR"),
    ("official", "официальные репозитории"),
)

THINKER_ROLES: tuple[tuple[str, str], ...] = (
    ("analyst", "Аналитик"),
    ("ranker", "Оценщик"),
    ("auditor", "Аудитор"),
)

RUNNER_ROLES: tuple[tuple[str, str], ...] = (
    ("preflight", "Проверка"),
    ("executor", "Запуск"),
)


@dataclass
class Agent:
    """One concrete worker. Every worker finishes with a visible status."""

    id: str
    kind: str  # scout | thinker | runner
    role: str
    supervisor: int  # 0-based AI index
    title: str
    index: int = 0
    source: str | None = None
    query: str | None = None
    status: str = "pending"  # pending | done | skipped | error
    detail: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def finish(self, status: str, detail: str = "") -> None:
        self.status = status
        self.detail = detail


def build_agents() -> list[Agent]:
    """Create 10 supervisors x 10 agents = 100 agents.

    Per supervisor: 5 scouts, 3 thinkers, 2 runners.
    Total: 50 scouts, 30 thinkers, 20 runners.
    """
    agents: list[Agent] = []
    for sup in range(AI_COUNT):
        ai_no = sup + 1
        for lane, (source, source_label) in enumerate(SCOUT_LANES):
            agents.append(
                Agent(
                    id=f"ai{ai_no}-scout-{lane + 1}",
                    kind="scout",
                    role=f"scout-{source}",
                    supervisor=sup,
                    title=f"Поисковик {lane + 1} ({source_label})",
                    index=lane,
                    source=source,
                )
            )
        for role, role_title in THINKER_ROLES:
            agents.append(
                Agent(
                    id=f"ai{ai_no}-think-{role}",
                    kind="thinker",
                    role=role,
                    supervisor=sup,
                    title=role_title,
                )
            )
        for role, role_title in RUNNER_ROLES:
            agents.append(
                Agent(
                    id=f"ai{ai_no}-run-{role}",
                    kind="runner",
                    role=role,
                    supervisor=sup,
                    title=role_title,
                )
            )
    return agents


def assign_scout_queries(agents: list[Agent], intent: Any) -> list[Agent]:
    """Give each scout a real query variant and trusted source."""
    variants: list[str] = []
    for value in (
        *getattr(intent, "queries", ()),
        getattr(intent, "app_query", ""),
        *getattr(intent, "hints", ()),
    ):
        value = str(value).strip()
        if value and value not in variants:
            variants.append(value)
    if not variants:
        variants = ["app"]
    variants = variants[:6]

    scouts = [agent for agent in agents if agent.kind == "scout"]
    for agent in scouts:
        agent.query = variants[(agent.supervisor + agent.index) % len(variants)]
    return scouts


def summarize_agents(agents: list[Agent]) -> dict[str, Any]:
    counts: dict[str, Any] = {
        "total": len(agents),
        "done": 0,
        "skipped": 0,
        "error": 0,
        "pending": 0,
        "by_kind": {
            "scout": {"total": 0, "done": 0, "skipped": 0, "error": 0, "pending": 0},
            "thinker": {"total": 0, "done": 0, "skipped": 0, "error": 0, "pending": 0},
            "runner": {"total": 0, "done": 0, "skipped": 0, "error": 0, "pending": 0},
        },
    }
    for agent in agents:
        counts[agent.status] = counts.get(agent.status, 0) + 1
        bucket = counts["by_kind"].get(agent.kind)
        if bucket is not None:
            bucket["total"] += 1
            bucket[agent.status] = bucket.get(agent.status, 0) + 1
    return counts


def skip_pending(agents: list[Agent], reason: str) -> None:
    for agent in agents:
        if agent.status == "pending":
            agent.finish("skipped", reason)


__all__ = [
    "AI_COUNT",
    "AGENTS_PER_AI",
    "AI_DUTIES",
    "AI_TITLES",
    "Agent",
    "assign_scout_queries",
    "build_agents",
    "skip_pending",
    "summarize_agents",
]
