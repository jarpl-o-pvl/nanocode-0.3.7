"""Web search helpers (stdlib only)."""

from __future__ import annotations

import html
import re
import urllib.parse
import urllib.request
from html.parser import HTMLParser

USER_AGENT = "NanoCode/0.2 (+https://github.com/jarpl-o-pvl/nanocode)"


class _ResultParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._in_result = False
        self._current: dict[str, str] = {}
        self._field: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        if tag == "a" and attr.get("class") and "result__a" in (attr.get("class") or ""):
            self._in_result = True
            self._current = {"title": "", "url": attr.get("href") or "", "snippet": ""}
            self._field = "title"
        elif self._in_result and tag == "a" and attr.get("class") and "result__snippet" in (attr.get("class") or ""):
            self._field = "snippet"

    def handle_data(self, data: str) -> None:
        if self._in_result and self._field:
            self._current[self._field] += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_result and self._field == "title":
            self._field = None
        elif tag == "div" and self._in_result and "result__body" in (self._current.get("_class") or ""):
            pass


def search_web(query: str, max_results: int = 5) -> list[dict[str, str]]:
    """Search DuckDuckGo HTML and return list of {title, url, snippet}."""
    query = (query or "").strip()
    if not query:
        return []
    url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except Exception:
        return []
    # simple regex extraction for reliability
    results: list[dict[str, str]] = []
    # find result blocks
    pattern = re.compile(
        r'<a[^>]*class="result__a"[^>]*href="([^"]*)"[^>]*>(.*?)</a>.*?<a[^>]*class="result__snippet"[^>]*>(.*?)</a>',
        re.S,
    )
    for m in pattern.finditer(raw):
        url_val = html.unescape(m.group(1))
        title = re.sub(r"<[^>]+>", "", html.unescape(m.group(2))).strip()
        snippet = re.sub(r"<[^>]+>", "", html.unescape(m.group(3))).strip()
        # duckduckgo redirect links
        if url_val.startswith("//duckduckgo.com/l/?"):
            parsed = urllib.parse.urlparse(url_val)
            qs = urllib.parse.parse_qs(parsed.query)
            if "uddg" in qs:
                url_val = qs["uddg"][0]
        results.append({"title": title, "url": url_val, "snippet": snippet})
        if len(results) >= max_results:
            break
    return results


SEARCH_TRIGGERS = (
    "что такое", "кто такой", "где ", "когда ", "сколько", "цена", "новости",
    "погода", "найди", "поищи", "поиск", "как ", "почему", "зачем",
)


def _needs_web_search(question: str) -> bool:
    lowered = (question or "").lower()
    return any(trigger in lowered for trigger in SEARCH_TRIGGERS)


def format_results(results: list[dict[str, str]]) -> str:
    if not results:
        return "Ничего не найдено."
    lines = []
    for i, r in enumerate(results, 1):
        lines.append(f"{i}. {r['title']}")
        if r.get("snippet"):
            lines.append(f"   {r['snippet']}")
        if r.get("url"):
            lines.append(f"   {r['url']}")
    return "\n".join(lines)
