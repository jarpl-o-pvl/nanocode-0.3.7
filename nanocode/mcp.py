"""MCP (Model Context Protocol) client for NanoCode.

Supports stdio-based MCP servers configured in ~/.config/nanocode/mcp.json:
{
  "servers": [
    {"name": "github", "command": "npx", "args": ["-y", "@modelcontextprotocol/server-github"], "env": {"GITHUB_TOKEN": "..."}}
  ]
}
Provides list_tools and call_tool via JSON-RPC 2.0 over stdin/stdout.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from pathlib import Path

from .config import config_dir


MCP_PATH = config_dir() / "mcp.json"


def load_config() -> dict:
    try:
        data = json.loads(MCP_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def save_config(data: dict) -> None:
    MCP_PATH.parent.mkdir(parents=True, exist_ok=True)
    MCP_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


class McpServer:
    def __init__(self, spec: dict):
        self.name = spec.get("name") or spec.get("command")
        self.spec = spec
        self.proc: subprocess.Popen | None = None
        self._id = 0
        self._lock = threading.Lock()
        self.tools: list[dict] = []

    def start(self) -> None:
        cmd = [self.spec["command"]] + list(self.spec.get("args") or [])
        env = dict(os.environ)
        env.update(self.spec.get("env") or {})
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, env=env, bufsize=1,
        )
        self._request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "nanocode", "version": "1.0.1 Beta"},
        })
        self._notify("notifications/initialized", {})
        tools = self._request("tools/list", {})
        self.tools = (tools or {}).get("tools", []) if isinstance(tools, dict) else []

    def _next_id(self) -> int:
        with self._lock:
            self._id += 1
            return self._id

    def _request(self, method: str, params: dict):
        if self.proc is None or self.proc.stdin is None or self.proc.stdout is None:
            return None
        rid = self._next_id()
        msg = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
        try:
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            return None
        while True:
            try:
                line = self.proc.stdout.readline()
            except (OSError, ValueError):
                return None
            if not line:
                return None
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if obj.get("id") == rid:
                if "error" in obj:
                    return {"error": obj["error"]}
                return obj.get("result")

    def _notify(self, method: str, params: dict) -> None:
        if self.proc is None or self.proc.stdin is None:
            return
        msg = {"jsonrpc": "2.0", "method": method, "params": params}
        try:
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass

    def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        return self._request("tools/call", {"name": name, "arguments": arguments or {}}) or {}

    def stop(self) -> None:
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None


def list_servers() -> list[dict]:
    return load_config().get("servers", []) or []


def connect_all() -> list[McpServer]:
    servers = []
    for spec in list_servers():
        s = McpServer(spec)
        try:
            s.start()
            servers.append(s)
        except Exception:  # noqa: BLE001
            s.stop()
    return servers
