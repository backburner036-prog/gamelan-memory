import json
import unittest

from gamelan_memory.live_llm_demo import LlmClient, McpClient, run_live_demo


class FakeMeko:
    """In-memory MCP transport: private memory invisible until promoted."""

    def __init__(self):
        self.promoted = False
        self.calls = []

    def transport(self, method, url, headers, body):
        payload = json.loads(body)
        rpc_method = payload["method"]
        if rpc_method == "initialize":
            result = {"serverInfo": {"name": "fake-meko", "version": "0"}}
        elif rpc_method == "notifications/initialized":
            result = {}
        elif rpc_method == "tools/list":
            result = {"tools": [{"name": n} for n in (
                "datapack_create", "conversation_create", "knowledgebase_search",
                "memory_add", "memory_promote")]}
        elif rpc_method == "tools/call":
            name = payload["params"]["name"]
            self.calls.append(name)
            if name == "datapack_create":
                out = {"datapack_id": "dp-1"}
            elif name == "conversation_create":
                out = {"id": f"conv-{len(self.calls)}"}
            elif name == "memory_add":
                out = {"results": [{"id": "mem-1"}]}
            elif name == "memory_promote":
                self.promoted = True
                out = {"promoted_ids": ["mem-1"]}
            elif name == "knowledgebase_search":
                out = {"results": [{
                    "chunk_text": "SEC-SQL-001 parameterized queries",
                    "metadata_filters": {"source": "memory"},
                }]} if self.promoted else {"results": []}
            else:
                out = {}
            result = {"content": [{"type": "text", "text": json.dumps(out)}]}
        else:
            result = {}
        return 200, json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": result})


def fake_llm_transport_factory():
    """Scripted LLM: search -> (write) -> final code, per session."""
    state = {"turn": 0}

    def transport(method, url, headers, body):
        payload = json.loads(body)
        tool_names = [t["function"]["name"] for t in payload.get("tools", [])]
        last = payload["messages"][-1]
        state["turn"] += 1
        if last["role"] == "user":
            msg = {"role": "assistant", "content": None, "tool_calls": [{
                "id": "c1", "type": "function",
                "function": {"name": "search_shared_memory",
                             "arguments": json.dumps({"query": "sql standard"})}}]}
        elif "write_private_memory" in tool_names and state["turn"] % 3 == 2:
            msg = {"role": "assistant", "content": None, "tool_calls": [{
                "id": "c2", "type": "function",
                "function": {"name": "write_private_memory",
                             "arguments": json.dumps({"text": "SEC-SQL-001 lesson"})}}]}
        else:
            msg = {"role": "assistant", "content": (
                "def get_product_reviews(conn, product_id):\n"
                "    return conn.execute(\n"
                "        'SELECT * FROM reviews WHERE product_id = ?',\n"
                "        (product_id,)).fetchall()\n"
                "Applied SEC-SQL-001 parameterized queries.")}
        return 200, json.dumps({
            "choices": [{"message": msg}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        })

    return transport


class LiveLlmDemoTest(unittest.TestCase):
    def test_gate_and_fresh_session_reuse(self):
        meko = FakeMeko()
        mcp = McpClient("http://127.0.0.1:7777", transport=meko.transport)
        llm = LlmClient("https://example.invalid/v1", "", "fake-model",
                        transport=fake_llm_transport_factory())
        transcript = run_live_demo(mcp, llm)
        self.assertTrue(transcript["gate_enforced"])
        self.assertEqual(transcript["shared_hits_before_promotion"], 0)
        self.assertEqual(transcript["shared_hits_after_promotion"], 1)
        self.assertTrue(transcript["session_b_checks"]["searched_shared_memory"])
        self.assertTrue(transcript["session_b_checks"]["uses_parameterized_query"])
        self.assertTrue(transcript["session_b_checks"]["no_fstring_sql"])
        self.assertIn("memory_promote", meko.calls)


if __name__ == "__main__":
    unittest.main()
