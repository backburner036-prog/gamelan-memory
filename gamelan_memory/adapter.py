"""Abstract adapter interface and backend factory for Gamelan Memory."""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Any

from .models import (
    Artifact,
    ConversationTurn,
    Datapack,
    DecisionTrace,
    KnowledgeDoc,
    MemoryItem,
)


class MemoryBackend(ABC):
    """Unified interface implemented by both LocalSQLiteAdapter and MekoAdapter."""

    backend_name: str = "abstract"

    @abstractmethod
    def create_datapack(self, name: str, description: str = "") -> Datapack:
        """Create a project datapack."""

    @abstractmethod
    def get_datapack(self, datapack_id: str) -> Datapack | None:
        """Fetch a datapack by ID."""

    @abstractmethod
    def list_datapacks(self) -> list[Datapack]:
        """List all accessible datapacks."""

    @abstractmethod
    def add_knowledge(
        self,
        datapack_id: str,
        title: str,
        content: str,
        doc_type: str = "standard",
        tags: list[str] | None = None,
    ) -> KnowledgeDoc:
        """Add a project standard or ADR document to the knowledge base."""

    @abstractmethod
    def list_knowledge(self, datapack_id: str) -> list[KnowledgeDoc]:
        """List knowledge base documents in a datapack."""

    @abstractmethod
    def search_knowledge(
        self, datapack_id: str, query: str, limit: int = 5
    ) -> list[KnowledgeDoc]:
        """Search the project knowledge base."""

    @abstractmethod
    def add_memory(
        self,
        datapack_id: str,
        agent_id: str,
        content: str,
        title: str = "",
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        conversation_id: str | None = None,
    ) -> MemoryItem:
        """Write a new finding as PRIVATE memory (never shared until promoted)."""

    @abstractmethod
    def list_memories(
        self, datapack_id: str, status: str | None = None
    ) -> list[MemoryItem]:
        """List memories filtered by status ('private', 'shared', or None for all)."""

    @abstractmethod
    def search_memories(
        self,
        datapack_id: str,
        query: str,
        scope: str = "shared",
        agent_id: str | None = None,
        limit: int = 5,
    ) -> list[MemoryItem]:
        """Search memories.

        scope='shared' returns ONLY QC/human-approved promoted memories.
        scope='private' returns unpromoted memories for agent_id.
        scope='all' returns shared memories plus agent_id's private memories.
        """

    @abstractmethod
    def promote_memory(
        self,
        datapack_id: str,
        memory_id: str,
        reviewer_id: str,
        reason: str = "",
    ) -> MemoryItem:
        """Approve and promote a PRIVATE memory into SHARED project memory."""

    @abstractmethod
    def create_conversation(
        self,
        datapack_id: str,
        agent_id: str,
        session_id: str,
        title: str,
    ) -> str:
        """Create or reconnect a conversation thread for an agent session."""

    @abstractmethod
    def add_conversation_turn(
        self,
        datapack_id: str,
        conversation_id: str,
        agent_id: str,
        user_input: str,
        agent_output: str,
        reasoning: str = "",
        plan: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ConversationTurn:
        """Record an agent conversation turn."""

    @abstractmethod
    def search_conversations(
        self,
        datapack_id: str,
        query: str = "",
        agent_id: str | None = None,
        limit: int = 20,
    ) -> list[ConversationTurn]:
        """Search conversation turns across agents."""

    @abstractmethod
    def record_decision_trace(
        self,
        datapack_id: str,
        agent_id: str,
        session_id: str,
        action: str,
        context_used: list[str],
        source_memory_ids: list[str],
        reason: str,
        token_estimate: int,
        outcome: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> DecisionTrace:
        """Record a structured decision trace for audit and replay."""

    @abstractmethod
    def list_decision_traces(
        self, datapack_id: str, session_id: str | None = None
    ) -> list[DecisionTrace]:
        """List recorded decision traces in chronological order."""

    @abstractmethod
    def put_artifact(
        self,
        datapack_id: str,
        name: str,
        artifact_type: str,
        content: str,
        agent_id: str,
        trace_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> Artifact:
        """Store a versioned artifact linked to a decision trace."""

    @abstractmethod
    def list_artifacts(
        self, datapack_id: str, trace_id: str | None = None
    ) -> list[Artifact]:
        """List artifacts in a datapack, optionally filtered by trace_id."""

    @abstractmethod
    def get_artifact(self, datapack_id: str, artifact_id: str) -> Artifact | None:
        """Retrieve a single artifact by ID."""


def create_backend(
    backend: str = "local",
    db_path: str = "gamelan_memory.db",
    meko_url: str | None = None,
    meko_api_key: str | None = None,
) -> MemoryBackend:
    """Create either the offline SQLite fallback or the Meko adapter."""
    if backend == "local":
        from .local_adapter import LocalSQLiteAdapter

        return LocalSQLiteAdapter(db_path=db_path)
    if backend == "meko":
        from .meko_adapter import MekoAdapter

        url = meko_url or os.environ.get("MEKO_URL", "http://127.0.0.1:7777")
        api_key = meko_api_key or os.environ.get("MEKO_API_KEY", "")
        if not api_key:
            raise ValueError(
                "MEKO_API_KEY environment variable is required for backend='meko'. "
                "For self-hosted Meko, export MEKO_API_KEY=\"$(meko token)\"."
            )
        return MekoAdapter(base_url=url, api_key=api_key)
    raise ValueError(f"Unsupported backend: {backend!r}. Expected 'local' or 'meko'.")
