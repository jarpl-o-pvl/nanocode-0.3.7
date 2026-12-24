import unittest

from nanocode.ai import (
    AIError,
    AIPool,
    AIWorker,
    ModelRoute,
    OllamaProvider,
    OpenRouterProvider,
    PollinationsProvider,
    discover_pool,
    filter_free_openrouter_models,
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
    def test_five_openrouter_free_models(self):
        or_provider = FakeOpenRouter([f"free/m{i}:free" for i in range(7)])
        ollama = FakeOllama(["local-a", "local-b"])
        poll = FakePollinations()
        cfg = Config(openrouter_api_key="test-key")
        pool = discover_pool(cfg, {"openrouter": or_provider, "ollama": ollama, "pollinations": poll})
        self.assertEqual(pool.unique_model_count, 5)
        self.assertEqual([w.route.model for w in pool.workers], [f"free/m{i}:free" for i in range(5)])
        self.assertEqual(pool.council_slots, [0, 1, 2, 3, 4])
        self.assertTrue(all(w.route.provider == "openrouter" for w in pool.workers))
        # Pollinations stays as a fallback route, but not as a primary slot.
        fallback_ids = [route.id for route, _ in pool.fallback]
        self.assertIn("pollinations:openai-fast", fallback_ids)
        self.assertIn("openrouter:free/m5:free", fallback_ids)

    def test_keyless_pollinations_single_route(self):
        cfg = Config(openrouter_api_key=None)
        ollama = FakeOllama([])
        poll = FakePollinations()
        pool = discover_pool(cfg, {"openrouter": FakeOpenRouter(), "ollama": ollama, "pollinations": poll})
        self.assertEqual(len(pool.workers), 5)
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
                "openrouter:free/b:free",
                "ollama:local-a",
                "pollinations:openai-fast",
                "openrouter:free/a:free",
            ],
        )
        self.assertEqual(pool.unique_model_count, 4)
        self.assertEqual(pool.council_slots, [0, 1, 2, 3])
        owners = pool.route_owner()
        self.assertEqual(owners["openrouter:free/a:free"], 0)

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
            AIWorker(i, AI_TITLES[i], AI_DUTIES[i], main_route, bad) for i in range(5)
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
        workers = [AIWorker(i, AI_TITLES[i], AI_DUTIES[i], route, bad) for i in range(5)]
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


if __name__ == "__main__":
    unittest.main()
