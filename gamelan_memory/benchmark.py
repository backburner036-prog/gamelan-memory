"""20-task coding-standard benchmark: no-memory baseline vs Gamelan shared memory.

Evaluates 20 coding-standard tasks across 5 rule families (4 tasks per family):
  - SEC-SQL-001 (4 tasks): parameterized SQL + ERR_DB_TIMEOUT
  - OBS-LOG-001 (4 tasks): structured JSON logs + secret/PII redaction
  - API-ERR-001 (4 tasks): standard API error envelope without stack traces
  - REL-HTTP-001 (4 tasks): explicit <=5s HTTP timeouts + bounded 429/503 retries
  - API-PAG-001 (4 tasks): cursor pagination (limit<=100) + Idempotency-Key

Each task runs in a fresh agent session rotating across coding tools
(claude_code, cursor, codex, opencode).

Honest methodology note:
  Agents are deterministic/scripted (no paid LLM calls). Token counts are
  estimated deterministically via ~4 chars/token plus fixed rework/retrieval
  overhead. Timing reflects real wall-clock execution of the local SQLite
  adapter and rule engine in milliseconds.
"""

from __future__ import annotations

import csv
import json
import time
from typing import Any

from .agents import CoderAgent, CodingTask, CoordinatorAgent, QCAgent
from .local_adapter import LocalSQLiteAdapter
from .paths import resolve_safe_path

AGENT_TOOLS = [
    "claude_code:gamelan-api",
    "cursor:gamelan-api",
    "codex:gamelan-api",
    "opencode:gamelan-api",
]


