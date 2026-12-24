import unittest

from nanocode.slang import merge_intent, parse_intent


class SlangTests(unittest.TestCase):
    def test_minecraft_slang(self):
        intent = parse_intent("Скачай мне Майнкрафт", assume_install=True)
        self.assertTrue(intent.install)
        self.assertFalse(intent.question)
        self.assertTrue(intent.recognized)
        self.assertEqual(intent.app_query, "minecraft")
        self.assertEqual(intent.display_name, "Minecraft")
        self.assertTrue(intent.needs_choice)
        self.assertIn("prismlauncher", intent.hints)
        self.assertIn("prismlauncher", intent.queries)
        self.assertIn("minecraft-launcher", intent.queries)
        self.assertIn("майнкрафт", intent.slang_hits)

    def test_telegram_accusative_slang(self):
        intent = parse_intent("поставь телегу пж", assume_install=True)
        self.assertTrue(intent.recognized)
        self.assertTrue(intent.install)
        self.assertEqual(intent.app_query, "telegram")
        self.assertEqual(intent.hints, ("telegram-desktop",))

    def test_vscode_slang(self):
        intent = parse_intent("залей вс код", assume_install=True)
        self.assertTrue(intent.recognized)
        self.assertEqual(intent.app_query, "code")
        self.assertTrue(intent.needs_choice)

    def test_blender_slang(self):
        intent = parse_intent("поставь блендер", assume_install=True)
        self.assertTrue(intent.recognized)
        self.assertEqual(intent.app_query, "blender")

    def test_firefox_accusative(self):
        intent = parse_intent("скачай лису", assume_install=True)
        self.assertTrue(intent.recognized)
        self.assertEqual(intent.app_query, "firefox")

    def test_question_is_not_install(self):
        intent = parse_intent("что такое майнкрафт?", assume_install=True)
        self.assertFalse(intent.install)
        self.assertTrue(intent.question)

    def test_how_to_question_is_not_install(self):
        intent = parse_intent("как установить майнкрафт", assume_install=True)
        self.assertFalse(intent.install)
        self.assertTrue(intent.question)

    def test_english_request(self):
        intent = parse_intent("get me minecraft", assume_install=True)
        self.assertTrue(intent.install)
        self.assertEqual(intent.app_query, "minecraft")

    def test_unknown_slang_keeps_residual_query(self):
        intent = parse_intent("скачай мне какую-нибудь прогу для монтажа видео", assume_install=True)
        self.assertTrue(intent.install)
        self.assertFalse(intent.recognized)
        self.assertEqual(intent.app_query, "для монтажа видео")
        self.assertTrue(intent.needs_choice)

    def test_empty_input(self):
        intent = parse_intent("", assume_install=True)
        self.assertFalse(intent.install)
        self.assertEqual(intent.queries, ())

    def test_ai_translates_unknown_slang(self):
        local = parse_intent("поставь фотожопу", assume_install=True)
        self.assertFalse(local.recognized)
        merged = merge_intent(
            local,
            {
                "query": "gimp",
                "display_name": "GIMP",
                "queries": ["gimp", "krita"],
                "hints": ["gimp"],
                "needs_choice": True,
            },
        )
        self.assertEqual(merged.app_query, "gimp")
        self.assertEqual(merged.queries, ("gimp", "krita", "фотожопу"))
        self.assertEqual(merged.hints, ("gimp",))
        self.assertTrue(merged.needs_choice)

    def test_ai_cannot_override_known_canonical(self):
        local = parse_intent("Скачай мне Майнкрафт", assume_install=True)
        merged = merge_intent(
            local,
            {"query": "some-random-package", "hints": ["prismlauncher"], "needs_choice": False},
        )
        self.assertEqual(merged.app_query, "minecraft")
        self.assertEqual(merged.hints, ("prismlauncher",))
        self.assertTrue(merged.needs_choice)
        self.assertIn("some-random-package", merged.queries)

    def test_ai_hints_can_be_primary_when_query_missing(self):
        local = parse_intent("поставь непонятную штуку", assume_install=True)
        merged = merge_intent(local, {"hints": ["gimp"], "queries": [], "needs_choice": False})
        self.assertEqual(merged.app_query, "gimp")
        self.assertTrue(any(q == "gimp" for q in merged.queries))

    def test_ai_shell_text_is_cleaned(self):
        local = parse_intent("поставь непонятную штуку", assume_install=True)
        merged = merge_intent(
            local,
            {"query": "telegram-desktop; rm -rf /", "queries": ["$(evil) telegram"], "hints": ["bad name;rm"]},
        )
        self.assertNotIn(";", merged.app_query)
        self.assertNotIn("$", " ".join(merged.queries))
        self.assertEqual(merged.hints, ())


if __name__ == "__main__":
    unittest.main()
