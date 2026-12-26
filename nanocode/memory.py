"""Project and user memory for NanoCode (NANOCODE.md / CLAUDE.md).

NanoCode reads instruction files the way Claude Code reads CLAUDE.md: a
global file in the config directory and project files in the workspace root.
The combined text is injected into the system prompt of every answer.
"""

from __future__ import annotations

import os
from pathlib import Path

from .config import config_dir


MEMORY_NAMES = ("NANOCODE.md", "CLAUDE.md", ".nanocode/instructions.md")
GLOBAL_MEMORY = config_dir() / "NANOCODE.md"


def _read_text(path: Path) -> str:
    try:
        if path.is_file():
            return path.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def load_memory(workspace_root) -> str:
    """Return combined memory text for a workspace (may be empty)."""
    parts: list[str] = []
    # Global memory first.
    g = _read_text(GLOBAL_MEMORY)
    if g:
        parts.append(f"# Глобальная память ({GLOBAL_MEMORY})\n{g}")
    root = Path(workspace_root)
    for name in MEMORY_NAMES:
        p = root / name
        text = _read_text(p)
        if text:
            parts.append(f"# Память проекта ({p})\n{text}")
    # Also any markdown in .nanocode/memory/
    mem_dir = root / ".nanocode" / "memory"
    if mem_dir.is_dir():
        for p in sorted(mem_dir.glob("*.md")):
            text = _read_text(p)
            if text:
                parts.append(f"# {p.name}\n{text}")
    return "\n\n".join(parts)


def memory_paths(workspace_root) -> list[Path]:
    root = Path(workspace_root)
    out = [GLOBAL_MEMORY]
    for name in MEMORY_NAMES:
        out.append(root / name)
    return out


def save_project_memory(workspace_root, text: str) -> Path:
    root = Path(workspace_root)
    target = root / "NANOCODE.md"
    target.write_text(text.strip() + "\n", encoding="utf-8")
    return target