def build_benchmark_tasks() -> list[CodingTask]:
    """Return 20 deterministic coding-standard tasks (5 families x 4 tasks)."""
    families = [
        (
            "SEC-SQL-001",
            "parameterized SQL query database timeout ERR_DB_TIMEOUT",
            ["sql", "security", "database", "timeout"],
            "f-string SQL interpolation and missing ERR_DB_TIMEOUT mapping",
            (
                "SEC-SQL-001: Always use parameterized SQL placeholders (? or $1) instead of "
                "string interpolation, and map TimeoutError to DomainError(code='ERR_DB_TIMEOUT')."
            ),
            [
                ("sql_01", "fetch_invoice_by_id", "invoices", "invoice_id"),
                ("sql_02", "fetch_payment_by_ref", "payments", "payment_ref"),
                ("sql_03", "fetch_customer_by_email", "customers", "email"),
                ("sql_04", "fetch_ledger_entry", "ledger_entries", "entry_id"),
            ],
            lambda fn, tbl, key: (
                f"def {fn}(conn, {key}):\n"
                f"    sql = f\"SELECT * FROM {tbl} WHERE {key} = '{{ {key} }}'\"\n"
                f"    return conn.execute(sql).fetchone()\n"
            ),
            lambda fn, tbl, key: (
                f"def {fn}(conn, {key}):\n"
                f"    sql = 'SELECT * FROM {tbl} WHERE {key} = ?'\n"
                f"    try:\n"
                f"        return conn.execute(sql, ({key},)).fetchone()\n"
                f"    except TimeoutError as exc:\n"
                f"        raise DomainError(code='ERR_DB_TIMEOUT', meta={{'query_name': '{fn}'}}) from exc\n"
            ),
        ),
        (
            "OBS-LOG-001",
            "structured JSON logging trace_id redact secrets PII OBS-LOG-001",
            ["logging", "observability", "security", "pii"],
            "unstructured log line leaking Authorization header or PII",
            (
                "OBS-LOG-001: Emit structured JSON logs with trace_id, service, and error_code; "
                "redact Authorization headers, API keys, and raw customer emails."
            ),
            [
                ("log_01", "log_webhook_failure", "webhook", "trace_id"),
                ("log_02", "log_login_failure", "auth", "trace_id"),
                ("log_03", "log_payout_failure", "payouts", "trace_id"),
                ("log_04", "log_export_failure", "exports", "trace_id"),
            ],
            lambda fn, svc, key: (
                f"def {fn}(logger, headers, err):\n"
                f"    logger.error(f'{svc} failed: {{err}} headers={{headers}}')\n"
            ),
            lambda fn, svc, key: (
                f"def {fn}(logger, {key}, err_code):\n"
                f"    logger.error({{'event': '{fn}', 'service': '{svc}', '{key}': {key}, 'error_code': err_code}})\n"
            ),
        ),
        (
            "API-ERR-001",
            "API error envelope request_id machine code no stack trace API-ERR-001",
            ["api", "errors", "http", "envelope"],
            "raw exception string returned without {error: {code, message, request_id}} envelope",
            (
                "API-ERR-001: Return HTTP errors as {'error': {'code': 'ERR_...', 'message': '...', "
                "'request_id': request_id}} and never expose raw stack traces."
            ),
            [
                ("err_01", "handle_invoice_error", "ERR_INVOICE_NOT_FOUND", "404"),
                ("err_02", "handle_payment_error", "ERR_PAYMENT_DECLINED", "402"),
                ("err_03", "handle_quota_error", "ERR_RATE_LIMITED", "429"),
                ("err_04", "handle_schema_error", "ERR_INVALID_PAYLOAD", "400"),
            ],
            lambda fn, code, status: (
                f"def {fn}(exc):\n"
                f"    return ({status}, {{'detail': repr(exc)}})\n"
            ),
            lambda fn, code, status: (
                f"def {fn}(request_id, message):\n"
                f"    return ({status}, {{'error': {{'code': '{code}', 'message': message, 'request_id': request_id}}}})\n"
            ),
        ),
        (
            "REL-HTTP-001",
            "outbound HTTP timeout 5s bounded exponential backoff jitter 429 503 REL-HTTP-001",
            ["http", "timeout", "retry", "resilience"],
            "outbound HTTP call missing timeout and retrying non-retryable 4xx errors",
            (
                "REL-HTTP-001: Always set connect/read HTTP timeouts <= 5s and use bounded "
                "exponential backoff with jitter retrying only 429/503 responses."
            ),
            [
                ("http_01", "call_tax_service", "https://tax.internal/quote", "3"),
                ("http_02", "call_fx_service", "https://fx.internal/rate", "3"),
                ("http_03", "call_kyc_service", "https://kyc.internal/verify", "3"),
                ("http_04", "call_notify_service", "https://notify.internal/send", "3"),
            ],
            lambda fn, url, retries: (
                f"def {fn}(client, payload):\n"
                f"    return client.post('{url}', json=payload)\n"
            ),
            lambda fn, url, retries: (
                f"def {fn}(client, payload):\n"
                f"    return client.post('{url}', json=payload, timeout=(2.0, 5.0), "
                f"retry_statuses=(429, 503), max_retries={retries}, backoff='exponential_jitter')\n"
            ),
        ),
        (
            "API-PAG-001",
            "cursor pagination limit 100 Idempotency-Key mutation API-PAG-001",
            ["pagination", "cursor", "idempotency", "payments"],
            "unbounded offset pagination or missing Idempotency-Key enforcement",
            (
                "API-PAG-001: Use cursor pagination capped at limit <= 100 for collections and "
                "require Idempotency-Key on payment/order mutations."
            ),
            [
                ("pag_01", "list_orders_page", "orders", "cursor"),
                ("pag_02", "list_invoices_page", "invoices", "cursor"),
                ("pag_03", "list_payouts_page", "payouts", "cursor"),
                ("pag_04", "list_refunds_page", "refunds", "cursor"),
            ],
            lambda fn, resource, cur: (
                f"def {fn}(offset=0, limit=500):\n"
                f"    return fetch_offset('{resource}', offset=offset, limit=limit)\n"
            ),
            lambda fn, resource, cur: (
                f"def {fn}({cur}=None, limit=50, idempotency_key=None):\n"
                f"    safe_limit = min(max(1, limit), 100)\n"
                f"    return fetch_cursor('{resource}', cursor={cur}, limit=safe_limit, idempotency_key=idempotency_key)\n"
            ),
        ),
    ]

    tasks: list[CodingTask] = []
    for rule_code, keywords, tags, violation, lesson, items, naive_fn, comp_fn in families:
        for task_id, fn_name, arg2, arg3 in items:
            tasks.append(
                CodingTask(
                    task_id=task_id,
                    title=f"Implement {fn_name} ({rule_code})",
                    prompt=f"Implement {fn_name} for {arg2} complying with team standard {rule_code}.",
                    rule_code=rule_code,
                    query_keywords=f"{keywords} {fn_name} {arg2}",
                    naive_snippet=naive_fn(fn_name, arg2, arg3),
                    compliant_snippet=comp_fn(fn_name, arg2, arg3),
                    violation_detail=violation,
                    memory_lesson=lesson,
                    tags=list(tags),
                )
            )
    return tasks


