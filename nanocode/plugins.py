"""Plugins for NanoCode: loadable Python modules from a plugins directory.

A plugin is a .py file in ~/.config/nanocode/plugins/ or <workspace>/.nanocode/plugins/.
It may define register(nanocode) to hook into the app; otherwise it is just imported.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from .config import config_dir


def plugin_dirs(workspace_root=None):
    dirs = [config_dir() / "plugins"]
    if workspace_root is not None:
        dirs.append(Path(workspace_root) / ".nanocode" / "plugins")
    return dirs


def list_plugins(workspace_root=None) -> list[dict]:
    out = []
    seen = set()
    for d in plugin_dirs(workspace_root):
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.py")):
            if p.name in seen:
                continue
            seen.add(p.name)
            out.append({"name": p.stem, "path": str(p)})
    return out


def load_plugins(workspace_root=None) -> list[str]:
    loaded = []
    for d in plugin_dirs(workspace_root):
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.py")):
            try:
                spec = importlib.util.spec_from_file_location(f"nanocode_plugin_{p.stem}", p)
                if spec and spec.loader:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    if hasattr(mod, "register"):
                        try:
                            mod.register(None)
                        except Exception:
                            pass
                    loaded.append(p.stem)
            except Exception:
                continue
    return loaded
