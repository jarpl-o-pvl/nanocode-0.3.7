"""Free AI providers and the five-role specialist pool."""

from __future__ import annotations

import json
import socket
from dataclasses import dataclass, field
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import APP_NAME, __version__
from .agents import AI_DUTIES, AI_TITLES
from .config import Config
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

    code = exc.code
    if code == 402:
        suffix = f" Повторите через {int(retry_after) + 1} с." if retry_after is not None else ""
        message = f"{label}: бесплатный лимит исчерпан.{suffix}"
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

    def __init__(self, base_url: str, timeout: float = 60.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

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
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        data = _json_request(
            f"{self.base_url}/openai",
            label=self.label,
            payload=payload,
            timeout=timeout or self.timeout,
        )
        return _extract_content(data, self.label)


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
        if len(workers) != 5:
            raise ValueError("AIPool requires exactly five AI workers")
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
                text = provider.chat(
                    route.model,
                    messages,
                    max_tokens=max_tokens,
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
    if provider == "openrouter":
        if not config.openrouter_api_key:
            raise AIError("Ключ OpenRouter не задан. Откройте /settings → API ключ.")
        url = f"{config.openrouter_base}/chat/completions"
        headers = {
            "Authorization": f"Bearer {config.openrouter_api_key}",
            "X-Title": APP_NAME,
        }
    elif provider == "ollama":
        url = f"{config.ollama_base}/v1/chat/completions"
        headers = {}
    elif provider == "pollinations":
        url = f"{config.pollinations_base}/openai"
        headers = {}
    else:
        raise AIError(f"Неизвестный провайдер: {provider}")
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }
    req = Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Accept": "text/event-stream, application/json",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            **headers,
        },
        method="POST",
    )
    label = route.provider
    accum = ""
    stopped = False
    resp = None
    try:
        try:
            resp = urlopen(req, timeout=max(10, config.request_timeout))
        except HTTPError as exc:
            raise _http_error(exc, label) from None
        except (URLError, TimeoutError, socket.timeout, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise AIError(f"{label}: нет связи ({short(reason, 100)})") from None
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
    if config.pollinations_enabled:
        providers["pollinations"] = PollinationsProvider(
            config.pollinations_base,
            timeout=max(config.request_timeout, 60),
        )
    return providers


def discover_pool(
    config: Config,
    providers: dict[str, ChatProvider] | None = None,
) -> AIPool:
    """Find free models and fill five AI supervisor slots.

    Order: OpenRouter zero-priced :free models, local Ollama models, then the
    keyless anonymous Pollinations Classic model as a fallback. Slots beyond
    the number of unique routes repeat a route, and the council asks each
    unique route only once.
    """
    providers = providers if providers is not None else default_providers(config)
    notes: list[str] = []
    ordered: list[tuple[ModelRoute, ChatProvider]] = []
    seen: set[str] = set()

    def add(route: ModelRoute, provider: ChatProvider) -> None:
        if route.id not in seen:
            seen.add(route.id)
            ordered.append((route, provider))

    openrouter = providers.get("openrouter")
    if config.openrouter_api_key and isinstance(openrouter, OpenRouterProvider):
        try:
            free_models = openrouter.list_free_models()
            if not free_models:
                notes.append("OpenRouter не вернул бесплатных :free моделей с нулевой ценой.")
            for model in free_models:
                add(ModelRoute("openrouter", model, config.openrouter_base), openrouter)
        except AIError as exc:
            notes.append(f"OpenRouter недоступен: {short(exc, 140)}")
    elif "openrouter" in providers and not config.openrouter_api_key:
        notes.append("Ключ OpenRouter не задан: доступна одна анонимная модель Pollinations.")

    ollama = providers.get("ollama")
    if isinstance(ollama, OllamaProvider):
        try:
            for model in ollama.list_models(timeout=1.5)[:3]:
                add(ModelRoute("ollama", model, config.ollama_base), ollama)
        except AIError:
            pass  # Local Ollama is optional and usually not running.

    pollinations = providers.get("pollinations")
    poll_binding: tuple[ModelRoute, ChatProvider] | None = None
    if isinstance(pollinations, PollinationsProvider):
        poll_route = ModelRoute("pollinations", "openai-fast", config.pollinations_base)
        poll_binding = (poll_route, pollinations)
        add(poll_route, pollinations)

    if not ordered:
        raise AIError(
            "Нет доступных бесплатных моделей. Включите Pollinations, "
            "запустите Ollama или задайте бесплатный ключ OpenRouter."
        )

    primary = ordered[:5]
    while len(primary) < 5:
        # Only possible when Pollinations is disabled and fewer than 5 unique
        # free models exist. The same free route then serves several roles.
        primary.append(ordered[len(primary) % len(ordered)])

    fallback: list[tuple[ModelRoute, ChatProvider]] = list(ordered[5:])
    if poll_binding and poll_binding[0].id not in {route.id for route, _ in primary}:
        fallback.append(poll_binding)
    for binding in primary:
        if binding[0].id not in {route.id for route, _ in fallback}:
            fallback.append(binding)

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
    "ChatProvider",
    "ModelRoute",
    "OllamaProvider",
    "OpenRouterProvider",
    "PollinationsProvider",
    "build_pool",
    "default_providers",
    "discover_pool",
    "filter_free_openrouter_models",
]
