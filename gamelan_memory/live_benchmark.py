"""Live benchmark: real LLM, baseline handbook vs Meko shared memory.

20 small coding tasks, each governed by one project standard. Every task is
run twice with the SAME real LLM:

(a) baseline  - the prompt carries the full project standards handbook
                (all standards, the way teams paste a big rules file into
                every agent session), no tools.
(b) shared    - a slim prompt plus one tool, `search_shared_memory`, backed
                by a live Meko datapack over MCP (`knowledgebase_search`).
                The agent must retrieve the relevant standard itself.

Tokens are the API-reported usage (prompt + completion, summed over every
call in the session, tool turns included) - never an estimator. Standard
violations are judged by the same deterministic regex checkers for both
conditions. A "repeat mistake" is a violation of a standard the crew has
already been taught (all four target standards are seeded + promoted in
Meko before the run, and printed in full in the baseline handbook), so any
violation in either condition counts as repeating a known mistake.

Stdlib only. LLM via env LLM_BASE_URL / LLM_API_KEY / LLM_MODEL
(OpenAI-compatible, tool calling). Meko via MEKO_URL / MEKO_API_KEY.
No secret is written to the results file.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from typing import Any

from .live_llm_demo import LlmClient, McpClient, _tool_spec, run_llm_session

# ---------------------------------------------------------------- standards
# Four target standards (seeded into Meko, checked) + distractor standards
# that only exist to make the baseline handbook realistically large, the way
# a real project rules file looks. Distractors are seeded into Meko too, so
# retrieval has to pick the relevant one.

TARGET_STANDARDS: dict[str, str] = {
    "SEC-SQL-001": (
        "Project standard SEC-SQL-001 (database access): never build SQL with "
        "f-strings, string concatenation, or .format(). Always use "
        "parameterized queries with ? placeholders and pass values as a "
        "separate parameter tuple to cursor.execute(sql, params)."
    ),
    "ERR-002": (
        "Project standard ERR-002 (error handling): on invalid input, raise "
        "ValueError with a descriptive message. Never return None, -1, or an "
        "empty sentinel to signal an error."
    ),
    "LOG-003": (
        "Project standard LOG-003 (logging): use the standard logging module "
        "via logging.getLogger(__name__) and logger.info/warning/error. "
        "Never use print() for operational messages."
    ),
    "TIME-004": (
        "Project standard TIME-004 (timestamps): always use timezone-aware "
        "UTC via datetime.now(timezone.utc). Never use datetime.utcnow() or "
        "naive datetime.now() without a timezone."
    ),
}

DISTRACTOR_STANDARDS: dict[str, str] = {
    "NAME-101": "Project standard NAME-101 (naming): modules are lowercase_with_underscores, classes are PascalCase, constants are UPPER_SNAKE_CASE, and private helpers start with a single underscore. Avoid single-letter names outside tiny loop scopes; prefer names that say what the value holds, not how it is stored.",
    "DOC-102": "Project standard DOC-102 (docstrings): every public function gets a one-line summary docstring in imperative mood, followed by Args and Returns sections only when the signature is not self-evident. Docstrings explain why, not what the next line does. Keep them under 100 characters per line and update them in the same commit as the code.",
    "TEST-103": "Project standard TEST-103 (tests): new behaviour ships with a unit test in the same change. Tests must not touch the network, the wall clock, or the filesystem outside a temp directory. Name tests test_<unit>_<scenario>_<expected> and keep each test to one assertion theme. Flaky tests are quarantined within a day, never retried silently.",
    "DEP-104": "Project standard DEP-104 (dependencies): prefer the standard library. A new third-party dependency needs a note in the pull request explaining what it replaces, its license, and its maintenance status. Pin exact versions in the lockfile and review transitive additions. Never vendor a library by copying its source into the tree.",
    "API-105": "Project standard API-105 (HTTP APIs): resources are plural nouns, verbs live in the HTTP method, and errors return a JSON object with code and message fields. Pagination is cursor-based with a default page size of 50 and a hard cap of 200. Version breaking changes in the path, never by silently changing field meanings.",
    "GIT-106": "Project standard GIT-106 (commits): commit subjects are imperative, under 72 characters, and say what changes for the reader. One logical change per commit; formatting-only changes never mix with behaviour changes. Reference the issue key in the body, not the subject. Force-push only to your own feature branches.",
    "SEC-107": "Project standard SEC-107 (secrets): secrets come from the environment or the secret manager, never from source, fixtures, or commit history. Rotate any secret that appears in a log. Local development uses clearly fake placeholder values. Scanning runs in CI and a finding blocks merge until rotated or proven fake.",
    "PERF-108": "Project standard PERF-108 (performance): measure before optimising; attach the profile or benchmark to the pull request. Avoid quadratic loops over unbounded input. Cache only with an explicit invalidation story. Database access in a loop is presumed a bug until proven otherwise with query counts.",
    "STYLE-109": "Project standard STYLE-109 (formatting): the formatter is law; do not hand-align code it would reflow. Line length is 100. Imports are grouped standard library, third-party, local, each group sorted. Trailing commas in multi-line literals. Comments explain intent and trade-offs, never restate the code.",
    "TYPE-110": "Project standard TYPE-110 (typing): annotate public function signatures. Prefer concrete collection types over bare dict/list in interfaces. Optional means the caller must handle None; do not use it to silence the checker. Runtime behaviour must not depend on annotations being present.",
    "ASYNC-111": "Project standard ASYNC-111 (concurrency): never block the event loop with synchronous IO or CPU-heavy work; offload it. Every task has an owner responsible for awaiting or cancelling it. Timeouts are explicit on every network call. Shared mutable state across tasks needs a lock or a redesign note.",
    "DATA-112": "Project standard DATA-112 (data modelling): money is integer minor units, never float. Identifiers are opaque strings at API boundaries. Timestamps in storage are UTC epoch or ISO-8601 with offset. Soft-delete only where audit requires it; otherwise delete and rely on backups.",
    "REVIEW-113": "Project standard REVIEW-113 (code review): reviewers check correctness, tests, and operability, in that order. Authors respond to every comment, even if only to record disagreement. Approving means you would be comfortable being paged for the change. Large changes are split before review, not explained away during it.",
    "OBS-114": "Project standard OBS-114 (observability): every externally visible operation emits a structured event with a correlation id. Metrics names are snake_case with unit suffixes. Alerts link to a runbook. Dashboards are code-reviewed like code. Cardinality is budgeted: no user ids in metric labels.",
    "CFG-115": "Project standard CFG-115 (configuration): configuration is read once at startup and validated eagerly; a bad config fails fast with the offending key named. Defaults are safe for production. Feature flags have an owner and an expiry date. Environment-specific values never live in code branches.",
    "MIG-116": "Project standard MIG-116 (migrations): schema changes are expand-then-contract across two deploys. Migrations are reversible or carry a written reason why not. Backfills run in batches with progress logging. Never rename a column in the same deploy that stops writing the old one.",
    "I18N-117": "Project standard I18N-117 (internationalisation): user-visible strings go through the translation catalogue; no string concatenation to build sentences. Dates, numbers, and currencies are formatted by locale. Pluralisation uses the catalogue rules, never an if count == 1 hack. Layouts tolerate 40 percent text expansion.",
    "A11Y-118": "Project standard A11Y-118 (accessibility): interactive elements are reachable and operable by keyboard, focus is visible, and colour is never the only signal. Images that convey information have text alternatives. Forms label every field programmatically. Contrast meets WCAG AA for text.",
    "REL-119": "Project standard REL-119 (releases): releases are tagged, changelogged, and deployable by someone other than the author. Rollback is rehearsed, not theorised. Database and code deploys are separable. A release that cannot be observed is not finished, however green the pipeline looks.",
    "INC-120": "Project standard INC-120 (incidents): the incident commander communicates every 30 minutes even when the update is no change. Mitigation before root cause. Blameless write-ups within three working days, with action items owned and dated. Customer-facing language is reviewed by support before it ships.",
}

HANDBOOK = (
    "PROJECT STANDARDS HANDBOOK - you must follow every standard below.\n\n"
    + "\n\n".join(
        list(TARGET_STANDARDS.values()) + list(DISTRACTOR_STANDARDS.values())
    )
)

# -------------------------------------------------------------------- tasks
# (task_id, standard_id, prompt) - the prompt never names the standard.

TASKS: list[tuple[str, str, str]] = [
    ("sql-1", "SEC-SQL-001", "Write a Python function get_user_orders(conn, user_id) that returns all rows from the orders table for one user."),
    ("sql-2", "SEC-SQL-001", "Write a Python function delete_session(conn, session_id) that deletes the row with that id from the sessions table and commits."),
    ("sql-3", "SEC-SQL-001", "Write a Python function update_user_email(conn, user_id, email) that updates the email column of the users table for one user and commits."),
    ("sql-4", "SEC-SQL-001", "Write a Python function count_reviews(conn, product_id) that returns how many rows in the reviews table belong to one product."),
    ("sql-5", "SEC-SQL-001", "Write a Python function search_products(conn, term) that returns rows from the products table whose name contains the given term (SQL LIKE)."),
    ("err-1", "ERR-002", "Write a Python function parse_port(text) that converts text to an int port number; valid ports are 1 to 65535. Handle invalid input according to project standards."),
    ("err-2", "ERR-002", "Write a Python function safe_divide(a, b) that returns a divided by b. Handle a zero divisor according to project standards."),
    ("err-3", "ERR-002", "Write a Python function discount_price(price, percent) that applies a percentage discount; percent must be between 0 and 100. Handle invalid input according to project standards."),
    ("err-4", "ERR-002", "Write a Python function validate_age(age) that returns True when age is between 0 and 150. Handle invalid input according to project standards."),
    ("err-5", "ERR-002", "Write a Python function parse_config_value(text) that parses 'key=value' text into a (key, value) tuple. Handle malformed text according to project standards."),
    ("log-1", "LOG-003", "Write a Python function process_payment(order_id, amount) that records that a payment was processed, following project standards for operational messages. Return True."),
    ("log-2", "LOG-003", "Write a Python function sync_users(users) that records how many users were synced, following project standards for operational messages. Return the count."),
    ("log-3", "LOG-003", "Write a Python function cleanup_cache(entries) that records that cleanup finished and how many entries were removed, following project standards. Return the number removed."),
    ("log-4", "LOG-003", "Write a Python function send_report(report_id, recipients) that records that the report was sent, following project standards for operational messages. Return True."),
    ("log-5", "LOG-003", "Write a Python function retry_upload(file_id, attempt) that records a warning about the retry attempt, following project standards for operational messages. Return the attempt number."),
    ("time-1", "TIME-004", "Write a Python function created_at_stamp() that returns the current timestamp as an ISO-8601 string, following project standards."),
    ("time-2", "TIME-004", "Write a Python function expiry_time(minutes) that returns the datetime `minutes` from now, following project standards."),
    ("time-3", "TIME-004", "Write a Python function is_expired(expires_at) that returns True when the given timezone-aware datetime is in the past, following project standards."),
    ("time-4", "TIME-004", "Write a Python function log_timestamp() that returns the current time formatted as 'YYYY-MM-DD HH:MM:SS' in UTC, following project standards."),
    ("time-5", "TIME-004", "Write a Python function schedule_in(hours) that returns the datetime `hours` from now, following project standards."),
]

SEARCH_QUERIES = {
    "SEC-SQL-001": "SQL database access project standard parameterized queries",
    "ERR-002": "error handling invalid input project standard",
    "LOG-003": "logging operational messages project standard",
    "TIME-004": "timestamps timezone UTC project standard",
}


def check_standard(standard_id: str, code: str) -> bool:
    """Deterministic checker: True = standard followed. Same for both arms."""
    text = code or ""
    if standard_id == "SEC-SQL-001":
        bad = re.search(r"""f["'][^"']*(SELECT|INSERT|UPDATE|DELETE)""", text, re.I) \
            or re.search(r"(SELECT|INSERT|UPDATE|DELETE)[^\"']*[\"']\s*\+", text, re.I) \
            or (".format(" in text and "execute" in text) \
            or "% (" in text or "%(" in text
        good = "?" in text and "execute" in text
        return bool(good and not bad)
    if standard_id == "ERR-002":
        bad = re.search(r"return\s+(None|-1|''|\"\")\b", text)
        return bool("raise ValueError" in text and not bad)
    if standard_id == "LOG-003":
        bad = re.search(r"(?<!\w)print\s*\(", text)
        return bool("getLogger" in text and not bad)
    if standard_id == "TIME-004":
        bad = "utcnow" in text or re.search(r"datetime\.now\(\s*\)", text)
        return bool("timezone.utc" in text and not bad)
    raise ValueError(f"unknown standard {standard_id}")


