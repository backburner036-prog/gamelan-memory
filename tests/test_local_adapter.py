"""Unit tests for LocalSQLiteAdapter and promotion gate semantics."""

from __future__ import annotations

import unittest

from gamelan_memory.local_adapter import LocalSQLiteAdapter


class TestLocalSQLiteAdapter(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = LocalSQLiteAdapter(db_path=":memory:")
        self.dp = self.backend.create_datapack("test-pack", "Unit test datapack")

    def tearDown(self) -> None:
        self.backend.close()

    def test_datapack_crud(self) -> None:
        fetched = self.backend.get_datapack(self.dp.datapack_id)
        self.assertIsNotNone(fetched)
        assert fetched is not None
        self.assertEqual(fetched.name, "test-pack")
        self.assertEqual(len(self.backend.list_datapacks()), 1)

    def test_knowledge_add_and_search(self) -> None:
        self.backend.add_knowledge(
            self.dp.datapack_id,
            title="ADR-001 SQL Safety",
            content="Always use parameterized SQL queries with ERR_DB_TIMEOUT.",
            doc_type="adr",
            tags=["sql", "security"],
        )
        hits = self.backend.search_knowledge(self.dp.datapack_id, "parameterized SQL timeout")
        self.assertEqual(len(hits), 1)
        self.assertIn("ADR-001", hits[0].title)
        self.assertGreater(hits[0].score, 0.0)

    def test_memory_promotion_gate_enforces_isolation(self) -> None:
        private = self.backend.add_memory(
            self.dp.datapack_id,
            agent_id="claude_code:repo",
            title="SQL Timeout Standard",
            content="Use parameterized SQL and map TimeoutError to ERR_DB_TIMEOUT.",
            tags=["sql", "ERR_DB_TIMEOUT"],
        )
        self.assertEqual(private.status, "private")

        # Another agent searching SHARED must NOT see unpromoted private memory
        before = self.backend.search_memories(
            self.dp.datapack_id, "parameterized SQL ERR_DB_TIMEOUT", scope="shared", agent_id="cursor:repo"
        )
        self.assertEqual(before, [])

        # Authoring agent can still find its own private memory
        own = self.backend.search_memories(
            self.dp.datapack_id, "parameterized SQL ERR_DB_TIMEOUT", scope="private", agent_id="claude_code:repo"
        )
        self.assertEqual(len(own), 1)

        # QC approves & promotes -> now visible in SHARED to any agent
        promoted = self.backend.promote_memory(
            self.dp.datapack_id, private.memory_id, reviewer_id="qc_reviewer:repo", reason="Verified ADR-001"
        )
        self.assertEqual(promoted.status, "shared")
        self.assertEqual(promoted.promoted_by, "qc_reviewer:repo")

        after = self.backend.search_memories(
            self.dp.datapack_id, "parameterized SQL ERR_DB_TIMEOUT", scope="shared", agent_id="cursor:repo"
        )
        self.assertEqual(len(after), 1)
        self.assertEqual(after[0].memory_id, private.memory_id)

    def test_conversations_traces_and_versioned_artifacts(self) -> None:
        conv_id = self.backend.create_conversation(self.dp.datapack_id, "claude_code:repo", "s1", "Session 1")
        self.backend.add_conversation_turn(
            self.dp.datapack_id,
            conv_id,
            "claude_code:repo",
            "Fix SQL bug",
            "Patched with parameterized SQL",
            reasoning="Avoid SQL injection",
            plan=["inspect", "patch"],
        )
        turns = self.backend.search_conversations(self.dp.datapack_id, query="parameterized SQL")
        self.assertEqual(len(turns), 1)

        trace = self.backend.record_decision_trace(
            self.dp.datapack_id,
            agent_id="claude_code:repo",
            session_id="s1",
            action="patch_sql",
            context_used=["ADR-001"],
            source_memory_ids=[],
            reason="Fixed f-string SQL",
            token_estimate=210,
            outcome="FIXED",
        )
        art1 = self.backend.put_artifact(
            self.dp.datapack_id, "invoice.py", "patch", "v1", "claude_code:repo", trace_id=trace.trace_id
        )
        art2 = self.backend.put_artifact(
            self.dp.datapack_id, "invoice.py", "patch", "v2", "claude_code:repo", trace_id=trace.trace_id
        )
        self.assertEqual(art1.version, 1)
        self.assertEqual(art2.version, 2)
        self.assertNotEqual(art1.content_hash, art2.content_hash)
        self.assertEqual(len(self.backend.list_artifacts(self.dp.datapack_id, trace_id=trace.trace_id)), 2)


if __name__ == "__main__":
    unittest.main()
