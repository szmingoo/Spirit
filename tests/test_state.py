import tempfile
import unittest
from pathlib import Path

from spirit_company.state import (
    RD_PENDING,
    WAITING_APPROVAL,
    StateStore,
    stable_market_id,
)


class StateStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = StateStore(Path(self.temp.name) / "company.db")

    def tearDown(self):
        self.temp.cleanup()

    def test_market_registration_is_idempotent_and_stable(self):
        first = self.store.register_market("<message-1@qq>", "subject", "research")
        second = self.store.register_market("<message-1@qq>", "subject", "research")
        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(first.task_id, second.task_id)
        self.assertEqual(stable_market_id("<message-1@qq>"), first.task_id)

    def test_approval_requires_waiting_market_report(self):
        registration = self.store.register_market("m1", "subject", "research")
        rejected = self.store.approve("approval-too-early", registration.task_id)
        self.assertFalse(rejected.accepted)
        self.assertIn("invalid_state", rejected.reason)

        claimed = self.store.claim_next()
        self.assertEqual(registration.task_id, claimed["id"])
        self.store.finish_market(registration.task_id, "market report")
        self.assertEqual(
            WAITING_APPROVAL, self.store.get_task(registration.task_id)["status"]
        )
        accepted = self.store.approve("approval-2", registration.task_id, "MVP only")
        self.assertTrue(accepted.accepted)
        self.assertEqual(RD_PENDING, self.store.get_task(registration.task_id)["status"])

    def test_duplicate_approval_message_does_not_run_twice(self):
        registration = self.store.register_market("m2", "subject", "research")
        self.store.claim_next()
        self.store.finish_market(registration.task_id, "report")
        first = self.store.approve("approval-same", registration.task_id)
        second = self.store.approve("approval-same", registration.task_id)
        self.assertTrue(first.accepted)
        self.assertTrue(second.duplicate)
        self.assertFalse(second.accepted)

    def test_outbox_is_idempotent(self):
        registration = self.store.register_market("m3", "subject", "research")
        self.store.claim_next()
        self.store.finish_market(registration.task_id, "report one")
        self.store.finish_market(registration.task_id, "report two")
        self.assertEqual(1, len(self.store.pending_outbox()))


if __name__ == "__main__":
    unittest.main()

