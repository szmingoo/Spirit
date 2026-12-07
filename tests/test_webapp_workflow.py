"""PostgreSQL integration checks; opt in with SPIRIT_TEST_DATABASE_URL."""
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from psycopg2.extras import Json

from webapp import main
from webapp.agent_runner import DepartmentUnavailable
from webapp.department_agents import AgentAnswer
from webapp.reply_queue import ReplyWorker


@unittest.skipUnless(os.environ.get("SPIRIT_TEST_DATABASE_URL"), "requires test PostgreSQL URL")
class AnnouncementWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.database_patch = patch.dict(os.environ, {"DATABASE_URL": os.environ["SPIRIT_TEST_DATABASE_URL"]})
        self.database_patch.start()
        self.client = TestClient(main.app)
        self.report_id = "MR-TEST-" + uuid4().hex[:12]
        conn = main.connection()
        try:
            with conn.cursor() as cur:
                cur.execute(main.SCHEMA.read_text(encoding='utf-8'))
                cur.execute("""INSERT INTO announcements
                    (id,category,accent,title,summary,report_date,stats,recommendation,lede,evidence)
                    VALUES (%s,'制造业','#2e7556','8D 证据包','质量工程师使用',CURRENT_DATE,%s,'待确认','8D 报告助手',%s)""",
                    (self.report_id, Json([]), Json([{"title": "目标客户", "text": "制造业质量工程师"}])))
            conn.commit()
        finally:
            conn.close()

    def tearDown(self):
        conn = main.connection()
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM workflow_runs WHERE announcement_id=%s", (self.report_id,))
                cur.execute("DELETE FROM announcements WHERE id=%s", (self.report_id,))
            conn.commit()
        finally:
            conn.close()
            self.database_patch.stop()

    def test_owner_approval_produces_documents_and_stops(self):
        base = "/api/announcements/" + self.report_id
        with patch("webapp.agent_graph.RD_AGENT.answer") as rd:
            response = self.client.post(base + "/messages", json={"role": "老板", "text": "@研发部 开始"})
            self.assertEqual(201, response.status_code, response.text)
            self.assertEqual("queued", response.json()["reply_job"]["status"])
            rd.assert_not_called()
            plan = {"delivery_time": "4 周", "estimated_cost": "4 万元，20 人天", "scope": "8D 证据包",
                    "tdd_markdown": "API POST /evidence；证据表记录文件摘要；测试缺证据和权限异常。"}
            rd.return_value = AgentAnswer("研发部", "@老板，排期费用和 TDD 已完成。", [], plan)
            first = self.client.post(base + "/approve", json={"approved_by": "老板"})
            self.assertEqual(201, first.status_code, first.text)
            self.assertEqual(plan["tdd_markdown"], first.json()["rd_plan"]["tdd_markdown"])
            self.assertEqual("8D 证据包", rd.call_args.kwargs["topic"])
            self.assertIn("evidence", rd.call_args.kwargs["report"])
            second = self.client.post(base + "/approve", json={"approved_by": "老板"})
            self.assertEqual(201, second.status_code)
            self.assertEqual(1, rd.call_count)
        detail = self.client.get(base).json()
        self.assertIn("tdd_markdown", detail["approval"]["rd_plan"])
        cards = self.client.get("/api/announcements").json()
        card = next(row for row in cards if row["id"] == self.report_id)
        self.assertEqual("已审核", card["workflow_status"])
        messages = self.client.get(base + "/messages").json()
        self.assertEqual(2, len(messages))
        self.assertIn(self.client.post(base + "/tdd/approve", json={}).status_code, (404, 405))
        self.assertIn(self.client.post(base + "/start-coding", json={}).status_code, (404, 405))

    def test_specific_question_uses_context_and_failure_is_not_a_fake_reply(self):
        base = "/api/announcements/" + self.report_id
        worker = ReplyWorker(main.connection, main.run_agent_event, main.agent_reply_text)
        with patch("webapp.agent_graph.MARKET_AGENT.answer") as market:
            market.return_value = AgentAnswer("市场部", "@老板，卖给需要提交客户 8D 整改报告的制造企业，使用者是质量工程师。", [], {})
            answer = self.client.post(base + "/messages", json={"role": "老板", "text": "这个助手卖给谁@市场部"})
            self.assertEqual(201, answer.status_code, answer.text)
            market.assert_not_called()
            self.assertIsNone(answer.json()["agent_reply"])
            self.assertEqual("queued", answer.json()["reply_job"]["status"])
            self.assertEqual(1, len(self.client.get(base + "/messages").json()))
            self.assertTrue(worker.process_one())
            self.assertIn("质量工程师", self.client.get(base + "/messages").json()[-1]["text"])
            self.assertEqual("8D 证据包", market.call_args.kwargs["topic"])
            market.side_effect = DepartmentUnavailable("模型连接失败")
            failed = self.client.post(base + "/messages", json={"role": "老板", "text": "@市场部 再详细说说"})
            self.assertEqual(201, failed.status_code)
            self.assertTrue(worker.process_one())
            job = self.client.get(base + "/reply-jobs").json()[0]
            self.assertEqual("failed", job["status"])
            self.assertEqual("模型连接失败", job["error"])
        # The failed department reply never removes the owner's sent question.
        self.assertEqual(3, len(self.client.get(base + "/messages").json()))

    def test_initial_brief_is_from_current_report_and_idempotent(self):
        base = "/api/announcements/" + self.report_id
        first = self.client.post(base + '/brief')
        second = self.client.post(base + '/brief')
        self.assertEqual(201, first.status_code)
        self.assertEqual(first.json()['id'], second.json()['id'])
        self.assertEqual('市场部', first.json()['role'])
        self.assertIn('8D 证据包', first.json()['text'])
        self.assertEqual(1, len(self.client.get(base + '/messages').json()))


class WorkflowStatusTests(unittest.TestCase):
    def test_asking_rd_to_proceed_leaves_waiting_status(self):
        self.assertEqual("待老板确认", main.announcement_workflow_status(False, False))
        self.assertEqual("已交研发", main.announcement_workflow_status(False, True))
        self.assertEqual("已审核", main.announcement_workflow_status(True, True))


if __name__ == "__main__":
    unittest.main()
