"""File operations for a chosen workspace folder (standard library only)."""

from __future__ import annotations

import json
from pathlib import Path

DEFAULT_PRESENTATION_NAME = "presentation.html"


class WorkspaceError(Exception):
    pass


class Workspace:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def resolve(self, relative: str) -> Path:
        if not relative or not relative.strip():
            raise WorkspaceError("Пустой путь к файлу.")
        candidate = (self.root / relative).resolve()
        if candidate != self.root and self.root not in candidate.parents:
            raise WorkspaceError("Путь вне рабочей папки.")
        return candidate

    def list_files(self, max_depth: int = 3) -> list[str]:
        result: list[str] = []
        for path in self.root.rglob("*"):
            try:
                rel = path.relative_to(self.root)
            except ValueError:
                continue
            if len(rel.parts) > max_depth:
                continue
            if path.is_file():
                result.append(str(rel))
        result.sort()
        return result

    def read_text(self, relative: str) -> str:
        path = self.resolve(relative)
        if not path.is_file():
            raise WorkspaceError(f"Файл не найден: {relative}")
        try:
            if path.stat().st_size > 2_000_000:
                raise WorkspaceError(f"Файл слишком большой (больше 2 МБ): {relative}")
            return path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            raise WorkspaceError(f"Файл двоичный, его нельзя прочитать как текст: {relative}") from None
        except OSError as exc:
            raise WorkspaceError(f"Не удалось прочитать {relative}: {exc}") from None

    def write_text(self, relative: str, content: str) -> Path:
        path = self.resolve(relative)
        if path.is_dir():
            raise WorkspaceError(f"Это папка, а не файл: {relative}")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        except OSError as exc:
            raise WorkspaceError(f"Не удалось записать {relative}: {exc}") from None
        return path

    def mkdir(self, relative: str) -> Path:
        path = self.resolve(relative)
        if path.is_file():
            raise WorkspaceError(f"Файл уже существует: {relative}")
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise WorkspaceError(f"Не удалось создать папку {relative}: {exc}") from None
        return path

    def list_tree(self, max_depth: int = 4, max_entries: int = 300) -> list[str]:
        """Return all workspace files relative to the root, sorted."""
        skip = {".git", "__pycache__", "node_modules", ".venv", "venv"}
        result: list[str] = []
        for path in sorted(self.root.rglob("*")):
            try:
                rel = path.relative_to(self.root)
            except ValueError:
                continue
            if any(part in skip for part in rel.parts):
                continue
            if len(rel.parts) > max_depth or path.is_dir():
                continue
            result.append(str(rel))
            if len(result) >= max_entries:
                break
        return result

    def create_presentation(self, relative: str, title: str, slides: list[dict]) -> Path:
        content = build_presentation_html(title, slides)
        return self.write_text(relative, content)

    def list_dir(self, relative: str = ".") -> tuple[list[str], list[str]]:
        """Return (folders, files) inside the workspace directory."""
        path = self.resolve(relative) if relative not in ("", ".") else self.root
        if not path.is_dir():
            raise WorkspaceError(f"Папка не найдена: {relative}")
        dirs: list[str] = []
        files: list[str] = []
        try:
            for item in sorted(path.iterdir(), key=lambda p: p.name.lower()):
                if item.is_dir():
                    dirs.append(item.name)
                else:
                    files.append(item.name)
        except OSError as exc:
            raise WorkspaceError(str(exc)) from exc
        return dirs, files

    def delete(self, relative: str) -> Path:
        path = self.resolve(relative)
        if not path.exists():
            raise WorkspaceError(f"Файл не найден: {relative}")
        if path.is_dir():
            raise WorkspaceError("Удалять папки нельзя, только файлы.")
        path.unlink()
        return path

    def rename(self, relative: str, new_relative: str) -> Path:
        src = self.resolve(relative)
        dst = self.resolve(new_relative)
        if not src.exists():
            raise WorkspaceError(f"Файл не найден: {relative}")
        if dst.exists():
            raise WorkspaceError(f"Файл уже существует: {new_relative}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dst)
        return dst

    def find_text(self, needle: str, max_results: int = 50) -> list[str]:
        """Search file contents in the workspace. Returns 'path:line: text'."""
        if not needle:
            return []
        hits: list[str] = []
        for path in self.root.rglob("*"):
            if not path.is_file():
                continue
            try:
                if path.stat().st_size > 2_000_000:
                    continue
                rel = path.relative_to(self.root)
                if any(part in (".git", "__pycache__", "node_modules", ".venv") for part in rel.parts):
                    continue
                for lineno, line in enumerate(path.read_text(encoding="utf-8-sig", errors="replace").splitlines(), 1):
                    if needle.lower() in line.lower():
                        hits.append(f"{rel}:{lineno}: {line.strip()[:160]}")
                        if len(hits) >= max_results:
                            return hits
            except OSError:
                continue
        return hits


def build_presentation_html(title: str, slides: list[dict]) -> str:
    safe_title = _escape(title or "Презентация")
    sections: list[str] = []
    for slide in slides or []:
        slide_title = _escape(str(slide.get("title", "")))
        bullets = slide.get("bullets") or []
        items = "".join(f"<li>{_escape(str(b))}</li>" for b in bullets)
        sections.append(
            "<section>\n"
            f"  <h2>{slide_title}</h2>\n"
            f"  <ul>{items}</ul>\n"
            "</section>"
        )
    body = "\n".join(sections) if sections else "<section><h2>Слайд 1</h2></section>"
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{safe_title}</title>
<style>
  body {{ margin: 0; font-family: system-ui, -apple-system, sans-serif; background: #0f172a; color: #e2e8f0; }}
  .deck {{ max-width: 960px; margin: 0 auto; padding: 32px 24px; }}
  section {{ display: none; min-height: 70vh; padding: 48px 32px; border-radius: 16px; background: #1e293b; box-shadow: 0 10px 30px rgba(0,0,0,.35); }}
  section.active {{ display: block; }}
  h1 {{ font-size: 2.2rem; margin: 0 0 12px; }}
  h2 {{ font-size: 1.8rem; margin: 0 0 16px; color: #38bdf8; }}
  ul {{ font-size: 1.2rem; line-height: 1.6; }}
  .nav {{ display: flex; justify-content: space-between; align-items: center; margin-top: 24px; gap: 12px; }}
  button {{ background: #38bdf8; color: #0f172a; border: none; border-radius: 8px; padding: 10px 18px; font-size: 1rem; cursor: pointer; }}
  button:disabled {{ opacity: .4; cursor: default; }}
  .counter {{ color: #94a3b8; }}
</style>
</head>
<body>
<div class="deck">
  <h1>{safe_title}</h1>
  {body}
  <div class="nav">
    <button id="prev">Назад</button>
    <span class="counter" id="counter"></span>
    <button id="next">Вперёд</button>
  </div>
</div>
<script>
  const slides = Array.from(document.querySelectorAll('section'));
  let index = 0;
  function show(i) {{
    index = Math.max(0, Math.min(slides.length - 1, i));
    slides.forEach((s, n) => s.classList.toggle('active', n === index));
    document.getElementById('counter').textContent = (index + 1) + ' / ' + slides.length;
    document.getElementById('prev').disabled = index === 0;
    document.getElementById('next').disabled = index === slides.length - 1;
  }}
  document.getElementById('prev').addEventListener('click', () => show(index - 1));
  document.getElementById('next').addEventListener('click', () => show(index + 1));
  document.addEventListener('keydown', (e) => {{
    if (e.key === 'ArrowRight' || e.key === ' ') show(index + 1);
    if (e.key === 'ArrowLeft') show(index - 1);
  }});
  show(0);
</script>
</body>
</html>
"""


def _escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )