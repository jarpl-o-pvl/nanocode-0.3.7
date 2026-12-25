"""Free AI providers and the five-role specialist pool."""

from __future__ import annotations

import json
import re
import socket
from dataclasses import dataclass, field
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import AI_COUNT, APP_NAME, __version__
from .agents import AI_DUTIES, AI_TITLES
from .config import (
    Config,
    DEFAULT_CEREBRAS_BASE,
    DEFAULT_GEMINI_BASE,
    DEFAULT_GITHUB_MODELS_BASE,
    DEFAULT_GROQ_BASE,
    DEFAULT_MISTRAL_BASE,
)
from .utils import short

USER_AGENT = f"{APP_NAME}/{__version__}"

# These IDs were free on OpenRouter at release time. Unknown zero-priced
# :free models are still accepted, so the app survives list changes.
PREFERRED_FREE_MODELS = (
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "z-ai/glm-5.3:free",
    "google/gemma-4-31b-it:free",
    "nvidia/nemotron-3.5-lightning:free",
    "prime-intellect/intellect-4:free",
    "google/gemma-4-26b-a4b-it:free",
    "recursive/flint-v1.1:free",
    "particle-ai/particle-1:free",
    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
    "scaledown/toolcall:free",
    "liquid/lfm-3-1.7b:free",
    "~recursive/flint-latest:free",
    "~z-ai/glm-latest:free",
    "nvidia/nemotron-3.5-super-vl:free",
)

# Pollinations Classic free (anonymous) API: prompts up to 16,000 characters
# including all messages, and replies up to 1,500 tokens. A longer prompt
# gets HTTP 413, so requests are fitted into this budget before sending.
POLLINATIONS_PROMPT_CHARS = 16_000
POLLINATIONS_MAX_TOKENS = 1_500
POLLINATIONS_SAFE_CHARS = POLLINATIONS_PROMPT_CHARS - 500
# Pollinations Generation API (needs a free API key at enter.pollinations.ai).
POLLINATIONS_GEN_URL = "https://gen.pollinations.ai/v1/chat/completions"
POLLINATIONS_GEN_MODEL = "openai"

# Keyless OpenAI-compatible backups. Pollinations Classic refuses some
# regions (HTTP 502) and has a daily limit, so NanoCode tries these next.
KILO_BASE = "https://ai-gateway.kilo.ai/api/v1"
KILO_MODELS = (
    "nvidia/nemotron-3.5-lightning:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "upstage/solar-mini-4-5-free",
)
HORDE_BASE = "https://oai.aihorde.net/v1"
HORDE_MODEL = "koboldcpp/L3-8B-Stheno-v3.2"


def keyless_fallbacks() -> list[tuple[str, str, str, dict[str, str]]]:
    """Return (label, url, model, headers) for keyless backup text providers."""
    result: list[tuple[str, str, str, dict[str, str]]] = [
        ("Kilo Gateway", f"{KILO_BASE}/chat/completions", model, {}) for model in KILO_MODELS
    ]
    result.append(("AI Horde", f"{HORDE_BASE}/chat/completions", HORDE_MODEL, {"Authorization": "Bearer 0000000000"}))
    return result