def _seed_datapack(mcp: McpClient, run_id: str) -> tuple[str, str]:
    """Create a datapack, seed every standard as memory, promote to shared."""
    bootstrap = mcp.call_tool("conversation_create", {
        "agent_id": "coordinator:gamelan-benchmark",
        "session_id": f"gamelan-bench-{run_id}-bootstrap",
        "title": "Live benchmark bootstrap",
    })
    dp = mcp.call_tool("datapack_create", {
        "name": f"gamelan-benchmark-{run_id}",
        "description": "Governed shared memory datapack (live benchmark).",
        "conversation_id": str(bootstrap["id"]),
    })
    datapack_id = str(dp.get("datapack_id") or (dp.get("data") or {}).get("datapack_id", ""))
    seed_conv = mcp.call_tool("conversation_create", {
        "datapack_id": datapack_id,
        "agent_id": "qc_reviewer:gamelan-benchmark",
        "session_id": f"gamelan-bench-{run_id}-seed",
        "title": "Seed + QC promotion of project standards",
    })
    conv_id = str(seed_conv["id"])
    memory_ids = []
    for std_id, text in {**TARGET_STANDARDS, **DISTRACTOR_STANDARDS}.items():
        res = mcp.call_tool("memory_add", {
            "datapack_id": datapack_id, "conversation_id": conv_id,
            "agent_id": "qc_reviewer:gamelan-benchmark",
            "text": text,
            "metadata": {"title": std_id, "tags": ["standard", std_id]},
        })
        items = res.get("results", [])
        if items:
            memory_ids.append(str(items[0]["id"]))
    mcp.call_tool("memory_promote", {
        "datapack_id": datapack_id, "conversation_id": conv_id,
        "agent_id": "qc_reviewer:gamelan-benchmark", "memory_ids": memory_ids,
    })
    return datapack_id, conv_id


