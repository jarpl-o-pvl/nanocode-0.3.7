"""GitHub client tests against a local fake GitHub REST API."""

from __future__ import annotations

import base64
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from nanocode.files import Workspace
from nanocode.github import GitHubClient, GitHubError, collect_workspace_files


class _FakeGitHub:
    def __init__(self):
        self.owner, self.repo = "octo", "demo"
        self.repo_ref = "refs/heads/main"
        self.ref_sha = "parent111"
        self.branches = ["main"]
        self.files: dict[str, str] = {"README.md": "old readme\n"}
        self.commits: list[dict] = [
            {
                "sha": "parent111",
                "commit": {
                    "message": "Initial commit",
                    "author": {"name": "Octo", "date": "2026-12-20T10:00:00Z"},
                },
                "html_url": "https://github.com/octo/demo/commit/parent111",
            }
        ]
        self.requests: list[tuple[str, str, dict | None]] = []
        self.counter = 0

    def handle(self, method: str, path: str, payload):
        self.requests.append((method, path, payload))
        base = f"/repos/{self.owner}/{self.repo}"
        if method == "GET" and path == "/user":
            return 200, {"login": "octo", "name": "Octo Cat", "html_url": "https://github.com/octo", "public_repos": 3}
        if method == "GET" and path.startswith("/user/repos"):
            return 200, [
                {"full_name": "octo/demo", "private": False, "default_branch": "main", "description": "Demo repo", "html_url": "https://github.com/octo/demo", "updated_at": "2026-12-20"},
                {"full_name": "octo/secret", "private": True, "default_branch": "main", "description": "", "html_url": "https://github.com/octo/secret", "updated_at": "2026-12-19"},
            ]
        if method == "POST" and path == "/user/repos":
            name = payload["name"]
            return 201, {"full_name": f"octo/{name}", "private": bool(payload.get("private")), "default_branch": "main", "html_url": f"https://github.com/octo/{name}"}
        if method == "GET" and path == base:
            return 200, {"full_name": "octo/demo", "private": False, "default_branch": "main", "description": "Demo", "html_url": "https://github.com/octo/demo", "size": 10}
        if method == "GET" and path.startswith(base + "/branches"):
            return 200, [{"name": name} for name in self.branches]
        if method == "GET" and path.startswith(base + "/commits?"):
            return 200, self.commits
        if method == "GET" and path.startswith(base + "/contents/"):
            raw_path = path[len(base + "/contents/"):].split("?")[0]
            if raw_path not in self.files:
                return 404, {"message": "Not Found"}
            content = base64.b64encode(self.files[raw_path].encode()).decode()
            return 200, {"type": "file", "content": content, "sha": "sha-" + raw_path}
        if method == "PUT" and path.startswith(base + "/contents/"):
            raw_path = path[len(base + "/contents/"):]
            self.files[raw_path] = base64.b64decode(payload["content"]).decode()
            self.counter += 1
            sha = f"put{self.counter:04d}"
            self.commits.insert(0, {"sha": sha, "commit": {"message": payload["message"], "author": {"name": "Octo", "date": "2026-12-25T00:00:00Z"}}, "html_url": f"https://github.com/octo/demo/commit/{sha}"})
            return 200, {"content": {"sha": "sha-" + raw_path}, "commit": {"sha": sha, "html_url": f"https://github.com/octo/demo/commit/{sha}"}}
        if method == "GET" and path.startswith(base + "/git/ref/heads/"):
            branch = path.rsplit("/", 1)[1]
            if branch not in self.branches:
                return 404, {"message": "Not Found"}
            return 200, {"ref": f"refs/heads/{branch}", "object": {"sha": self.ref_sha}}
        if method == "GET" and path.startswith(base + "/git/commits/"):
            return 200, {"sha": self.ref_sha, "tree": {"sha": "tree111"}}
        if method == "POST" and path == base + "/git/blobs":
            self.counter += 1
            return 201, {"sha": f"blob{self.counter:04d}"}
        if method == "POST" and path == base + "/git/trees":
            return 201, {"sha": "tree222"}
        if method == "POST" and path == base + "/git/commits":
            self.counter += 1
            sha = f"commit{self.counter:04d}"
            self.ref_sha = sha
            self.commits.insert(0, {"sha": sha, "commit": {"message": payload["message"], "author": {"name": "NanoCode", "date": "2026-12-25T00:00:00Z"}}, "html_url": f"https://github.com/octo/demo/commit/{sha}"})
            return 201, {"sha": sha}
        if method == "PATCH" and path.startswith(base + "/git/refs/heads/"):
            return 200, {"ref": path.split("/git/refs", 1)[1], "object": {"sha": payload["sha"]}}
        if method == "POST" and path == base + "/git/refs":
            branch = payload["ref"].split("refs/heads/", 1)[1]
            self.branches.append(branch)
            return 201, {"ref": payload["ref"], "object": {"sha": payload["sha"]}}
        if method == "POST" and path == base + "/pulls":
            return 201, {"number": 7, "title": payload["title"], "html_url": "https://github.com/octo/demo/pull/7", "state": "open"}
        return 404, {"message": "Not Found"}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code: int, payload) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _dispatch(self, method: str) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        payload = json.loads(raw.decode("utf-8")) if raw else None
        if self.headers.get("Authorization") != "Bearer good-token":
            self._send(401, {"message": "Bad credentials"})
            return
        code, body = self.server.state.handle(method, self.path, payload)
        self._send(code, body)

    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_PATCH(self):
        self._dispatch("PATCH")


