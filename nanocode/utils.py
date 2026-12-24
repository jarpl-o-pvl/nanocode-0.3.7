"""Small helpers shared by NanoCode modules."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any


PACKAGE_NAME_RE = re.compile(r"^[A-Za-z0-9@_+][A-Za-z0-9@._+-]{0,127}$")
_QUERY_ALLOWED_RE = re.compile(r"[^\w\s.+@-]", re.UNICODE)


def normalize_text(text: str) -> str:
    """Case-fold text, normalize Unicode, and collapse whitespace."""
    value = unicodedata.normalize("NFKC", text or "").casefold()
    value = value.replace("ё", "е")
    return re.sub(r"\s+", " ", value).strip()


def validate_package_name(name: Any) -> bool:
    """Return True only for a safe Arch/AUR package name."""
    return isinstance(name, str) and bool(PACKAGE_NAME_RE.fullmatch(name))


def clean_query(value: Any, max_len: int = 64) -> str:
    """Make an AI- or user-supplied search query safe for an HTTPS API call."""
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKC", value).strip().lower()
    # Search queries never need shell metacharacters. Reject them instead of
    # silently turning an injection attempt into a different query.
    if any(ch in value for ch in ";|&$`<>"):
        return ""
    value = "".join(ch for ch in value if ch.isprintable() and ch not in "\r\n\t")
    value = _QUERY_ALLOWED_RE.sub(" ", value)
    value = re.sub(r"\s+", " ", value).strip(" .,;:-")
    if not value:
        return ""
    return value[:max_len].strip()


def clean_display_name(value: Any, max_len: int = 60) -> str:
    """Clean a short human-readable app name."""
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKC", value).strip()
    value = "".join(ch for ch in value if ch.isprintable())
    value = re.sub(r"\s+", " ", value)
    return value[:max_len].strip()


def dedupe(values: list[str]) -> list[str]:
    """Keep the first occurrence of each value."""
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def short(text: Any, limit: int = 160) -> str:
    """Return one-line text trimmed to a limit."""
    value = re.sub(r"\s+", " ", str(text)).strip()
    return value if len(value) <= limit else value[: limit - 1] + "…"


def extract_json_object(text: str) -> dict[str, Any]:
    """Extract the first JSON object from model output.

    Models often wrap JSON in a fenced block or add a sentence around it.
    This function tries JSON blocks first, then scans balanced braces.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("пустой ответ модели")

    chunks = re.findall(r"```(?:json)?\s*(.*?)```", text, flags=re.S | re.I)
    chunks.append(text.strip())

    for chunk in chunks:
        chunk = chunk.strip()
        try:
            value = json.loads(chunk)
        except (json.JSONDecodeError, TypeError):
            value = None
        if isinstance(value, dict):
            return value

        for start, char in enumerate(chunk):
            if char != "{":
                continue
            depth = 0
            in_string = False
            escaped = False
            for pos in range(start, len(chunk)):
                current = chunk[pos]
                if in_string:
                    if escaped:
                        escaped = False
                    elif current == "\\":
                        escaped = True
                    elif current == '"':
                        in_string = False
                    continue
                if current == '"':
                    in_string = True
                elif current == "{":
                    depth += 1
                elif current == "}":
                    depth -= 1
                    if depth == 0:
                        try:
                            value = json.loads(chunk[start : pos + 1])
                        except json.JSONDecodeError:
                            value = None
                        if isinstance(value, dict):
                            return value
                        break

    raise ValueError("в ответе модели нет корректного JSON-объекта")


def mask_secret(value: str | None) -> str:
    """Hide most of a secret for display."""
    if not value:
        return "не задан"
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}…{value[-4:]}"
