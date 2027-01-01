"""CLI and live-demo/benchmark edge tests.

The CLI runs against a temporary working directory; LLM and Meko are
mocked at the transport boundary. No network, no API keys.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import runpy
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from gamelan_memory import cli, live_benchmark, live_llm_demo
from gamelan_memory.cli import _load_benchmark, main
from gamelan_memory.demo import run_demo
from gamelan_memory.live_benchmark import check_standard
from gamelan_memory.live_llm_demo import LlmClient, McpClient, run_llm_session
from gamelan_memory.local_adapter import LocalSQLiteAdapter


class CliTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._cwd = os.getcwd()
        os.chdir(self._tmp.name)

    def tearDown(self) -> None:
        os.chdir(self._cwd)
        self._tmp.cleanup()

    def run_cli(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()


class CliDemoBenchmarkTests(CliTestCase):
    def test_load_benchmark_missing_and_present(self) -> None:
        self.assertEqual(_load_benchmark("results/nope.json"), {})
        Path("bench.json").write_text('{"comparison": {"a": 1}}', encoding="utf-8")
        self.assertEqual(_load_benchmark("bench.json"), {"comparison": {"a": 1}})

    def test_demo_local_replaces_stale_db_and_prints_gate(self) -> None:
        Path("demo.db").write_bytes(b"stale")
        code, out, _ = self.run_cli(
            ["demo", "--db", "demo.db", "--output", "results/demo.json"])
        self.assertEqual(code, 0)
        self.assertIn("Promotion Gate", out)
        self.assertIn("Fresh Agent (S2)", out)
        saved = json.loads(Path("results/demo.json").read_text(encoding="utf-8"))
        self.assertTrue(saved["gate_verification"]["gate_enforced"])

    def test_demo_meko_backend_uses_factory_without_db_file(self) -> None:
        backend = LocalSQLiteAdapter(db_path=":memory:")
        self.addCleanup(backend.close)
        with mock.patch.object(cli, "create_backend", return_value=backend) as factory:
            code, out, _ = self.run_cli(
                ["demo", "--backend", "meko", "--output", "results/meko.json"])
        self.assertEqual(code, 0)
        factory.assert_called_once_with("meko", db_path="gamelan_memory.db")
        self.assertIn("Backend", out)

    def test_benchmark_command_prints_comparison(self) -> None:
        report = {"comparison": {"violations_baseline": 20, "violations_shared_memory": 0}}
        with mock.patch.object(cli, "run_benchmark", return_value=report) as bench:
            code, out, _ = self.run_cli(["benchmark", "--output-dir", "out"])
        self.assertEqual(code, 0)
        bench.assert_called_once_with(output_dir="out")
        self.assertIn('"violations_baseline": 20', out)
        self.assertIn("out/benchmark_results.json", out)

    def test_escaping_path_is_rejected_before_any_work(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                main(["demo", "--output", "../evil.json"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("..", err.getvalue())


class CliReplayUiTests(CliTestCase):
    def seed_db(self) -> None:
        backend = LocalSQLiteAdapter(db_path="seed.db")
        try:
            run_demo(backend)
        finally:
            backend.close()

    def test_replay_without_datapacks_exits_1(self) -> None:
        code, _, err = self.run_cli(["replay", "--db", "empty.db"])
        self.assertEqual(code, 1)
        self.assertIn("No datapacks found", err)

    def test_replay_prints_decision_traces(self) -> None:
        self.seed_db()
        code, out, _ = self.run_cli(["replay", "--db", "seed.db"])
        self.assertEqual(code, 0)
        self.assertIn("Decision Trace Replay", out)
        self.assertIn("Reason:", out)

    def test_ui_export_bootstraps_demo_and_benchmark_when_missing(self) -> None:
        report = {"comparison": {"violations_baseline": 1}}
        with mock.patch.object(cli, "run_benchmark", return_value=report):
            code, out, _ = self.run_cli(
                ["ui", "--db", "fresh.db", "--export-html", "snap/index.html"])
        self.assertEqual(code, 0)
        self.assertIn("Exported offline dashboard snapshot", out)
        self.assertIn("Gamelan Memory", Path("snap/index.html").read_text(encoding="utf-8"))

    def test_ui_export_reuses_existing_db_and_benchmark(self) -> None:
        self.seed_db()
        Path("bench.json").write_text('{"comparison": {"a": 1}}', encoding="utf-8")
        code, _, _ = self.run_cli(
            ["ui", "--db", "seed.db", "--benchmark-json", "bench.json",
             "--export-html", "snap.html"])
        self.assertEqual(code, 0)
        self.assertTrue(Path("snap.html").exists())

    def test_ui_serve_stops_cleanly_on_keyboard_interrupt(self) -> None:
        self.seed_db()
        Path("bench.json").write_text('{"comparison": {"a": 1}}', encoding="utf-8")
        server = mock.Mock()
        server.serve_forever.side_effect = KeyboardInterrupt
        with mock.patch.object(cli, "create_dashboard_server", return_value=server):
            code, out, _ = self.run_cli(
                ["ui", "--db", "seed.db", "--benchmark-json", "bench.json", "--port", "9999"])
        self.assertEqual(code, 0)
        self.assertIn("http://127.0.0.1:9999", out)
        server.server_close.assert_called_once_with()


class ModuleEntrypointTests(CliTestCase):
    def test_package_main_delegates_to_cli(self) -> None:
        with mock.patch("gamelan_memory.cli.main", return_value=0):
            with self.assertRaises(SystemExit) as ctx:
                runpy.run_module("gamelan_memory.__main__", run_name="__main__")
        self.assertEqual(ctx.exception.code, 0)

    def test_benchmark_module_main(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            runpy.run_module("gamelan_memory.benchmark", run_name="__main__")
        self.assertIn("violations", out.getvalue())
        self.assertTrue(Path("results/benchmark_results.json").exists())

    def test_demo_module_main(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            runpy.run_module("gamelan_memory.demo", run_name="__main__")
        self.assertIn("gate_enforced", out.getvalue())


def rpc_result(payload) -> str:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return json.dumps({"jsonrpc": "2.0", "id": 1,
                       "result": {"content": [{"type": "text", "text": text}]}})


class LiveTransportTests(unittest.TestCase):
    def test_default_transport_success_and_http_error_status(self) -> None:
        class FakeResponse:
            status = 200

            def read(self):
                return b"{}"

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with mock.patch.object(live_llm_demo.urllib.request, "urlopen",
                               return_value=FakeResponse()):
            self.assertEqual(
                live_llm_demo._default_transport("GET", "http://x.test", {}, None),
                (200, "{}"))
        error = urllib.error.HTTPError("http://x.test", 429, "slow", None, io.BytesIO(b"wait"))
        with mock.patch.object(live_llm_demo.urllib.request, "urlopen", side_effect=error):
            self.assertEqual(
                live_llm_demo._default_transport("GET", "http://x.test", {}, None),
                (429, "wait"))

    def test_parse_rpc_sse_and_plain(self) -> None:
        self.assertEqual(live_llm_demo._parse_rpc('data: {"a": 1}\n\n'), {"a": 1})
        self.assertEqual(live_llm_demo._parse_rpc('{"a": 2}'), {"a": 2})


class McpClientTests(unittest.TestCase):
    def test_url_normalization_and_auth_session_headers(self) -> None:
        seen = {}

        def transport(method, url, headers, body):
            seen.update(url=url, headers=headers)
            return 200, rpc_result({"ok": True})

        client = McpClient("http://meko.test/mcp/", "test-token", transport=transport)
        client.session_id = "sess-1"
        self.assertEqual(client.call_tool("anything", {}), {"ok": True})
        self.assertEqual(seen["url"], "http://meko.test/mcp")
        self.assertEqual(seen["headers"]["Authorization"], "Bearer test-token")
        self.assertEqual(seen["headers"]["Mcp-Session-Id"], "sess-1")

    def test_initialize_swallows_notification_failure(self) -> None:
        def transport(method, url, headers, body):
            rpc = json.loads(body)["method"]
            if rpc == "notifications/initialized":
                raise ConnectionError("no notification support")
            return 200, json.dumps({"jsonrpc": "2.0", "id": 1,
                                    "result": {"serverInfo": {"name": "fake"}}})

        client = McpClient("http://meko.test", transport=transport)
        self.assertEqual(client.initialize()["serverInfo"]["name"], "fake")

    def test_rpc_http_and_error_envelope_raise(self) -> None:
        client = McpClient("http://meko.test",
                           transport=lambda *a: (500, "down"))
        with self.assertRaisesRegex(RuntimeError, "MCP HTTP 500"):
            client.list_tools()
        client = McpClient(
            "http://meko.test",
            transport=lambda *a: (200, json.dumps({"error": {"code": -1}})))
        with self.assertRaisesRegex(RuntimeError, "MCP JSON-RPC error"):
            client.list_tools()

    def test_call_tool_payload_shapes_and_errors(self) -> None:
        cases = [
            (rpc_result("plain"), {"text": "plain"}),
            (rpc_result([1]), {"items": [1]}),
            (json.dumps({"result": {"content": []}}), {}),
        ]
        for raw, expected in cases:
            client = McpClient("http://meko.test", transport=lambda *a, r=raw: (200, r))
            self.assertEqual(client.call_tool("t", {}), expected)
        client = McpClient("http://meko.test",
                           transport=lambda *a: (200, rpc_result({"error": "denied"})))
        with self.assertRaisesRegex(RuntimeError, "MCP tool error"):
            client.call_tool("t", {})


class LlmClientTests(unittest.TestCase):
    def test_chat_sends_tools_and_auth(self) -> None:
        seen = {}

        def transport(method, url, headers, body):
            seen.update(url=url, headers=headers, payload=json.loads(body))
            return 200, json.dumps({"choices": [{"message": {"content": "hi"}}]})

        llm = LlmClient("http://llm.test/v1/", "test-token", "model-x", transport=transport)
        resp = llm.chat([{"role": "user", "content": "hi"}], tools=[{"type": "function"}])
        self.assertEqual(resp["choices"][0]["message"]["content"], "hi")
        self.assertEqual(seen["url"], "http://llm.test/v1/chat/completions")
        self.assertEqual(seen["headers"]["Authorization"], "Bearer test-token")
        self.assertIn("tools", seen["payload"])

    def test_client_error_raises_without_retry(self) -> None:
        calls = []

        def transport(*args):
            calls.append(1)
            return 400, "bad request"

        llm = LlmClient("http://llm.test", "", "m", transport=transport)
        with self.assertRaisesRegex(RuntimeError, "LLM HTTP 400"):
            llm.chat([])
        self.assertEqual(len(calls), 1)

    def test_server_error_then_success_retries(self) -> None:
        responses = [(503, "busy"), (200, json.dumps({"choices": []}))]
        llm = LlmClient("http://llm.test", "", "m",
                        transport=lambda *a: responses.pop(0))
        with mock.patch.object(live_llm_demo.time, "sleep") as sleep:
            self.assertEqual(llm.chat([]), {"choices": []})
        sleep.assert_called_once_with(2)

    def test_connection_failures_exhaust_retries(self) -> None:
        def transport(*args):
            raise ConnectionError("dropped")

        llm = LlmClient("http://llm.test", "", "m", transport=transport)
        with mock.patch.object(live_llm_demo.time, "sleep"):
            with self.assertRaisesRegex(RuntimeError, "failed after 3 attempts"):
                llm.chat([])


class LlmSessionTests(unittest.TestCase):
    def test_bad_tool_arguments_become_empty_dict(self) -> None:
        turns = [
            {"choices": [{"message": {"content": None, "tool_calls": [{
                "id": "c1", "function": {"name": "search", "arguments": "not json"}}]}}],
             "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}},
            {"choices": [{"message": {"content": "done"}}], "usage": {}},
        ]
        llm = mock.Mock()
        llm.chat.side_effect = turns
        result = run_llm_session(llm, "sys", "user", [], lambda n, a: {"args": a})
        self.assertEqual(result["final_text"], "done")
        self.assertEqual(result["tool_events"][0]["arguments"], {})
        self.assertEqual(result["usage"]["total_tokens"], 5)

    def test_max_turns_without_final_text(self) -> None:
        llm = mock.Mock()
        llm.chat.return_value = {"choices": [{"message": {"content": None, "tool_calls": [{
            "id": "c1", "function": {"name": "loop", "arguments": "{}"}}]}}]}
        result = run_llm_session(llm, "sys", "user", [], lambda n, a: {}, max_turns=2)
        self.assertEqual(result["final_text"], "")
        self.assertEqual(len(result["tool_events"]), 2)


class FakeLiveMeko:
    """Stateful MCP fake: shared search only sees promoted memory."""

    def __init__(self) -> None:
        self.promoted = False

    def transport(self, method, url, headers, body):
        payload = json.loads(body)
        rpc = payload["method"]
        if rpc == "initialize":
            result = {"serverInfo": {"name": "fake"}}
        elif rpc == "tools/list":
            result = {"tools": [{"name": "memory_add"}]}
        elif rpc == "tools/call":
            name = payload["params"]["name"]
            if name == "datapack_create":
                out = {"data": {"datapack_id": "dp-1"}}
            elif name == "conversation_create":
                out = {"id": "conv-1"}
            elif name == "memory_add":
                out = {"results": [{"id": "mem-1"}]}
            elif name == "memory_promote":
                self.promoted = True
                out = {"promoted_ids": ["mem-1"]}
            elif name == "knowledgebase_search":
                out = {"results": [{
                    "chunk_text": "SEC-SQL-001 parameterized",
                    "metadata_filters": {"source": "memory"}}]} if self.promoted \
                    else {"results": []}
            else:
                out = {}
            result = {"content": [{"type": "text", "text": json.dumps(out)}]}
        else:
            result = {}
        return 200, json.dumps({"jsonrpc": "2.0", "id": payload["id"], "result": result})


def scripted_llm(script: list[list[str]]):
    """LLM fake consuming one list of tool names per session, then final code."""
    state = {"session": 0, "step": 0}

    def transport(method, url, headers, body):
        payload = json.loads(body)
        if payload["messages"][-1]["role"] == "user":
            if state["step"] > 0:
                state["session"] += 1
            state["step"] = 0
        tools = script[state["session"]] if state["session"] < len(script) else []
        if state["step"] < len(tools):
            name = tools[state["step"]]
            state["step"] += 1
            msg = {"role": "assistant", "content": None, "tool_calls": [{
                "id": f"c{state['step']}", "type": "function",
                "function": {"name": name, "arguments": json.dumps(
                    {"query": "sql", "text": "SEC-SQL-001 lesson"})}}]}
        else:
            msg = {"role": "assistant", "content":
                   "return conn.execute('SELECT * FROM t WHERE id = ?', (x,))"}
        return 200, json.dumps({"choices": [{"message": msg}], "usage": {}})

    return transport


class LiveDemoFlowTests(unittest.TestCase):
    def run_demo_with(self, script):
        meko = FakeLiveMeko()
        mcp = McpClient("http://meko.test", transport=meko.transport)
        llm = LlmClient("http://llm.test", "", "fake", transport=scripted_llm(script))
        return live_llm_demo.run_live_demo(mcp, llm)

    def test_unknown_tools_are_reported_back_to_llm(self) -> None:
        transcript = self.run_demo_with([
            ["bogus_tool", "search_shared_memory", "write_private_memory"],
            ["bogus_tool", "search_shared_memory"],
        ])
        self.assertTrue(transcript["gate_enforced"])
        errors = [e["result"].get("error") for e in transcript["session_a"]["tool_events"]]
        self.assertIn("unknown tool bogus_tool", errors)
        errors_b = [e["result"].get("error") for e in transcript["session_b"]["tool_events"]]
        self.assertIn("unknown tool bogus_tool", errors_b)

    def test_session_a_without_private_memory_fails_loudly(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "did not write a private memory"):
            self.run_demo_with([["search_shared_memory"]])

    def test_main_writes_transcript_and_prints_summary(self) -> None:
        transcript = {"gate_enforced": True, "shared_hits_before_promotion": 0,
                      "shared_hits_after_promotion": 1, "session_b_checks": {"ok": True}}
        with tempfile.TemporaryDirectory() as tmp:
            out_path = str(Path(tmp) / "live.json")
            env = {"MEKO_URL": "http://meko.test", "MEKO_API_KEY": "test-token",
                   "LLM_BASE_URL": "http://llm.test", "LLM_API_KEY": "test-token",
                   "LLM_MODEL": "fake", "LIVE_LLM_OUTPUT": out_path}
            stdout = io.StringIO()
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(live_llm_demo, "run_live_demo",
                                      return_value=transcript), \
                    contextlib.redirect_stdout(stdout):
                live_llm_demo.main()
            self.assertEqual(json.loads(Path(out_path).read_text(encoding="utf-8")),
                             transcript)
        self.assertIn('"gate_enforced": true', stdout.getvalue())


class LiveBenchmarkEdgeTests(unittest.TestCase):
    def test_unknown_standard_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown standard"):
            check_standard("NOPE-999", "code")

    def test_task_failures_are_recorded_not_raised(self) -> None:
        meko = FakeLiveMeko()
        mcp = McpClient("http://meko.test", transport=meko.transport)
        llm = LlmClient("http://llm.test", "", "fake",
                        transport=lambda *a: (400, "bad request"))
        with mock.patch.object(live_benchmark.time, "sleep") as sleep:
            result = live_benchmark.run_live_benchmark(
                mcp, llm, tasks=live_benchmark.TASKS[:1], pace_s=0.25)
        self.assertEqual(len(result["failures"]), 2)  # baseline + shared
        self.assertEqual(result["baseline"]["tasks_completed"], 0)
        self.assertEqual(sleep.call_count, 2)

    def test_main_writes_result_and_prints_summary(self) -> None:
        result = {"baseline": {"tasks_completed": 1}, "shared": {"tasks_completed": 1},
                  "token_saving_pct": 10.0, "failures": []}
        with tempfile.TemporaryDirectory() as tmp:
            out_path = str(Path(tmp) / "bench.json")
            env = {"MEKO_URL": "http://meko.test", "MEKO_API_KEY": "test-token",
                   "LLM_BASE_URL": "http://llm.test", "LLM_API_KEY": "test-token",
                   "LLM_MODEL": "fake", "BENCH_PACE_S": "0",
                   "LIVE_BENCH_OUTPUT": out_path}
            stdout = io.StringIO()
            with mock.patch.dict(os.environ, env), \
                    mock.patch.object(live_benchmark, "run_live_benchmark",
                                      return_value=result), \
                    contextlib.redirect_stdout(stdout):
                live_benchmark.main()
            self.assertEqual(json.loads(Path(out_path).read_text(encoding="utf-8")), result)
        self.assertIn('"token_saving_pct": 10.0', stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
