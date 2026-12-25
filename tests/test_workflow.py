import json
import unittest

from nanocode.ai import AIError
from nanocode.config import Config
from nanocode.workflow import InstallWorkflow
from tests.fakes import (
    FakeProvider,
    FakeSearch,
    RecordingInstaller,
    candidate,
    make_console,
    make_pool,
    minecraft_candidates,
)


def prism_json(model="free/model-0", messages=None):
    return json.dumps(
        {
            "choice": "prismlauncher",
            "source": "official",
            "confidence": 0.92,
            "reason": "официальный репозиторий",
            "warnings": [],
        }
    )


def make_workflow(
    *,
    pool,
    search,
    installer,
    inp="",
    assume_yes=False,
    dry_run=False,
    non_interactive=False,
    verbose=True,
):
    console, out, err = make_console(inp)
    workflow = InstallWorkflow(
        config=Config(),
        pool=pool,
        search=search,
        installer=installer,
        console=console,
        assume_yes=assume_yes,
        dry_run=dry_run,
        verbose=verbose,
        non_interactive=non_interactive,
    )
    return workflow, console, out, err


class MinecraftWorkflowTests(unittest.TestCase):
    def test_minecraft_asks_and_installs_recommended_prism(self):
        pool, provider = make_pool(unique=5, responder=prism_json)
        search = FakeSearch(minecraft_candidates())
        installer = RecordingInstaller()
        workflow, _console, out, err = make_workflow(
            pool=pool, search=search, installer=installer, inp="1\ny\n"
        )

        code = workflow.run("Скачай мне Майнкрафт")
        text = out.getvalue()

        self.assertEqual(code, 0, err.getvalue() + text)
        self.assertEqual(
            installer.runs,
            [["sudo", "pacman", "-S", "--needed", "--noconfirm", "prismlauncher"]],
        )
        self.assertIn("Сленг распознан", text)
        self.assertIn("50 агентов", text)
        self.assertIn("10 ИИ-ролей", text)
        self.assertIn("★ рекомендуется", text)
        self.assertIn("1. prismlauncher", text)
        self.assertIn("2. modrinth-app", text)
        self.assertIn("3. minecraft-launcher", text)
        self.assertIn("AUR", text)
        self.assertIn("Выберите вариант", text)
        self.assertIn("Выполнить установку?", text)
        self.assertIn("Готово: prismlauncher", text)
        self.assertIn("Агенты: 100 (10 ИИ × 10)", text)
        self.assertIn("поиск 50/50", text)
        self.assertIn("анализ 25/30", text)
        self.assertIn("уникальных бесплатных моделей: 5 из 10", text)
        self.assertIn("уникальных моделей: 5 из 10", text)

        # All five distinct free models were called once, in parallel council.
        self.assertEqual(len(provider.calls), 5)
        self.assertEqual(
            {model for model, _messages in provider.calls},
            {f"free/model-{index}" for index in range(5)},
        )
        self.assertEqual(len(search.calls), 50)
        opinion_lines = [
            line for line in text.splitlines() if line.startswith("  AI-") and "→ prismlauncher" in line
        ]
        self.assertEqual(len(opinion_lines), 5)
        self.assertTrue(any("AI-5" in line for line in opinion_lines))

        # Verbose journal lists all 100 concrete agent IDs.
        journal_section = text.split("Журнал 100 агентов:", 1)[1]
        journal_lines = [
            line.strip()
            for line in journal_section.splitlines()
            if line.startswith("  ai")
            and any(part in line for part in ("-scout-", "-think-", "-run-"))
            and ": " in line
        ]
        self.assertEqual(len(journal_lines), 100)
        self.assertIn("ai1-scout-1", text)
        self.assertIn("ai10-run-executor", text)
        # Only one executor actually launched a command; the rest were skipped.
        self.assertEqual(sum(1 for line in journal_lines if "-run-executor: done" in line), 1)
        self.assertEqual(sum(1 for line in journal_lines if "-run-executor: skipped" in line), 9)
        self.assertEqual(sum(1 for line in journal_lines if "-scout-" in line and ": done" in line), 50)
        self.assertEqual(sum(1 for line in journal_lines if "-think-" in line and ": done" in line), 25)

    def test_choose_aur_alternative_then_decline_runs_nothing(self):
        pool, _provider = make_pool(unique=5, responder=prism_json)
        search = FakeSearch(minecraft_candidates())
        installer = RecordingInstaller()
        workflow, _console, out, err = make_workflow(
            pool=pool, search=search, installer=installer, inp="3\nn\n"
        )

        code = workflow.run("Скачай мне Майнкрафт")
        text = out.getvalue()

        self.assertEqual(code, 0, err.getvalue() + text)
        self.assertEqual(installer.runs, [])
        self.assertIn("Выбран пакет из AUR", text)
        self.assertIn("minecraft-launcher", text)
        self.assertIn("Установка отменена", text)
        self.assertIn("пропущено 25", text)

    def test_cancel_at_launcher_prompt(self):
        pool, _provider = make_pool(unique=5, responder=prism_json)
        search = FakeSearch(minecraft_candidates())
        installer = RecordingInstaller()
        workflow, _console, out, err = make_workflow(
            pool=pool, search=search, installer=installer, inp="q\n"
        )
        code = workflow.run("Скачай мне Майнкрафт")
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(installer.runs, [])
        self.assertIn("Установка отменена", out.getvalue())

    def test_noninteractive_requires_confirmation(self):
        pool, _provider = make_pool(unique=5, responder=prism_json)
        search = FakeSearch(minecraft_candidates())
        installer = RecordingInstaller()
        workflow, _console, out, err = make_workflow(
            pool=pool,
            search=search,
            installer=installer,
            non_interactive=True,
            assume_yes=False,
            verbose=False,
        )
        code = workflow.run("Скачай мне Майнкрафт", choice="1")
        self.assertEqual(code, 2)
        self.assertEqual(installer.runs, [])
        self.assertIn("Нужно подтверждение установки", err.getvalue())

    def test_noninteractive_without_choice_or_yes(self):
        pool, _provider = make_pool(unique=5, responder=prism_json)
        search = FakeSearch(minecraft_candidates())
        installer = RecordingInstaller()
        workflow, _console, out, err = make_workflow(
            pool=pool, search=search, installer=installer, non_interactive=True, verbose=False
        )
        code = workflow.run("Скачай мне Майнкрафт")
        self.assertEqual(code, 2)
        self.assertEqual(installer.runs, [])
        self.assertIn("--choice N или --yes", err.getvalue())

    def test_noninteractive_yes_selects_recommended(self):
        pool, _provider = make_pool(unique=5, responder=prism_json)
        search = FakeSearch(minecraft_candidates())
        installer = RecordingInstaller()
        workflow, _console, out, err = make_workflow(
            pool=pool,
            search=search,
            installer=installer,
            non_interactive=True,
            assume_yes=True,
            verbose=False,
        )
        code = workflow.run("Скачай мне Майнкрафт", choice="prismlauncher")
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(len(installer.runs), 1)
        self.assertEqual(installer.runs[0][-1], "prismlauncher")

    def test_invalid_choice_is_rejected(self):
        pool, _provider = make_pool(unique=5, responder=prism_json)
        search = FakeSearch(minecraft_candidates())
        installer = RecordingInstaller()
        workflow, _console, out, err = make_workflow(
            pool=pool,
            search=search,
            installer=installer,
            non_interactive=True,
            assume_yes=True,
            verbose=False,
        )
        self.assertEqual(workflow.run("Скачай мне Майнкрафт", choice="99"), 2)
        self.assertEqual(workflow.run("Скачай мне Майнкрафт", choice="not-a-package"), 2)
        self.assertEqual(installer.runs, [])


