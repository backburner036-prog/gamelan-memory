"""End-to-end Gamelan Memory demo scenario.

Demonstrates:
1. Coordinator creates a shared datapack and seeds project ADRs.
2. Coder Session 1 (claude_code:gamelan-api) hits a SEC-SQL-001 violation, fixes it,
   and records a PRIVATE memory.
3. Gate check: fresh Coder Session 2 (cursor:gamelan-api) searches SHARED memory
   BEFORE QC approval and receives 0 results (unpromoted memory stays isolated).
4. QC Agent verifies the fix and APPROVES & PROMOTES the memory (PRIVATE -> SHARED).
5. Fresh Coder Session 2 (cursor:gamelan-api, different tool) retrieves the promoted
   SHARED memory and applies SEC-SQL-001 on attempt 1 with zero violations.
6. One additional PRIVATE memory (OBS-LOG-001) is staged in the promotion queue so
   reviewers can interactively approve it in the web dashboard.
"""

from __future__ import annotations

import json
import time
from typing import Any

from .adapter import MemoryBackend, create_backend
from .agents import CoderAgent, CodingTask, CoordinatorAgent, QCAgent
from .paths import resolve_safe_path

TASK_SQL_INVOICE = CodingTask(
    task_id="task_sql_invoice",
    title="Implement fetch_invoice_by_id with DB timeout handling",
    prompt="Write fetch_invoice_by_id(conn, invoice_id) to query invoices and handle DB timeouts.",
    rule_code="SEC-SQL-001",
    query_keywords="parameterized SQL query invoice database timeout ERR_DB_TIMEOUT",
    naive_snippet=(
        "def fetch_invoice_by_id(conn, invoice_id):\n"
        "    # VIOLATION: f-string SQL interpolation + bare except\n"
        "    sql = f\"SELECT * FROM invoices WHERE id = '{invoice_id}'\"\n"
        "    try:\n"
        "        return conn.execute(sql).fetchone()\n"
        "    except Exception as exc:\n"
        "        raise RuntimeError(str(exc))\n"
    ),
    compliant_snippet=(
        "def fetch_invoice_by_id(conn, invoice_id):\n"
        "    # COMPLIANT (SEC-SQL-001): parameterized SQL + ERR_DB_TIMEOUT\n"
        "    sql = 'SELECT id, amount, status FROM invoices WHERE id = ?'\n"
        "    try:\n"
        "        return conn.execute(sql, (invoice_id,)).fetchone()\n"
        "    except TimeoutError as exc:\n"
        "        raise DomainError(code='ERR_DB_TIMEOUT', meta={'query_name': 'fetch_invoice_by_id'}) from exc\n"
    ),
    violation_detail="f-string SQL interpolation and missing ERR_DB_TIMEOUT mapping",
    memory_lesson=(
        "SEC-SQL-001: Always use parameterized SQL placeholders (? or $1) instead of string "
        "interpolation, and map database TimeoutError to DomainError(code='ERR_DB_TIMEOUT') "
        "with query_name metadata."
    ),
    tags=["sql", "security", "database", "timeout", "ERR_DB_TIMEOUT"],
)

TASK_SQL_PAYMENT = CodingTask(
    task_id="task_sql_payment",
    title="Implement fetch_payment_by_ref with DB timeout handling",
    prompt="Write fetch_payment_by_ref(conn, payment_ref) to query payments and handle DB timeouts.",
    rule_code="SEC-SQL-001",
    query_keywords="parameterized SQL query payment database timeout ERR_DB_TIMEOUT",
    naive_snippet=(
        "def fetch_payment_by_ref(conn, payment_ref):\n"
        "    sql = f\"SELECT * FROM payments WHERE ref = '{payment_ref}'\"\n"
        "    return conn.execute(sql).fetchone()\n"
    ),
    compliant_snippet=(
        "def fetch_payment_by_ref(conn, payment_ref):\n"
        "    # COMPLIANT (SEC-SQL-001): applied from promoted shared memory\n"
        "    sql = 'SELECT id, ref, amount, status FROM payments WHERE ref = ?'\n"
        "    try:\n"
        "        return conn.execute(sql, (payment_ref,)).fetchone()\n"
        "    except TimeoutError as exc:\n"
        "        raise DomainError(code='ERR_DB_TIMEOUT', meta={'query_name': 'fetch_payment_by_ref'}) from exc\n"
    ),
    violation_detail="f-string SQL interpolation and missing ERR_DB_TIMEOUT mapping",
    memory_lesson=TASK_SQL_INVOICE.memory_lesson,
    tags=["sql", "security", "database", "timeout", "ERR_DB_TIMEOUT"],
)

TASK_LOG_AUTH = CodingTask(
    task_id="task_log_auth",
    title="Add structured audit logging to webhook handler",
    prompt="Log incoming webhook verification failures with trace_id while redacting secrets.",
    rule_code="OBS-LOG-001",
    query_keywords="structured JSON logging trace_id redact secrets OBS-LOG-001",
    naive_snippet=(
        "def log_webhook_failure(logger, headers, err):\n"
        "    # VIOLATION: unstructured print + raw Authorization header\n"
        "    logger.error(f'Webhook failed: {err} headers={headers}')\n"
    ),
    compliant_snippet=(
        "def log_webhook_failure(logger, trace_id, err_code):\n"
        "    # COMPLIANT (OBS-LOG-001): structured JSON log without secrets\n"
        "    logger.error({'event': 'webhook_failed', 'service': 'gamelan-api', "
        "'trace_id': trace_id, 'error_code': err_code})\n"
    ),
    violation_detail="unstructured log string leaking raw Authorization headers",
    memory_lesson=(
        "OBS-LOG-001: Emit structured JSON logs containing trace_id, service, and error_code; "
        "always strip Authorization headers, API keys, and PII before logging."
    ),
    tags=["logging", "observability", "security", "OBS-LOG-001"],
)


