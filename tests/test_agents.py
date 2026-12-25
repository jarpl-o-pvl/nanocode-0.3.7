import unittest
from collections import Counter

from nanocode import AI_COUNT
from nanocode.agents import (
    AI_TITLES,
    assign_scout_queries,
    build_agents,
    skip_pending,
    summarize_agents,
)
from nanocode.slang import parse_intent


class AgentStructureTests(unittest.TestCase):
    def test_exactly_hundred_agents(self):
        self.assertEqual(len(AI_TITLES), AI_COUNT)
        agents = build_agents()
        self.assertEqual(len(agents), 100)
        self.assertEqual(len({agent.id for agent in agents}), 100)

    def test_ten_supervisors_ten_each(self):
        agents = build_agents()
        self.assertEqual(Counter(agent.supervisor for agent in agents), {i: 10 for i in range(10)})

    def test_kind_counts(self):
        agents = build_agents()
        self.assertEqual(Counter(agent.kind for agent in agents), {"scout": 50, "thinker": 30, "runner": 20})

    def test_per_supervisor_roles(self):
        agents = build_agents()
        for sup in range(10):
            group = [a for a in agents if a.supervisor == sup]
            self.assertEqual(Counter(a.kind for a in group), {"scout": 5, "thinker": 3, "runner": 2})
            roles = Counter(a.role for a in group)
            self.assertEqual(roles["analyst"], 1)
            self.assertEqual(roles["ranker"], 1)
            self.assertEqual(roles["auditor"], 1)
            self.assertEqual(roles["preflight"], 1)
            self.assertEqual(roles["executor"], 1)

    def test_scouts_get_real_sources_and_queries(self):
        agents = build_agents()
        intent = parse_intent("Скачай мне Майнкraфт")
        scouts = assign_scout_queries(agents, intent)
        self.assertEqual(len(scouts), 50)
        for scout in scouts:
            self.assertIn(scout.source, {"official", "aur"})
            self.assertIn(scout.query, intent.queries)
        self.assertEqual(Counter(scout.source for scout in scouts), {"official": 30, "aur": 20})

    def test_summary_and_skip_pending(self):
        agents = build_agents()
        self.assertEqual(summarize_agents(agents)["pending"], 100)
        skip_pending(agents, "тест")
        summary = summarize_agents(agents)
        self.assertEqual(summary["skipped"], 100)
        self.assertEqual(summary["pending"], 0)
        self.assertEqual(summary["by_kind"]["scout"]["skipped"], 50)


if __name__ == "__main__":
    unittest.main()
