"""Core domain models for Gamelan Memory."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def estimate_tokens(text: str) -> int:
    """Deterministic lightweight token estimator (~4 chars per token)."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


@dataclass
class Datapack:
    datapack_id: str
    name: str
    description: str
    backend: str
    created_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class KnowledgeDoc:
    doc_id: str
    datapack_id: str
    title: str
    content: str
    doc_type: str = "standard"
    tags: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now)
    score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MemoryItem:
    memory_id: str
    datapack_id: str
    agent_id: str
    title: str
    content: str
    status: str = "private"  # "private" | "shared"
    tags: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now)
    promoted_at: str | None = None
    promoted_by: str | None = None
    promotion_reason: str | None = None
    score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ConversationTurn:
    turn_id: str
    conversation_id: str
    datapack_id: str
    agent_id: str
    user_input: str
    agent_output: str
    reasoning: str = ""
    plan: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DecisionTrace:
    trace_id: str
    datapack_id: str
    agent_id: str
    session_id: str
    action: str
    context_used: list[str]
    source_memory_ids: list[str]
    reason: str
    token_estimate: int
    outcome: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Artifact:
    artifact_id: str
    datapack_id: str
    name: str
    artifact_type: str  # "patch" | "qc_report" | "trace" | "benchmark"
    version: int
    content: str
    content_hash: str
    agent_id: str
    trace_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