class SafetyAndFailureWorkflowTests(unittest.TestCase):
    def test_dry_run_needs_no_tools_and_runs_nothing(self):
        pool, _provider = make_pool(unique=5, responder=prism_json)
        search = FakeSearch(minecraft_candidates())
        installer = RecordingInstaller(tools=set())
        workflow, _console, out, err = make_workflow(
            pool=pool,
            search=search,
            installer=installer,
            non_interactive=True,
            assume_yes=True,
            dry_run=True,
            verbose=False,
        )
        code = workflow.run("Скачай мне Майнкрафт", choice="1")
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(installer.runs, [])
        self.assertIn("Dry-run", out.getvalue())
        self.assertIn("sudo pacman -S --needed --noconfirm prismlauncher", out.getvalue())

    def test_missing_pacman_fails_before_execution(self):
        pool, _provider = make_pool(unique=5, responder=prism_json)
        search = FakeSearch(minecraft_candidates())
        installer = RecordingInstaller(tools=set())
        workflow, _console, out, err = make_workflow(
            pool=pool,
            search=search,
            installer=installer,
            non_interactive=True,
            assume_yes=True,
            verbose=False,
        )
        code = workflow.run("Скачай мне Майнкрафт", choice="1")
        self.assertEqual(code, 3)
        self.assertEqual(installer.runs, [])
        self.assertIn("Установка невозможна", err.getvalue())
        self.assertIn("pacman", out.getvalue() + err.getvalue())

    def test_aur_without_helper_fails_before_execution(self):
        pool, _provider = make_pool(unique=5, responder=prism_json)
        search = FakeSearch(minecraft_candidates())
        installer = RecordingInstaller(tools={"pacman", "sudo"})
        workflow, _console, out, err = make_workflow(
            pool=pool,
            search=search,
            installer=installer,
            non_interactive=True,
            assume_yes=True,
            verbose=False,
        )
        code = workflow.run("Скачай мне Майнкрафт", choice="3")
        self.assertEqual(code, 3)
        self.assertEqual(installer.runs, [])
        self.assertIn("yay или paru", err.getvalue())

    def test_install_command_failure_returns_4(self):
        pool, _provider = make_pool(unique=5, responder=prism_json)
        search = FakeSearch(minecraft_candidates())
        installer = RecordingInstaller(returncode=1)
        workflow, _console, out, err = make_workflow(
            pool=pool,
            search=search,
            installer=installer,
            non_interactive=True,
            assume_yes=True,
            verbose=False,
        )
        code = workflow.run("Скачай мне Майнкрафт", choice="1")
        self.assertEqual(code, 4)
        # pacman via sudo failed, so NanoCode tried the next available method (yay).
        self.assertEqual(len(installer.runs), 2)
        self.assertIn("Установка не завершена", err.getvalue())
        self.assertIn("испробовано способов: 2", out.getvalue() + err.getvalue())

    def test_verification_failure_is_warned(self):
        pool, _provider = make_pool(unique=5, responder=prism_json)
        search = FakeSearch(minecraft_candidates())
        installer = RecordingInstaller(verify=False)
        workflow, _console, out, err = make_workflow(
            pool=pool,
            search=search,
            installer=installer,
            non_interactive=True,
            assume_yes=True,
            verbose=False,
        )
        code = workflow.run("Скачай мне Майнкрафт", choice="1")
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("проверка не подтвердила установку", out.getvalue())
        self.assertIn("pacman -Q", out.getvalue())

    def test_search_failure_returns_2_without_ai_council(self):
        pool, provider = make_pool(unique=5, responder=prism_json)
        search = FakeSearch(error="нет связи")
        installer = RecordingInstaller()
        workflow, _console, out, err = make_workflow(
            pool=pool, search=search, installer=installer, verbose=False
        )
        code = workflow.run("Скачай мне Майнкрафт", choice="1")
        self.assertEqual(code, 2)
        self.assertEqual(provider.calls, [])
        self.assertEqual(installer.runs, [])
        self.assertIn("Ничего надёжного не найдено", err.getvalue())
        self.assertIn("Агенты: 100 (10 ИИ × 10)", out.getvalue())

    def test_question_is_not_installed(self):
        pool, provider = make_pool(unique=5, responder=prism_json)
        search = FakeSearch(minecraft_candidates())
        installer = RecordingInstaller()
        workflow, _console, out, err = make_workflow(
            pool=pool, search=search, installer=installer, verbose=False
        )
        code = workflow.run("что такое майнкрафт?")
        self.assertEqual(code, 2)
        self.assertEqual(search.calls, [])
        self.assertEqual(provider.calls, [])
        self.assertEqual(installer.runs, [])
        self.assertIn("похоже на вопрос", out.getvalue())
        self.assertIn("пропущено 100", out.getvalue())

    def test_invalid_ai_choice_is_ignored(self):
        def responder(model, messages):
            if model == "free/model-4":
                return json.dumps({"choice": "evil-package", "source": "official", "confidence": 1.0})
            return prism_json(model, messages)

        pool, provider = make_pool(unique=5, responder=responder)
        search = FakeSearch(minecraft_candidates())
        installer = RecordingInstaller()
        workflow, _console, out, err = make_workflow(
            pool=pool,
            search=search,
            installer=installer,
            non_interactive=True,
            assume_yes=True,
            verbose=False,
        )
        code = workflow.run("Скачай мне Майнкрафт", choice="1")
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(len(provider.calls), 5)
        self.assertIn("вне списка кандидатов", out.getvalue())
        self.assertEqual(installer.runs[0][-1], "prismlauncher")
        self.assertNotIn("evil-package", out.getvalue())


