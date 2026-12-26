"""GitHub client (REST API v3, standard library only).

Lets NanoCode connect with a personal token and read repositories, branches
and commits, create repositories and branches, read/write files and send a
folder of files as one commit.
"""

from __future__ import annotations

import base64
import json
import os
import re
import socket
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from . import APP_NAME, __version__
from .files import Workspace

DEFAULT_GITHUB_API = "https://api.github.com"
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_REPO_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_SKIP_PARTS = {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache"}


class GitHubError(Exception):
    """GitHub API call failed or returned unusable data."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class GitHubClient:
    def __init__(
        self,
        token: str | None,
        *,
        api: str | None = None,
        timeout: float = 20.0,
        request=None,
    ) -> None:
        self.token = (token or "").strip()
        self.api = (
            api or os.environ.get("NANOCODE_GITHUB_API") or DEFAULT_GITHUB_API
        ).rstrip("/")
        self.timeout = timeout
        self._request_custom = request

    # ----------------------------------------------------------- transport
    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        ok_404: bool = False,
    ) -> Any:
        if self._request_custom is not None:
            return self._request_custom(method, path, payload)
        if not self.token:
            raise GitHubError("Токен GitHub не задан. Выполните: nanocode key github")
        url = path if path.startswith(("http://", "https://")) else f"{self.api}{path}"
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": f"{APP_NAME}/{__version__}",
        }
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read(6_000_000 + 1)
        except HTTPError as exc:
            status = exc.code
            detail = ""
            try:
                body = exc.read(8000)
                try:
                    parsed = json.loads(body.decode("utf-8", "replace"))
                    if isinstance(parsed, dict):
                        detail = str(parsed.get("message") or "")
                        errors = parsed.get("errors")
                        if isinstance(errors, list) and errors:
                            parts = []
                            for item in errors[:3]:
                                if isinstance(item, dict):
                                    parts.append(str(item.get("message") or item.get("field") or item))
                                else:
                                    parts.append(str(item))
                            detail += ": " + "; ".join(parts)
                except ValueError:
                    detail = body.decode("utf-8", "replace")[:200]
            except Exception:
                detail = ""
            if status == 401:
                message = "GitHub: токен не принят (HTTP 401). Проверьте токен и срок действия."
            elif status == 403:
                message = "GitHub: доступ запрещён (HTTP 403)."
                if detail:
                    message += f" {detail[:200]}"
            elif status == 404:
                if ok_404:
                    return None
                message = "GitHub: не найдено (HTTP 404). Проверьте репозиторий, ветку или файл."
            elif status == 422:
                message = "GitHub: неверные данные (HTTP 422)."
                if detail:
                    message += f" {detail[:240]}"
            else:
                message = f"GitHub: HTTP {status}"
                if detail:
                    message += f" — {detail[:240]}"
            raise GitHubError(message, status=status) from None
        except (URLError, TimeoutError, socket.timeout, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise GitHubError(f"GitHub: нет связи ({str(reason)[:100]})") from None
        if len(raw) > 6_000_000:
            raise GitHubError("GitHub: слишком большой ответ")
        if not raw.strip():
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise GitHubError("GitHub не вернул JSON") from None

    # -------------------------------------------------------------- account
    def whoami(self) -> dict[str, Any]:
        data = self._request("GET", "/user")
        if not isinstance(data, dict) or not data.get("login"):
            raise GitHubError("GitHub не вернул данные аккаунта")
        return {
            "login": data.get("login"),
            "name": data.get("name") or "",
            "html_url": data.get("html_url") or "",
            "public_repos": data.get("public_repos", 0),
        }

    def list_repos(self, limit: int = 30) -> list[dict[str, Any]]:
        query = urlencode({"per_page": max(1, min(limit, 100)), "sort": "updated"})
        data = self._request("GET", f"/user/repos?{query}")
        if not isinstance(data, list):
            raise GitHubError("GitHub вернул неожиданный список репозиториев")
        repos: list[dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict) or not item.get("full_name"):
                continue
            repos.append(
                {
                    "full_name": item["full_name"],
                    "private": bool(item.get("private")),
                    "default_branch": item.get("default_branch") or "main",
                    "description": item.get("description") or "",
                    "html_url": item.get("html_url") or "",
                    "updated_at": item.get("updated_at") or "",
                }
            )
        return repos

    def get_repo(self, repo: str) -> dict[str, Any]:
        _check_repo(repo)
        data = self._request("GET", f"/repos/{repo}")
        if not isinstance(data, dict):
            raise GitHubError("GitHub не вернул данные репозитория")
        return {
            "full_name": data.get("full_name") or repo,
            "private": bool(data.get("private")),
            "default_branch": data.get("default_branch") or "main",
            "description": data.get("description") or "",
            "html_url": data.get("html_url") or "",
            "empty": bool(data.get("size", 0) == 0),
        }

    def create_repo(self, name: str, *, private: bool = False, description: str = "") -> dict[str, Any]:
        name = (name or "").strip()
        if not _REPO_NAME_RE.fullmatch(name):
            raise GitHubError("Недопустимое имя репозитория. Можно буквы, цифры, точку, дефис и подчёркивание.")
        data = self._request(
            "POST",
            "/user/repos",
            {"name": name, "private": bool(private), "description": description, "auto_init": True},
        )
        if not isinstance(data, dict) or not data.get("full_name"):
            raise GitHubError("GitHub не вернул данные нового репозитория")
        return {
            "full_name": data["full_name"],
            "private": bool(data.get("private")),
            "default_branch": data.get("default_branch") or "main",
            "html_url": data.get("html_url") or "",
        }

    # -------------------------------------------------------------- branches
    def list_branches(self, repo: str) -> list[str]:
        _check_repo(repo)
        data = self._request("GET", f"/repos/{repo}/branches?per_page=100")
        if not isinstance(data, list):
            raise GitHubError("GitHub вернул неожиданный список веток")
        return [str(item.get("name")) for item in data if isinstance(item, dict) and item.get("name")]

    def create_branch(self, repo: str, branch: str, from_branch: str | None = None) -> dict[str, Any]:
        _check_repo(repo)
        branch = (branch or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*", branch):
            raise GitHubError("Недопустимое имя ветки.")
        source = (from_branch or "").strip() or self.get_repo(repo)["default_branch"]
        ref = self._request("GET", f"/repos/{repo}/git/ref/heads/{quote(source, safe='/')}")
        sha = _ref_sha(ref)
        if not sha:
            raise GitHubError(f"Ветка не найдена: {source}")
        self._request(
            "POST",
            f"/repos/{repo}/git/refs",
            {"ref": f"refs/heads/{branch}", "sha": sha},
        )
        return {"repo": repo, "branch": branch, "from": source, "sha": sha}

    # --------------------------------------------------------------- commits
    def list_commits(
        self,
        repo: str,
        *,
        branch: str | None = None,
        per_page: int = 10,
        path: str | None = None,
    ) -> list[dict[str, Any]]:
        _check_repo(repo)
        params: dict[str, Any] = {"per_page": max(1, min(per_page, 100))}
        if branch:
            params["sha"] = branch
        if path:
            params["path"] = path
        data = self._request("GET", f"/repos/{repo}/commits?{urlencode(params)}")
        if isinstance(data, dict) and data.get("message"):
            # Empty repository: GitHub answers 409 with a JSON message.
            return []
        if not isinstance(data, list):
            raise GitHubError("GitHub вернул неожиданный список коммитов")
        commits: list[dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            commit = item.get("commit") if isinstance(item.get("commit"), dict) else {}
            author = commit.get("author") if isinstance(commit.get("author"), dict) else {}
            commits.append(
                {
                    "sha": str(item.get("sha") or ""),
                    "message": str(commit.get("message") or "").splitlines()[0][:160],
                    "author": str(author.get("name") or ""),
                    "date": str(author.get("date") or ""),
                    "url": str(item.get("html_url") or ""),
                }
            )
        return commits

    # ----------------------------------------------------------------- files
    def get_file(self, repo: str, path: str, ref: str | None = None) -> str:
        _check_repo(repo)
        endpoint = f"/repos/{repo}/contents/{quote(path.strip('/'), safe='/')}"
        if ref:
            endpoint += "?" + urlencode({"ref": ref})
        data = self._request("GET", endpoint)
        if isinstance(data, list):
            raise GitHubError(f"Это папка, а не файл: {path}")
        if not isinstance(data, dict) or data.get("type") != "file":
            raise GitHubError(f"Файл не найден: {path}")
        content = data.get("content")
        if content is None:
            raise GitHubError(f"GitHub не вернул содержимое файла: {path}")
        try:
            return base64.b64decode(content).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            raise GitHubError(f"Файл двоичный или повреждён: {path}") from None

    def put_file(
        self,
        repo: str,
        path: str,
        content: str,
        message: str,
        *,
        branch: str | None = None,
    ) -> dict[str, Any]:
        """Create or update one file with one commit."""
        _check_repo(repo)
        path = path.strip().lstrip("/")
        if not path:
            raise GitHubError("Пустой путь файла.")
        payload: dict[str, Any] = {
            "message": message or f"Update {path}",
            "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        }
        if branch:
            payload["branch"] = branch
        existing = self._request(
            "GET",
            f"/repos/{repo}/contents/{quote(path, safe='/')}"
            + (f"?{urlencode({'ref': branch})}" if branch else ""),
            ok_404=True,
        )
        if isinstance(existing, dict) and existing.get("sha"):
            payload["sha"] = existing["sha"]
        data = self._request("PUT", f"/repos/{repo}/contents/{quote(path, safe='/')}", payload)
        commit = data.get("commit") if isinstance(data, dict) else None
        commit_sha = (commit or {}).get("sha", "") if isinstance(commit, dict) else ""
        return {
            "repo": repo,
            "path": path,
            "branch": branch,
            "commit": commit_sha,
            "sha": commit_sha,
            "url": (commit or {}).get("html_url", "") if isinstance(commit, dict) else "",
        }

    def push_files(
        self,
        repo: str,
        files: dict[str, str],
        message: str,
        *,
        branch: str | None = None,
        delete: list[str] | None = None,
    ) -> dict[str, Any]:
        """Send many files as ONE commit (Git Data API) and return the commit."""
        _check_repo(repo)
        files = {str(k).strip().lstrip("/"): str(v) for k, v in (files or {}).items() if str(k).strip()}
        delete = [str(k).strip().lstrip("/") for k in (delete or []) if str(k).strip()]
        if not files and not delete:
            raise GitHubError("Нет файлов для коммита.")
        info = self.get_repo(repo)
        target_branch = (branch or "").strip() or info["default_branch"]
        ref = self._request(
            "GET",
            f"/repos/{repo}/git/ref/heads/{quote(target_branch, safe='/')}",
            ok_404=True,
        )
        sha = _ref_sha(ref)
        if not sha:
            # Empty repository or missing branch: fall back to contents API.
            if not files:
                raise GitHubError(f"Ветка не найдена: {target_branch}")
            last: dict[str, Any] = {}
            for path, content in files.items():
                last = self.put_file(repo, path, content, message, branch=target_branch)
            return {
                "repo": repo,
                "branch": target_branch,
                "commit": last.get("sha", ""),
                "url": last.get("url", ""),
                "files": list(files),
                "deleted": [],
                "fallback": True,
            }
        parent_commit = self._request("GET", f"/repos/{repo}/git/commits/{sha}")
        base_tree = ""
        if isinstance(parent_commit, dict) and isinstance(parent_commit.get("tree"), dict):
            base_tree = str(parent_commit["tree"].get("sha") or "")
        tree_items: list[dict[str, Any]] = []
        for path, content in files.items():
            blob = self._request(
                "POST",
                f"/repos/{repo}/git/blobs",
                {"content": content, "encoding": "utf-8"},
            )
            blob_sha = blob.get("sha") if isinstance(blob, dict) else None
            if not blob_sha:
                raise GitHubError(f"GitHub не вернул sha для файла {path}")
            tree_items.append({"path": path, "mode": "100644", "type": "blob", "sha": blob_sha})
        for path in delete:
            tree_items.append({"path": path, "mode": "100644", "type": "blob", "sha": None})
        tree_payload: dict[str, Any] = {"tree": tree_items}
        if base_tree:
            tree_payload["base_tree"] = base_tree
        new_tree = self._request("POST", f"/repos/{repo}/git/trees", tree_payload)
        tree_sha = new_tree.get("sha") if isinstance(new_tree, dict) else None
        if not tree_sha:
            raise GitHubError("GitHub не вернул sha нового дерева")
        new_commit = self._request(
            "POST",
            f"/repos/{repo}/git/commits",
            {"message": message or "Update files", "tree": tree_sha, "parents": [sha]},
        )
        commit_sha = new_commit.get("sha") if isinstance(new_commit, dict) else None
        if not commit_sha:
            raise GitHubError("GitHub не вернул sha нового коммита")
        self._request(
            "PATCH",
            f"/repos/{repo}/git/refs/heads/{quote(target_branch, safe='/')}",
            {"sha": commit_sha, "force": False},
        )
        return {
            "repo": repo,
            "branch": target_branch,
            "commit": commit_sha,
            "url": f"https://github.com/{repo}/commit/{commit_sha}",
            "files": list(files),
            "deleted": delete,
            "fallback": False,
        }

    def delete_file(self, repo: str, path: str, message: str, *, branch: str | None = None) -> dict[str, Any]:
        return self.push_files(repo, {}, message or f"Delete {path}", branch=branch, delete=[path])

    # ------------------------------------------------------------ pull requests
    def create_pr(
        self,
        repo: str,
        title: str,
        head: str,
        *,
        base: str | None = None,
        body: str = "",
    ) -> dict[str, Any]:
        _check_repo(repo)
        if not (head or "").strip():
            raise GitHubError("Укажите ветку с изменениями.")
        base_branch = (base or "").strip() or self.get_repo(repo)["default_branch"]
        data = self._request(
            "POST",
            f"/repos/{repo}/pulls",
            {"title": title or head, "head": head.strip(), "base": base_branch, "body": body},
        )
        if not isinstance(data, dict):
            raise GitHubError("GitHub не вернул данные pull request")
        return {
            "number": data.get("number"),
            "title": data.get("title") or title,
            "url": data.get("html_url") or "",
            "state": data.get("state") or "open",
        }


    def list_workflows(self, repo: str) -> list[dict[str, Any]]:
        _check_repo(repo)
        data = self._request("GET", f"/repos/{repo}/actions/workflows")
        if not isinstance(data, dict):
            return []
        out = []
        for w in data.get("workflows") or []:
            if isinstance(w, dict):
                out.append({
                    "id": w.get("id"),
                    "name": w.get("name") or "",
                    "path": w.get("path") or "",
                    "state": w.get("state") or "",
                })
        return out

    def list_workflow_runs(self, repo: str, *, per_page: int = 10) -> list[dict[str, Any]]:
        _check_repo(repo)
        data = self._request("GET", f"/repos/{repo}/actions/runs?per_page={per_page}")
        if not isinstance(data, dict):
            return []
        out = []
        for r in data.get("workflow_runs") or []:
            if isinstance(r, dict):
                out.append({
                    "id": r.get("id"),
                    "name": r.get("name") or "",
                    "status": r.get("status") or "",
                    "conclusion": r.get("conclusion") or "",
                    "branch": r.get("head_branch") or "",
                    "url": r.get("html_url") or "",
                })
        return out

    def trigger_workflow(self, repo: str, workflow: str, ref: str = "main", inputs: dict | None = None) -> bool:
        _check_repo(repo)
        try:
            self._request("POST", f"/repos/{repo}/actions/workflows/{workflow}/dispatches",
                          {"ref": ref, "inputs": inputs or {}})
            return True
        except GitHubError:
            return False


def _check_repo(repo: str) -> None:
    if not _REPO_RE.fullmatch((repo or "").strip()):
        raise GitHubError("Укажите репозиторий в виде владелец/имя, например jarpl-o-pvl/nanocode-0.3.7.")


def _ref_sha(ref: Any) -> str:
    if not isinstance(ref, dict):
        return ""
    obj = ref.get("object")
    if isinstance(obj, dict) and obj.get("sha"):
        return str(obj["sha"])
    return ""


def collect_workspace_files(
    workspace: Workspace,
    *,
    max_files: int = 200,
    max_file_bytes: int = 500_000,
    max_total_bytes: int = 4_000_000,
) -> dict[str, str]:
    """Read text files from the workspace for a GitHub commit."""
    result: dict[str, str] = {}
    total = 0
    for path in sorted(workspace.root.rglob("*")):
        if not path.is_file():
            continue
        try:
            rel = path.relative_to(workspace.root)
        except ValueError:
            continue
        if any(part in _SKIP_PARTS for part in rel.parts):
            continue
        try:
            size = path.stat().st_size
            if size > max_file_bytes:
                continue
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        total += len(text.encode("utf-8"))
        if total > max_total_bytes or len(result) >= max_files:
            break
        result[str(rel)] = text
    return result


__all__ = [
    "DEFAULT_GITHUB_API",
    "GitHubClient",
    "GitHubError",
    "collect_workspace_files",
]
