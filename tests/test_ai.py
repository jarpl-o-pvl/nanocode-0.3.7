import unittest

import nanocode.ai as ai_module
from nanocode.ai import (
    AIError,
    AIPool,
    AIWorker,
    CerebrasProvider,
    GeminiProvider,
    GitHubModelsProvider,
    GroqProvider,
    MistralProvider,
    ModelRoute,
    OllamaProvider,
    OpenRouterProvider,
    POLLINATIONS_MAX_TOKENS,
    POLLINATIONS_PROMPT_CHARS,
    PollinationsProvider,
    discover_pool,
    filter_free_openrouter_models,
    fit_messages,
    route_from_spec,
)
from nanocode.agents import AI_DUTIES, AI_TITLES
from nanocode.config import Config
from tests.fakes import FakeProvider, make_pool


def model_row(model_id, prompt="0", completion="0", pricing=True, modalities=None, context=100000):
    row = {
        "id": model_id,
        "context_length": context,
        "created": 1,
    }
    if pricing:
        row["pricing"] = {"prompt": prompt, "completion": completion}
    if modalities is not None:
        row["architecture"] = {"output_modalities": modalities}
    return row


class FakeOpenRouter(OpenRouterProvider):
    def __init__(self, models=None, error=None):
        super().__init__("https://openrouter.test/api/v1", "test-key")
        self._models = list(models or [])
        self._error = error

    def list_free_models(self, timeout=None):
        if self._error:
            raise self._error
        return list(self._models)


class FakeOllama(OllamaProvider):
    def __init__(self, models=None, error=None):
        super().__init__("http://127.0.0.1:11434")
        self._models = list(models or [])
        self._error = error

    def list_models(self, timeout=None):
        if self._error:
            raise self._error
        return list(self._models)


class FakePollinations(PollinationsProvider):
    def __init__(self):
        super().__init__("https://pollinations.test")


class FreeModelFilterTests(unittest.TestCase):
    def test_only_zero_priced_free_chat_models(self):
        models = [
            model_row("paid/model:free", prompt="0.001", completion="0"),
            model_row("missing-price:free", pricing=False),
            model_row("internal/router", prompt="0", completion="0"),
            model_row("paid/nonfree", prompt="0", completion="0"),
            model_row("google/lyria:free", prompt="0", completion="0"),
            model_row("audio/model:free", prompt="0", completion="0", modalities=["audio"]),
            model_row("nvidia/nemotron-3-ultra-550b-a55b:free", context=1000000),
            model_row("unknown/new-free:free", context=500000),
            model_row("google/gemma-4-31b-it:free", context=262144),
        ]
        result = filter_free_openrouter_models(models)
        self.assertEqual(
            result,
            [
                "nvidia/nemotron-3-ultra-550b-a55b:free",
                "google/gemma-4-31b-it:free",
                "unknown/new-free:free",
            ],
        )

    def test_payload_not_list(self):
        self.assertEqual(filter_free_openrouter_models({"data": []}), [])
        self.assertEqual(filter_free_openrouter_models(None), [])


