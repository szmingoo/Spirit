import unittest

from webapp.department_agents import _has_tdd
from webapp.main import agent_reply_text, tdd_document_html


class TddLinkTests(unittest.TestCase):
    def test_discussion_reply_includes_cycle_and_document_link(self):
        text = agent_reply_text({
            "response": "@老板，可以按证据包范围开始。",
            "announcement_id": "MR-20261106-002",
            "rd_plan": {"delivery_time": "4 周", "tdd_markdown": "API 与测试说明"},
            "sources": [],
        })
        self.assertIn("研发周期：4 周", text)
        self.assertIn("/api/announcements/MR-20261106-002/tdd", text)

    def test_existing_cycle_is_not_repeated(self):
        text = agent_reply_text({
            "response": "@老板，研发周期：4 周。",
            "announcement_id": "MR-1",
            "rd_plan": {"delivery_time": "4 周", "tdd_markdown": "文档"},
            "sources": [],
        })
        self.assertEqual(1, text.count("研发周期："))
        self.assertIn("/api/announcements/MR-1/tdd", text)

    def test_reply_without_document_has_no_link(self):
        text = agent_reply_text({"response": "@老板，先确认范围。", "announcement_id": "MR-1", "rd_plan": {}, "sources": []})
        self.assertNotIn("/tdd", text)

    def test_document_page_contains_cycle_and_escapes_markup(self):
        page = tdd_document_html("8D 助手", "4 周", "接口 <script>alert(1)</script>")
        self.assertIn("研发周期：4 周", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<script>alert", page)

    def test_plan_detection(self):
        self.assertTrue(_has_tdd({"rd_plan": {"tdd_markdown": "已有文档"}}))
        self.assertFalse(_has_tdd({}))
        self.assertFalse(_has_tdd({"rd_plan": {"tdd_markdown": "  "}}))


if __name__ == "__main__":
    unittest.main()
