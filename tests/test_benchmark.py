"""Tests for the 20-task coding-standard benchmark harness."""

from __future__ import annotations

import csv
import json
import os
import tempfile
import unittest

from gamelan_memory.benchmark import build_benchmark_tasks, run_benchmark


class TestBenchmark(unittest.TestCase):
    def test_benchmark_has_20_tasks(self) -> None:
        tasks = build_benchmark_tasks()
        self.assertEqual(len(tasks), 20)

    def test_benchmark_runs_and_writes_json_and_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rep = run_benchmark(output_dir=tmp)
            comp = rep["comparison"]
            self.assertEqual(comp["repeat_mistake_rate_baseline"], 1.0)
            self.assertEqual(comp["repeat_mistake_rate_shared_memory"], 0.0)
            self.assertEqual(comp["violations_baseline"], 20)
            self.assertEqual(comp["violations_shared_memory"], 5)
            self.assertGreater(comp["token_savings_pct"], 40.0)

            json_path = os.path.join(tmp, "benchmark_results.json")
            csv_path = os.path.join(tmp, "benchmark_results.csv")
            self.assertTrue(os.path.exists(json_path))
            self.assertTrue(os.path.exists(csv_path))

            with open(json_path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            self.assertEqual(len(loaded["rows"]), 40)

            with open(csv_path, "r", encoding="utf-8") as fh:
                csv_rows = list(csv.DictReader(fh))
            self.assertEqual(len(csv_rows), 40)


if __name__ == "__main__":
    unittest.main()
