"""Shared deterministic fakes for unit and workflow tests."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Callable

from nanocode import AI_COUNT
from nanocode.agents import AI_DUTIES, AI_TITLES
from nanocode.ai import AIError, AIPool, AIWorker, ChatProvider, ModelRoute
from nanocode.installer import Installer
from nanocode.package_search import Candidate, SearchError


class FakeProvider(ChatProvider):
    def __init__(
        self,
        name: str = "openrouter",
        *,
        responder: Callable[[str, list[dict[str, str]]], str] | None = None,
        fail: Exception | None = None,
        models: list[str] | None = None,
        anonymous: bool = False,
        delay: float = 0.0,
    ) -> None:
        self.name = name
        self.label = name
        self.anonymous = anonymous
        self.responder = responder
        self.fail = fail
        self.models = list(models or [])
        self.delay = delay
        self.calls: list[tuple[str, list[dict[str, str]]]] = []
        self._lock = threading.Lock()

    def list_models(self, timeout=None) -> list[str]:
        if isinstance(self.fail, Exception):
            raise self.fail
        return list(self.models)

    def chat(self, model, messages, *, max_tokens=512, temperature=0.2, timeout=None) -> str:
        if self.delay:
            time.sleep(self.delay)
        with self._lock:
            self.calls.append((model, messages))
        if isinstance(self.fail, Exception):
            raise self.fail
        if self.responder is not None:
            return self.responder(model, messages)
        return '{"choice":"prismlauncher","source":"official","confidence":0.9,"reason":"тест","warnings":[]}'


def make_pool(
    *,
    models: list[str] | None = None,
    provider: FakeProvider | None = None,
    unique: int | None = None,
    responder=None,
) -> tuple[AIPool, FakeProvider]:
    """Build a full-slot pool with one or more distinct fake routes."""
    if provider is None:
        provider = FakeProvider(responder=responder)
    if models is None:
        count = unique if unique is not None else AI_COUNT
        models = [f"free/model-{index}" for index in range(count)]
    workers = []
    for slot in range(AI_COUNT):
        model = models[slot % len(models)]
        workers.append(
            AIWorker(
                slot=slot,
                title=AI_TITLES[slot],
                duty=AI_DUTIES[slot],
                route=ModelRoute(provider.name, model, "https://fake.invalid"),
                provider=provider,
            )
        )
    return AIPool(workers), provider


def candidate(
    name: str,
    source: str = "official",
    *,
    repo: str | None = None,
    description: str = "",
    version: str = "1.0-1",
    votes: int = 0,
    popularity: float = 0.0,
    out_of_date: bool = False,
    url: str | None = None,
) -> Candidate:
    if repo is None:
        repo = "extra" if source == "official" else "aur"
    if url is None:
        if source == "official":
            url = f"https://archlinux.org/packages/{repo}/x86_64/{name}/"
        else:
            url = f"https://aur.archlinux.org/packages/{name}"
    return Candidate(
        name=name,
        source=source,
        repo=repo,
        version=version,
        description=description,
        url=url,
        votes=votes,
        popularity=popularity,
        out_of_date=out_of_date,
    )


def minecraft_candidates() -> list[Candidate]:
    return [
        candidate(
            "prismlauncher",
            "official",
            description="Minecraft launcher with ability to manage multiple instances",
            version="12.0.0-1",
        ),
        candidate(
            "modrinth-app",
            "official",
            description="Minecraft launcher to play your favorite mods and keep them up to date",
            version="0.24.2-1",
        ),
        candidate(
            "minecraft-launcher",
            "aur",
            description="Official Minecraft Launcher",
            version="1:2.1.3-4",
            votes=1145,
            popularity=1.54,
        ),
    ]


class FakeSearch:
    """Returns configured candidates for each source and records every call."""

    def __init__(
        self,
        candidates: list[Candidate] | None = None,
        *,
        error: str | None = None,
        delay: float = 0.0,
    ) -> None:
        self.candidates = list(candidates or [])
        self.error = error
        self.delay = delay
        self.calls: list[tuple[str, str]] = []
        self._lock = threading.Lock()

    def search(self, source: str, query: str) -> list[Candidate]:
        if self.delay:
            time.sleep(self.delay)
        with self._lock:
            self.calls.append((source, query))
        if self.error:
            raise SearchError(self.error)
        return [item for item in self.candidates if item.source == source]


class RecordingInstaller(Installer):
    """Real Installer logic with a fake command runner and tool lookup."""

    def __init__(
        self,
        *,
        tools: set[str] | None = None,
        euid: int = 1000,
        returncode: int = 0,
        returncodes: list[int] | None = None,
        verify: bool | None = True,
        raise_on_run: Exception | None = None,
        cache_dir: str | None = None,
        local_prefix: str | None = None,
    ) -> None:
        self.runs: list[list[str]] = []
        self.run_cwds: list[str | None] = []
        self.downloads: list[str] = []
        self.tools = {"pacman", "sudo", "yay"} if tools is None else set(tools)
        self._fake_euid = euid
        self.returncode = returncode
        self.returncodes = list(returncodes) if returncodes is not None else None
        self._fake_verify = verify
        self.raise_on_run = raise_on_run

        def fake_run(argv, cwd=None):
            self.runs.append(list(argv))
            self.run_cwds.append(cwd)
            if self.raise_on_run is not None:
                raise self.raise_on_run
            if self.returncodes is not None:
                code = self.returncodes.pop(0) if self.returncodes else self.returncode
            else:
                code = self.returncode
            if code == 0 and argv[0] == "git" and len(argv) >= 2 and argv[1] == "clone":
                target = Path(argv[-1])
                target.mkdir(parents=True, exist_ok=True)
                (target / "PKGBUILD").write_text("pkgname=fake\n", encoding="utf-8")
            if code == 0 and argv[0] == "makepkg" and cwd:
                (Path(cwd) / "fake-1.0-1-any.pkg.tar.zst").write_bytes(b"fake")
            return SimpleNamespace(returncode=code)

        def fake_which(name):
            return f"/usr/bin/{name}" if name in self.tools else None

        def fake_fetch(url, dest):
            self.downloads.append(url)
            dest = Path(dest)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if url.endswith(".tar.gz"):
                name = dest.name[: -len(".tar.gz")]
                import io
                import tarfile

                data = b"pkgname=fake\npkgver=1\n"
                buffer = io.BytesIO()
                with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
                    info = tarfile.TarInfo(f"{name}/PKGBUILD")
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
                dest.write_bytes(buffer.getvalue())
            else:
                dest.write_bytes(b"fake-package")
            return True, ""

        super().__init__(
            run=fake_run,
            which=fake_which,
            geteuid=lambda: self._fake_euid,
            verify=lambda name: self._fake_verify,
            fetch=fake_fetch,
            cache_dir=cache_dir,
            local_prefix=local_prefix,
        )


def make_console(inp: str = ""):
    from io import StringIO

    from nanocode.ui import Console

    out = StringIO()
    err = StringIO()
    console = Console(inp=StringIO(inp), out=out, err=err, color=False)
    return console, out, err
