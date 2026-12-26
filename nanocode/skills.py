"""Skills for NanoCode: reusable instruction packs loaded from disk.

A skill is a Markdown file with a short description in its first line (or
YAML front matter). Skills are stored in:
  - ~/.config/nanocode/skills/*.md   (global)
  - <workspace>/.nanocode/skills/*.md (project)
NanoCode lists them via /skills and injects the ones the user names.
"""

from __future__ import annotations

from pathlib import Path

from .config import config_dir


def _skill_dirs(workspace_root=None):
    dirs = [config_dir() / "skills"]
    if workspace_root is not None:
        dirs.append(Path(workspace_root) / ".nanocode" / "skills")
    return dirs


def list_skills(workspace_root=None) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for d in _skill_dirs(workspace_root):
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.md")):
            name = p.stem
            if name in seen:
                continue
            seen.add(name)
            try:
                text = p.read_text(encoding="utf-8")
            except OSError:
                continue
            desc = ""
            for line in text.splitlines():
                s = line.strip()
                if s and not s.startswith("#"):
                    desc = s[:120]
                    break
            out.append({"name": name, "path": str(p), "description": desc, "content": text})
    return out


def get_skill(name: str, workspace_root=None) -> str | None:
    for s in list_skills(workspace_root):
        if s["name"] == name:
            return s["content"]
    return None


def skills_text(workspace_root=None) -> str:
    skills = list_skills(workspace_root)
    if not skills:
        return ""
    lines = ["# Доступные навыки (Skills)"]
    for s in skills:
        lines.append(f"- {s['name']}: {s['description']}")
    return "\n".join(lines)
