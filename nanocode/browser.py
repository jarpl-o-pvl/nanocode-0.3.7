"""Browser helpers for NanoCode: fetch and extract text from web pages.

Uses stdlib urllib; if playwright is installed, can render JS pages.
"""

from __future__ import annotations

import html
import re
import urllib.request
from html.parser import HTMLParser


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self._skip > 0:
            self._skip -= 1

    def handle_data(self, data):
        if self._skip == 0:
            self.parts.append(data)

    def text(self) -> str:
        raw = " ".join(self.parts)
        raw = re.sub(r"\s+", " ", raw).strip()
        return html.unescape(raw)


def fetch(url: str, timeout: int = 20, max_chars: int = 20000) -> dict:
    """Fetch a URL and return {url, status, title, text, error}."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "NanoCode/1.0.1 Beta"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            status = resp.status
        if "text/html" in ctype or url.endswith(".html"):
            text = data.decode("utf-8", errors="replace")
            ex = _TextExtractor()
            ex.feed(text)
            body = ex.text()
            m = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
            title = html.unescape(m.group(1).strip()) if m else ""
        else:
            body = data.decode("utf-8", errors="replace")
            title = ""
        if len(body) > max_chars:
            body = body[:max_chars] + "\n… (обрезано)"
        return {"url": url, "status": status, "title": title, "text": body, "error": None}
    except Exception as exc:  # noqa: BLE001
        return {"url": url, "status": None, "title": "", "text": "", "error": str(exc)}


def render_js(url: str, timeout: int = 30) -> dict:
    """Render a JS page with playwright if available."""
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except Exception:
        return fetch(url, timeout=timeout)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(url, timeout=timeout * 1000)
            html_text = page.content()
            title = page.title()
            browser.close()
        ex = _TextExtractor()
        ex.feed(html_text)
        body = ex.text()
        return {"url": url, "status": 200, "title": title, "text": body[:20000], "error": None}
    except Exception as exc:  # noqa: BLE001
        return fetch(url, timeout=timeout)