class PoolDiscoveryTests(unittest.TestCase):
    def test_ten_slots_mixed_across_providers(self):
        or_provider = FakeOpenRouter([f"free/m{i}:free" for i in range(7)])
        ollama = FakeOllama(["local-a", "local-b"])
        poll = FakePollinations()
        cfg = Config(openrouter_api_key="test-key")
        pool = discover_pool(cfg, {"openrouter": or_provider, "ollama": ollama, "pollinations": poll})
        self.assertEqual(len(pool.workers), 10)
        self.assertEqual(pool.unique_model_count, 10)
        self.assertEqual(pool.council_slots, list(range(10)))
        routes = [w.route.id for w in pool.workers]
        # Round-robin: OpenRouter and Ollama models alternate, Pollinations fills the last slot.
        self.assertEqual(routes[0], "openrouter:free/m0:free")
        self.assertEqual(routes[1], "ollama:local-a")
        self.assertEqual(routes[2], "openrouter:free/m1:free")
        self.assertEqual(routes[3], "ollama:local-b")
        self.assertEqual(routes[-1], "pollinations:openai-fast")
        fallback_ids = [route.id for route, _ in pool.fallback]
        self.assertIn("pollinations:openai-fast", fallback_ids)
        self.assertIn("openrouter:free/m5:free", fallback_ids)

    def test_five_extra_providers_get_their_own_slots(self):
        class FakeExtra(GroqProvider):
            pass

        def extra(cls, models):
            class Provider(cls):
                def list_models(self, timeout=None):
                    return list(models)

            return Provider("https://extra.test/v1", "key")

        providers = {
            "openrouter": FakeOpenRouter([f"free/m{i}:free" for i in range(4)]),
            "groq": extra(GroqProvider, ["groq-a"]),
            "gemini": extra(GeminiProvider, ["gemini-a"]),
            "mistral": extra(MistralProvider, ["mistral-a"]),
            "cerebras": extra(CerebrasProvider, ["cerebras-a"]),
            "github_models": extra(GitHubModelsProvider, ["gh-a"]),
            "ollama": FakeOllama([]),
            "pollinations": FakePollinations(),
        }
        cfg = Config(
            openrouter_api_key="k",
            groq_api_key="k",
            gemini_api_key="k",
            mistral_api_key="k",
            cerebras_api_key="k",
            github_token="k",
        )
        pool = discover_pool(cfg, providers)
        self.assertEqual(len(pool.workers), 10)
        providers_used = [w.route.provider for w in pool.workers[:6]]
        self.assertEqual(
            providers_used,
            ["openrouter", "groq", "gemini", "mistral", "cerebras", "github_models"],
        )
        self.assertIsInstance(FakeExtra("https://x", "k"), GroqProvider)

    def test_keyless_pollinations_single_route(self):
        cfg = Config(openrouter_api_key=None)
        ollama = FakeOllama([])
        poll = FakePollinations()
        pool = discover_pool(cfg, {"openrouter": FakeOpenRouter(), "ollama": ollama, "pollinations": poll})
        self.assertEqual(len(pool.workers), 10)
        self.assertEqual(pool.unique_model_count, 1)
        self.assertEqual(pool.council_slots, [0])
        self.assertTrue(all(w.route.id == "pollinations:openai-fast" for w in pool.workers))
        self.assertTrue(any("Ключ OpenRouter не задан" in note for note in pool.discovery_notes))

    def test_partial_routes_and_duplicate_slot(self):
        or_provider = FakeOpenRouter(["free/a:free", "free/b:free"])
        ollama = FakeOllama(["local-a"])
        poll = FakePollinations()
        pool = discover_pool(
            Config(openrouter_api_key="test-key"),
            {"openrouter": or_provider, "ollama": ollama, "pollinations": poll},
        )
        self.assertEqual(
            [w.route.id for w in pool.workers],
            [
                "openrouter:free/a:free",
                "ollama:local-a",
                "openrouter:free/b:free",
                "pollinations:openai-fast",
                "openrouter:free/a:free",
                "ollama:local-a",
                "openrouter:free/b:free",
                "pollinations:openai-fast",
                "openrouter:free/a:free",
                "ollama:local-a",
            ],
        )
        self.assertEqual(pool.unique_model_count, 4)
        self.assertEqual(pool.council_slots, [0, 1, 2, 3])
        owners = pool.route_owner()
        self.assertEqual(owners["openrouter:free/a:free"], 0)

    def test_route_from_spec_supports_new_providers(self):
        cfg = Config(groq_base="https://groq.test/v1")
        route = route_from_spec(cfg, "groq:llama-3.3-70b-versatile")
        self.assertEqual(route.provider, "groq")
        self.assertEqual(route.model, "llama-3.3-70b-versatile")
        self.assertEqual(route.base_url, "https://groq.test/v1")
        plain = route_from_spec(cfg, "free/model:free")
        self.assertEqual(plain.provider, "openrouter")
        self.assertEqual(plain.model, "free/model:free")

    def test_openrouter_failure_falls_back_to_pollinations(self):
        pool = discover_pool(
            Config(openrouter_api_key="test-key"),
            {
                "openrouter": FakeOpenRouter(error=AIError("OpenRouter: HTTP 401")),
                "ollama": FakeOllama(error=AIError("нет связи")),
                "pollinations": FakePollinations(),
            },
        )
        self.assertEqual(pool.unique_model_count, 1)
        self.assertTrue(any("OpenRouter недоступен" in note for note in pool.discovery_notes))

    def test_no_models_raises(self):
        cfg = Config(openrouter_api_key=None, pollinations_enabled=False)
        with self.assertRaises(AIError):
            discover_pool(cfg, {"openrouter": FakeOpenRouter(), "ollama": FakeOllama()})


