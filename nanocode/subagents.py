"""Subagents for NanoCode: delegate a task to a separate AI context.

Each subagent runs an independent chat with its own system prompt and
returns its final answer. Multiple subagents can run in parallel.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed


ROLES = {
    "developer": "Ты разработчик: пишешь и правишь код.",
    "tester": "Ты тестировщик: проверяешь программу и ищешь баги.",
    "reviewer": "Ты ревьюер: проверяешь качество кода и архитектуру.",
    "security": "Ты специалист по безопасности: ищешь уязвимости.",
    "researcher": "Ты исследователь: ищешь информацию и документацию.",
}


def run_subagent(pool, task: str, role: str = "developer", context: str = "") -> dict:
    """Run one subagent synchronously. Returns {role, task, answer, error}."""
    system = ROLES.get(role, ROLES["developer"])
    if context:
        system += "\n\nКонтекст:\n" + context[:4000]
    messages = [{"role": "system", "content": system}, {"role": "user", "content": task}]
    try:
        answer, route = pool.ask(messages, preferred_slot=0, max_tokens=1200, temperature=0.3)
        return {"role": role, "task": task, "answer": answer, "route": f"{route.provider}:{route.model}", "error": None}
    except Exception as exc:  # noqa: BLE001
        return {"role": role, "task": task, "answer": "", "route": None, "error": str(exc)}


def run_parallel(pool, tasks: list[dict]) -> list[dict]:
    """Run many subagents in parallel. tasks: [{task, role, context}]."""
    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=min(8, len(tasks) or 1)) as ex:
        futures = [ex.submit(run_subagent, pool, t.get("task", ""), t.get("role", "developer"), t.get("context", "")) for t in tasks]
        for f in as_completed(futures):
            results.append(f.result())
    return results