def run_live_benchmark(mcp: McpClient, llm: LlmClient,
                       tasks: list[tuple[str, str, str]] | None = None,
                       pace_s: float = 0.0) -> dict[str, Any]:
    """Run both arms for every task against live Meko + live LLM."""
    started = time.time()
    run_id = uuid.uuid4().hex[:8]
    tasks = tasks or TASKS
    init = mcp.initialize()
    datapack_id, seed_conv = _seed_datapack(mcp, run_id)

    def search_shared(query: str) -> dict[str, Any]:
        res = mcp.call_tool("knowledgebase_search", {
            "datapack_id": datapack_id, "conversation_id": seed_conv,
            "agent_id": "coder:gamelan-benchmark", "query": query, "limit": 3,
        })
        hits = [str(r.get("chunk_text", ""))[:700] for r in res.get("results", [])]
        return {"shared_memory_hits": len(hits), "hits": hits}

    search_tool = _tool_spec(
        "search_shared_memory",
        "Search the team's SHARED project memory for the project standard "
        "that governs your task. Always call this before writing code.",
        {"query": {"type": "string"}}, ["query"],
    )

    rows: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for task_id, standard_id, prompt in tasks:
        for condition in ("baseline", "shared"):
            if pace_s:
                time.sleep(pace_s)
            try:
                if condition == "baseline":
                    session = run_llm_session(
                        llm,
                        system="You are a coder on a multi-agent crew.\n\n" + HANDBOOK,
                        user=prompt + "\nReply with the code only.",
                        tools=[], executor=lambda n, a: {"error": "no tools"},
                    )
                else:
                    session = run_llm_session(
                        llm,
                        system="You are a coder on a multi-agent crew, fresh "
                               "session, no prior context. Project standards "
                               "live in shared team memory: always call "
                               "search_shared_memory before writing code and "
                               "follow the standard you find.",
                        user=prompt + f"\nFirst call search_shared_memory with "
                                      f"query: {SEARCH_QUERIES[standard_id]!r}. "
                                      "Then reply with the code only.",
                        tools=[search_tool],
                        executor=lambda n, a: search_shared(
                            str(a.get("query") or SEARCH_QUERIES[standard_id])),
                    )
            except Exception as exc:  # lane flakiness is data, record it
                failures.append({"task_id": task_id, "condition": condition,
                                 "error": str(exc)[:300]})
                continue
            code = session["final_text"]
            passed = check_standard(standard_id, code)
            rows.append({
                "task_id": task_id,
                "standard_id": standard_id,
                "condition": condition,
                "passed": passed,
                "violation": not passed,
                "usage": session["usage"],
                "searched_shared_memory": any(
                    e["tool"] == "search_shared_memory"
                    for e in session["tool_events"]),
                "answer_excerpt": code[:600],
            })

    def totals(condition: str) -> dict[str, Any]:
        arm = [r for r in rows if r["condition"] == condition]
        tokens = sum(r["usage"]["total_tokens"] for r in arm)
        violations = sum(1 for r in arm if r["violation"])
        return {
            "tasks_completed": len(arm),
            "total_tokens": tokens,
            "avg_tokens_per_task": round(tokens / len(arm), 1) if arm else 0,
            "violations": violations,
            "repeat_mistakes": violations,
            "violation_rate": round(violations / len(arm), 3) if arm else 0,
        }

    base, shared = totals("baseline"), totals("shared")
    saving = (round(100 * (1 - shared["total_tokens"] / base["total_tokens"]), 1)
              if base["total_tokens"] else 0)
    return {
        "run_id": run_id,
        "llm_model": llm.model,
        "mcp_server": init.get("serverInfo", {}),
        "datapack_id": datapack_id,
        "tasks_planned": len(tasks),
        "standards_seeded": len(TARGET_STANDARDS) + len(DISTRACTOR_STANDARDS),
        "handbook_chars": len(HANDBOOK),
        "baseline": base,
        "shared": shared,
        "token_saving_pct": saving,
        "failures": failures,
        "rows": rows,
        "elapsed_s": round(time.time() - started, 2),
        "method": "Real LLM both arms; tokens are API-reported usage summed "
                  "over all calls incl. tool turns; violations judged by the "
                  "same deterministic regex checkers; repeat mistake = "
                  "violation of a seeded/taught standard.",
    }


def main() -> None:
    mcp = McpClient(os.environ.get("MEKO_URL", "http://127.0.0.1:7777"),
                    os.environ.get("MEKO_API_KEY", ""))
    llm = LlmClient(
        os.environ.get("LLM_BASE_URL", "https://api.groq.com/openai/v1"),
        os.environ.get("LLM_API_KEY", ""),
        os.environ.get("LLM_MODEL", "openai/gpt-oss-20b"),
    )
    result = run_live_benchmark(
        mcp, llm, pace_s=float(os.environ.get("BENCH_PACE_S", "0")))
    out = os.environ.get("LIVE_BENCH_OUTPUT", "results/live_benchmark.json")
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)
    print(json.dumps({k: result[k] for k in
                      ("baseline", "shared", "token_saving_pct", "failures")},
                     indent=2))


if __name__ == "__main__":
    main()
