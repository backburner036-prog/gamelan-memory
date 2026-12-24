"""End-to-end tests for the Coordinator/Coder/QC crew and demo scenario."""

from __future__ import annotations

import unittest

from gamelan_memory.demo import run_demo
from gamelan_memory.local_adapter import LocalSQLiteAdapter


class TestCrewAndDemo(unittest.TestCase):
    def test_end_to_end_demo_flow(self) -> None:
        backend = LocalSQLiteAdapter(db_path=":memory:")
        try:
            res = run_demo(backend)
            gv = res["gate_verification"]
            self.assertEqual(gv["shared_hits_before_qc_approval"], 0)
            self.assertGreaterEqual(gv["shared_hits_after_qc_approval"], 1)
            self.assertTrue(gv["gate_enforced"])

            s1 = res["session_1_claude_code"]
            self.assertEqual(s1["violations"], 1)
            self.assertEqual(s1["patch_version"], 2)

            s2 = res["session_2_cursor_fresh"]
            self.assertTrue(s2["used_shared_memory"])
            self.assertEqual(s2["violations"], 0)
            self.assertEqual(s2["patch_version"], 1)
            self.assertIn(gv["promoted_memory_id"], s2["source_memory_ids"])
            self.assertIn(gv["promoted_memory_id"], s2["trace_replay"]["source_memory_ids"])
            self.assertIn("SEC-SQL-001", s2["trace_replay"]["reason"])

            # One additional private memory remains queued for interactive dashboard promotion
            self.assertEqual(res["pending_promotion_queue"]["count"], 1)
        finally:
            backend.close()


if __name__ == "__main__":
    unittest.main()
