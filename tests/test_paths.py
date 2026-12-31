"""Tests for CLI path validation (S8707), SQLite URI safety (S8706),
and sqlite3.Row conversion (S6663)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from gamelan_memory.benchmark import run_benchmark
from gamelan_memory.cli import _load_benchmark, main
from gamelan_memory.dashboard import export_dashboard_snapshot
from gamelan_memory.demo import run_demo
from gamelan_memory.local_adapter import LocalSQLiteAdapter
from gamelan_memory.paths import resolve_safe_path


def _outside_path() -> Path:
    """Return an absolute path outside both cwd and the temp directory."""
    bases = (Path.cwd().resolve(), Path(tempfile.gettempdir()).resolve())
    for candidate in (Path("/etc/passwd"), Path("/usr/bin"), Path.home() / "escape.txt"):
        resolved = candidate.resolve()
        if not any(resolved.is_relative_to(base) for base in bases):
            return resolved
    raise unittest.SkipTest("no path outside cwd/temp available on this system")


class TestResolveSafePath(unittest.TestCase):
    def test_relative_path_inside_cwd_is_allowed(self) -> None:
        resolved = resolve_safe_path("results/benchmark_results.json")
        self.assertTrue(resolved.is_relative_to(Path.cwd().resolve()))

    def test_absolute_temp_path_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            resolved = resolve_safe_path(os.path.join(tmp, "out.json"))
            self.assertEqual(resolved.parent, Path(tmp).resolve())

    def test_dotdot_traversal_is_rejected(self) -> None:
        for bad in ("../escape.json", "results/../../escape.json", ".."):
            with self.assertRaises(ValueError, msg=bad):
                resolve_safe_path(bad)

    def test_absolute_path_outside_allowed_roots_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            resolve_safe_path(str(_outside_path()))

    def test_symlink_escape_is_rejected(self) -> None:
        outside = _outside_path()
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "link"
            try:
                link.symlink_to(outside.parent, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("symlinks not available")
            with self.assertRaises(ValueError):
                resolve_safe_path(str(link / outside.name))

    def test_empty_and_nul_paths_are_rejected(self) -> None:
        for bad in ("", "a\x00b"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                resolve_safe_path(bad)


class TestSinksRejectTraversal(unittest.TestCase):
    def test_benchmark_output_dir_traversal_rejected(self) -> None:
        with self.assertRaises(ValueError):
            run_benchmark(output_dir="../escape")

    def test_demo_output_traversal_rejected(self) -> None:
        backend = LocalSQLiteAdapter(db_path=":memory:")
        try:
            with self.assertRaises(ValueError):
                run_demo(backend, output_json_path="../escape.json")
        finally:
            backend.close()

    def test_dashboard_export_traversal_rejected(self) -> None:
        backend = LocalSQLiteAdapter(db_path=":memory:")
        try:
            dp = backend.create_datapack("pack")
            with self.assertRaises(ValueError):
                export_dashboard_snapshot(backend, dp.datapack_id, "../escape.html")
        finally:
            backend.close()

    def test_load_benchmark_traversal_rejected(self) -> None:
        with self.assertRaises(ValueError):
            _load_benchmark("../benchmark_results.json")

    def test_cli_rejects_traversal_with_clean_error(self) -> None:
        with self.assertRaises(SystemExit) as ctx:
            main(["benchmark", "--output-dir", "../escape"])
        self.assertEqual(ctx.exception.code, 2)

    def test_cli_demo_and_benchmark_still_work_in_temp_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "demo.db")
            out = os.path.join(tmp, "demo.json")
            self.assertEqual(main(["demo", "--db", db, "--output", out]), 0)
            self.assertTrue(os.path.exists(out))
            with open(out, encoding="utf-8") as fh:
                self.assertTrue(json.load(fh)["gate_verification"]["gate_enforced"])
            self.assertEqual(main(["benchmark", "--output-dir", tmp]), 0)
            self.assertTrue(os.path.exists(os.path.join(tmp, "benchmark_results.json")))


class TestSQLitePathSafety(unittest.TestCase):
    def test_uri_database_path_is_rejected(self) -> None:
        for bad in ("file:/etc/passwd?mode=ro", "FILE:evil.db?mode=memory&cache=shared"):
            with self.assertRaises(ValueError, msg=bad):
                LocalSQLiteAdapter(db_path=bad)

    def test_traversal_database_path_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            LocalSQLiteAdapter(db_path="../escape.db")

    def test_special_characters_in_filename_stay_literal(self) -> None:
        # '?' and '#' must not turn into SQLite URI parameters: the file
        # created on disk carries them literally and data persists.
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "weird ?#name.db")
            backend = LocalSQLiteAdapter(db_path=db)
            dp = backend.create_datapack("literal-name-pack")
            backend.close()
            self.assertTrue(os.path.exists(db))

            reopened = LocalSQLiteAdapter(db_path=db)
            try:
                packs = reopened.list_datapacks()
                self.assertEqual([p.datapack_id for p in packs], [dp.datapack_id])
            finally:
                reopened.close()


class TestRowToMemory(unittest.TestCase):
    def test_fields_mapped_by_name_regardless_of_column_order(self) -> None:
        backend = LocalSQLiteAdapter(db_path=":memory:")
        try:
            dp = backend.create_datapack("pack")
            mem = backend.add_memory(
                dp.datapack_id,
                agent_id="agent:test",
                content="content body",
                title="a title",
                tags=["sql"],
                metadata={"k": "v"},
            )
            # Deliberately select columns in reverse schema order.
            row = backend._conn.execute(
                "SELECT promotion_reason, promoted_by, promoted_at, created_at,"
                " metadata_json, tags_json, status, content, title, agent_id,"
                " datapack_id, memory_id FROM memories WHERE memory_id = ?",
                (mem.memory_id,),
            ).fetchone()
            converted = backend._row_to_memory(row)
            self.assertEqual(converted.memory_id, mem.memory_id)
            self.assertEqual(converted.datapack_id, dp.datapack_id)
            self.assertEqual(converted.agent_id, "agent:test")
            self.assertEqual(converted.title, "a title")
            self.assertEqual(converted.content, "content body")
            self.assertEqual(converted.status, "private")
            self.assertEqual(converted.tags, ["sql"])
            self.assertEqual(converted.metadata, {"k": "v"})
        finally:
            backend.close()


if __name__ == "__main__":
    unittest.main()