class GitHubClientTests(unittest.TestCase):
    def setUp(self):
        self.state = _FakeGitHub()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.state = self.state
        port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.client = GitHubClient("good-token", api=self.base, timeout=5)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_whoami_and_repos(self):
        user = self.client.whoami()
        self.assertEqual(user["login"], "octo")
        repos = self.client.list_repos()
        self.assertEqual([r["full_name"] for r in repos], ["octo/demo", "octo/secret"])
        self.assertTrue(repos[1]["private"])

    def test_get_file_commits_and_branches(self):
        self.assertEqual(self.client.get_file("octo/demo", "README.md"), "old readme\n")
        commits = self.client.list_commits("octo/demo", branch="main")
        self.assertEqual(commits[0]["sha"], "parent111")
        self.assertEqual(commits[0]["message"], "Initial commit")
        self.assertEqual(self.client.list_branches("octo/demo"), ["main"])

    def test_push_files_creates_single_commit(self):
        result = self.client.push_files(
            "octo/demo",
            {"app.py": "print('hi')\n", "src/util.py": "x = 1\n"},
            "Add app",
            branch="main",
        )
        self.assertEqual(result["branch"], "main")
        self.assertTrue(result["commit"].startswith("commit"))
        self.assertEqual(result["files"], ["app.py", "src/util.py"])
        self.assertFalse(result["fallback"])
        posts = [(path, payload) for method, path, payload in self.state.requests if method == "POST"]
        tree_call = [payload for path, payload in posts if path.endswith("/git/trees")]
        self.assertEqual(len(tree_call), 1)
        self.assertEqual(tree_call[0]["base_tree"], "tree111")
        self.assertEqual([item["path"] for item in tree_call[0]["tree"]], ["app.py", "src/util.py"])
        commit_call = [payload for path, payload in posts if path.endswith("/git/commits")]
        self.assertEqual(commit_call[0]["parents"], ["parent111"])
        patches = [path for method, path, _ in self.state.requests if method == "PATCH"]
        self.assertEqual(len(patches), 1)
        self.assertIn("/git/refs/heads/main", patches[0])

    def test_push_files_with_delete_entry(self):
        result = self.client.push_files(
            "octo/demo", {"new.txt": "hi\n"}, "Replace", delete=["old.txt"]
        )
        self.assertEqual(result["deleted"], ["old.txt"])
        tree_call = [
            payload
            for method, path, payload in self.state.requests
            if method == "POST" and path.endswith("/git/trees")
        ][0]
        self.assertEqual(tree_call["tree"][-1], {"path": "old.txt", "mode": "100644", "type": "blob", "sha": None})

    def test_put_file_updates_existing_file_with_sha(self):
        result = self.client.put_file("octo/demo", "README.md", "new readme\n", "Update readme", branch="main")
        self.assertTrue(result["commit"].startswith("put"))
        self.assertEqual(self.state.files["README.md"], "new readme\n")
        put = [payload for method, _path, payload in self.state.requests if method == "PUT"][0]
        self.assertEqual(put["sha"], "sha-README.md")
        self.assertEqual(put["branch"], "main")

    def test_branch_pull_request_and_create_repo(self):
        branch = self.client.create_branch("octo/demo", "feature/x")
        self.assertEqual(branch["branch"], "feature/x")
        self.assertIn("feature/x", self.state.branches)
        pr = self.client.create_pr("octo/demo", "Feature", "feature/x")
        self.assertEqual(pr["number"], 7)
        self.assertEqual(pr["url"], "https://github.com/octo/demo/pull/7")
        created = self.client.create_repo("new-project", private=True)
        self.assertEqual(created["full_name"], "octo/new-project")
        self.assertTrue(created["private"])

    def test_bad_token_and_bad_repo_name(self):
        bad = GitHubClient("wrong-token", api=self.base, timeout=5)
        with self.assertRaises(GitHubError) as ctx:
            bad.whoami()
        self.assertEqual(ctx.exception.status, 401)
        self.assertIn("токен не принят", str(ctx.exception))
        with self.assertRaises(GitHubError):
            self.client.get_repo("not a repo")
        with self.assertRaises(GitHubError) as ctx:
            GitHubClient(None, api=self.base).whoami()
        self.assertIn("Токен GitHub не задан", str(ctx.exception))

    def test_collect_workspace_files_skips_binary_and_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(tmp)
            ws.write_text("a.txt", "text\n")
            ws.write_text("src/b.py", "print(1)\n")
            ws.write_text(".git/config", "x")
            (Path(tmp) / "bin.dat").write_bytes(b"\xff\xfe\x00binary")
            files = collect_workspace_files(ws)
            self.assertEqual(sorted(files), ["a.txt", "src/b.py"])


if __name__ == "__main__":
    unittest.main()
