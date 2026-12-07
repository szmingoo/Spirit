import json
import tempfile
import unittest
from pathlib import Path

from spirit_company.codex_runner import CodexRunner
from spirit_company.config import load_config


class CodexCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        (root / "config").mkdir()
        (root / ".cursor" / "agents").mkdir(parents=True)
        (root / ".cursor" / "agents" / "market-department.md").write_text(
            "market rules", encoding="utf-8"
        )
        (root / ".cursor" / "agents" / "rd-department.md").write_text(
            "rd rules", encoding="utf-8"
        )
        config = {
            "owner_email": "254901517@qq.com",
            "paths": {"workspace": "projects"},
            "codex": {
                "market_agent": ".cursor/agents/market-department.md",
                "rd_agent": ".cursor/agents/rd-department.md",
            },
        }
        path = root / "config" / "company.json"
        path.write_text(json.dumps(config), encoding="utf-8")
        self.config = load_config(path)
        self.runner = CodexRunner(self.config)

    def tearDown(self):
        self.temp.cleanup()

    def test_market_is_search_enabled_and_read_only(self):
        run = self.runner.build_market({"任务ID": "MR-1", "需求": "test"})
        self.assertIn("--search", run.argv)
        self.assertIn("read-only", run.argv)
        self.assertNotIn("--approve-for-me", run.argv)
        self.assertFalse(any("bypass" in arg for arg in run.argv))

    def test_rd_is_workspace_write_but_keeps_approval_review(self):
        run = self.runner.build_rd({"任务ID": "MR-1", "需求": "test"})
        self.assertIn("workspace-write", run.argv)
        self.assertIn("--approve-for-me", run.argv)
        self.assertNotIn("--search", run.argv)
        self.assertFalse(any("bypass" in arg for arg in run.argv))
        self.assertEqual(self.config.workspace / "MR-1", run.working_directory)


if __name__ == "__main__":
    unittest.main()

