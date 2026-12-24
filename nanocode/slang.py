"""Local slang and intent recognition for installation requests."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from .catalog import KNOWN_APPS, KnownApp
from .utils import clean_display_name, clean_query, dedupe, normalize_text, validate_package_name


INSTALL_VERBS = {
    "скачай",
    "скачать",
    "скачивай",
    "установи",
    "установить",
    "устанавливай",
    "поставь",
    "поставить",
    "ставь",
    "загрузи",
    "загрузить",
    "накати",
    "накатить",
    "залей",
    "залить",
    "дай",
    "дайте",
    "хочу",
    "нужен",
    "нужна",
    "нужно",
    "install",
    "download",
    "setup",
    "get",
    "fetch",
    "add",
}

LEAD_FILLERS = {
    "слушай",
    "слышь",
    "ну",
    "а",
    "и",
    "можешь",
    "пожалуйста",
    "плиз",
    "пж",
    "давай",
    "давай-ка",
    "будь",
    "добр",
    "бро",
    "брат",
    "чел",
    "эй",
    "please",
    "hey",
    "ok",
    "ок",
}

QUESTION_STARTS = {
    "что",
    "как",
    "почему",
    "зачем",
    "кто",
    "где",
    "когда",
    "сколько",
    "какой",
    "какая",
    "какое",
    "какие",
    "чем",
    "можно",
    "what",
    "how",
    "why",
    "who",
    "where",
    "when",
    "which",
    "is",
    "are",
    "can",
}

STRIP_WORDS = INSTALL_VERBS | LEAD_FILLERS | {
    "мне",
    "меня",
    "себе",
    "на",
    "в",
    "во",
    "мой",
    "мою",
    "комп",
    "компьютер",
    "пк",
    "ноут",
    "ноутбук",
    "прогу",
    "программа",
    "программу",
    "прилу",
    "прилуху",
    "приложение",
    "апп",
    "штуку",
    "игру",
    "игрушку",
    "игра",
    "какую-нибудь",
    "какой-нибудь",
    "какое-нибудь",
    "что-нибудь",
    "нибудь",
    "app",
    "program",
    "application",
    "game",
    "me",
    "my",
    "a",
    "an",
    "the",
    "on",
    "to",
    "for",
    "pc",
    "computer",
    "laptop",
    "linux",
    "arch",
    "pls",
    "plz",
    "срочно",
    "быстро",
    "пожалуйста",
    "будь",
    "добр",
    "друг",
    "чувак",
    "брат",
    "бро",
    "ка",
    "бы",
    "ли",
}

_WORD = r"[0-9a-zа-я]+"
_ALIAS_PATTERNS: list[tuple[KnownApp, str, re.Pattern[str]]] = []
for _app in KNOWN_APPS:
    for _alias in _app.aliases:
        _norm = normalize_text(_alias)
        if not _norm:
            continue
        _parts = [re.escape(part) for part in _norm.split()]
        _pattern = re.compile(
            r"(?<![\w])" + r"\s+".join(_parts) + r"(?![\w])", re.UNICODE
        )
        _ALIAS_PATTERNS.append((_app, _norm, _pattern))
_ALIAS_PATTERNS.sort(key=lambda item: len(item[1]), reverse=True)


@dataclass(frozen=True)
class Intent:
    """What the user wants to install, according to local parsing and AI."""

    raw: str
    install: bool
    app_query: str
    display_name: str
    queries: tuple[str, ...] = ()
    hints: tuple[str, ...] = ()
    needs_choice: bool = False
    recognized: bool = False
    question: bool = False
    note: str = ""
    slang_hits: tuple[str, ...] = ()


def parse_intent(text: str, assume_install: bool = False) -> Intent:
    """Parse Russian/English slang without a network call.

    Examples:
      «Скачай мне Майнкрафт» -> minecraft, Prism Launcher hint, needs choice
      «поставь телегу пж»    -> telegram
      «что такое Linux?»     -> question, not an install request
    """
    raw = text or ""
    norm = normalize_text(raw)
    tokens = re.findall(r"[\w+.-]+", norm, flags=re.UNICODE)
    tokens = [token for token in tokens if re.search(r"\w", token)]

    meaningful = list(tokens)
    while meaningful and meaningful[0] in LEAD_FILLERS:
        meaningful.pop(0)
    first = meaningful[0] if meaningful else ""
    question = first in QUESTION_STARTS
    has_verb = any(token in INSTALL_VERBS for token in tokens)
    install = bool(tokens) and not question and (has_verb or assume_install)

    matched_app: KnownApp | None = None
    matched_alias = ""
    for app, alias, pattern in _ALIAS_PATTERNS:
        if pattern.search(norm):
            matched_app = app
            matched_alias = alias
            break

    if matched_app is not None:
        hits: list[str] = []
        if matched_alias != matched_app.canonical:
            hits.append(matched_alias)
        return Intent(
            raw=raw,
            install=install,
            app_query=matched_app.canonical,
            display_name=matched_app.display,
            queries=tuple(dedupe([matched_app.canonical, *matched_app.queries])),
            hints=matched_app.hints,
            needs_choice=matched_app.needs_choice,
            recognized=True,
            question=question,
            note=matched_app.note,
            slang_hits=tuple(hits),
        )

    if not install:
        return Intent(
            raw=raw,
            install=False,
            app_query="",
            display_name="",
            question=question,
        )

    leftover = [
        token
        for token in tokens
        if token not in STRIP_WORDS and not token.startswith("пожалуйст")
    ]
    query = clean_query(" ".join(leftover))
    display = clean_display_name(" ".join(leftover)) or query
    return Intent(
        raw=raw,
        install=True,
        app_query=query,
        display_name=display,
        queries=(query,) if query else (),
        hints=(),
        needs_choice=True,
        recognized=False,
        question=False,
    )


def _sanitize_ai_queries(ai_data: dict | None) -> list[str]:
    if not isinstance(ai_data, dict):
        return []
    candidates: list[object] = [ai_data.get("query")]
    raw_list = ai_data.get("queries")
    if isinstance(raw_list, list):
        candidates.extend(raw_list[:6])
    result: list[str] = []
    for item in candidates:
        query = clean_query(item)
        if query:
            result.append(query)
    return dedupe(result)


def _sanitize_ai_hints(ai_data: dict | None) -> list[str]:
    if not isinstance(ai_data, dict):
        return []
    raw = ai_data.get("hints")
    if not isinstance(raw, list):
        raw = [ai_data.get("query")]
    result: list[str] = []
    for item in raw[:4]:
        if validate_package_name(item):
            result.append(item)
    return dedupe(result)


def merge_intent(local: Intent, ai_data: dict | None) -> Intent:
    """Combine the local parse with validated AI interpretation.

    A known local app always keeps its canonical query and hint. AI can add
    extra search queries and is required to translate unknown slang.
    """
    if not isinstance(ai_data, dict):
        return local

    ai_queries = _sanitize_ai_queries(ai_data)
    ai_hints = _sanitize_ai_hints(ai_data)
    ai_needs_choice = bool(ai_data.get("needs_choice", True))

    if local.recognized:
        queries = tuple(dedupe([*local.queries, *ai_queries])[:8])
        return replace(local, queries=queries)

    ai_primary = ai_queries[0] if ai_queries else (ai_hints[0] if ai_hints else "")
    if not ai_primary and not local.queries:
        return local

    query = ai_primary or local.app_query
    ai_display = clean_display_name(ai_data.get("display_name"))
    display = ai_display or (ai_primary if ai_primary else local.display_name) or query
    queries = tuple(dedupe([*ai_queries, ai_primary, *local.queries])[:8])
    hints = tuple(ai_hints) if ai_hints else local.hints
    return Intent(
        raw=local.raw,
        install=local.install,
        app_query=query,
        display_name=display,
        queries=queries,
        hints=hints,
        needs_choice=ai_needs_choice if ai_primary else True,
        recognized=False,
        question=False,
        note=local.note,
        slang_hits=local.slang_hits,
    )


__all__ = ["Intent", "parse_intent", "merge_intent", "INSTALL_VERBS"]
