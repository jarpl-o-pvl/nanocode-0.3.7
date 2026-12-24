import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from nanocode.package_search import PackageSearch, SearchError
from nanocode.ranking import (
    RankedCandidate,
    apply_ai_votes,
    audit_candidate,
    blocked_candidates,
    match_choice,
    rank_candidates,
)
from nanocode.slang import parse_intent
from tests.fakes import candidate, minecraft_candidates


def official_payload():
    return {
        "version": 2,
        "valid": True,
        "results": [
            {
                "pkgname": "prismlauncher",
                "repo": "extra",
                "arch": "x86_64",
                "pkgver": "12.0.0",
                "pkgrel": "1",
                "pkgdesc": "Minecraft launcher",
            },
            {
                "pkgname": "bad;rm -rf /",
                "repo": "extra",
                "arch": "x86_64",
                "pkgver": "1",
                "pkgrel": "1",
                "pkgdesc": "Minecraft evil",
            },
            {
                "pkgname": "badrepo",
                "repo": "../extra",
                "arch": "x86_64",
                "pkgver": "1",
                "pkgrel": "1",
                "pkgdesc": "Minecraft evil",
            },
        ],
    }


def aur_payload():
    return {
        "type": "search",
        "resultcount": 6,
        "results": [
            {
                "Name": "minecraft-launcher",
                "Description": "Official Minecraft Launcher",
                "Version": "1:2.1.3-4",
                "NumVotes": 1145,
                "Popularity": 1.54,
                "OutOfDate": None,
                "Maintainer": "alice",
            },
            {
                "Name": "prismlauncher-git",
                "Description": "Minecraft launcher git",
                "Version": "11.0-1",
                "NumVotes": 21,
                "Popularity": 0.5,
                "OutOfDate": 1700000000,
                "Maintainer": "bob",
            },
            {
                "Name": "bad name;rm",
                "Description": "Minecraft",
                "Version": "1",
                "NumVotes": 9999,
                "Popularity": 2,
                "OutOfDate": None,
            },
        ],
    }


class PackageSearchTests(unittest.TestCase):
    def test_official_and_aur_parsing(self):
        def get_json(url):
            if "/packages/search/json/" in url:
                return official_payload()
            return aur_payload()

        search = PackageSearch(arch_api="https://arch.test", aur_rpc="https://aur.test/rpc/v5", get_json=get_json)
        official = search.search("official", "minecraft")
        self.assertEqual(len(official), 1)
        item = official[0]
        self.assertEqual(item.name, "prismlauncher")
        self.assertEqual(item.source, "official")
        self.assertEqual(item.repo, "extra")
        self.assertEqual(item.version, "12.0.0-1")
        self.assertEqual(item.url, "https://archlinux.org/packages/extra/x86_64/prismlauncher/")

        aur = search.search("aur", "minecraft")
        self.assertEqual([c.name for c in aur], ["minecraft-launcher", "prismlauncher-git"])
        self.assertEqual(aur[0].votes, 1145)
        self.assertFalse(aur[0].out_of_date)
        self.assertTrue(aur[1].out_of_date)
        self.assertEqual(aur[0].url, "https://aur.archlinux.org/packages/minecraft-launcher")

    def test_cache_deduplicates_concurrent_requests(self):
        calls = []
        lock = threading.Lock()

        def slow_get(url):
            with lock:
                calls.append(url)
            time.sleep(0.06)
            return official_payload()

        search = PackageSearch(get_json=slow_get, timeout=5)
        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(lambda _: search.search("official", "minecraft"), range(8)))
        self.assertTrue(all(len(items) == 1 for items in results))
        self.assertEqual(len(calls), 1)
        self.assertEqual(search.network_calls, 1)
        # Cached result after completion.
        search.search("official", "MINECRAFT")
        self.assertEqual(len(calls), 1)

    def test_errors_are_cached_and_wrapped(self):
        calls = []

        def bad_get(url):
            calls.append(url)
            raise RuntimeError("boom")

        search = PackageSearch(get_json=bad_get)
        for _ in range(2):
            with self.assertRaises(SearchError) as ctx:
                search.search("official", "minecraft")
            self.assertIn("ошибка поиска", str(ctx.exception))
        self.assertEqual(len(calls), 1)

    def test_empty_or_unsafe_query_returns_empty(self):
        search = PackageSearch(get_json=lambda url: self.fail("must not call network"))
        self.assertEqual(search.search("official", ""), [])
        self.assertEqual(search.search("official", " ; rm -rf / "), [])
        with self.assertRaises(SearchError):
            search.search("flatpak", "telegram")

    def test_bad_payloads_raise(self):
        search = PackageSearch(get_json=lambda url: {"valid": False})
        with self.assertRaises(SearchError):
            search.search("official", "x")
        search2 = PackageSearch(get_json=lambda url: {"type": "error"})
        with self.assertRaises(SearchError):
            search2.search("aur", "x")
        search3 = PackageSearch(get_json=lambda url: [])
        with self.assertRaises(SearchError):
            search3.search("official", "x")