class AIError(Exception):
    """An AI provider failed or returned unusable data."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


class ChatProvider:
    """Minimal OpenAI-compatible chat provider."""

    name = "base"
    label = "AI"
    anonymous = False

    def list_models(self, timeout: float | None = None) -> list[str]:
        raise NotImplementedError

    def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 512,
        temperature: float = 0.2,
        timeout: float | None = None,
    ) -> str:
        raise NotImplementedError


def _json_request(
    url: str,
    *,
    label: str,
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float = 30.0,
    max_bytes: int = 4_000_000,
) -> Any:
    request_headers = {
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    if headers:
        request_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=request_headers, method="POST" if data is not None else "GET")
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(max_bytes + 1)
    except HTTPError as exc:
        raise _http_error(exc, label) from None
    except (URLError, TimeoutError, socket.timeout, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise AIError(f"{label}: нет связи ({short(reason, 100)})") from None
    if len(raw) > max_bytes:
        raise AIError(f"{label}: слишком большой ответ сервера")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise AIError(f"{label}: сервер вернул не JSON") from None


def _http_error(exc: HTTPError, label: str) -> AIError:
    try:
        raw = exc.read(4000)
    except Exception:
        raw = b""
    detail = ""
    try:
        body = json.loads(raw.decode("utf-8", "replace"))
        if isinstance(body, dict):
            error = body.get("error")
            if isinstance(error, dict):
                detail = str(error.get("message") or error.get("code") or "")
            elif error:
                detail = str(error)
            else:
                detail = str(body.get("message") or body.get("detail") or "")
    except (ValueError, TypeError):
        detail = ""
    if not detail and raw:
        text = raw.decode("utf-8", "replace")
        if text.lstrip().startswith("<"):
            detail = ""
        else:
            detail = text

    retry_after: float | None = None
    header = exc.headers.get("Retry-After") if exc.headers else None
    if header:
        try:
            retry_after = max(0.0, float(header))
        except ValueError:
            retry_after = None
    if retry_after is None and detail:
        match = re.search(r"retry after\s+(\d+(?:\.\d+)?)\s*s", detail, re.I)
        if match:
            retry_after = max(0.0, float(match.group(1)))

    code = exc.code
    if code == 402:
        suffix = f" Повторите через {int(retry_after) + 1} с." if retry_after is not None else ""
        hint = " (бесплатный тариф даёт 1 ответ в 45 с)" if "FREE_LIMIT" in detail else ""
        message = f"{label}: бесплатный лимит исчерпан{hint}.{suffix}"
    elif code == 429:
        suffix = f" Повторите через {int(retry_after) + 1} с." if retry_after is not None else ""
        message = f"{label}: слишком много запросов.{suffix}"
    elif code in (401, 403):
        message = f"{label}: ключ не принят или доступ запрещён (HTTP {code})."
    else:
        message = f"{label}: HTTP {code}"
        if detail:
            message += f" — {short(detail, 160)}"
    return AIError(message, status=code, retry_after=retry_after)


def _extract_content(data: Any, label: str) -> str:
    if not isinstance(data, dict):
        raise AIError(f"{label}: неожиданный формат ответа")
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise AIError(f"{label}: в ответе нет choices")
    first = choices[0] if isinstance(choices[0], dict) else {}
    message = first.get("message") if isinstance(first.get("message"), dict) else {}
    content = message.get("content")
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
        content = "".join(parts)
    if not isinstance(content, str) or not content.strip():
        raise AIError(f"{label}: модель вернула пустой ответ")
    return content.strip()


def _shorten_middle(content: str, budget: int) -> str:
    """Fit text into budget characters, keeping its start and its end."""
    if len(content) <= budget:
        return content
    marker = "\n… (середина скрыта из-за лимита длины) …\n"
    if budget <= len(marker) + 20:
        return content[:max(0, budget)]
    keep = budget - len(marker)
    head = int(keep * 0.6)
    tail = keep - head
    return content[:head] + marker + content[-tail:]


def fit_messages(messages: list[dict[str, str]], limit_chars: int) -> list[dict[str, str]]:
    """Return a copy of messages with total content length <= limit_chars.

    System prompts come first and get at most 45% of the budget. Then the
    oldest dialogue messages are dropped. If one kept message is still too
    long, its middle is hidden. The last message is always kept.
    """
    items = [
        {"role": str(m.get("role", "user")), "content": str(m.get("content", ""))}
        for m in messages
    ]
    if limit_chars <= 0 or not items:
        return items
    if sum(len(m["content"]) for m in items) <= limit_chars:
        return items
    systems = [m for m in items if m["role"] == "system"]
    others = [m for m in items if m["role"] != "system"]
    if systems:
        sys_budget = max(200, int(limit_chars * 0.45))
        if sum(len(m["content"]) for m in systems) > sys_budget:
            per = max(120, sys_budget // len(systems))
            for m in systems:
                if len(m["content"]) > per:
                    m["content"] = _shorten_middle(m["content"], per)
    budget = max(120, limit_chars - sum(len(m["content"]) for m in systems))
    used = sum(len(m["content"]) for m in others)
    start = 0
    while len(others) - start > 1 and used > budget:
        used -= len(others[start]["content"])
        start += 1
    kept = others[start:]
    if kept:
        total = sum(len(m["content"]) for m in kept)
        if total > budget:
            per = max(80, budget // len(kept))
            for m in kept:
                if len(m["content"]) > per:
                    m["content"] = _shorten_middle(m["content"], per)
            total = sum(len(m["content"]) for m in kept)
            if total > budget:
                kept[-1]["content"] = _shorten_middle(kept[-1]["content"], max(40, budget))
    return systems + kept


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def filter_free_openrouter_models(models: Any) -> list[str]:
    """Return only chat models whose prompt and completion price are zero.

    The filter deliberately requires a :free suffix and zero prices in both
    fields. Paid models, image/video/audio models, and router aliases are
    rejected.
    """
    if not isinstance(models, list):
        return []
    accepted: list[tuple[str, int, int]] = []
    for item in models:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        if not isinstance(model_id, str) or not model_id.endswith(":free"):
            continue
        pricing = item.get("pricing")
        if not isinstance(pricing, dict):
            continue
        prompt_price = _as_float(pricing.get("prompt"))
        completion_price = _as_float(pricing.get("completion"))
        if prompt_price != 0 or completion_price != 0:
            continue
        architecture = item.get("architecture")
        if isinstance(architecture, dict):
            outputs = architecture.get("output_modalities")
            if isinstance(outputs, list) and "text" not in outputs:
                continue
        lowered = model_id.lower()
        if any(bad in lowered for bad in ("lyria", "image", "video", "audio", "embed")):
            continue
        context = item.get("context_length")
        created = item.get("created")
        accepted.append(
            (
                model_id,
                int(context) if isinstance(context, (int, float)) else 0,
                int(created) if isinstance(created, (int, float)) else 0,
            )
        )

    by_id = {model_id: (context, created) for model_id, context, created in accepted}
    ordered: list[str] = []
    for preferred in PREFERRED_FREE_MODELS:
        if preferred in by_id:
            ordered.append(preferred)
    rest = [m for m in by_id if m not in ordered]
    rest.sort(key=lambda m: (by_id[m][0], by_id[m][1], m), reverse=True)
    ordered.extend(rest)
    return ordered


class OpenRouterProvider(ChatProvider):
    name = "openrouter"
    label = "OpenRouter"
    anonymous = False

    def __init__(self, base_url: str, api_key: str, timeout: float = 45.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "X-Title": APP_NAME,
        }

    def list_free_models(self, timeout: float | None = None) -> list[str]:
        query = urlencode({"max_price": 0})
        data = _json_request(
            f"{self.base_url}/models?{query}",
            label=self.label,
            headers=self._headers(),
            timeout=timeout or min(self.timeout, 20.0),
        )
        models = data.get("data") if isinstance(data, dict) else None
        return filter_free_openrouter_models(models)

    def list_models(self, timeout: float | None = None) -> list[str]:
        return self.list_free_models(timeout=timeout)

    def key_info(self) -> dict[str, Any]:
        data = _json_request(
            f"{self.base_url}/key",
            label=self.label,
            headers=self._headers(),
            timeout=min(self.timeout, 20.0),
        )
        info = data.get("data") if isinstance(data, dict) else None
        if not isinstance(info, dict):
            raise AIError(f"{self.label}: не удалось проверить ключ")
        return info

    def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 512,
        temperature: float = 0.2,
        timeout: float | None = None,
    ) -> str:
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "reasoning": {"exclude": True},
        }
        data = _json_request(
            f"{self.base_url}/chat/completions",
            label=self.label,
            headers=self._headers(),
            payload=payload,
            timeout=timeout or self.timeout,
        )
        return _extract_content(data, self.label)


class PollinationsProvider(ChatProvider):
    name = "pollinations"
    label = "Pollinations (бесплатно, без ключа)"
    anonymous = True

    def __init__(self, base_url: str, timeout: float = 60.0, api_key: str | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.api_key = api_key

    def _headers(self) -> dict[str, str]:
        if self.api_key:
            return {"Authorization": f"Bearer {self.api_key}"}
        return {}

    def list_models(self, timeout: float | None = None) -> list[str]:
        data = _json_request(
            f"{self.base_url}/models",
            label=self.label,
            timeout=timeout or min(self.timeout, 15.0),
        )
        if isinstance(data, list):
            result: list[str] = []
            for item in data:
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    result.append(item["name"])
            return result
        return []

    def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 512,
        temperature: float = 0.2,
        timeout: float | None = None,
    ) -> str:
        payload = {
            "model": model,
            "messages": fit_messages(messages, POLLINATIONS_SAFE_CHARS),
            "temperature": temperature,
            "max_tokens": min(max_tokens, POLLINATIONS_MAX_TOKENS),
        }
        if self.api_key:
            payload["model"] = POLLINATIONS_GEN_MODEL
            url = POLLINATIONS_GEN_URL
        else:
            url = f"{self.base_url}/openai"
        try:
            data = _json_request(
                url,
                label=self.label,
                headers=self._headers(),
                payload=payload,
                timeout=timeout or self.timeout,
            )
            return _extract_content(data, self.label)
        except AIError as first_error:
            # Classic may refuse the region or hit its daily limit. Try the
            # keyless backups instead of failing the request.
            for fb_label, fb_url, fb_model, fb_headers in keyless_fallbacks():
                fb_payload: dict[str, Any] = {
                    "model": fb_model,
                    "messages": payload["messages"],
                    "temperature": temperature,
                    "max_tokens": min(max(max_tokens, 800), POLLINATIONS_MAX_TOKENS),
                }
                if "kilo" in fb_url:
                    fb_payload["reasoning"] = {"exclude": True}
                try:
                    data = _json_request(
                        fb_url,
                        label=fb_label,
                        headers=fb_headers,
                        payload=fb_payload,
                        timeout=timeout or self.timeout,
                    )
                    return _extract_content(data, fb_label)
                except AIError:
                    continue
            raise first_error


class OllamaProvider(ChatProvider):
    name = "ollama"
    label = "Ollama (локально)"
    anonymous = False

    def __init__(self, base_url: str, timeout: float = 120.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def list_models(self, timeout: float | None = None) -> list[str]:
        data = _json_request(
            f"{self.base_url}/api/tags",
            label=self.label,
            timeout=timeout or 2.0,
        )
        models = data.get("models") if isinstance(data, dict) else None
        result: list[str] = []
        if isinstance(models, list):
            for item in models:
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    result.append(item["name"])
        return sorted(set(result))

    def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 512,
        temperature: float = 0.2,
        timeout: float | None = None,
    ) -> str:
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        data = _json_request(
            f"{self.base_url}/v1/chat/completions",
            label=self.label,
            payload=payload,
            timeout=timeout or self.timeout,
        )
        return _extract_content(data, self.label)


@dataclass(frozen=True)
class ModelRoute:
    provider: str
    model: str
    base_url: str = ""

    @property
    def id(self) -> str:
        return f"{self.provider}:{self.model}"


class OpenAICompatProvider(ChatProvider):
    """Keyed OpenAI-compatible provider (Groq, Gemini, Mistral, Cerebras, GitHub Models)."""

    anonymous = False

    def __init__(self, base_url: str, api_key: str, timeout: float = 45.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "X-Title": APP_NAME,
        }

    def list_models(self, timeout: float | None = None) -> list[str]:
        data = _json_request(
            f"{self.base_url}/models",
            label=self.label,
            headers=self._headers(),
            timeout=timeout or min(self.timeout, 20.0),
        )
        rows = data.get("data") if isinstance(data, dict) else data
        result: list[str] = []
        if isinstance(rows, list):
            for item in rows:
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    result.append(item["id"])
        return result

    def chat(
        self,
        model: str,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 512,
        temperature: float = 0.2,
        timeout: float | None = None,
    ) -> str:
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        data = _json_request(
            f"{self.base_url}/chat/completions",
            label=self.label,
            headers=self._headers(),
            payload=payload,
            timeout=timeout or self.timeout,
        )
        return _extract_content(data, self.label)


class GroqProvider(OpenAICompatProvider):
    name = "groq"
    label = "Groq"


class GeminiProvider(OpenAICompatProvider):
    name = "gemini"
    label = "Google Gemini"


class MistralProvider(OpenAICompatProvider):
    name = "mistral"
    label = "Mistral"


class CerebrasProvider(OpenAICompatProvider):
    name = "cerebras"
    label = "Cerebras"


class GitHubModelsProvider(OpenAICompatProvider):
    name = "github_models"
    label = "GitHub Models"


# name, class, key field in Config, base field in Config, default base, first model
EXTRA_PROVIDER_SPECS: tuple[tuple[str, type[OpenAICompatProvider], str, str, str, tuple[str, ...]], ...] = (
    ("groq", GroqProvider, "groq_api_key", "groq_base", DEFAULT_GROQ_BASE, ("llama-3.3-70b-versatile",)),
    ("gemini", GeminiProvider, "gemini_api_key", "gemini_base", DEFAULT_GEMINI_BASE, ("gemini-2.0-flash",)),
    ("mistral", MistralProvider, "mistral_api_key", "mistral_base", DEFAULT_MISTRAL_BASE, ("mistral-small-latest",)),
    ("cerebras", CerebrasProvider, "cerebras_api_key", "cerebras_base", DEFAULT_CEREBRAS_BASE, ("llama-3.3-70b",)),
    ("github_models", GitHubModelsProvider, "github_token", "github_models_base", DEFAULT_GITHUB_MODELS_BASE, ("openai/gpt-4o-mini",)),
)

PROVIDER_LABELS: dict[str, str] = {
    "openrouter": "OpenRouter",
    "ollama": "Ollama (локально)",
    "pollinations": "Pollinations",
    "groq": "Groq",
    "gemini": "Google Gemini",
    "mistral": "Mistral",
    "cerebras": "Cerebras",
    "github_models": "GitHub Models",
}


def provider_label(name: str) -> str:
    return PROVIDER_LABELS.get(name, name)


def provider_base(config: Config, name: str) -> str:
    if name == "openrouter":
        return config.openrouter_base
    if name == "ollama":
        return config.ollama_base
    if name == "pollinations":
        return config.pollinations_base
    for spec_name, _cls, _key, base_field, default_base, _models in EXTRA_PROVIDER_SPECS:
        if name == spec_name:
            return getattr(config, base_field, default_base)
    return ""


def route_from_spec(config: Config, spec: str) -> ModelRoute:
    """Parse 'provider:model' (or a bare model for OpenRouter) into a route."""
    spec = (spec or "").strip()
    provider, model = "openrouter", spec
    if ":" in spec:
        head, tail = spec.split(":", 1)
        if head in PROVIDER_LABELS and tail:
            provider, model = head, tail
    return ModelRoute(provider, model, provider_base(config, provider))


def _stream_target(config: Config, provider: str) -> tuple[str, dict[str, str]]:
    if provider == "openrouter":
        if not config.openrouter_api_key:
            raise AIError("Ключ OpenRouter не задан. Откройте /settings → API ключ.")
        return (
            f"{config.openrouter_base}/chat/completions",
            {"Authorization": f"Bearer {config.openrouter_api_key}", "X-Title": APP_NAME},
        )
    if provider == "ollama":
        return f"{config.ollama_base}/v1/chat/completions", {}
    if provider == "pollinations":
        if config.pollinations_api_key:
            return POLLINATIONS_GEN_URL, {"Authorization": f"Bearer {config.pollinations_api_key}"}
        return f"{config.pollinations_base}/openai", {}
    for name, cls, key_field, base_field, default_base, _models in EXTRA_PROVIDER_SPECS:
        if provider == name:
            key = getattr(config, key_field, None)
            if not key:
                hint = "github" if name == "github_models" else name
                raise AIError(f"{cls.label}: ключ не задан. Выполните: nanocode key {hint}")
            base = getattr(config, base_field, default_base).rstrip("/")
            return f"{base}/chat/completions", {"Authorization": f"Bearer {key}", "X-Title": APP_NAME}
    raise AIError(f"Неизвестный провайдер: {provider}")


@dataclass
class AIWorker:
    slot: int
    title: str
    duty: str
    route: ModelRoute
    provider: ChatProvider = field(repr=False, compare=False)


class AIPool:
    """Five AI specialist slots backed by one or more free providers."""

    def __init__(
        self,
        workers: list[AIWorker],
        fallback: list[tuple[ModelRoute, ChatProvider]] | None = None,
        *,
        discovery_notes: list[str] | None = None,
    ) -> None:
        if len(workers) < 1:
            raise ValueError("AIPool requires at least one AI worker")
        self.workers = workers
        self.fallback = list(fallback or [])
        self.discovery_notes = list(discovery_notes or [])

    @property
    def council_slots(self) -> list[int]:
        """First slot for every unique model route, in AI-1..AI-5 order."""
        seen: set[str] = set()
        slots: list[int] = []
        for worker in self.workers:
            if worker.route.id not in seen:
                seen.add(worker.route.id)
                slots.append(worker.slot)
        return slots

    @property
    def unique_model_count(self) -> int:
        return len(self.council_slots)

    def route_owner(self) -> dict[str, int]:
        owners: dict[str, int] = {}
        for worker in self.workers:
            owners.setdefault(worker.route.id, worker.slot)
        return owners

    def chat_as(
        self,
        slot: int,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 512,
        temperature: float = 0.2,
    ) -> str:
        """Ask the exact model assigned to one supervisor slot (no fallback)."""
        worker = self.workers[slot]
        if worker.route.provider == "pollinations":
            messages = fit_messages(messages, POLLINATIONS_SAFE_CHARS)
            max_tokens = min(max_tokens, POLLINATIONS_MAX_TOKENS)
        return worker.provider.chat(
            worker.route.model,
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
        )

    def ask(
        self,
        messages: list[dict[str, str]],
        *,
        preferred_slot: int = 0,
        max_tokens: int = 900,
        temperature: float = 0.3,
    ) -> tuple[str, ModelRoute]:
        """Ask one model, falling back to other free routes on failure."""
        bindings: list[tuple[ModelRoute, ChatProvider]] = []
        preferred = self.workers[preferred_slot]
        bindings.append((preferred.route, preferred.provider))
        for worker in self.workers:
            bindings.append((worker.route, worker.provider))
        bindings.extend(self.fallback)

        seen: set[tuple[str, str, str]] = set()
        errors: list[str] = []
        for route, provider in bindings:
            key = (route.provider, route.model, route.base_url)
            if key in seen:
                continue
            seen.add(key)
            try:
                out_messages = messages
                out_tokens = max_tokens
                if route.provider == "pollinations":
                    out_messages = fit_messages(messages, POLLINATIONS_SAFE_CHARS)
                    out_tokens = min(max_tokens, POLLINATIONS_MAX_TOKENS)
                try:
                    text = provider.chat(
                        route.model,
                        out_messages,
                        max_tokens=out_tokens,
                        temperature=temperature,
                    )
                except AIError as exc:
                    compact = fit_messages(messages, 6000) if exc.status == 413 else None
                    before = sum(len(m["content"]) for m in out_messages)
                    after = sum(len(m["content"]) for m in compact) if compact else before
                    if compact is None or after >= before:
                        raise
                    text = provider.chat(
                        route.model,
                        compact,
                        max_tokens=min(out_tokens, 600),
                        temperature=temperature,
                    )
                return text, route
            except AIError as exc:
                errors.append(str(exc))
        if errors:
            unique_errors = list(dict.fromkeys(errors))
            raise AIError("Не удалось получить ответ ИИ. " + " | ".join(unique_errors[-3:]))
        raise AIError("Нет доступных бесплатных моделей ИИ.")


def stream_chat(
    config: Config,
    route: ModelRoute,
    messages: list[dict[str, str]],
    on_delta,
    cancel,
    *,
    on_response=None,
    on_wait=None,
    on_notice=None,
    max_tokens: int = 1200,
    temperature: float = 0.4,
) -> tuple[str, bool]:
    """Stream an OpenAI-compatible chat completion.

    Calls ``on_delta(text)`` for every chunk and checks ``cancel`` between
    chunks. Returns (accumulated_text, stopped). Closing the response on
    cancel really stops the generation; already received text is kept.
    """
    provider = route.provider
    model = route.model
    url, headers = _stream_target(config, provider)
    if provider == "pollinations":
        messages = fit_messages(messages, POLLINATIONS_SAFE_CHARS)
        max_tokens = min(max_tokens, POLLINATIONS_MAX_TOKENS)
        if getattr(config, "pollinations_api_key", None):
            model = POLLINATIONS_GEN_MODEL
    base_payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }
    label = provider_label(provider)
    # Backup keyless routes (only used when Pollinations fails).
    candidates: list[tuple[str, str, dict[str, str], dict[str, Any], bool]] = [
        (label, url, headers, base_payload, True)
    ]
    if provider == "pollinations":
        for fb_label, fb_url, fb_model, fb_headers in keyless_fallbacks():
            fb_payload: dict[str, Any] = dict(base_payload)
            fb_payload["model"] = fb_model
            if "kilo" in fb_url:
                fb_payload["reasoning"] = {"exclude": True}
            candidates.append((fb_label, fb_url, fb_headers, fb_payload, False))

    accum = ""
    stopped = False
    resp = None
    errors: list[str] = []

    def build_request(c_url: str, c_headers: dict[str, str], c_payload: dict[str, Any]) -> Request:
        return Request(
            c_url,
            data=json.dumps(c_payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Accept": "text/event-stream, application/json",
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
                **c_headers,
            },
            method="POST",
        )

    def open_stream(c_url: str, c_headers: dict[str, str], c_payload: dict[str, Any], c_label: str):
        try:
            return urlopen(build_request(c_url, c_headers, c_payload), timeout=max(10, config.request_timeout))
        except HTTPError as exc:
            raise _http_error(exc, c_label) from None
        except (URLError, TimeoutError, socket.timeout, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise AIError(f"{c_label}: нет связи ({short(reason, 100)})") from None

    try:
        active = None
        for idx, (c_label, c_url, c_headers, c_payload, is_primary) in enumerate(candidates):
            waits = 0
            while active is None:
                try:
                    resp = open_stream(c_url, c_headers, c_payload, c_label)
                    active = (c_label, c_url, c_headers, c_payload)
                    break
                except AIError as err:
                    # Free providers allow one reply per ~45 s. Wait for the
                    # advertised pause instead of failing the request.
                    if (
                        is_primary
                        and err.status in (402, 429)
                        and err.retry_after is not None
                        and err.retry_after <= 90
                        and waits < 2
                        and not cancel.is_set()
                    ):
                        delay = min(90.0, max(1.0, err.retry_after + 1.0))
                        waits += 1
                        if on_wait is not None:
                            on_wait(delay)
                        if cancel.wait(delay):
                            return "", True
                        continue
                    compact = fit_messages(c_payload["messages"], 6000) if err.status == 413 else None
                    before = sum(len(m["content"]) for m in c_payload["messages"])
                    after = sum(len(m["content"]) for m in compact) if compact else before
                    if is_primary and compact is not None and after < before:
                        c_payload["messages"] = compact
                        c_payload["max_tokens"] = min(int(c_payload.get("max_tokens", 600)), 600)
                        try:
                            resp = open_stream(c_url, c_headers, c_payload, c_label)
                            active = (c_label, c_url, c_headers, c_payload)
                            break
                        except AIError as retry_err:
                            err = retry_err
                    if is_primary and err.status == 413:
                        raise err
                    errors.append(str(err))
                    break
            if active is not None:
                break
            if is_primary and idx + 1 < len(candidates) and on_notice is not None and not cancel.is_set():
                on_notice("Pollinations недоступен — переключаюсь на резервный бесплатный ИИ…")
        if active is None:
            unique_errors = list(dict.fromkeys(errors))
            shown = unique_errors[:1] + unique_errors[-2:]
            text = "Не удалось получить ответ ИИ. " + " | ".join(dict.fromkeys(shown))
            if provider == "pollinations":
                text += (
                    " Совет: получите бесплатный ключ Pollinations (https://enter.pollinations.ai/) "
                    "и выполните nanocode key pollinations, или ключ OpenRouter: nanocode key openrouter."
                )
            raise AIError(text)
        label, url, headers, payload = active
        if on_response is not None:
            on_response(resp)
        content_type = ""
        try:
            content_type = (resp.headers.get("Content-Type") or "").lower()
        except Exception:
            pass
        if "json" in content_type and "event-stream" not in content_type:
            raw = resp.read()
            data = json.loads(raw.decode("utf-8", "replace"))
            text = _extract_content(data, label)
            on_delta(text)
            return text, False
        while True:
            if cancel.is_set():
                stopped = True
                break
            try:
                raw_line = resp.readline()
            except Exception:
                if cancel.is_set():
                    stopped = True
                    break
                raise AIError(f"{label}: обрыв соединения во время ответа") from None
            if not raw_line:
                break
            line = raw_line.decode("utf-8", "replace").strip()
            if not line or line.startswith(":"):
                continue
            if line.startswith("data:"):
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    data = json.loads(data_str)
                except ValueError:
                    continue
                choices = data.get("choices") if isinstance(data, dict) else None
                if not isinstance(choices, list) or not choices:
                    continue
                delta = choices[0].get("delta") if isinstance(choices[0], dict) else None
                if isinstance(delta, dict):
                    piece = delta.get("content")
                    if isinstance(piece, str) and piece:
                        accum += piece
                        on_delta(piece)
            elif line.startswith("{"):
                try:
                    data = json.loads(line)
                    piece = _extract_content(data, label)
                except (ValueError, AIError):
                    continue
                accum += piece
                on_delta(piece)
    finally:
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass
        if on_response is not None:
            on_response(None)
    if not accum.strip() and not stopped:
        # Provider ignored streaming: retry without stream and parse once.
        payload["stream"] = False
        try:
            data = _json_request(url, label=label, headers=headers, payload=payload,
                                 timeout=max(10, config.request_timeout))
            text = _extract_content(data, label)
            on_delta(text)
            return text, False
        except AIError:
            raise
    return accum, stopped


def default_providers(config: Config) -> dict[str, ChatProvider]:
    providers: dict[str, ChatProvider] = {
        "openrouter": OpenRouterProvider(
            config.openrouter_base,
            config.openrouter_api_key or "",
            timeout=config.request_timeout,
        ),
        "ollama": OllamaProvider(config.ollama_base),
    }
    for name, cls, key_field, base_field, default_base, _models in EXTRA_PROVIDER_SPECS:
        key = getattr(config, key_field, None)
        if key:
            base = getattr(config, base_field, default_base)
            providers[name] = cls(base, key, timeout=config.request_timeout)
    if config.pollinations_enabled:
        providers["pollinations"] = PollinationsProvider(
            config.pollinations_base,
            timeout=max(config.request_timeout, 60),
            api_key=getattr(config, "pollinations_api_key", None),
        )
    return providers


def discover_pool(
    config: Config,
    providers: dict[str, ChatProvider] | None = None,
) -> AIPool:
    """Find free models and fill the AI supervisor slots.

    Sources are mixed round-robin: OpenRouter zero-priced :free models, the
    five extra keyed providers (Groq, Gemini, Mistral, Cerebras, GitHub
    Models), local Ollama models, and the keyless Pollinations model as a
    last-resort fallback. Repeated routes are allowed when fewer unique routes
    exist, and the council asks each unique route only once.
    """
    providers = providers if providers is not None else default_providers(config)
    notes: list[str] = []
    groups: list[list[tuple[ModelRoute, ChatProvider]]] = []
    seen: set[str] = set()

    def build_group() -> list[tuple[ModelRoute, ChatProvider]]:
        return []

    def add(group: list[tuple[ModelRoute, ChatProvider]], route: ModelRoute, provider: ChatProvider) -> None:
        if route.id not in seen:
            seen.add(route.id)
            group.append((route, provider))

    openrouter = providers.get("openrouter")
    if config.openrouter_api_key and isinstance(openrouter, OpenRouterProvider):
        group = build_group()
        try:
            free_models = openrouter.list_free_models()
            if not free_models:
                notes.append("OpenRouter не вернул бесплатных :free моделей с нулевой ценой.")
            for model in free_models:
                add(group, ModelRoute("openrouter", model, config.openrouter_base), openrouter)
        except AIError as exc:
            notes.append(f"OpenRouter недоступен: {short(exc, 140)}")
        if group:
            groups.append(group)
    elif "openrouter" in providers and not config.openrouter_api_key:
        notes.append("Ключ OpenRouter не задан: доступна одна анонимная модель Pollinations.")

    for name, cls, _key_field, _base_field, _default_base, default_models in EXTRA_PROVIDER_SPECS:
        provider = providers.get(name)
        if not isinstance(provider, OpenAICompatProvider):
            continue
        group = build_group()
        models: list[str] = []
        try:
            models = provider.list_models(timeout=min(config.request_timeout, 15.0))
        except AIError as exc:
            notes.append(f"{cls.label} недоступен: {short(exc, 120)}")
        if not models:
            models = list(default_models)
        for model in models[:6]:
            add(group, ModelRoute(name, model, provider.base_url), provider)
        if group:
            groups.append(group)

    ollama = providers.get("ollama")
    if isinstance(ollama, OllamaProvider):
        try:
            models = ollama.list_models(timeout=1.5)[:3]
            if models:
                group = build_group()
                for model in models:
                    add(group, ModelRoute("ollama", model, config.ollama_base), ollama)
                if group:
                    groups.append(group)
        except AIError:
            pass  # Local Ollama is optional and usually not running.

    ordered: list[tuple[ModelRoute, ChatProvider]] = []
    if groups:
        longest = max(len(group) for group in groups)
        for index in range(longest):
            for group in groups:
                if index < len(group):
                    ordered.append(group[index])

    pollinations = providers.get("pollinations")
    poll_binding: tuple[ModelRoute, ChatProvider] | None = None
    if isinstance(pollinations, PollinationsProvider):
        poll_route = ModelRoute("pollinations", "openai-fast", config.pollinations_base)
        poll_binding = (poll_route, pollinations)

    if not ordered and poll_binding is None:
        raise AIError(
            "Нет доступных бесплатных моделей. Включите Pollinations, "
            "запустите Ollama или задайте бесплатный ключ OpenRouter."
        )

    primary = ordered[:AI_COUNT]
    cycle: list[tuple[ModelRoute, ChatProvider]] = list(ordered)
    if poll_binding is not None:
        cycle.append(poll_binding)
    while len(primary) < AI_COUNT:
        # Fewer unique routes than AI roles: the same free route serves
        # several roles, and the council asks each unique route only once.
        primary.append(cycle[len(primary) % len(cycle)])

    fallback: list[tuple[ModelRoute, ChatProvider]] = []
    candidates = list(ordered[AI_COUNT:])
    if poll_binding is not None:
        candidates.append(poll_binding)
    candidates.extend(primary)
    fallback_ids: set[str] = set()
    for route, provider in candidates:
        if route.id not in fallback_ids:
            fallback_ids.add(route.id)
            fallback.append((route, provider))

    workers = [
        AIWorker(
            slot=index,
            title=AI_TITLES[index],
            duty=AI_DUTIES[index],
            route=route,
            provider=provider,
        )
        for index, (route, provider) in enumerate(primary)
    ]
    return AIPool(workers, fallback=fallback, discovery_notes=notes)


def build_pool(config: Config, providers: dict[str, ChatProvider] | None = None) -> AIPool:
    return discover_pool(config, providers)


__all__ = [
    "AIError",
    "AIPool",
    "AIWorker",
    "CerebrasProvider",
    "ChatProvider",
    "EXTRA_PROVIDER_SPECS",
    "GeminiProvider",
    "GitHubModelsProvider",
    "GroqProvider",
    "MistralProvider",
    "ModelRoute",
    "OllamaProvider",
    "OpenAICompatProvider",
    "OpenRouterProvider",
    "PollinationsProvider",
    "PROVIDER_LABELS",
    "build_pool",
    "default_providers",
    "discover_pool",
    "filter_free_openrouter_models",
    "fit_messages",
    "POLLINATIONS_MAX_TOKENS",
    "POLLINATIONS_PROMPT_CHARS",
    "provider_base",
    "provider_label",
    "route_from_spec",
]