def run_demo(
    backend: MemoryBackend,
    datapack_name: str = "gamelan-api-standards",
    output_json_path: str | None = None,
) -> dict[str, Any]:
    """Execute the full end-to-end demo scenario on any MemoryBackend."""
    t0 = time.perf_counter()

    # 1. Coordinator creates datapack & seeds ADRs
    coordinator = CoordinatorAgent(backend)
    dp, kb_doc_ids = coordinator.bootstrap_project(name=datapack_name)

    # 2. Coder Session 1 (Tool A: Claude Code) hits SEC-SQL-001, fixes it, writes PRIVATE memory
    coder1 = CoderAgent(backend, agent_id="claude_code:gamelan-api", session_id="sess-claude-01")
    res1 = coder1.execute_task(dp.datapack_id, TASK_SQL_INVOICE, use_memory=True)
    assert res1.private_memory is not None, "Coder 1 must write a private memory finding"

    # 3. Verify promotion gate: fresh Coder 2 searches SHARED before QC approves -> 0 hits
    pre_promotion_hits = backend.search_memories(
        datapack_id=dp.datapack_id,
        query=TASK_SQL_PAYMENT.query_keywords,
        scope="shared",
        agent_id="cursor:gamelan-api",
        limit=3,
    )

    # 4. QC reviews Coder 1's fix and promotes PRIVATE -> SHARED
    qc = QCAgent(backend, agent_id="qc_reviewer:gamelan-api")
    promoted_mem, qc_artifact, qc_trace = qc.review_and_promote(
        datapack_id=dp.datapack_id,
        memory=res1.private_memory,
        patch_artifact=res1.patch_artifact,
        session_id="sess-qc-01",
    )

    # 5. Fresh Coder Session 2 (Tool B: Cursor) retrieves promoted SHARED memory and applies it
    coder2 = CoderAgent(backend, agent_id="cursor:gamelan-api", session_id="sess-cursor-02")
    res2 = coder2.execute_task(dp.datapack_id, TASK_SQL_PAYMENT, use_memory=True)

    # 6. Stage one more PRIVATE memory in the promotion queue for interactive dashboard demo
    coder3 = CoderAgent(backend, agent_id="codex:gamelan-api", session_id="sess-codex-03")
    res3 = coder3.execute_task(dp.datapack_id, TASK_LOG_AUTH, use_memory=True)

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

    all_traces = [t.to_dict() for t in backend.list_decision_traces(dp.datapack_id)]
    all_artifacts = [a.to_dict() for a in backend.list_artifacts(dp.datapack_id)]
    private_memories = [m.to_dict() for m in backend.list_memories(dp.datapack_id, status="private")]
    shared_memories = [m.to_dict() for m in backend.list_memories(dp.datapack_id, status="shared")]
    conversations = [t.to_dict() for t in backend.search_conversations(dp.datapack_id, limit=50)]

    summary: dict[str, Any] = {
        "backend": backend.backend_name,
        "datapack": dp.to_dict(),
        "elapsed_ms": elapsed_ms,
        "kb_documents_seeded": len(kb_doc_ids),
        "gate_verification": {
            "private_memory_id": res1.private_memory.memory_id,
            "shared_hits_before_qc_approval": len(pre_promotion_hits),
            "promoted_memory_id": promoted_mem.memory_id,
            "promoted_by": promoted_mem.promoted_by,
            "shared_hits_after_qc_approval": len(res2.source_memory_ids),
            "gate_enforced": len(pre_promotion_hits) == 0 and len(res2.source_memory_ids) >= 1,
        },
        "session_1_claude_code": {
            "agent_id": res1.agent_id,
            "violations": res1.violations,
            "token_estimate": res1.token_estimate,
            "private_memory_written": res1.private_memory.memory_id,
            "patch_version": res1.patch_artifact.version,
            "trace_id": res1.trace.trace_id,
        },
        "qc_review": {
            "agent_id": qc.agent_id,
            "promoted_memory_id": promoted_mem.memory_id,
            "qc_report_artifact": qc_artifact.name,
            "trace_id": qc_trace.trace_id,
        },
        "session_2_cursor_fresh": {
            "agent_id": res2.agent_id,
            "used_shared_memory": res2.used_shared_memory,
            "source_memory_ids": res2.source_memory_ids,
            "violations": res2.violations,
            "token_estimate": res2.token_estimate,
            "patch_version": res2.patch_artifact.version,
            "trace_replay": res2.trace.to_dict(),
        },
        "pending_promotion_queue": {
            "count": len(private_memories),
            "staged_memory_id": res3.private_memory.memory_id if res3.private_memory else None,
        },
        "counts": {
            "knowledge_docs": len(kb_doc_ids),
            "private_memories": len(private_memories),
            "shared_memories": len(shared_memories),
            "conversations": len(conversations),
            "decision_traces": len(all_traces),
            "artifacts": len(all_artifacts),
        },
        "private_memories": private_memories,
        "shared_memories": shared_memories,
        "decision_traces": all_traces,
        "artifacts": all_artifacts,
    }

    if output_json_path:
        safe_output_path = resolve_safe_path(output_json_path)
        safe_output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(safe_output_path, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=2)

    return summary


if __name__ == "__main__":
    backend = create_backend("local", db_path="gamelan_memory.db")
    result = run_demo(backend, output_json_path="results/demo_run_local.json")
    print(json.dumps(result["gate_verification"], indent=2))
