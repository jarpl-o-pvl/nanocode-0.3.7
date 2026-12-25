"""Configuration and free-provider endpoints for NanoCode."""

from __future__ import annotations

import json
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import APP_NAME


DEFAULT_OPENROUTER_BASE = "https://openrouter.ai/api/v1"
DEFAULT_POLLINATIONS_BASE = "https://text.pollinations.ai"
DEFAULT_OLLAMA_BASE = "http://127.0.0.1:11434"


class ConfigError(Exception):
    """Raised when the configuration cannot be read or written."""


@dataclass
class Config:
    """Runtime settings. Environment variables override config-file values."""

    openrouter_api_key: str | None = None
    openrouter_base: str = DEFAULT_OPENROUTER_BASE
    pollinations_base: str = DEFAULT_POLLINATIONS_BASE
    ollama_base: str = DEFAULT_OLLAMA_BASE
    pollinations_enabled: bool = True
    request_timeout: int = 45
    search_timeout: int = 15
    ui_theme: str = "nano"
    search_provider: str = "duckduckgo"
    selected_model: str = ""
    last_project: str = ""

    def redacted(self) -> dict:
        data = self.to_dict()
        data["openrouter_api_key"] = "***" if self.openrouter_api_key else None
        return data

    def to_dict(self) -> dict:
        return {
            "openrouter_api_key": self.openrouter_api_key,
            "openrouter_base": self.openrouter_base,
            "pollinations_base": self.pollinations_base,
            "ollama_base": self.ollama_base,
            "pollinations_enabled": self.pollinations_enabled,
            "request_timeout": self.request_timeout,
            "search_timeout": self.search_timeout,
            "ui_theme": self.ui_theme,
            "search_provider": self.search_provider,
            "selected_model": self.selected_model,
            "last_project": self.last_project,
        }


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / "nanocode"
    return Path.home() / ".config" / "nanocode"


def config_path() -> Path:
    return config_dir() / "config.json"


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    if base:
        return Path(base) / "nanocode"
    return Path.home() / ".local" / "share" / "nanocode"


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        return default


def _clean_base(value: object, default: str) -> str:
    if not isinstance(value, str) or not value.strip():
        return default
    value = value.strip().rstrip("/")
    if not value.lower().startswith(("https://", "http://")):
        return default
    return value


def load_config() -> Config:
    """Load config.json and apply environment overrides.

    A broken config file does not stop NanoCode: defaults are used.
    """
    cfg = Config()
    path = config_path()
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                key = data.get("openrouter_api_key")
                if isinstance(key, str) and key.strip():
                    cfg.openrouter_api_key = key.strip()
                cfg.openrouter_base = _clean_base(
                    data.get("openrouter_base"), DEFAULT_OPENROUTER_BASE
                )
                cfg.pollinations_base = _clean_base(
                    data.get("pollinations_base"), DEFAULT_POLLINATIONS_BASE
                )
                cfg.ollama_base = _clean_base(
                    data.get("ollama_base"), DEFAULT_OLLAMA_BASE
                )
                if isinstance(data.get("pollinations_enabled"), bool):
                    cfg.pollinations_enabled = data["pollinations_enabled"]
                for field in ("request_timeout", "search_timeout"):
                    value = data.get(field)
                    if isinstance(value, int) and 1 <= value <= 600:
                        setattr(cfg, field, value)
                if data.get("ui_theme") in ("nano", "light", "amber"):
                    cfg.ui_theme = data["ui_theme"]
                if data.get("search_provider") in ("duckduckgo", "wikipedia"):
                    cfg.search_provider = data["search_provider"]
                if isinstance(data.get("selected_model"), str):
                    cfg.selected_model = data["selected_model"]
                if isinstance(data.get("last_project"), str):
                    cfg.last_project = data["last_project"]
    except (OSError, ValueError, TypeError):
        cfg = Config()

    env_key = os.environ.get("OPENROUTER_API_KEY")
    if env_key and env_key.strip():
        cfg.openrouter_api_key = env_key.strip()
    cfg.openrouter_base = _clean_base(
        os.environ.get("NANOCODE_OPENROUTER_BASE"), cfg.openrouter_base
    )
    cfg.pollinations_base = _clean_base(
        os.environ.get("NANOCODE_POLLINATIONS_BASE"), cfg.pollinations_base
    )
    cfg.ollama_base = _clean_base(
        os.environ.get("NANOCODE_OLLAMA_BASE"), cfg.ollama_base
    )
    cfg.pollinations_enabled = _env_bool(
        "NANOCODE_POLLINATIONS_ENABLED", cfg.pollinations_enabled
    )
    cfg.request_timeout = _env_int("NANOCODE_REQUEST_TIMEOUT", cfg.request_timeout)
    cfg.search_timeout = _env_int("NANOCODE_SEARCH_TIMEOUT", cfg.search_timeout)
    return cfg


def save_config(cfg: Config) -> Path:
    """Write config.json atomically with owner-only permissions.

    The file can contain an API key, so it is always created as 0600.
    """
    directory = config_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        try:
            directory.chmod(0o700)
        except OSError:
            pass
        target = config_path()
        fd, tmp_name = tempfile.mkstemp(prefix="config.", suffix=".tmp", dir=directory)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(cfg.to_dict(), handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
            target.chmod(0o600)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    except OSError as exc:
        raise ConfigError(f"Не удалось сохранить настройки: {exc}") from exc
    return target


def config_permissions_warning() -> str | None:
    """Warn when a key file is readable by other users."""
    path = config_path()
    try:
        mode = path.stat().st_mode
    except OSError:
        return None
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        return (
            f"Файл {path} доступен другим пользователям. "
            f"Выполните: chmod 600 {path}"
        )
    return None


__all__ = [
    "APP_NAME",
    "Config",
    "ConfigError",
    "config_dir",
    "config_path",
    "config_permissions_warning",
    "data_dir",
    "load_config",
    "save_config",
]
