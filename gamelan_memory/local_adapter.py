"""Offline SQLite implementation of MemoryBackend (zero external dependencies)."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from typing import Any
from urllib.parse import quote

from .adapter import MemoryBackend
from .paths import resolve_safe_path
from .models import (
    Artifact,
    ConversationTurn,
    Datapack,
    DecisionTrace,
    KnowledgeDoc,
    MemoryItem,
    utc_now,
)

_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "are",
        "was",
        "were",
        "have",
        "has",
        "had",
        "not",
        "but",
        "all",
        "any",
        "can",
        "use",
        "using",
        "into",
        "when",
        "must",
        "should",
        "our",
        "your",
    }
)


def _tokenize(text: str) -> set[str]:
    tokens = set(_TOKEN_RE.findall(text.lower()))
    return {t for t in tokens if len(t) >= 2 and t not in _STOPWORDS}


def score_text(query: str, text: str, tags: list[str] | None = None) -> float:
    """Deterministic lexical overlap + exact phrase bonus scorer."""
    q_tokens = _tokenize(query)
    if not q_tokens:
        return 0.0
    haystack = text + (" " + " ".join(tags) if tags else "")
    h_tokens = _tokenize(haystack)
    overlap = q_tokens & h_tokens
    if not overlap:
        return 0.0
    coverage = len(overlap) / len(q_tokens)
    phrase_bonus = 0.25 if query.strip().lower() in haystack.lower() else 0.0
    return round(min(1.0, coverage * 0.85 + phrase_bonus), 4)


class LocalSQLiteAdapter(MemoryBackend):
    """Local offline SQLite backend with identical semantics to Meko."""

    backend_name = "local-sqlite"

    def __init__(self, db_path: str = ":memory:") -> None:
        if db_path == ":memory:":
            self.db_path = db_path
            self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        else:
            # A caller-supplied path must never be interpreted as a SQLite
            # URI (e.g. "file:/etc/passwd?mode=ro" or "?cache=shared"
            # parameters): reject URI syntax, confine the path to the
            # working/temp directory, then percent-encode it into a URI
            # we construct ourselves so '?', '#', and spaces in a real
            # filename stay literal filename characters.
            if db_path.strip().lower().startswith("file:"):
                raise ValueError(
                    "SQLite URI database paths are not accepted; "
                    f"pass a plain file path instead: {db_path!r}"
                )
            safe_db_path = resolve_safe_path(db_path)
            safe_db_path.parent.mkdir(parents=True, exist_ok=True)
            self.db_path = str(safe_db_path)
            uri = f"file:{quote(str(safe_db_path), safe='/:')}?mode=rwc"
            self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def close(self) -> None:
        self._conn.close()

    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS datapacks (
                datapack_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS knowledge_docs (
                doc_id TEXT PRIMARY KEY,
                datapack_id TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                doc_type TEXT NOT NULL,
                tags_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS memories (
                memory_id TEXT PRIMARY KEY,
                datapack_id TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                status TEXT NOT NULL,
                tags_json TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                promoted_at TEXT,
                promoted_by TEXT,
                promotion_reason TEXT
            );

            CREATE TABLE IF NOT EXISTS conversations (
                conversation_id TEXT PRIMARY KEY,
                datapack_id TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(datapack_id, session_id)
            );

            CREATE TABLE IF NOT EXISTS conversation_turns (
                turn_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                datapack_id TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                user_input TEXT NOT NULL,
                agent_output TEXT NOT NULL,
                reasoning TEXT NOT NULL,
                plan_json TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS decision_traces (
                trace_id TEXT PRIMARY KEY,
                datapack_id TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                action TEXT NOT NULL,
                context_used_json TEXT NOT NULL,
                source_memory_ids_json TEXT NOT NULL,
                reason TEXT NOT NULL,
                token_estimate INTEGER NOT NULL,
                outcome TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS artifacts (
                artifact_id TEXT PRIMARY KEY,
                datapack_id TEXT NOT NULL,
                name TEXT NOT NULL,
                artifact_type TEXT NOT NULL,
                version INTEGER NOT NULL,
                content TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                trace_id TEXT,
                metadata_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    def create_datapack(self, name: str, description: str = "") -> Datapack:
        dp = Datapack(
            datapack_id=f"dp-{uuid.uuid4().hex[:12]}",
            name=name,
            description=description,
            backend=self.backend_name,
            created_at=utc_now(),
        )
        self._conn.execute(
            "INSERT INTO datapacks (datapack_id, name, description, created_at) VALUES (?, ?, ?, ?)",
            (dp.datapack_id, dp.name, dp.description, dp.created_at),
        )
        self._conn.commit()
        return dp

    def get_datapack(self, datapack_id: str) -> Datapack | None:
        row = self._conn.execute(
            "SELECT * FROM datapacks WHERE datapack_id = ?", (datapack_id,)
        ).fetchone()
        if not row:
            return None
        return Datapack(
            datapack_id=row["datapack_id"],
            name=row["name"],
            description=row["description"],
            backend=self.backend_name,
            created_at=row["created_at"],
        )

    def list_datapacks(self) -> list[Datapack]:
        rows = self._conn.execute(
            "SELECT * FROM datapacks ORDER BY created_at DESC"
        ).fetchall()
        return [
            Datapack(
                datapack_id=r["datapack_id"],
                name=r["name"],
                description=r["description"],
                backend=self.backend_name,
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def add_knowledge(
        self,
        datapack_id: str,
        title: str,
        content: str,
        doc_type: str = "standard",
        tags: list[str] | None = None,
    ) -> KnowledgeDoc:
        doc = KnowledgeDoc(
            doc_id=f"kb-{uuid.uuid4().hex[:10]}",
            datapack_id=datapack_id,
            title=title,
            content=content,
            doc_type=doc_type,
            tags=list(tags or []),
            created_at=utc_now(),
        )
        self._conn.execute(
            """
            INSERT INTO knowledge_docs
            (doc_id, datapack_id, title, content, doc_type, tags_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                doc.doc_id,
                doc.datapack_id,
                doc.title,
                doc.content,
                doc.doc_type,
                json.dumps(doc.tags),
                doc.created_at,
            ),
        )
        self._conn.commit()
        return doc

    def list_knowledge(self, datapack_id: str) -> list[KnowledgeDoc]:
        rows = self._conn.execute(
            "SELECT * FROM knowledge_docs WHERE datapack_id = ? ORDER BY created_at ASC",
            (datapack_id,),
        ).fetchall()
        return [
            KnowledgeDoc(
                doc_id=r["doc_id"],
                datapack_id=r["datapack_id"],
                title=r["title"],
                content=r["content"],
                doc_type=r["doc_type"],
                tags=json.loads(r["tags_json"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def search_knowledge(
        self, datapack_id: str, query: str, limit: int = 5
    ) -> list[KnowledgeDoc]:
        docs = self.list_knowledge(datapack_id)
        scored: list[KnowledgeDoc] = []
        for doc in docs:
            sc = score_text(query, f"{doc.title}\n{doc.content}", doc.tags)
            if sc > 0:
                doc.score = sc
                scored.append(doc)
        scored.sort(key=lambda d: d.score, reverse=True)
        return scored[:limit]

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
        meta = dict(metadata or {})
        if conversation_id:
            meta["conversation_id"] = conversation_id
        mem = MemoryItem(
            memory_id=f"mem-{uuid.uuid4().hex[:10]}",
            datapack_id=datapack_id,
            agent_id=agent_id,
            title=title or content[:64],
            content=content,
            status="private",
            tags=list(tags or []),
            metadata=meta,
            created_at=utc_now(),
        )
        self._conn.execute(
            """
            INSERT INTO memories
            (memory_id, datapack_id, agent_id, title, content, status, tags_json,
             metadata_json, created_at, promoted_at, promoted_by, promotion_reason)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                mem.memory_id,
                mem.datapack_id,
                mem.agent_id,
                mem.title,
                mem.content,
                mem.status,
                json.dumps(mem.tags),
                json.dumps(mem.metadata),
                mem.created_at,
                None,
                None,
                None,
            ),
        )
        self._conn.commit()
        return mem

    def _row_to_memory(self, r: sqlite3.Row) -> MemoryItem:
        # sqlite3.Row is tuple-like; convert to a dict first so fields are
        # addressed by column name (robust to column reordering) instead of
        # relying on Row's string-key indexing.
        row = dict(r)
        return MemoryItem(
            memory_id=row["memory_id"],
            datapack_id=row["datapack_id"],
            agent_id=row["agent_id"],
            title=row["title"],
            content=row["content"],
            status=row["status"],
            tags=json.loads(row["tags_json"]),
            metadata=json.loads(row["metadata_json"]),
            created_at=row["created_at"],
            promoted_at=row["promoted_at"],
            promoted_by=row["promoted_by"],
            promotion_reason=row["promotion_reason"],
        )

    def list_memories(
        self, datapack_id: str, status: str | None = None
    ) -> list[MemoryItem]:
        if status:
            rows = self._conn.execute(
                "SELECT * FROM memories WHERE datapack_id = ? AND status = ? ORDER BY created_at ASC",
                (datapack_id, status),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM memories WHERE datapack_id = ? ORDER BY created_at ASC",
                (datapack_id,),
            ).fetchall()
        return [self._row_to_memory(r) for r in rows]

    def search_memories(
        self,
        datapack_id: str,
        query: str,
        scope: str = "shared",
        agent_id: str | None = None,
        limit: int = 5,
    ) -> list[MemoryItem]:
        if scope == "shared":
            candidates = self.list_memories(datapack_id, status="shared")
        elif scope == "private":
            candidates = [
                m
                for m in self.list_memories(datapack_id, status="private")
                if agent_id is None or m.agent_id == agent_id
            ]
        elif scope == "all":
            shared = self.list_memories(datapack_id, status="shared")
            private = [
                m
                for m in self.list_memories(datapack_id, status="private")
                if agent_id is None or m.agent_id == agent_id
            ]
            candidates = shared + private
        else:
            raise ValueError(f"Unsupported memory scope: {scope!r}")

        scored: list[MemoryItem] = []
        for mem in candidates:
            sc = score_text(query, f"{mem.title}\n{mem.content}", mem.tags)
            if sc > 0:
                mem.score = sc
                scored.append(mem)
        scored.sort(key=lambda m: m.score, reverse=True)
        return scored[:limit]

    def promote_memory(
        self,
        datapack_id: str,
        memory_id: str,
        reviewer_id: str,
        reason: str = "",
    ) -> MemoryItem:
        row = self._conn.execute(
            "SELECT * FROM memories WHERE datapack_id = ? AND memory_id = ?",
            (datapack_id, memory_id),
        ).fetchone()
        if not row:
            raise KeyError(f"Memory {memory_id!r} not found in datapack {datapack_id!r}")
        now = utc_now()
        self._conn.execute(
            """
            UPDATE memories
            SET status = 'shared', promoted_at = ?, promoted_by = ?, promotion_reason = ?
            WHERE datapack_id = ? AND memory_id = ?
            """,
            (now, reviewer_id, reason, datapack_id, memory_id),
        )
        self._conn.commit()
        updated = self._conn.execute(
            "SELECT * FROM memories WHERE datapack_id = ? AND memory_id = ?",
            (datapack_id, memory_id),
        ).fetchone()
        return self._row_to_memory(updated)

    def create_conversation(
        self,
        datapack_id: str,
        agent_id: str,
        session_id: str,
        title: str,
    ) -> str:
        existing = self._conn.execute(
            "SELECT conversation_id FROM conversations WHERE datapack_id = ? AND session_id = ?",
            (datapack_id, session_id),
        ).fetchone()
        if existing:
            return str(existing["conversation_id"])
        conv_id = f"conv-{uuid.uuid4().hex[:10]}"
        self._conn.execute(
            """
            INSERT INTO conversations
            (conversation_id, datapack_id, agent_id, session_id, title, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (conv_id, datapack_id, agent_id, session_id, title, utc_now()),
        )
        self._conn.commit()
        return conv_id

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
        turn = ConversationTurn(
            turn_id=f"turn-{uuid.uuid4().hex[:10]}",
            conversation_id=conversation_id,
            datapack_id=datapack_id,
            agent_id=agent_id,
            user_input=user_input,
            agent_output=agent_output,
            reasoning=reasoning,
            plan=list(plan or []),
            metadata=dict(metadata or {}),
            created_at=utc_now(),
        )
        self._conn.execute(
            """
            INSERT INTO conversation_turns
            (turn_id, conversation_id, datapack_id, agent_id, user_input, agent_output,
             reasoning, plan_json, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                turn.turn_id,
                turn.conversation_id,
                turn.datapack_id,
                turn.agent_id,
                turn.user_input,
                turn.agent_output,
                turn.reasoning,
                json.dumps(turn.plan),
                json.dumps(turn.metadata),
                turn.created_at,
            ),
        )
        self._conn.commit()
        return turn

    def search_conversations(
        self,
        datapack_id: str,
        query: str = "",
        agent_id: str | None = None,
        limit: int = 20,
    ) -> list[ConversationTurn]:
        if agent_id:
            rows = self._conn.execute(
                "SELECT * FROM conversation_turns WHERE datapack_id = ? AND agent_id = ? ORDER BY created_at ASC",
                (datapack_id, agent_id),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM conversation_turns WHERE datapack_id = ? ORDER BY created_at ASC",
                (datapack_id,),
            ).fetchall()
        turns = [
            ConversationTurn(
                turn_id=r["turn_id"],
                conversation_id=r["conversation_id"],
                datapack_id=r["datapack_id"],
                agent_id=r["agent_id"],
                user_input=r["user_input"],
                agent_output=r["agent_output"],
                reasoning=r["reasoning"],
                plan=json.loads(r["plan_json"]),
                metadata=json.loads(r["metadata_json"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]
        if not query.strip():
            return turns[:limit]
        matched = [
            (score_text(query, f"{t.user_input}\n{t.agent_output}\n{t.reasoning}"), t)
            for t in turns
        ]
        matched = [(s, t) for s, t in matched if s > 0]
        matched.sort(key=lambda pair: pair[0], reverse=True)
        return [t for _, t in matched[:limit]]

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
        trace = DecisionTrace(
            trace_id=f"trc-{uuid.uuid4().hex[:10]}",
            datapack_id=datapack_id,
            agent_id=agent_id,
            session_id=session_id,
            action=action,
            context_used=list(context_used),
            source_memory_ids=list(source_memory_ids),
            reason=reason,
            token_estimate=int(token_estimate),
            outcome=outcome,
            metadata=dict(metadata or {}),
            created_at=utc_now(),
        )
        self._conn.execute(
            """
            INSERT INTO decision_traces
            (trace_id, datapack_id, agent_id, session_id, action, context_used_json,
             source_memory_ids_json, reason, token_estimate, outcome, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                trace.trace_id,
                trace.datapack_id,
                trace.agent_id,
                trace.session_id,
                trace.action,
                json.dumps(trace.context_used),
                json.dumps(trace.source_memory_ids),
                trace.reason,
                trace.token_estimate,
                trace.outcome,
                json.dumps(trace.metadata),
                trace.created_at,
            ),
        )
        self._conn.commit()
        return trace

    def list_decision_traces(
        self, datapack_id: str, session_id: str | None = None
    ) -> list[DecisionTrace]:
        if session_id:
            rows = self._conn.execute(
                "SELECT * FROM decision_traces WHERE datapack_id = ? AND session_id = ? ORDER BY created_at ASC",
                (datapack_id, session_id),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM decision_traces WHERE datapack_id = ? ORDER BY created_at ASC",
                (datapack_id,),
            ).fetchall()
        return [
            DecisionTrace(
                trace_id=r["trace_id"],
                datapack_id=r["datapack_id"],
                agent_id=r["agent_id"],
                session_id=r["session_id"],
                action=r["action"],
                context_used=json.loads(r["context_used_json"]),
                source_memory_ids=json.loads(r["source_memory_ids_json"]),
                reason=r["reason"],
                token_estimate=int(r["token_estimate"]),
                outcome=r["outcome"],
                metadata=json.loads(r["metadata_json"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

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
        row = self._conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS max_v FROM artifacts WHERE datapack_id = ? AND name = ?",
            (datapack_id, name),
        ).fetchone()
        version = int(row["max_v"]) + 1
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        art = Artifact(
            artifact_id=f"art-{uuid.uuid4().hex[:10]}",
            datapack_id=datapack_id,
            name=name,
            artifact_type=artifact_type,
            version=version,
            content=content,
            content_hash=content_hash,
            agent_id=agent_id,
            trace_id=trace_id,
            metadata=dict(metadata or {}),
            created_at=utc_now(),
        )
        self._conn.execute(
            """
            INSERT INTO artifacts
            (artifact_id, datapack_id, name, artifact_type, version, content, content_hash,
             agent_id, trace_id, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                art.artifact_id,
                art.datapack_id,
                art.name,
                art.artifact_type,
                art.version,
                art.content,
                art.content_hash,
                art.agent_id,
                art.trace_id,
                json.dumps(art.metadata),
                art.created_at,
            ),
        )
        self._conn.commit()
        return art

    def list_artifacts(
        self, datapack_id: str, trace_id: str | None = None
    ) -> list[Artifact]:
        if trace_id:
            rows = self._conn.execute(
                "SELECT * FROM artifacts WHERE datapack_id = ? AND trace_id = ? ORDER BY created_at ASC",
                (datapack_id, trace_id),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM artifacts WHERE datapack_id = ? ORDER BY created_at ASC",
                (datapack_id,),
            ).fetchall()
        return [
            Artifact(
                artifact_id=r["artifact_id"],
                datapack_id=r["datapack_id"],
                name=r["name"],
                artifact_type=r["artifact_type"],
                version=int(r["version"]),
                content=r["content"],
                content_hash=r["content_hash"],
                agent_id=r["agent_id"],
                trace_id=r["trace_id"],
                metadata=json.loads(r["metadata_json"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def get_artifact(self, datapack_id: str, artifact_id: str) -> Artifact | None:
        r = self._conn.execute(
            "SELECT * FROM artifacts WHERE datapack_id = ? AND artifact_id = ?",
            (datapack_id, artifact_id),
        ).fetchone()
        if not r:
            return None
        return Artifact(
            artifact_id=r["artifact_id"],
            datapack_id=r["datapack_id"],
            name=r["name"],
            artifact_type=r["artifact_type"],
            version=int(r["version"]),
            content=r["content"],
            content_hash=r["content_hash"],
            agent_id=r["agent_id"],
            trace_id=r["trace_id"],
            metadata=json.loads(r["metadata_json"]),
            created_at=r["created_at"],
        )
