"""Edge-case tests for the Meko/local backends and dashboard.

All network access is mocked at the transport boundary: no real HTTP,
no LLM, and no API keys are involved.
"""

from __future__ import annotations

import hashlib
import io
import json
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from gamelan_memory import meko_adapter
from gamelan_memory.adapter import create_backend
from gamelan_memory.dashboard import (
    create_dashboard_server,
    export_dashboard_snapshot,
    render_dashboard_html,
)
from gamelan_memory.local_adapter import LocalSQLiteAdapter, score_text
from gamelan_memory.meko_adapter import MekoAdapter, _default_http_transport
from gamelan_memory.models import estimate_tokens


def mcp_envelope(payload, *, sse: bool = False) -> str:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": text}]}}
    )
    return f"event: message\ndata: {body}\n\n" if sse else body


class FakeMekoTransport:
    """Scriptable REST + MCP transport for MekoAdapter."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.rest: dict[tuple[str, str], tuple[int, str]] = {}
        self.tools: dict[str, object] = {}
        self.sse = False

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url))
        if "/api/v1" in url:
            path = url.split("/api/v1", 1)[1]
            return self.rest.get((method, path), (200, "{}"))
        req = json.loads((body or b"{}").decode("utf-8"))
        tool = req["params"]["name"]
        handler = self.tools.get(tool, {})
        payload = handler(req["params"]["arguments"]) if callable(handler) else handler
        if isinstance(payload, tuple):  # raw (status, text) override
            return payload
        return 200, mcp_envelope(payload, sse=self.sse)

    def tool_calls(self, name: str) -> int:
        return sum(1 for method, url in self.calls if url.endswith("/mcp") and method == "POST")


def make_adapter(transport: FakeMekoTransport) -> MekoAdapter:
    transport.tools.setdefault("conversation_create", {"id": "conv-1"})
    return MekoAdapter("http://meko.test/", "test-token", transport=transport)


class DefaultTransportTests(unittest.TestCase):
    def test_success_returns_status_and_body(self) -> None:
        class FakeResponse:
            status = 200

            def read(self):
                return b'{"ok": true}'

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with mock.patch.object(
            meko_adapter.urllib.request, "urlopen", return_value=FakeResponse()
        ) as urlopen:
            status, text = _default_http_transport("GET", "http://meko.test/x", {}, None)
        self.assertEqual((status, text), (200, '{"ok": true}'))
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 20)

    def test_http_error_becomes_runtime_error_with_body(self) -> None:
        error = urllib.error.HTTPError(
            "http://meko.test/x", 503, "unavailable", hdrs=None, fp=io.BytesIO(b"boom")
        )
        with mock.patch.object(meko_adapter.urllib.request, "urlopen", side_effect=error):
            with self.assertRaisesRegex(RuntimeError, "Meko HTTP 503.*boom"):
                _default_http_transport("POST", "http://meko.test/x", {}, b"{}")


class MekoRestTests(unittest.TestCase):
    def test_rest_error_status_raises(self) -> None:
        transport = FakeMekoTransport()
        transport.rest[("GET", "/datapacks?limit=100")] = (500, "server exploded")
        with self.assertRaisesRegex(RuntimeError, "Meko REST error 500"):
            make_adapter(transport).list_datapacks()

    def test_delete_datapack_and_empty_body(self) -> None:
        transport = FakeMekoTransport()
        transport.rest[("DELETE", "/datapacks/dp-9")] = (204, "")
        make_adapter(transport).delete_datapack("dp-9")
        self.assertIn(("DELETE", "http://meko.test/api/v1/datapacks/dp-9"), transport.calls)

    def test_get_datapack_found_and_missing(self) -> None:
        transport = FakeMekoTransport()
        transport.rest[("GET", "/datapacks/dp-1")] = (
            200,
            json.dumps({"data": {"datapack_id": "dp-1", "datapack_name": "Pack",
                                 "description": "d", "created_at": "2026-01-01T00:00:00Z"}}),
        )
        transport.rest[("GET", "/datapacks/nope")] = (404, "not found")
        adapter = make_adapter(transport)
        found = adapter.get_datapack("dp-1")
        self.assertIsNotNone(found)
        assert found is not None
        self.assertEqual((found.name, found.description), ("Pack", "d"))
        self.assertIsNone(adapter.get_datapack("nope"))

    def test_list_datapacks_items_and_bare_list_shapes(self) -> None:
        transport = FakeMekoTransport()
        adapter = make_adapter(transport)
        transport.rest[("GET", "/datapacks?limit=100")] = (
            200, json.dumps({"data": {"items": [{"datapack_id": "a", "name": "A"}]}}))
        self.assertEqual([dp.name for dp in adapter.list_datapacks()], ["A"])
        transport.rest[("GET", "/datapacks?limit=100")] = (
            200, json.dumps([{"datapack_id": "b", "datapack_name": "B"}]))
        self.assertEqual([dp.datapack_id for dp in adapter.list_datapacks()], ["b"])


class MekoMcpEnvelopeTests(unittest.TestCase):
    def adapter_returning(self, raw: tuple[int, str]) -> MekoAdapter:
        transport = FakeMekoTransport()
        transport.tools["anything"] = raw
        return MekoAdapter("http://meko.test", "test-token", transport=transport)

    def test_sse_framed_response_is_unwrapped(self) -> None:
        transport = FakeMekoTransport()
        transport.sse = True
        adapter = make_adapter(transport)
        self.assertEqual(adapter.create_conversation("dp", "a", "s", "t"), "conv-1")

    def test_plain_text_and_list_payloads_are_wrapped(self) -> None:
        adapter = self.adapter_returning((200, mcp_envelope("hello")))
        self.assertEqual(adapter._mcp("anything", {}), {"text": "hello"})
        adapter = self.adapter_returning((200, mcp_envelope([1, 2])))
        self.assertEqual(adapter._mcp("anything", {}), {"items": [1, 2]})

    def test_empty_content_returns_empty_dict(self) -> None:
        raw = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"content": []}})
        self.assertEqual(self.adapter_returning((200, raw))._mcp("anything", {}), {})

    def test_http_and_jsonrpc_errors_raise(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "Meko MCP HTTP 502"):
            self.adapter_returning((502, "bad gateway"))._mcp("anything", {})
        raw = json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": -32601}})
        with self.assertRaisesRegex(RuntimeError, "JSON-RPC error"):
            self.adapter_returning((200, raw))._mcp("anything", {})

    def test_tool_level_errors_raise(self) -> None:
        raw = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {
            "isError": True, "content": [{"type": "text", "text": '{"error": "nope"}'}]}})
        with self.assertRaisesRegex(RuntimeError, "MCP tool error"):
            self.adapter_returning((200, raw))._mcp("anything", {})
        with self.assertRaisesRegex(RuntimeError, "MCP tool error"):
            self.adapter_returning((200, mcp_envelope({"error": "denied"})))._mcp("anything", {})


class MekoKnowledgeTests(unittest.TestCase):
    def test_add_list_and_search_knowledge(self) -> None:
        transport = FakeMekoTransport()
        transport.tools["knowledgebase_upload_file"] = {"document_key": "doc-1"}
        transport.tools["knowledgebase_search"] = {"results": [
            {"document_id": "doc-1", "chunk_text": "parameterized SQL",
             "rerank_score": 0.91234, "metadata_filters": {"filename": "adr.md"}},
            {"document_id": "mem-1", "chunk_text": "private lesson",
             "metadata_filters": {"source": "memory"}},
        ]}
        adapter = make_adapter(transport)
        doc = adapter.add_knowledge("dp-1", "SQL ADR!", "Use parameterized SQL",
                                    doc_type="adr", tags=["sql"])
        self.assertEqual(doc.doc_id, "doc-1")
        self.assertEqual(adapter.list_knowledge("dp-1"), [doc])
        self.assertEqual(adapter.list_knowledge("other"), [])

        hits = adapter.search_knowledge("dp-1", "parameterized SQL")
        self.assertEqual(len(hits), 1)  # memory-sourced chunk is not knowledge
        self.assertEqual((hits[0].title, hits[0].score), ("adr.md", 0.9123))

    def test_search_knowledge_falls_back_to_session_cache(self) -> None:
        transport = FakeMekoTransport()
        transport.tools["knowledgebase_upload_file"] = {}
        transport.tools["knowledgebase_search"] = {"results": []}
        adapter = make_adapter(transport)
        adapter.add_knowledge("dp-1", "Timeout ADR", "Map TimeoutError to ERR_DB_TIMEOUT",
                              tags=["timeout"])
        hits = adapter.search_knowledge("dp-1", "timeout error")
        self.assertEqual([h.title for h in hits], ["Timeout ADR"])
        self.assertGreater(hits[0].score, 0)
        self.assertEqual(adapter.search_knowledge("dp-1", "unrelated zebra"), [])


class MekoMemoryTests(unittest.TestCase):
    def test_add_memory_generates_id_when_server_returns_none(self) -> None:
        transport = FakeMekoTransport()
        transport.tools["memory_add"] = {"results": []}
        mem = make_adapter(transport).add_memory("dp-1", "agent:a", "lesson body")
        self.assertTrue(mem.memory_id.startswith("mem-"))
        self.assertEqual(mem.title, "lesson body")

    def test_list_memories_private_shared_and_both(self) -> None:
        transport = FakeMekoTransport()

        def get_all(args):
            if args["promoted"]:
                return {"promoted_memories": [
                    {"id": "m2", "agent_id": "agent:b", "data": "shared lesson",
                     "promoted_to_kb_at": "2026-01-02T00:00:00Z"}]}
            return {"memories": [
                {"id": "m1", "agent_id": "agent:a", "data": "private lesson"}]}

        transport.tools["memory_get_all"] = get_all
        adapter = make_adapter(transport)
        both = adapter.list_memories("dp-1")
        self.assertEqual([(m.memory_id, m.status) for m in both],
                         [("m1", "private"), ("m2", "shared")])
        self.assertEqual(both[1].promoted_at, "2026-01-02T00:00:00Z")
        self.assertEqual([m.memory_id for m in adapter.list_memories("dp-1", "private")], ["m1"])
        self.assertEqual([m.memory_id for m in adapter.list_memories("dp-1", "shared")], ["m2"])

    def test_search_memories_all_scope_merges_and_filters(self) -> None:
        transport = FakeMekoTransport()
        transport.tools["knowledgebase_search"] = {"results": [
            {"id": "c1", "chunk_text": "shared SQL lesson", "rerank_score": 0.8,
             "metadata_filters": {"source": "memory", "memory_id": "m-shared",
                                  "agent_id": "agent:b"}},
            {"id": "c2", "chunk_text": "knowledge chunk",
             "metadata_filters": {"source": "knowledge"}},
        ]}
        transport.tools["memory_search"] = {"results": [
            {"id": "m-mine", "agent_id": "agent:a", "memory": "my SQL note", "score": 0.95},
            {"id": "m-theirs", "agent_id": "agent:z", "memory": "their note", "score": 0.99},
        ]}
        adapter = make_adapter(transport)
        hits = adapter.search_memories("dp-1", "SQL", scope="all", agent_id="agent:a")
        self.assertEqual([h.memory_id for h in hits], ["m-mine", "m-shared"])
        self.assertEqual([h.status for h in hits], ["private", "shared"])
        private = adapter.search_memories("dp-1", "SQL", scope="private", agent_id="agent:a")
        self.assertEqual([h.memory_id for h in private], ["m-mine"])

    def test_promote_unknown_memory_raises_key_error(self) -> None:
        transport = FakeMekoTransport()
        transport.tools["memory_promote"] = {"not_found_ids": ["ghost"]}
        with self.assertRaises(KeyError):
            make_adapter(transport).promote_memory("dp-1", "ghost", "qc:a")

    def test_promote_falls_back_when_shared_listing_lags(self) -> None:
        transport = FakeMekoTransport()
        transport.tools["memory_promote"] = {"inserted_ids": ["m1"], "not_found_ids": []}
        transport.tools["memory_get_all"] = {"promoted_memories": []}
        promoted = make_adapter(transport).promote_memory("dp-1", "m1", "qc:a", "verified")
        self.assertEqual(promoted.status, "shared")
        self.assertEqual((promoted.promoted_by, promoted.promotion_reason), ("qc:a", "verified"))


class MekoConversationTraceArtifactTests(unittest.TestCase):
    def test_conversation_turns_search_and_filter(self) -> None:
        transport = FakeMekoTransport()
        transport.tools["conversation_add_message"] = {"message_id": "turn-1"}
        adapter = make_adapter(transport)
        turn = adapter.add_conversation_turn(
            "dp-1", "conv-1", "agent:a", "fix SQL", "used parameterized SQL",
            reasoning="injection risk", plan=["patch"])
        self.assertEqual(turn.turn_id, "turn-1")
        adapter.add_conversation_turn("dp-1", "conv-1", "agent:b", "hi", "hello")
        self.assertEqual(len(adapter.search_conversations("dp-1")), 2)
        self.assertEqual(
            [t.agent_id for t in adapter.search_conversations("dp-1", agent_id="agent:b")],
            ["agent:b"])
        hits = adapter.search_conversations("dp-1", query="parameterized SQL")
        self.assertEqual([t.turn_id for t in hits], ["turn-1"])
        self.assertEqual(adapter.search_conversations("dp-1", query="zebra"), [])

    def test_decision_trace_persisted_as_artifact_and_listed(self) -> None:
        transport = FakeMekoTransport()
        seen = {}
        transport.tools["artifact_put"] = lambda args: seen.update(args) or {}
        adapter = make_adapter(transport)
        trace = adapter.record_decision_trace(
            "dp-1", "agent:a", "sess-1", "patch_sql", ["ADR-001"], ["m1"],
            "follow standard", 120, outcome="FIXED")
        self.assertTrue(seen["filename"].startswith("trace_trc-"))
        self.assertEqual(adapter.list_decision_traces("dp-1", session_id="sess-1"), [trace])
        self.assertEqual(adapter.list_decision_traces("dp-1", session_id="other"), [])
        self.assertEqual(adapter.list_decision_traces("dp-1"), [trace])

    def test_artifact_versions_hash_fallback_and_lookup(self) -> None:
        transport = FakeMekoTransport()
        transport.tools["artifact_put"] = {}  # server omits id/hash/created_at
        adapter = make_adapter(transport)
        first = adapter.put_artifact("dp-1", "patch.py", "patch", "v1", "agent:a",
                                     trace_id="trc-1")
        second = adapter.put_artifact("dp-1", "patch.py", "patch", "v2", "agent:a",
                                      trace_id="trc-1")
        self.assertEqual((first.version, second.version), (1, 2))
        self.assertEqual(first.content_hash, hashlib.sha256(b"v1").hexdigest())
        self.assertTrue(first.artifact_id.startswith("art-"))
        self.assertEqual(len(adapter.list_artifacts("dp-1", trace_id="trc-1")), 2)
        self.assertEqual(adapter.list_artifacts("dp-1", trace_id="nope"), [])
        self.assertEqual(adapter.get_artifact("dp-1", second.artifact_id), second)
        self.assertIsNone(adapter.get_artifact("dp-1", "missing"))


class LocalAdapterEdgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = LocalSQLiteAdapter(db_path=":memory:")
        self.dp = self.backend.create_datapack("pack", "desc")

    def tearDown(self) -> None:
        self.backend.close()

    def test_score_text_empty_and_no_overlap(self) -> None:
        self.assertEqual(score_text("", "anything"), 0.0)
        self.assertEqual(score_text("the and of", "anything"), 0.0)  # stopwords only
        self.assertEqual(score_text("zebra", "parameterized SQL"), 0.0)

    def test_missing_datapack_and_artifact(self) -> None:
        self.assertIsNone(self.backend.get_datapack("nope"))
        self.assertIsNone(self.backend.get_artifact(self.dp.datapack_id, "nope"))

    def test_search_all_scope_and_bad_scope(self) -> None:
        mine = self.backend.add_memory(self.dp.datapack_id, "agent:a",
                                       "parameterized SQL lesson", title="SQL")
        other = self.backend.add_memory(self.dp.datapack_id, "agent:b",
                                        "parameterized SQL other", title="SQL2")
        self.backend.promote_memory(self.dp.datapack_id, other.memory_id, "qc:a")
        hits = self.backend.search_memories(
            self.dp.datapack_id, "parameterized SQL", scope="all", agent_id="agent:a")
        self.assertEqual({h.memory_id for h in hits}, {mine.memory_id, other.memory_id})
        with self.assertRaisesRegex(ValueError, "Unsupported memory scope"):
            self.backend.search_memories(self.dp.datapack_id, "SQL", scope="everyone")

    def test_promote_missing_and_list_all_statuses(self) -> None:
        with self.assertRaises(KeyError):
            self.backend.promote_memory(self.dp.datapack_id, "ghost", "qc:a")
        self.backend.add_memory(self.dp.datapack_id, "agent:a", "lesson", title="L")
        self.assertEqual(len(self.backend.list_memories(self.dp.datapack_id)), 1)

    def test_conversation_reuse_traces_and_artifact_lookup(self) -> None:
        first = self.backend.create_conversation(self.dp.datapack_id, "agent:a", "s1", "One")
        again = self.backend.create_conversation(self.dp.datapack_id, "agent:a", "s1", "Dup")
        self.assertEqual(first, again)
        self.backend.add_conversation_turn(self.dp.datapack_id, first, "agent:a", "q", "a")
        self.assertEqual(
            len(self.backend.search_conversations(self.dp.datapack_id, agent_id="agent:a")), 1)
        trace = self.backend.record_decision_trace(
            self.dp.datapack_id, "agent:a", "s1", "act", [], [], "why", 10)
        self.assertEqual(
            self.backend.list_decision_traces(self.dp.datapack_id, session_id="s1"), [trace])
        art = self.backend.put_artifact(self.dp.datapack_id, "p.py", "patch", "x", "agent:a")
        self.assertEqual(self.backend.get_artifact(self.dp.datapack_id, art.artifact_id), art)
        self.assertEqual(len(self.backend.list_artifacts(self.dp.datapack_id)), 1)


class FactoryAndModelTests(unittest.TestCase):
    def test_meko_backend_constructed_without_network(self) -> None:
        backend = create_backend("meko", meko_url="http://meko.test",
                                 meko_api_key="test-token")
        self.assertIsInstance(backend, MekoAdapter)
        self.assertEqual(backend.base_url, "http://meko.test")

    def test_unknown_backend_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "Unsupported backend"):
            create_backend("carrier-pigeon")

    def test_estimate_tokens_empty(self) -> None:
        self.assertEqual(estimate_tokens(""), 0)
        self.assertGreaterEqual(estimate_tokens("abcd"), 1)


class DashboardEdgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = LocalSQLiteAdapter(db_path=":memory:")
        self.dp = self.backend.create_datapack("empty-pack", "no memories yet")

    def tearDown(self) -> None:
        self.backend.close()

    def test_empty_dashboard_prompts_for_benchmark_and_promotions(self) -> None:
        html_doc = render_dashboard_html(self.backend, self.dp.datapack_id)
        self.assertIn("to generate benchmark metrics", html_doc)
        self.assertIn("No pending private memories", html_doc)
        self.assertIn("No memories promoted yet", html_doc)

    def test_export_snapshot_writes_offline_html(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            out = export_dashboard_snapshot(
                self.backend, self.dp.datapack_id, str(Path(tmp) / "snap" / "index.html"))
            content = Path(out).read_text(encoding="utf-8")
        self.assertIn("Gamelan Memory", content)
        self.assertNotIn("https://cdn", content)

    def test_unknown_routes_and_bad_promote_return_json_errors(self) -> None:
        server = create_dashboard_server(self.backend, self.dp.datapack_id,
                                         host="127.0.0.1", port=0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/nope", timeout=5)
            self.assertEqual(ctx.exception.code, 404)

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/unknown", data=b"{}", method="POST")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 404)

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/promote",
                data=json.dumps({"memory_id": "ghost"}).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 400)
            self.assertIn("error", json.loads(ctx.exception.read().decode("utf-8")))
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
