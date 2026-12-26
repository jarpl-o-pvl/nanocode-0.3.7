"""Hooks: run shell commands on NanoCode events.

Configuration is stored in ~/.config/nanocode/hooks.json as:
{
  "PostToolUse": [{"command": "ruff format {file}"}],
  "SessionStart": [{"command": "echo started"}]
}
Commands run with the workspace as cwd. Failures are reported, not fatal.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .config import config_dir


HOOKS_PATH = config_dir() / "hooks.json"
EVENTS = ("SessionStart", "SessionEnd", "PostToolUse", "PreToolUse", "Stop")


def load_hooks() -> dict:
    try:
        data = json.loads(HOOKS_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def save_hooks(data: dict) -> None:
    HOOKS_PATH.parent.mkdir(parents=True, exist_ok=True)
    HOOKS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def run_hooks(event: str, *, cwd=None, env=None, timeout: int = 30) -> list[dict]:
    """Run all hooks for an event. Return list of {command, ok, output}."""
    hooks = load_hooks()
    entries = hooks.get(event) or []
    results: list[dict] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        cmd = entry.get("command")
        if not cmd:
            continue
        try:
            proc = subprocess.run(
                cmd, shell=True, cwd=cwd, env=env, capture_output=True, text=True,
                timeout=timeout,
            )
            ok = proc.returncode == 0
            output = (proc.stdout or "") + (proc.stderr or "")
        except Exception as exc:  # noqa: BLE001
            ok = False
            output = str(exc)
        results.append({"command": cmd, "ok": ok, "output": output.strip()})
    return results
