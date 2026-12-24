"""Search trusted Arch package sources: official repositories and AUR."""

from __future__ import annotations

import json
import os
import re
import socket
import threading
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from . import APP_NAME, __version__
from .config import Config, load_config
from .utils import clean_query, short, validate_package_name

USER_AGENT = f"{APP_NAME}/{__version__}"
ARCH_WEB = "https://archlinux.org"
AUR_WEB = "https://aur.archlinux.org"
DEFAULT_ARCH_API = ARCH_WEB
DEFAULT_AUR_RPC = f"{AUR_WEB}/rpc/v5"
_REPO_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_ARCH_RE = re.compile(r"^[a-z0-9_]{1,20}$")


class SearchError(Exception):
    """A package source could not be searched."""


@dataclass(frozen=True)
class Candidate:
    """One installable package from an official repository or the AUR."""

    name: str
    source: str  # official | aur
    repo: str
    version: str
    description: str
    url: str
    arch: str = "any"
    votes: int = 0
    popularity: float = 0.0
    out_of_date: bool = False
    maintainer: str = ""

    @property
    def key(self) -> tuple[str, str]:
        return (self.source, self.name)


class PackageSearch:
    """Thread-safe, cached client for Arch package search APIs."""

    def __init__(
        self,
        config: Config | None = None,
        *,
        arch_api: str | None = None,
        aur_rpc: str | None = None,
        timeout: float | None = None,
        get_json=None,
    ) -> None:
        config = config or load_config()
        self.arch_api = (
            arch_api
            or os.environ.get("NANOCODE_ARCH_API")
            or DEFAULT_ARCH_API
        ).rstrip("/")
        self.aur_rpc = (
            aur_rpc
            or os.environ.get("NANOCODE_AUR_RPC")
            or DEFAULT_AUR_RPC
        ).rstrip("/")
        self.timeout = float(timeout or config.search_timeout)
        self._get_json_custom = get_json
        self._cache: dict[tuple[str, str], tuple[str, object]] = {}
        self._inflight: dict[tuple[str, str], threading.Event] = {}
        self._lock = threading.RLock()
        self.network_calls = 0

    def search(self, source: str, query: str) -> list[Candidate]:
        """Search one source. Raises SearchError on network/API failure."""
        if source not in ("official", "aur"):
            raise SearchError(f"неизвестный источник: {source}")
        clean = clean_query(query, max_len=64)
        if not clean:
            return []
        key = (source, clean)
        cached = False
        with self._lock:
            if key in self._cache:
                state, payload = self._cache[key]
                event = None
                owner = False
                cached = True
            elif key in self._inflight:
                state, payload = None, None
                event = self._inflight[key]
                owner = False
            else:
                state, payload = None, None
                event = threading.Event()
                self._inflight[key] = event
                owner = True

        if cached:
            if state == "err":
                raise SearchError(str(payload))
            return list(payload)  # type: ignore[arg-type]
        if not owner:
            if not event.wait(self.timeout * 2 + 5):
                raise SearchError(f"таймаут ожидания поиска «{short(clean, 40)}»")
            with self._lock:
                state, payload = self._cache.get(key, ("err", "поиск не завершён"))
        elif owner:
            try:
                with self._lock:
                    self.network_calls += 1
                results = tuple(self._fetch(source, clean))
            except Exception as exc:
                message = str(exc) if isinstance(exc, SearchError) else self._friendly_error(exc)
                with self._lock:
                    self._cache[key] = ("err", message)
                    self._inflight.pop(key, None)
                    event.set()
                raise SearchError(message) from None
            else:
                with self._lock:
                    self._cache[key] = ("ok", results)
                    self._inflight.pop(key, None)
                    event.set()
                return list(results)

        if state == "err":
            raise SearchError(str(payload))
        return list(payload)  # type: ignore[arg-type]

    def _fetch(self, source: str, query: str) -> list[Candidate]:
        if source == "official":
            return self._fetch_official(query)
        return self._fetch_aur(query)

    def _get_json(self, url: str):
        if self._get_json_custom is not None:
            return self._get_json_custom(url)
        request = Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read(3_000_000 + 1)
        except HTTPError as exc:
            raise SearchError(f"HTTP {exc.code} от {url.split('/')[2]}") from None
        except (URLError, TimeoutError, socket.timeout, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise SearchError(f"нет связи с {url.split('/')[2]} ({short(reason, 80)})") from None
        if len(raw) > 3_000_000:
            raise SearchError("сервер вернул слишком большой ответ")
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise SearchError("сервер вернул некорректный JSON") from None

    def _friendly_error(self, exc: Exception) -> str:
        if isinstance(exc, HTTPError):
            return f"HTTP {exc.code}"
        if isinstance(exc, (URLError, TimeoutError, socket.timeout, OSError)):
            return f"ошибка сети: {short(getattr(exc, 'reason', exc), 100)}"
        return f"ошибка поиска: {short(exc, 100)}"

    def _fetch_official(self, query: str) -> list[Candidate]:
        url = f"{self.arch_api}/packages/search/json/?{urlencode({'q': query})}"
        data = self._get_json(url)
        if not isinstance(data, dict) or data.get("valid") is False:
            raise SearchError("официальный поиск Arch вернул ошибку")
        rows = data.get("results")
        if not isinstance(rows, list):
            raise SearchError("неожиданный ответ официального поиска Arch")

        result: list[Candidate] = []
        for row in rows[:120]:
            if not isinstance(row, dict):
                continue
            name = row.get("pkgname")
            if not validate_package_name(name):
                continue
            repo = row.get("repo") if isinstance(row.get("repo"), str) else ""
            arch = row.get("arch") if isinstance(row.get("arch"), str) else "any"
            if not _REPO_RE.fullmatch(repo) or not _ARCH_RE.fullmatch(arch):
                continue
            pkgver = str(row.get("pkgver") or "").strip()
            pkgrel = str(row.get("pkgrel") or "").strip()
            version = f"{pkgver}-{pkgrel}" if pkgver and pkgrel else (pkgver or "unknown")
            description = str(row.get("pkgdesc") or "").strip()
            link = (
                f"{ARCH_WEB}/packages/{quote(repo, safe='')}/"
                f"{quote(arch, safe='')}/{quote(name, safe='')}/"
            )
            result.append(
                Candidate(
                    name=name,
                    source="official",
                    repo=repo,
                    version=version,
                    description=description,
                    url=link,
                    arch=arch,
                )
            )
        return result

    def _fetch_aur(self, query: str) -> list[Candidate]:
        url = f"{self.aur_rpc}/search/{quote(query, safe='')}"
        data = self._get_json(url)
        if not isinstance(data, dict) or data.get("type") == "error":
            raise SearchError("AUR вернул ошибку поиска")
        rows = data.get("results")
        if not isinstance(rows, list):
            raise SearchError("неожиданный ответ AUR")

        cleaners: list[dict] = [row for row in rows if isinstance(row, dict)]
        # AUR search can return hundreds of packages. Keep the strongest
        # community candidates before local relevance ranking.
        def popularity_key(row: dict) -> tuple[float, float, str]:
            try:
                votes = float(row.get("NumVotes") or 0)
            except (TypeError, ValueError):
                votes = 0.0
            try:
                popularity = float(row.get("Popularity") or 0)
            except (TypeError, ValueError):
                popularity = 0.0
            return (votes, popularity, str(row.get("Name") or ""))

        cleaners.sort(key=popularity_key, reverse=True)
        result: list[Candidate] = []
        for row in cleaners[:120]:
            name = row.get("Name")
            if not validate_package_name(name):
                continue
            try:
                votes = int(row.get("NumVotes") or 0)
            except (TypeError, ValueError):
                votes = 0
            try:
                popularity = float(row.get("Popularity") or 0.0)
            except (TypeError, ValueError):
                popularity = 0.0
            description = str(row.get("Description") or "").strip()
            maintainer = str(row.get("Maintainer") or "").strip()
            link = f"{AUR_WEB}/packages/{quote(name, safe='')}"
            result.append(
                Candidate(
                    name=name,
                    source="aur",
                    repo="aur",
                    version=str(row.get("Version") or "unknown"),
                    description=description,
                    url=link,
                    arch="any",
                    votes=votes,
                    popularity=popularity,
                    out_of_date=bool(row.get("OutOfDate")),
                    maintainer=maintainer,
                )
            )
        return result


def package_details(candidate: Candidate) -> dict:
    """Compact data passed to AI analysts."""
    return {
        "name": candidate.name,
        "source": candidate.source,
        "repo": candidate.repo,
        "version": candidate.version,
        "description": short(candidate.description, 260),
        "votes": candidate.votes,
        "out_of_date": candidate.out_of_date,
        "url": candidate.url,
    }


__all__ = [
    "ARCH_WEB",
    "AUR_WEB",
    "Candidate",
    "PackageSearch",
    "SearchError",
    "package_details",
]
