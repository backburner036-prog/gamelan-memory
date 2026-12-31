"""Command-line interface for Gamelan Memory."""

from __future__ import annotations

import argparse
import json
import sys

from .adapter import create_backend
from .benchmark import run_benchmark
from .dashboard import create_dashboard_server, export_dashboard_snapshot
from .demo import run_demo
from .paths import resolve_safe_path


def _load_benchmark(path: str) -> dict:
    safe_path = resolve_safe_path(path)
    if safe_path.exists():
        with open(safe_path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    return {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="gamelan-memory",
        description="Gamelan Memory: One governed shared memory for every coding agent.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_demo = sub.add_parser("demo", help="Run the end-to-end multi-agent promotion demo")
    p_demo.add_argument("--backend", choices=["local", "meko"], default="local")
    p_demo.add_argument("--db", default="gamelan_memory.db")
    p_demo.add_argument("--datapack-name", default="gamelan-api-standards")
    p_demo.add_argument("--output", default="results/demo_run_local.json")

    p_bench = sub.add_parser("benchmark", help="Run the 20-task coding-standard benchmark")
    p_bench.add_argument("--output-dir", default="results")

    p_replay = sub.add_parser("replay", help="Replay decision traces from a local database")
    p_replay.add_argument("--db", default="gamelan_memory.db")

    p_ui = sub.add_parser("ui", help="Serve the offline Nusantara Gamelan web dashboard")
    p_ui.add_argument("--db", default="gamelan_memory.db")
    p_ui.add_argument("--benchmark-json", default="results/benchmark_results.json")
    p_ui.add_argument("--host", default="127.0.0.1")
    p_ui.add_argument("--port", type=int, default=8765)
    p_ui.add_argument("--export-html", default="")

    args = parser.parse_args(argv)

    # Validate every CLI-supplied path up front so a faulty argument fails
    # with a clean error before anything is read, written, or deleted.
    cli_paths: list[str] = []
    if args.command == "demo":
        cli_paths = [args.output] + ([args.db] if args.backend == "local" else [])
    elif args.command == "benchmark":
        cli_paths = [args.output_dir]
    elif args.command == "replay":
        cli_paths = [args.db]
    elif args.command == "ui":
        cli_paths = [args.db, args.benchmark_json] + ([args.export_html] if args.export_html else [])
    try:
        for cli_path in cli_paths:
            resolve_safe_path(cli_path)
    except ValueError as exc:
        parser.error(str(exc))

    if args.command == "demo":
        if args.backend == "local":
            safe_db_path = resolve_safe_path(args.db)
            if safe_db_path.exists():
                safe_db_path.unlink()
        backend = create_backend(args.backend, db_path=args.db)
        res = run_demo(
            backend,
            datapack_name=args.datapack_name,
            output_json_path=args.output,
        )
        print(f"Backend          : {res['backend']}")
        print(f"Datapack         : {res['datapack']['name']} ({res['datapack']['datapack_id']})")
        gv = res["gate_verification"]
        print(
            f"Promotion Gate   : before_qc={gv['shared_hits_before_qc_approval']} hits -> "
            f"promoted={gv['promoted_memory_id']} -> after_qc={gv['shared_hits_after_qc_approval']} hits "
            f"(enforced={gv['gate_enforced']})"
        )
        s2 = res["session_2_cursor_fresh"]
        print(
            f"Fresh Agent (S2) : {s2['agent_id']} used_shared={s2['used_shared_memory']} "
            f"violations={s2['violations']} tokens={s2['token_estimate']}"
        )
        print(f"Trace Replay S2  : {s2['trace_replay']['reason']}")
        print(f"Saved JSON       : {args.output}")
        return 0

    if args.command == "benchmark":
        rep = run_benchmark(output_dir=args.output_dir)
        print(json.dumps(rep["comparison"], indent=2))
        print(f"Saved results to {args.output_dir}/benchmark_results.json and .csv")
        return 0

    if args.command == "replay":
        backend = create_backend("local", db_path=args.db)
        dps = backend.list_datapacks()
        if not dps:
            print("No datapacks found. Run: python3 -m gamelan_memory demo", file=sys.stderr)
            return 1
        dp = dps[0]
        print(f"=== Decision Trace Replay :: {dp.name} ({dp.datapack_id}) ===")
        for idx, tr in enumerate(backend.list_decision_traces(dp.datapack_id), start=1):
            print(
                f"[{idx}] {tr.agent_id} | {tr.action} | outcome={tr.outcome} | "
                f"tokens={tr.token_estimate} | source_memories={tr.source_memory_ids}"
            )
            print(f"    Reason: {tr.reason}")
        return 0

    if args.command == "ui":
        if not resolve_safe_path(args.db).exists():
            backend = create_backend("local", db_path=args.db)
            run_demo(backend, output_json_path="results/demo_run_local.json")
        else:
            backend = create_backend("local", db_path=args.db)
        dps = backend.list_datapacks()
        dp = dps[0]
        bench = _load_benchmark(args.benchmark_json)
        if not bench:
            bench = run_benchmark(output_dir="results")
        if args.export_html:
            out = export_dashboard_snapshot(backend, dp.datapack_id, args.export_html, bench)
            print(f"Exported offline dashboard snapshot to {out}")
            return 0
        server = create_dashboard_server(
            backend, dp.datapack_id, benchmark_data=bench, host=args.host, port=args.port
        )
        print(f"Gamelan Memory dashboard running at http://{args.host}:{args.port} (Ctrl+C to stop)")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.server_close()
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
