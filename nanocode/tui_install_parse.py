"""Stream progress parsing and failure explanations for the TUI installer."""

from __future__ import annotations

import re
from typing import Any

from .tui_install_core import (
    _APT_TOTAL,
    _PACMAN_LINE,
    _PERCENT,
    _UNIT,
    format_size,
    short,
)


def _to_bytes(number: str, unit: str) -> int:
    try:
        value = float(number.replace(",", "."))
    except ValueError:
        return 0
    return int(value * _UNIT.get(unit.lower(), 1))


def parse_stream_progress(text: str, stage: str, *, auto_stage: bool = False) -> dict[str, Any]:
    """Extract real progress from pacman/apt/dnf output."""
    result: dict[str, Any] = {
        "label": stage,
        "percent": None,
        "received": None,
        "total": None,
        "speed": None,
        "last_line": "",
    }
    tail = text[-12000:]
    lines = [line.strip() for line in re.split(r"[\r\n]+", tail) if line.strip()]
    if lines:
        result["last_line"] = lines[-1]
    low = tail.lower()

    pacman_matches = list(_PACMAN_LINE.finditer(tail))
    if pacman_matches:
        match = pacman_matches[-1]
        total = _to_bytes(match.group(1), match.group(2))
        speed = _to_bytes(match.group(3), match.group(4))
        percent = float(match.group(5))
        result["total"] = total
        result["percent"] = percent
        result["received"] = int(total * percent / 100.0)
        result["speed"] = float(speed)
        result["label"] = "Скачивание пакетов…"
    else:
        pct_matches = list(_PERCENT.finditer(tail))
        if pct_matches:
            try:
                result["percent"] = float(pct_matches[-1].group(1))
            except ValueError:
                pass
        total_match = None
        for total_match in _APT_TOTAL.finditer(tail):
            pass
        if total_match is not None:
            result["total"] = _to_bytes(total_match.group(1), total_match.group(2))
        if result["total"] and result["percent"] is not None:
            result["received"] = int(result["total"] * result["percent"] / 100.0)

    if auto_stage:
        if any(word in low for word in ("unpacking", "setting up", "распаков", "раскрытие")):
            result["label"] = "Распаковка пакетов…"
        elif any(word in low for word in ("processing triggers", "installing", "upgrading", "установка")):
            result["label"] = "Установка пакетов…"
        elif any(word in low for word in ("need to get", "get:", "fetch", "скачиван", "download")):
            result["label"] = "Скачивание пакетов…"
        elif result["percent"] is not None:
            result["label"] = "Скачивание пакетов…"
    else:
        if any(word in low for word in ("installing", "upgrading", "reinstalling", "установка")):
            result["label"] = "Установка пакетов…"
        elif pacman_matches:
            result["label"] = "Скачивание пакетов…"
        elif any(word in low for word in ("checking keys", "checking package integrity", "loading package files", "проверка")):
            result["label"] = "Проверка пакетов…"
    return result


def classify_stream_error(output: str, fallback: str, raw_output: str | None = None) -> str:
    """Return a clear reason for a failed command, using its real output."""
    blob = f"{fallback}\n{output or ''}\n{raw_output or ''}"
    low = blob.lower()
    if "incorrect password" in low or "sorry, try again" in low:
        return "sudo отклонил пароль администратора"
    if "not in the sudoers" in low:
        return "пользователь не входит в группу sudo"
    if "no space left on device" in low or "нет места на устройстве" in low:
        return "недостаточно места на диске"
    if "target not found" in low or "unable to locate package" in low or "no match for argument" in low:
        return "пакет не найден в репозитории"
    if "unable to satisfy dependency" in low or "unresolved dependencies" in low or "depends:" in low:
        return "не удалось установить зависимости пакета"
    if any(
        word in low
        for word in (
            "could not resolve host",
            "failed to connect",
            "connection timed out",
            "temporary failure",
            "network is unreachable",
            "временный сбой",
        )
    ):
        return "нет связи с сервером пакетов"
    if "404" in low or "not found" in low and "file" in low:
        return "файл пакета не найден на зеркале"
    return fallback


# ------------------------------------------------------- error explanation


def explain_failure(candidate_name: str, message: str, output: str = "") -> str:
    """Turn a real failure message into a clear Russian explanation."""
    blob = f"{message}\n{output[-4000:]}"
    low = blob.lower()
    reason = short(message, 240)
    tip = "Повторите установку и проверьте вывод выше."

    if "отменен" in low or "отменён" in low:
        reason = "операция отменена пользователем"
        tip = "Запустите установку снова, когда будете готовы."
    elif "incorrect password" in low or "sorry, try again" in low or "пароль" in low:
        reason = "sudo не принял пароль администратора"
        tip = "Проверьте пароль администратора и повторите установку."
    elif "sudoers" in low or "нет прав sudo" in low:
        reason = "у пользователя нет прав администратора (sudo)"
        tip = "Войдите под пользователем с правами sudo или попросите администратора установить пакет."
    elif "no space left" in low or "места на диске" in low or "недостаточно места" in low:
        reason = "на диске не хватает места"
        tip = "Удалите лишние файлы или кэш пакетов и повторите установку."
    elif "не найдена" in low or "не найден" in low or "not found" in low and "пакет" not in low:
        reason = f"программа или файл не найдены: {short(message, 120)}"
        tip = "Проверьте название программы или установите недостающий инструмент."
    elif "нет связи" in low or "could not resolve host" in low or "timed out" in low or "обрыв связи" in low or "сеть" in low:
        reason = "нет связи с сервером пакетов"
        tip = "Проверьте интернет-соединение и повторите установку."
    elif "target not found" in low or "не найден в репозитории" in low or "unable to locate" in low:
        reason = "пакет не найден в репозитории"
        tip = "Проверьте название пакета и выберите другой вариант из списка."
    elif "зависимост" in low or "unable to satisfy dependency" in low or "depends:" in low:
        reason = "не удалось установить зависимости пакета"
        tip = "Обновите базы пакетов (например, pacman -Sy или pkg update) и повторите установку."
    elif "404" in low or "на зеркале" in low:
        reason = "файл пакета не найден на зеркале (HTTP 404)"
        tip = "Возможно, версия пакета устарела. Повторите установку или выберите другой вариант."
    elif "makepkg" in low:
        reason = f"сборка пакета из AUR завершилась ошибкой: {short(message, 140)}"
        tip = "Проверьте, что установлены base-devel и git, затем повторите установку."
    elif "нет доступного способа" in low or "preflight" in low:
        reason = f"нет доступного способа установки: {short(message, 160)}"
        tip = "Установите недостающие инструменты (например, sudo, pacman, yay или base-devel)."

    lines = [f"**Не удалось установить `{candidate_name}`**", "", f"Что сломалось: {reason}.", "", f"Что сделать: {tip}"]
    tail = [line.strip() for line in output.splitlines() if line.strip()][-4:]
    if tail and tail[-1] != reason:
        lines += ["", "Последние строки вывода:", "```", *tail, "```"]
    return "\n".join(lines)


__all__ = [
    "classify_stream_error",
    "explain_failure",
    "parse_stream_progress",
]
