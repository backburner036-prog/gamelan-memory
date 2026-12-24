"""Tests for the offline Nusantara Gamelan web dashboard and live promote API."""

from __future__ import annotations

import json
import threading
import unittest
import urllib.request

from gamelan_memory.benchmark import run_benchmark
from gamelan_memory.dashboard import create_dashboard_server, render_dashboard_html
from gamelan_memory.demo import run_demo
from gamelan_memory.local_adapter import LocalSQLiteAdapter


class TestDashboard(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = LocalSQLiteAdapter(db_path=":memory:")
        self.demo_res = run_demo(self.backend)
        self.dp_id = self.demo_res["datapack"]["datapack_id"]
        self.bench = run_benchmark(output_dir="/tmp/gamelan_test_bench")

    def tearDown(self) -> None:
        self.backend.close()

    def test_rendered_html_is_offline_and_contains_sections(self) -> None:
        html_doc = render_dashboard_html(self.backend, self.dp_id, benchmark_data=self.bench)
        self.assertIn("Gamelan Memory", html_doc)
        self.assertIn("Promotion Queue (PRIVATE)", html_doc)
        self.assertIn("Decision Trace Replay", html_doc)
        self.assertIn("<svg", html_doc)
        # Verify no external CDN dependencies
        self.assertNotIn("https://cdn", html_doc)
        self.assertNotIn("http://cdn", html_doc)
        self.assertNotIn("fonts.googleapis.com", html_doc)

    def test_live_http_endpoints_and_promote_action(self) -> None:
        server = create_dashboard_server(
            self.backend, self.dp_id, benchmark_data=self.bench, host="127.0.0.1", port=0
        )
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                body = resp.read().decode("utf-8")
                self.assertIn("Gamelan Memory", body)

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as resp:
                state = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(len(state["private_memories"]), 1)
                self.assertEqual(len(state["shared_memories"]), 1)
                pending_id = state["private_memories"][0]["memory_id"]

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/promote",
                data=json.dumps(
                    {"memory_id": pending_id, "reviewer_id": "human:test", "reason": "Approved in test"}
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                promoted = json.loads(resp.read().decode("utf-8"))["promoted"]
                self.assertEqual(promoted["status"], "shared")

            self.assertEqual(len(self.backend.list_memories(self.dp_id, status="private")), 0)
            self.assertEqual(len(self.backend.list_memories(self.dp_id, status="shared")), 2)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