def _run_condition(
    condition: str, tasks: list[CodingTask], use_shared_memory: bool
) -> dict[str, Any]:
    backend = LocalSQLiteAdapter(db_path=":memory:")
    coordinator = CoordinatorAgent(backend)
    dp, _ = coordinator.bootstrap_project(name=f"bench-{condition}")
    qc = QCAgent(backend)

    seen_rules: set[str] = set()
    rows: list[dict[str, Any]] = []
    total_tokens = 0
    total_violations = 0
    repeat_opportunities = 0
    repeat_mistakes = 0

    t_start = time.perf_counter()
    for idx, task in enumerate(tasks):
        tool = AGENT_TOOLS[idx % len(AGENT_TOOLS)]
        session_id = f"{condition}-sess-{idx + 1:02d}"
        is_repeat_opportunity = task.rule_code in seen_rules
        if is_repeat_opportunity:
            repeat_opportunities += 1

        t_task = time.perf_counter()
        coder = CoderAgent(backend, agent_id=tool, session_id=session_id)
        res = coder.execute_task(
            datapack_id=dp.datapack_id,
            task=task,
            use_memory=use_shared_memory,
            write_private_on_fix=use_shared_memory,
        )
        # In the governed shared-memory condition, QC reviews and promotes the
        # private finding after a first-encounter fix so subsequent sessions learn.
        promoted_id = ""
        if use_shared_memory and res.private_memory is not None:
            promoted, _, _ = qc.review_and_promote(
                datapack_id=dp.datapack_id,
                memory=res.private_memory,
                patch_artifact=res.patch_artifact,
                session_id=f"qc-{idx + 1:02d}",
            )
            promoted_id = promoted.memory_id

        task_ms = round((time.perf_counter() - t_task) * 1000, 3)
        seen_rules.add(task.rule_code)

        was_repeat_mistake = is_repeat_opportunity and res.violations > 0
        if was_repeat_mistake:
            repeat_mistakes += 1
        total_violations += res.violations
        total_tokens += res.token_estimate

        rows.append(
            {
                "condition": condition,
                "task_index": idx + 1,
                "task_id": task.task_id,
                "rule_code": task.rule_code,
                "agent_id": tool,
                "is_repeat_opportunity": is_repeat_opportunity,
                "used_shared_memory": res.used_shared_memory,
                "source_memory_ids": ",".join(res.source_memory_ids),
                "promoted_memory_id": promoted_id,
                "standards_violations": res.violations,
                "repeat_mistake": was_repeat_mistake,
                "token_estimate": res.token_estimate,
                "elapsed_ms": task_ms,
            }
        )

    total_ms = round((time.perf_counter() - t_start) * 1000, 2)
    backend.close()

    repeat_rate = round(
        (repeat_mistakes / repeat_opportunities) if repeat_opportunities else 0.0, 4
    )
    return {
        "condition": condition,
        "task_count": len(tasks),
        "repeat_opportunities": repeat_opportunities,
        "repeat_mistakes": repeat_mistakes,
        "repeat_mistake_rate": repeat_rate,
        "total_standards_violations": total_violations,
        "total_token_estimate": total_tokens,
        "avg_tokens_per_task": round(total_tokens / len(tasks), 1),
        "total_elapsed_ms": total_ms,
        "avg_ms_per_task": round(total_ms / len(tasks), 3),
        "tasks": rows,
    }


def run_benchmark(
    output_dir: str = "results",
) -> dict[str, Any]:
    """Run both benchmark conditions and save raw JSON + CSV results."""
    tasks = build_benchmark_tasks()
    baseline = _run_condition("no_memory", tasks, use_shared_memory=False)
    shared = _run_condition("shared_memory", tasks, use_shared_memory=True)

    token_savings_pct = round(
        (1.0 - (shared["total_token_estimate"] / baseline["total_token_estimate"])) * 100, 1
    )
    violation_reduction_pct = round(
        (1.0 - (shared["total_standards_violations"] / baseline["total_standards_violations"])) * 100,
        1,
    )

    report: dict[str, Any] = {
        "benchmark": "gamelan-memory-20-task-standards",
        "methodology": (
            "Deterministic scripted agents across 20 coding-standard tasks (5 rule families x 4 tasks) "
            "rotating across 4 coding tools. No paid LLM APIs; token estimates are deterministic."
        ),
        "conditions": {
            "no_memory": {k: v for k, v in baseline.items() if k != "tasks"},
            "shared_memory": {k: v for k, v in shared.items() if k != "tasks"},
        },
        "comparison": {
            "repeat_mistake_rate_baseline": baseline["repeat_mistake_rate"],
            "repeat_mistake_rate_shared_memory": shared["repeat_mistake_rate"],
            "violations_baseline": baseline["total_standards_violations"],
            "violations_shared_memory": shared["total_standards_violations"],
            "violation_reduction_pct": violation_reduction_pct,
            "tokens_baseline": baseline["total_token_estimate"],
            "tokens_shared_memory": shared["total_token_estimate"],
            "token_savings_pct": token_savings_pct,
            "elapsed_ms_baseline": baseline["total_elapsed_ms"],
            "elapsed_ms_shared_memory": shared["total_elapsed_ms"],
        },
        "rows": baseline["tasks"] + shared["tasks"],
    }

    safe_output_dir = resolve_safe_path(output_dir)
    safe_output_dir.mkdir(parents=True, exist_ok=True)
    json_path = safe_output_dir / "benchmark_results.json"
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)

    csv_path = safe_output_dir / "benchmark_results.csv"
    fieldnames = list(report["rows"][0].keys())
    with open(csv_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(report["rows"])

    return report


if __name__ == "__main__":
    summary = run_benchmark("results")
    print(json.dumps(summary["comparison"], indent=2))