class AIPoolAskTests(unittest.TestCase):
    def test_ask_uses_fallback_route(self):
        bad = FakeProvider(name="openrouter", fail=AIError("OpenRouter: HTTP 429"))
        good = FakeProvider(name="pollinations", responder=lambda model, messages: "ответ")
        main_route = ModelRoute("openrouter", "free/x:free", "https://fake.invalid")
        fallback_route = ModelRoute("pollinations", "openai-fast", "https://fake.invalid")
        workers = [
            AIWorker(i, AI_TITLES[i], AI_DUTIES[i], main_route, bad) for i in range(len(AI_TITLES))
        ]
        pool = AIPool(workers, fallback=[(fallback_route, good)])
        text, route = pool.ask([{"role": "user", "content": "привет"}], max_tokens=10)
        self.assertEqual(text, "ответ")
        self.assertEqual(route.id, "pollinations:openai-fast")
        self.assertEqual(len(bad.calls), 1)
        self.assertEqual(len(good.calls), 1)

    def test_ask_reports_all_errors(self):
        bad = FakeProvider(name="openrouter", fail=AIError("OpenRouter: HTTP 429"))
        route = ModelRoute("openrouter", "free/x:free", "https://fake.invalid")
        workers = [AIWorker(i, AI_TITLES[i], AI_DUTIES[i], route, bad) for i in range(len(AI_TITLES))]
        pool = AIPool(workers)
        with self.assertRaises(AIError) as ctx:
            pool.ask([{"role": "user", "content": "привет"}], max_tokens=10)
        self.assertIn("OpenRouter: HTTP 429", str(ctx.exception))
        # Duplicate route is asked only once.
        self.assertEqual(len(bad.calls), 1)

    def test_chat_as_uses_exact_slot_and_model(self):
        pool, provider = make_pool(unique=5)
        pool.chat_as(3, [{"role": "user", "content": "x"}], max_tokens=5)
        self.assertEqual(provider.calls[0][0], "free/model-3")

    def test_council_slots_for_duplicate_routes(self):
        pool, _ = make_pool(models=["same-model"])
        self.assertEqual(pool.unique_model_count, 1)
        self.assertEqual(pool.council_slots, [0])


class PollinationsLimitTests(unittest.TestCase):
    def test_fit_messages_drops_old_history_and_keeps_last(self):
        messages = [{"role": "system", "content": "правила " * 100}]
        for i in range(40):
            role = "user" if i % 2 == 0 else "assistant"
            messages.append({"role": role, "content": f"{i} " + "x" * 500})
        messages.append({"role": "user", "content": "создай игру змейка"})
        fitted = fit_messages(messages, 6000)
        self.assertLessEqual(sum(len(m["content"]) for m in fitted), 6000)
        self.assertEqual(fitted[0]["role"], "system")
        self.assertTrue(fitted[0]["content"].startswith("правила"))
        self.assertEqual(fitted[-1]["content"], "создай игру змейка")
        self.assertLess(len(fitted), len(messages))

    def test_fit_messages_shortens_huge_last_message(self):
        messages = [
            {"role": "system", "content": "s" * 1000},
            {"role": "user", "content": "y" * 30000},
        ]
        fitted = fit_messages(messages, 4000)
        self.assertLessEqual(sum(len(m["content"]) for m in fitted), 4000)
        self.assertTrue(fitted[-1]["content"].startswith("y"))
        self.assertIn("скрыта", fitted[-1]["content"])

    def test_fit_messages_keeps_small_dialog_unchanged(self):
        messages = [{"role": "system", "content": "a"}, {"role": "user", "content": "b"}]
        self.assertEqual(fit_messages(messages, 1000), messages)

    def test_pollinations_request_fits_free_limit(self):
        captured = {}
        original = ai_module._json_request

        def fake_json_request(url, *, label, headers=None, payload=None, timeout=30.0, max_bytes=4_000_000):
            captured["url"] = url
            captured["payload"] = payload
            return {"choices": [{"message": {"content": "ok"}}]}

        big_tree = "\n".join(f"- file_{i}.py" for i in range(1000))
        messages = [
            {"role": "system", "content": "правила\n" + big_tree},
            {"role": "user", "content": "создай игру змейка"},
        ]
        ai_module._json_request = fake_json_request
        try:
            provider = PollinationsProvider("https://pollinations.test")
            text = provider.chat("openai-fast", messages, max_tokens=4000)
        finally:
            ai_module._json_request = original
        payload = captured["payload"]
        self.assertEqual(text, "ok")
        self.assertEqual(payload["model"], "openai-fast")
        self.assertLessEqual(
            sum(len(m["content"]) for m in payload["messages"]), POLLINATIONS_PROMPT_CHARS
        )
        self.assertLessEqual(payload["max_tokens"], POLLINATIONS_MAX_TOKENS)
        self.assertEqual(payload["messages"][-1]["content"], "создай игру змейка")


if __name__ == "__main__":
    unittest.main()
