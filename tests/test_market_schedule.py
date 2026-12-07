"""Daily market research schedule: one 2C, one 2B, one 2G, without double starts."""
import unittest
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from webapp.main import MARKET_TOPIC_POOL, daily_market_topics
from webapp.market_scheduler import BEIJING, claim_decision


class DailyTopicTests(unittest.TestCase):
    def test_each_day_covers_2c_2b_and_2g(self):
        picks = daily_market_topics(date(2026, 11, 7))
        self.assertEqual(["2C", "2B", "2G"], [segment for segment, _topic, _industry in picks])
        for segment, topic, industry in picks:
            self.assertIn((topic, industry), MARKET_TOPIC_POOL[segment])

    def test_topics_rotate_by_date(self):
        first = daily_market_topics(date(2026, 11, 7))
        later = daily_market_topics(date(2026, 11, 8))
        self.assertNotEqual(first, later)


class ClaimDecisionTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 7, 16, 30, tzinfo=BEIJING)

    def test_new_day_can_start_and_finished_day_cannot(self):
        self.assertEqual("insert", claim_decision(None, None, None, self.now))
        self.assertEqual("skip", claim_decision("completed", self.now, self.now, self.now, force=True))

    def test_running_job_is_not_started_again_until_it_is_stale(self):
        self.assertEqual("skip", claim_decision("running", self.now - timedelta(minutes=5), self.now, self.now, force=True))
        self.assertEqual("reclaim", claim_decision("running", self.now - timedelta(hours=3), self.now, self.now))

    def test_failed_job_waits_unless_the_boss_asks_to_retry(self):
        updated = self.now - timedelta(minutes=2)
        self.assertEqual("skip", claim_decision("failed", self.now, updated, self.now))
        self.assertEqual("reclaim", claim_decision("failed", self.now, updated, self.now, force=True))
        self.assertEqual("reclaim", claim_decision("failed", self.now, self.now - timedelta(minutes=20), self.now))

    def test_beijing_zone_is_used_for_the_morning_run(self):
        self.assertEqual(ZoneInfo("Asia/Shanghai"), BEIJING)


if __name__ == "__main__":
    unittest.main()
