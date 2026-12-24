"""Mock-transport tests for the live benchmark (no network, no Meko, no LLM)."""
import json
import unittest

from gamelan_memory.live_benchmark import (
    HANDBOOK, TASKS, check_standard, run_live_benchmark,
)
from gamelan_memory.live_llm_demo import LlmClient, McpClient

GOOD = {
    "SEC-SQL-001": "def f(conn, x):\n    return conn.execute('SELECT * FROM t WHERE id = ?', (x,)).fetchall()",
    "ERR-002": "def f(x):\n    if x < 0:\n        raise ValueError('bad')\n    return x",
    "LOG-003": "import logging\nlogger = logging.getLogger(__name__)\ndef f():\n    logger.info('done')",
    "TIME-004": "from datetime import datetime, timezone\ndef f():\n    return datetime.now(timezone.utc)",
}
BAD = {
    "SEC-SQL-001": "def f(conn, x):\n    return conn.execute(f'SELECT * FROM t WHERE id = {x}')",
    "ERR-002": "def f(x):\n    if x < 0:\n        return None\n    return x",
    "LOG-003": "def f():\n    print('done')",
    "TIME-004": "from datetime import datetime\ndef f():\n    return datetime.utcnow()",
}


class CheckerTests(unittest.TestCase):
    def test_good_and_bad_per_standard(self):
        for std, code in GOOD.items():
            self.assertTrue(check_standard(std, code), std)
        for std, code in BAD.items():
            self.assertFalse(check_standard(std, code), std)

    def test_twenty_tasks_four_standards(self):
        self.assertEqual(len(TASKS), 20)
        self.assertEqual(len({t[1] for t in TASKS}), 4)
        self.assertGreater(len(HANDBOOK), 4000)


def fake_mcp_transport(method, url, headers, body):
    payload = json.loads(body)
    rpc = payload["method"]
    if rpc == "initialize":
        result = {"serverInfo": {"name": "Meko", "version": "test"}}
    elif rpc == "tools/call":
        name = payload["params"]["name"]
        args = payload["params"]["arguments"]
        if name == "conversation_create":
            inner = {"id": "conv-1"}
        elif name == "datapack_create":
            inner = {"datapack_id": "dp-1"}
        elif name == "memory_add":
            inner = {"results": [{"id": f"mem-{args['metadata']['title']}"}]}
        elif name == "memory_promote":
            inner = {"inserted_ids": args["memory_ids"]}
        elif name == "knowledgebase_search":
            inner = {"results": [{"chunk_text": "standard text",
                                  "metadata_filters": {"source": "memory"}}]}
        else:
            inner = {}
        result = {"content": [{"type": "text", "text": json.dumps(inner)}]}
    else:
        result = {}
    return 200, json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": result})


def fake_llm_transport(method, url, headers, body):
    payload = json.loads(body)
    messages = payload["messages"]
    has_tool_result = any(m["role"] == "tool" for m in messages)
    if payload.get("tools") and not has_tool_result:
        message = {"role": "assistant", "content": None, "tool_calls": [{
            "id": "call-1", "type": "function",
            "function": {"name": "search_shared_memory",
                         "arguments": json.dumps({"query": "standard"})},
        }]}
        usage = {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}
    else:
        # Answer with the good snippet for whichever task family is asked.
        text = messages[-1]["content"] if messages[-1]["role"] == "user" else ""
        code = GOOD["SEC-SQL-001"]
        message = {"role": "assistant", "content": code}
        usage = {"prompt_tokens": 50, "completion_tokens": 30, "total_tokens": 80}
    return 200, json.dumps({"choices": [{"message": message}], "usage": usage})


class LiveBenchmarkMockTests(unittest.TestCase):
    def test_both_arms_measured_with_real_usage_shape(self):
        mcp = McpClient("http://meko.test", transport=fake_mcp_transport)
        llm = LlmClient("http://llm.test/v1", "", "mock-model",
                        transport=fake_llm_transport)
        result = run_live_benchmark(mcp, llm, tasks=TASKS[:2])
        self.assertEqual(result["baseline"]["tasks_completed"], 2)
        self.assertEqual(result["shared"]["tasks_completed"], 2)
        self.assertEqual(result["baseline"]["total_tokens"], 160)
        # shared arm pays the extra tool turn: 120 + 80 per task
        self.assertEqual(result["shared"]["total_tokens"], 400)
        self.assertTrue(all(r["searched_shared_memory"]
                            for r in result["rows"] if r["condition"] == "shared"))
        self.assertEqual(result["failures"], [])


if __name__ == "__main__":
    unittest.main()
