"""Seed project standards and Architecture Decision Records (ADRs)."""

from __future__ import annotations

PROJECT_STANDARDS: list[dict[str, object]] = [
    {
        "title": "ADR-001: Parameterized SQL and Structured DB Timeout Errors (SEC-SQL-001)",
        "doc_type": "adr",
        "tags": ["sql", "security", "database", "timeout", "SEC-SQL-001", "ERR_DB_TIMEOUT"],
        "content": (
            "All database queries MUST use parameterized placeholders ($1 / ?) and never "
            "f-string or % interpolation. Timeout exceptions MUST be caught explicitly and "
            "mapped to error code ERR_DB_TIMEOUT with query_name metadata."
        ),
    },
    {
        "title": "ADR-002: Structured JSON Logging without Secrets (OBS-LOG-001)",
        "doc_type": "adr",
        "tags": ["logging", "observability", "security", "pii", "OBS-LOG-001"],
        "content": (
            "Services MUST emit structured JSON logs with trace_id, service, and error_code. "
            "Authorization headers, API keys, and raw customer emails MUST be redacted before logging."
        ),
    },
    {
        "title": "ADR-003: Stable API Error Envelope (API-ERR-001)",
        "doc_type": "standard",
        "tags": ["api", "errors", "http", "envelope", "API-ERR-001"],
        "content": (
            "HTTP error responses MUST return {\"error\": {\"code\": \"ERR_...\", \"message\": \"...\", "
            "\"request_id\": \"...\"}} and MUST NEVER expose Python stack traces or raw SQL errors."
        ),
    },
    {
        "title": "ADR-004: Outbound HTTP Timeouts and Bounded Retries (REL-HTTP-001)",
        "doc_type": "standard",
        "tags": ["http", "timeout", "retry", "resilience", "REL-HTTP-001"],
        "content": (
            "Every outbound HTTP client call MUST specify connect and read timeouts (<= 5s). "
            "Retries MUST use bounded exponential backoff with jitter and retry only 429/503."
        ),
    },
    {
        "title": "ADR-005: Cursor Pagination and Mutation Idempotency (API-PAG-001)",
        "doc_type": "standard",
        "tags": ["pagination", "cursor", "idempotency", "payments", "API-PAG-001"],
        "content": (
            "Collection endpoints MUST use cursor-based pagination capped at limit <= 100. "
            "All payment and order creation endpoints MUST require an Idempotency-Key header."
        ),
    },
]