class RankingTests(unittest.TestCase):
    def setUp(self):
        self.intent = parse_intent("Скачай мне Майнкрафт", assume_install=True)

    def test_prism_is_best_and_themes_are_downranked(self):
        candidates = minecraft_candidates() + [
            candidate(
                "prismlauncher-themes-git",
                "aur",
                description="Themes for Prism Launcher Minecraft",
                votes=3,
            ),
            candidate("prismlauncher", "official", description="duplicate row"),
            candidate("krita", "official", description="Digital painting program"),
        ]
        ranked = rank_candidates(candidates, self.intent, limit=5)
        self.assertEqual(ranked[0].candidate.name, "prismlauncher")
        self.assertEqual(ranked[0].candidate.source, "official")
        self.assertTrue(any("рекомендуемый" in reason for reason in ranked[0].reasons))
        names = [item.candidate.name for item in ranked]
        self.assertIn("modrinth-app", names)
        self.assertIn("minecraft-launcher", names)
        self.assertNotIn("krita", names)
        self.assertNotIn("prismlauncher-themes-git", names[:3])
        self.assertEqual(names.count("prismlauncher"), 1)

    def test_outdated_aur_is_penalized_and_flagged(self):
        fresh = candidate("minecraft-launcher", "aur", description="Minecraft launcher", votes=500)
        stale = candidate("prismlauncher", "aur", description="Minecraft launcher", votes=500, out_of_date=True)
        ranked = rank_candidates([fresh, stale], self.intent, limit=5)
        self.assertEqual(ranked[0].candidate.name, "minecraft-launcher")
        stale_item = next(item for item in ranked if item.candidate.name == "prismlauncher")
        self.assertTrue(stale_item.warnings)

    def test_apply_ai_votes_reorders_and_validates(self):
        a = candidate("alpha", "official", description="Minecraft launcher")
        b = candidate("beta", "official", description="Minecraft launcher")
        ranked = [
            RankedCandidate(a, score=100.0, reasons=[]),
            RankedCandidate(b, score=90.0, reasons=[]),
        ]
        result = apply_ai_votes(
            ranked,
            [
                {"ok": True, "choice": "beta", "source": "official", "confidence": 1.0, "slot": 2, "warnings": ["w"]},
                {"ok": True, "choice": "beta", "source": "official", "confidence": 0.5, "slot": 0},
                {"ok": True, "choice": "evil-package", "source": "official", "confidence": 1.0, "slot": 1},
                {"ok": True, "choice": "alpha", "source": "aur", "confidence": 1.0, "slot": 3},
                {"ok": False, "choice": "alpha", "source": "official", "confidence": 1.0, "slot": 4},
            ],
        )
        self.assertEqual(result[0].candidate.name, "beta")
        self.assertAlmostEqual(result[0].score, 135.0)
        self.assertEqual(result[0].ai_support, [3, 1])
        self.assertIn("w", result[0].warnings)
        self.assertIn("выбор совета ИИ: AI-1, AI-3", result[0].reasons[0])
        self.assertAlmostEqual(result[1].score, 100.0)
        # Original objects are not mutated.
        self.assertEqual(ranked[0].score, 100.0)
        self.assertEqual(ranked[1].score, 90.0)

    def test_match_choice_rules(self):
        candidates = minecraft_candidates()
        self.assertEqual(match_choice("Prism Launcher", "official", candidates), 0)
        self.assertEqual(match_choice("prismlauncher", None, candidates), 0)
        self.assertIsNone(match_choice("prismlauncher", "aur", candidates))
        self.assertIsNone(match_choice("rm -rf /", "official", candidates))
        self.assertIsNone(match_choice("", "official", candidates))
        self.assertEqual(match_choice("minecraft-launcher", "aur", candidates), 2)

    def test_audit_security_rules(self):
        self.assertEqual(audit_candidate(minecraft_candidates()[0]), [])
        self.assertEqual(audit_candidate(minecraft_candidates()[2]), [])
        bad_cases = [
            candidate("httpfoo", "official", url="http://archlinux.org/packages/extra/x86_64/httpfoo/"),
            candidate("evilfoo", "official", url="https://evil.example/packages/extra/x86_64/evilfoo/"),
            candidate("evilaue", "aur", url="https://evil.example/packages/evilaue"),
            candidate("foo;rm", "official"),
            candidate("evilrepo", "official", repo="evilrepo"),
            candidate("oldfoo", "aur", out_of_date=True),
        ]
        for item in bad_cases:
            self.assertTrue(audit_candidate(item), item)
        blocked = blocked_candidates([minecraft_candidates()[0], minecraft_candidates()[1], *bad_cases])
        self.assertEqual(len(blocked), len(bad_cases))
        self.assertNotIn(("official", "prismlauncher"), blocked)


if __name__ == "__main__":
    unittest.main()
