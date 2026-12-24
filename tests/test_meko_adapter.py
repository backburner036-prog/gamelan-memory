"""Unit tests for MekoAdapter using a deterministic mock HTTP transport."""

from __future__ import annotations

import json
import os
import unittest

from gamelan_memory.adapter import create_backend
from gamelan_memory.meko_adapter import MekoAdapter


class TestMekoAdapter(unittest.TestCase):
    def test_factory_requires_api_key(self) -> None:
        old = os.environ.pop("MEKO_API_KEY", None)
        try:
            with self.assertRaises(ValueError):
                create_backend("meko", meko_url="http://127.0.0.1:7777")
        finally:
            if old is not None:
                os.environ["MEKO_API_KEY"] = old

    def test_meko_rest_and_mcp_protocol_flow(self) -> None:
        calls: list[tuple[str, str]] = []

        def fake_transport(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, str]:
            calls.append((method, url))
            self.assertEqual(headers.get("Authorization"), "Bearer test-token")
            if url.endswith("/api/v1/datapacks") and method == "POST":
                return 201, json.dumps({"data": {"datapack_id": "dp-meko-1", "name": "demo"}})
            if url.endswith("/mcp"):
                req = json.loads((body or b"{}").decode("utf-8"))
                tool = req["params"]["name"]
                args = req["params"]["arguments"]
                if tool == "conversation_create":
                    payload = {"id": "conv-meko-1"}
                elif tool == "memory_add":
                    payload = {"results": [{"id": "mem-meko-1", "memory": args["text"]}]}
                elif tool == "memory_promote":
                    payload = {"inserted_ids": args["memory_ids"], "updated_ids": [], "not_found_ids": []}
                elif tool == "memory_get_all":
                    if args.get("promoted"):
                        payload = {
                            "promoted_memories": [
                                {
                                    "id": "mem-meko-1",
                                    "agent_id": "claude_code:repo",
                                    "data": "Use parameterized SQL",
                                    "promoted_to_kb_at": "2026-12-24T00:00:00Z",
                                }
                            ]
                        }
                    else:
                        payload = {"memories": []}
                elif tool == "knowledgebase_search":
                    payload = {
                        "results": [
                            {
                                "id": "chunk-1",
                                "chunk_text": "Use parameterized SQL",
                                "rerank_score": 0.99,
                                "metadata_filters": {
                                    "source": "memory",
                                    "memory_id": "mem-meko-1",
                                    "agent_id": "claude_code:repo",
                                },
                            }
                        ]
                    }
                elif tool == "artifact_put":
                    payload = {
                        "artifact_id": "art-meko-1",
                        "content_hash": "abc123",
                        "created_at": "2026-12-24T00:00:00Z",
                    }
                else:
                    payload = {"status": "ok"}
                return 200, json.dumps(
                    {"jsonrpc": "2.0", "id": req["id"], "result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}
                )
            return 404, "{}"

        adapter = MekoAdapter(
            base_url="http://127.0.0.1:7777",
            api_key="test-token",
            transport=fake_transport,
        )
        dp = adapter.create_datapack("demo", "Mock Meko test")
        self.assertEqual(dp.datapack_id, "dp-meko-1")

        mem = adapter.add_memory(dp.datapack_id, "claude_code:repo", "Use parameterized SQL")
        self.assertEqual(mem.status, "private")
        self.assertEqual(mem.memory_id, "mem-meko-1")

        promoted = adapter.promote_memory(dp.datapack_id, mem.memory_id, "qc:repo", "Looks good")
        self.assertEqual(promoted.status, "shared")
        self.assertEqual(promoted.promoted_by, "qc:repo")

        hits = adapter.search_memories(dp.datapack_id, "parameterized SQL", scope="shared", agent_id="cursor:repo")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].memory_id, "mem-meko-1")
        self.assertGreater(hits[0].score, 0.9)

        art = adapter.put_artifact(dp.datapack_id, "patch.py", "patch", "print('ok')", "cursor:repo")
        self.assertEqual(art.artifact_id, "art-meko-1")
        self.assertTrue(any(u.endswith("/mcp") for _, u in calls))


if __name__ == "__main__":
    unittest.main()
