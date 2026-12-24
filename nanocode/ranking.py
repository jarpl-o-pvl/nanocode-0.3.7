"""Deterministic ranking and safety checks for package candidates."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from typing import Any, Iterable
from urllib.parse import urlsplit

from .catalog import HINT_REASONS
from .package_search import Candidate
from .utils import normalize_text, short, validate_package_name

OFFICIAL_REPOS = {
    "core",
    "extra",
    "multilib",
    "testing",
    "staging",
    "community",
    "core-testing",
    "extra-testing",
    "multilib-testing",
    "community-testing",
    "kde-unstable",
    "gnome-unstable",
}
GENERIC_TERMS = {
    "app",
    "apps",
    "program",
    "application",
    "linux",
    "arch",
    "the",
    "and",
    "for",
    "with",
    "utility",
    "tool",
}
_APP_VARIANT_SUFFIXES = {
    "git",
    "bin",
    "appimage",
    "nightly",
    "stable",
    "latest",
    "beta",
    "alpha",
    "wayland",
    "x11",
}
_ACCESSORY_TOKENS = {
    "theme",
    "themes",
    "icon",
    "icons",
    "font",
    "fonts",
    "wallpaper",
    "wallpapers",
    "plugin",
    "plugins",
    "extension",
    "extensions",
    "addon",
    "addons",
    "completion",
    "completions",
    "config",
    "configs",
    "settings",
    "fix",
    "fixes",
    "patch",
    "patches",
    "example",
    "examples",
    "template",
    "templates",
    "translation",
    "translations",
    "language",
    "languages",
    "docs",
    "doc",
    "debug",
}


@dataclass
class RankedCandidate:
    candidate: Candidate
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    ai_support: list[int] = field(default_factory=list)


def _intent_terms(intent: Any) -> set[str]:
    values: list[object] = [
        getattr(intent, "app_query", ""),
        getattr(intent, "display_name", ""),
    ]
    values.extend(getattr(intent, "queries", ()) or ())
    values.extend(getattr(intent, "hints", ()) or ())
    terms: set[str] = set()
    for value in values:
        norm = normalize_text(str(value))
        if not norm:
            continue
        terms.add(norm)
        for token in re.split(r"[^0-9a-zа-я]+", norm):
            if len(token) >= 3 and token not in GENERIC_TERMS:
                terms.add(token)
    return terms


def is_relevant(candidate: Candidate, intent: Any) -> bool:
    haystack = normalize_text(f"{candidate.name} {candidate.description}")
    for hint in getattr(intent, "hints", ()) or ():
        hint_norm = normalize_text(str(hint))
        if hint_norm and hint_norm in haystack:
            return True
    return any(term in haystack for term in _intent_terms(intent))


def _unique(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _hint_reason(hint: str) -> str:
    return HINT_REASONS.get(hint, f"рекомендуемый вариант: {hint}")


def rank_candidates(
    candidates: Iterable[Candidate],
    intent: Any,
    *,
    limit: int | None = 5,
) -> list[RankedCandidate]:
    """Filter, deduplicate and rank candidates by trust and relevance."""
    terms = _intent_terms(intent)
    hints = tuple(getattr(intent, "hints", ()) or ())
    queries_norm = {
        normalize_text(str(query))
        for query in (
            getattr(intent, "app_query", ""),
            *(getattr(intent, "queries", ()) or ()),
        )
        if str(query).strip()
    }

    deduped: dict[tuple[str, str], Candidate] = {}
    for candidate in candidates:
        if candidate.source not in ("official", "aur"):
            continue
        if not validate_package_name(candidate.name):
            continue
        if not is_relevant(candidate, intent):
            continue
        key = (candidate.source, candidate.name)
        if key not in deduped:
            deduped[key] = candidate

    ranked: list[RankedCandidate] = []
    for candidate in deduped.values():
        name_norm = normalize_text(candidate.name)
        haystack = normalize_text(f"{candidate.name} {candidate.description}")
        score = 0.0
        reasons: list[str] = []
        warnings: list[str] = []

        if candidate.source == "official":
            score += 35
            reasons.append(f"официальный репозиторий Arch ({candidate.repo})")
        else:
            score -= 10
            if candidate.out_of_date:
                score -= 120
                warnings.append("пакет AUR помечен как устаревший")
            elif candidate.votes >= 20:
                reasons.append(f"AUR: {candidate.votes} голосов сообщества")
            else:
                reasons.append("доступен только в AUR")

        hint_matched = False
        for hint in hints:
            hint_norm = normalize_text(str(hint))
            if not hint_norm:
                continue
            if name_norm == hint_norm:
                score += 90
                reasons.append(_hint_reason(str(hint)))
                hint_matched = True
                break
            hint_suffix = (
                name_norm[len(hint_norm) + 1 :]
                if name_norm.startswith(hint_norm + "-")
                else ""
            )
            if hint_suffix in _APP_VARIANT_SUFFIXES:
                score += 35
                reasons.append(_hint_reason(str(hint)) + " (вариант сборки)")
                hint_matched = True
                break
            if not hint_matched and hint_norm in haystack:
                score += 15

        if name_norm in queries_norm:
            score += 45
            reasons.append("точное совпадение с именем пакета")
        elif any(query and query in name_norm for query in queries_norm):
            score += 20
            reasons.append("название пакета содержит запрос")

        matched_terms = sorted(term for term in terms if term in haystack)
        if matched_terms:
            score += min(27, 9 * len(matched_terms))
            reasons.append("описание соответствует запросу")

        if candidate.votes > 0:
            score += min(25, math.log10(candidate.votes + 1) * 8)
        if candidate.popularity > 0:
            score += min(10, candidate.popularity * 5)

        name_tokens = set(re.split(r"[^0-9a-zа-я]+", name_norm))
        if name_norm.endswith("-debug") or "debug" in name_tokens:
            score -= 25
            warnings.append("отладочная сборка")
        if name_norm.endswith(("-doc", "-docs")):
            score -= 20
            warnings.append("это документация, а не программа")
        accessory_hits = sorted(name_tokens & _ACCESSORY_TOKENS)
        if accessory_hits and candidate.name != normalize_text(intent.app_query):
            score -= 50
            warnings.append("похоже на дополнение или тему, а не на саму программу")

        ranked.append(
            RankedCandidate(
                candidate=candidate,
                score=round(score, 3),
                reasons=_unique(reasons)[:5],
                warnings=_unique(warnings),
            )
        )

    ranked.sort(key=lambda item: (-item.score, item.candidate.source != "official", item.candidate.name))
    return ranked if limit is None else ranked[: max(0, limit)]


def _compact(value: str) -> str:
    return re.sub(r"[^0-9a-zа-я]+", "", normalize_text(value))


def match_choice(
    choice: Any,
    source: Any,
    candidates: list[Candidate],
) -> int | None:
    """Match an AI choice to a known candidate name; never accept a new name."""
    if not isinstance(choice, str) or not choice.strip():
        return None
    normalized = normalize_text(choice)
    compact = _compact(choice)
    allowed_source = source if source in ("official", "aur") else None

    for index, candidate in enumerate(candidates):
        if allowed_source and candidate.source != allowed_source:
            continue
        if normalize_text(candidate.name) == normalized:
            return index
    if not compact:
        return None
    for index, candidate in enumerate(candidates):
        if allowed_source and candidate.source != allowed_source:
            continue
        if _compact(candidate.name) == compact:
            return index
    return None


def apply_ai_votes(
    ranked: list[RankedCandidate],
    opinions: list[dict[str, Any]],
) -> list[RankedCandidate]:
    """Add bounded vote bonuses from valid AI opinions and sort again."""
    result = [
        replace(
            item,
            reasons=list(item.reasons),
            warnings=list(item.warnings),
            ai_support=list(item.ai_support),
        )
        for item in ranked
    ]
    candidates = [item.candidate for item in result]
    for opinion in opinions:
        if not isinstance(opinion, dict) or not opinion.get("ok"):
            continue
        index = match_choice(opinion.get("choice"), opinion.get("source"), candidates)
        if index is None:
            continue
        try:
            confidence = float(opinion.get("confidence", 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
        if math.isnan(confidence):
            confidence = 0.5
        confidence = max(0.0, min(1.0, confidence))
        if confidence > 0:
            result[index].score = round(result[index].score + 30.0 * confidence, 3)
        try:
            slot = int(opinion.get("slot", -1)) + 1
        except (TypeError, ValueError):
            slot = 0
        if slot > 0 and slot not in result[index].ai_support:
            result[index].ai_support.append(slot)
        for warning in opinion.get("warnings") or []:
            if isinstance(warning, str) and warning.strip():
                clean = short(warning, 160)
                if clean not in result[index].warnings:
                    result[index].warnings.append(clean)

    for item in result:
        if item.ai_support:
            support = ", ".join(f"AI-{slot}" for slot in sorted(item.ai_support))
            reason = f"выбор совета ИИ: {support}"
            if reason not in item.reasons:
                item.reasons.insert(0, reason)

    order = {id(item): index for index, item in enumerate(result)}
    result.sort(key=lambda item: (-item.score, order[id(item)]))
    return result


def audit_candidate(candidate: Candidate) -> list[str]:
    """Return reasons a candidate must not be installed. Empty means safe."""
    problems: list[str] = []
    if not validate_package_name(candidate.name):
        return ["недопустимое имя пакета"]
    if candidate.source not in ("official", "aur"):
        return ["неизвестный источник пакета"]

    parts = urlsplit(candidate.url)
    expected_host = "archlinux.org" if candidate.source == "official" else "aur.archlinux.org"
    if parts.scheme != "https" or parts.hostname != expected_host:
        problems.append("ссылка не ведёт на доверенный сайт Arch")
    if candidate.source == "official":
        if candidate.repo not in OFFICIAL_REPOS:
            problems.append("неизвестный официальный репозиторий")
    else:
        if candidate.out_of_date:
            problems.append("устаревший пакет AUR")
    return problems


def blocked_candidates(candidates: Iterable[Candidate]) -> dict[tuple[str, str], list[str]]:
    blocked: dict[tuple[str, str], list[str]] = {}
    for candidate in candidates:
        problems = audit_candidate(candidate)
        if problems:
            blocked[(candidate.source, candidate.name)] = problems
    return blocked


__all__ = [
    "RankedCandidate",
    "apply_ai_votes",
    "audit_candidate",
    "blocked_candidates",
    "is_relevant",
    "match_choice",
    "rank_candidates",
]