class SingleAnonymousModelWorkflowTests(unittest.TestCase):
    def test_known_request_makes_one_anonymous_call(self):
        provider = FakeProvider(name="pollinations", anonymous=True, responder=prism_json)
        pool, _ = make_pool(provider=provider, models=["openai-fast"])
        search = FakeSearch(minecraft_candidates())
        installer = RecordingInstaller()
        workflow, _console, out, err = make_workflow(
            pool=pool,
            search=search,
            installer=installer,
            non_interactive=True,
            assume_yes=True,
            verbose=True,
        )
        code = workflow.run("Скачай мне Майнкрафт", choice="1")
        text = out.getvalue()
        self.assertEqual(code, 0, err.getvalue() + text)
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(provider.calls[0][0], "openai-fast")
        self.assertIn("голосов ИИ: 1; уникальных моделей: 1 из 10", text)
        self.assertIn("AI-1", text)
        self.assertIn("без отдельного голоса", text)
        self.assertIn("уникальных бесплатных моделей: 1 из 10", text)
        self.assertEqual(installer.runs[0][-1], "prismlauncher")

    def test_unknown_request_reuses_one_call_for_interpreter(self):
        def responder(model, messages):
            system = messages[0]["content"]
            if "интерпретатор" in system:
                return json.dumps(
                    {
                        "query": "gimp",
                        "display_name": "GIMP",
                        "queries": ["gimp"],
                        "hints": ["gimp"],
                        "needs_choice": False,
                    },
                    ensure_ascii=False,
                )
            raise AssertionError("analyst must be skipped for single anonymous model")

        provider = FakeProvider(name="pollinations", anonymous=True, responder=responder)
        pool, _ = make_pool(provider=provider, models=["openai-fast"])
        candidates = [
            candidate("gimp", "official", description="GNU Image Manipulation Program for photo editing")
        ]
        search = FakeSearch(candidates)
        installer = RecordingInstaller()
        workflow, _console, out, err = make_workflow(
            pool=pool,
            search=search,
            installer=installer,
            non_interactive=True,
            assume_yes=True,
            verbose=False,
        )
        code = workflow.run("поставь фотожопу", choice="1")
        text = out.getvalue()
        self.assertEqual(code, 0, err.getvalue() + text)
        self.assertEqual(len(provider.calls), 1)
        self.assertIn("голосов ИИ: 0", text)
        self.assertIn("бесплатная анонимная модель уже ответила", text)
        self.assertIn("Цель: GIMP", text)
        self.assertEqual(installer.runs[0][-1], "gimp")

    def test_unknown_request_with_five_models_uses_six_calls(self):
        def responder(model, messages):
            system = messages[0]["content"]
            if "интерпретатор" in system:
                return json.dumps(
                    {
                        "query": "teams-for-linux",
                        "display_name": "Microsoft Teams",
                        "queries": ["teams-for-linux", "microsoft-teams"],
                        "hints": ["teams-for-linux"],
                        "needs_choice": False,
                    },
                    ensure_ascii=False,
                )
            return json.dumps(
                {
                    "choice": "teams-for-linux",
                    "source": "official",
                    "confidence": 0.8,
                    "reason": "официальный репозиторий",
                }
            )

        pool, provider = make_pool(unique=5, responder=responder)
        candidates = [
            candidate(
                "teams-for-linux",
                "official",
                description="Unofficial Microsoft Teams client for Linux",
            )
        ]
        search = FakeSearch(candidates)
        installer = RecordingInstaller()
        workflow, _console, out, err = make_workflow(
            pool=pool,
            search=search,
            installer=installer,
            non_interactive=True,
            assume_yes=True,
            verbose=False,
        )
        code = workflow.run("поставь тимку", choice="1")
        self.assertEqual(code, 0, err.getvalue() + out.getvalue())
        self.assertEqual(len(provider.calls), 6)
        self.assertEqual(installer.runs[0][-1], "teams-for-linux")
        self.assertIn("голосов ИИ: 5", out.getvalue())


if __name__ == "__main__":
    unittest.main()
