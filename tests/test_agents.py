import unittest
from collections import Counter

from nanocode.agents import assign_scout_queries, build_agents, skip_pending, summarize_agents
from nanocode.slang import parse_intent


class AgentStructureTests(unittest.TestCase):
    def test_exactly_fifty_agents(self):
        agents = build_agents()
        self.assertEqual(len(agents), 50)
        self.assertEqual(len({agent.id for agent in agents}), 50)

    def test_five_supervisors_ten_each(self):
        agents = build_agents()
        self.assertEqual(Counter(agent.supervisor for agent in agents), {i: 10 for i in range(5)})

    def test_kind_counts(self):
        agents = build_agents()
        self.assertEqual(Counter(agent.kind for agent in agents), {"scout": 25, "thinker": 15, "runner": 10})

    def test_per_supervisor_roles(self):
        agents = build_agents()
        for sup in range(5):
            group = [a for a in agents if a.supervisor == sup]
            self.assertEqual(Counter(a.kind for a in group), {"scout": 5, "thinker": 3, "runner": 2})
            roles = Counter(a.role for a in group)
            self.assertEqual(roles["analyst"], 1)
            self.assertEqual(roles["ranker"], 1)
            self.assertEqual(roles["auditor"], 1)
            self.assertEqual(roles["preflight"], 1)
            self.assertEqual(roles["executor"], 1)

    def test_scouts_get_real_sources_and_queries(self):
        intent = parse_intent("Скачай мне Майнкрафт", assume_install=True)
        agents = build_agents()
        scouts = assign_scout_queries(agents, intent)
        self.assertEqual(len(scouts), 25)
        for scout in scouts:
            self.assertIn(scout.source, {"official", "aur"})
            self.assertIn(scout.query, intent.queries)
        self.assertEqual(Counter(scout.source for scout in scouts), {"official": 15, "aur": 10})

    def test_summary_and_skip_pending(self):
        agents = build_agents()
        self.assertEqual(summarize_agents(agents)["pending"], 50)
        skip_pending(agents, "тест")
        summary = summarize_agents(agents)
        self.assertEqual(summary["skipped"], 50)
        self.assertEqual(summary["pending"], 0)
        self.assertEqual(summary["by_kind"]["scout"]["skipped"], 25)


if __name__ == "__main__":
    unittest.main()
