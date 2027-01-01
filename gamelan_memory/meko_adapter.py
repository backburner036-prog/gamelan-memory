"""Meko REST + MCP JSON-RPC implementation of MemoryBackend.

Works against both self-hosted open-source Meko (http://127.0.0.1:7777) and
Meko Cloud via MEKO_URL and MEKO_API_KEY environment variables.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import tempfile
import urllib.error
import urllib.request
import uuid
from typing import Any, Callable

from .adapter import MemoryBackend
from .local_adapter import score_text
from .models import (
    Artifact,
    ConversationTurn,
    Datapack,
    DecisionTrace,
    KnowledgeDoc,
    MemoryItem,
    utc_now,
)

TransportFn = Callable[[str, str, dict[str, str], bytes | None], tuple[int, str]]


def _default_http_transport(
    method: str, url: str, headers: dict[str, str], body: bytes | None
) -> tuple[int, str]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Meko HTTP {exc.code} on {method} {url}: {err_body}") from exc


class MekoAdapter(MemoryBackend):
    """Adapter speaking Meko's REST API (/api/v1) and MCP JSON-RPC (/mcp)."""

    backend_name = "meko"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        mcp_url: str | None = None,
        transport: TransportFn | None = None,
        user_agent: str = "gamelan-memory/0.1",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.mcp_url = (mcp_url or f"{self.base_url}/mcp").rstrip("/")
        self.api_key = api_key
        self._transport = transport or _default_http_transport
        self._user_agent = user_agent
        self._rpc_id = 0

        # Lightweight in-process index for metadata Meko stores across separate
        # surfaces (e.g. governance reviewer/reason, trace links, artifact versions).
        self._default_conv_by_dp: dict[str, str] = {}
        self._knowledge_cache: dict[str, list[KnowledgeDoc]] = {}
        self._memory_meta: dict[str, dict[str, Any]] = {}
        self._turns_cache: dict[str, list[ConversationTurn]] = {}
        self._traces_cache: dict[str, list[DecisionTrace]] = {}
        self._artifacts_cache: dict[str, list[Artifact]] = {}

    def _rest(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}/api/v1{path}"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "User-Agent": self._user_agent,
            "Content-Type": "application/json",
        }
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        status, text = self._transport(method, url, headers, body)
        if status >= 400:
            raise RuntimeError(f"Meko REST error {status} on {method} {path}: {text}")
        return json.loads(text) if text.strip() else {}

    def _mcp(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self._rpc_id += 1
        payload = {
            "jsonrpc": "2.0",
            "id": self._rpc_id,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "User-Agent": self._user_agent,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        status, raw = self._transport(
            "POST", self.mcp_url, headers, json.dumps(payload).encode("utf-8")
        )
        if status >= 400:
            raise RuntimeError(f"Meko MCP HTTP {status} calling {tool_name}: {raw}")
        for line in raw.splitlines():
            if line.startswith("data: "):
                raw = line[6:]
                break
        envelope = json.loads(raw)
        if "error" in envelope:
            raise RuntimeError(f"Meko MCP JSON-RPC error on {tool_name}: {envelope['error']}")
        result = envelope.get("result", {})
        content = result.get("content", [])
        text = content[0].get("text", "{}") if content else "{}"
        parsed = json.loads(text) if text.strip().startswith(("{", "[")) else {"text": text}
        if result.get("isError") or (isinstance(parsed, dict) and parsed.get("error")):
            raise RuntimeError(f"Meko MCP tool error on {tool_name}: {parsed}")
        return parsed if isinstance(parsed, dict) else {"items": parsed}

    def _ensure_conversation(self, datapack_id: str, agent_id: str = "gamelan:system") -> str:
        if datapack_id in self._default_conv_by_dp:
            return self._default_conv_by_dp[datapack_id]
        conv_id = self.create_conversation(
            datapack_id=datapack_id,
            agent_id=agent_id,
            session_id=f"gamelan-sys-{datapack_id[:8]}",
            title="Gamelan Memory System Channel",
        )
        self._default_conv_by_dp[datapack_id] = conv_id
        return conv_id

    def create_datapack(self, name: str, description: str = "") -> Datapack:
        res = self._rest("POST", "/datapacks", {"name": name, "description": description})
        data = res.get("data", res)
        dp_id = data["datapack_id"]
        return Datapack(
            datapack_id=dp_id,
            name=data.get("name", name),
            description=description,
            backend=self.backend_name,
            created_at=utc_now(),
        )

    def delete_datapack(self, datapack_id: str) -> None:
        """Delete a datapack on Meko (helpful for test/demo cleanup)."""
        self._rest("DELETE", f"/datapacks/{datapack_id}")

    def get_datapack(self, datapack_id: str) -> Datapack | None:
        try:
            res = self._rest("GET", f"/datapacks/{datapack_id}")
        except RuntimeError:
            return None
        data = res.get("data", res)
        return Datapack(
            datapack_id=data.get("datapack_id", datapack_id),
            name=data.get("datapack_name", data.get("name", "")),
            description=data.get("description", ""),
            backend=self.backend_name,
            created_at=data.get("created_at", utc_now()),
        )

    def list_datapacks(self) -> list[Datapack]:
        res = self._rest("GET", "/datapacks?limit=100")
        data = res.get("data", res) if isinstance(res, dict) else res
        items = data.get("items", data) if isinstance(data, dict) else data
        return [
            Datapack(
                datapack_id=item["datapack_id"],
                name=item.get("datapack_name", item.get("name", "")),
                description=item.get("description", ""),
                backend=self.backend_name,
                created_at=item.get("created_at", utc_now()),
            )
            for item in items
        ]

    def add_knowledge(
        self,
        datapack_id: str,
        title: str,
        content: str,
        doc_type: str = "standard",
        tags: list[str] | None = None,
    ) -> KnowledgeDoc:
        conv_id = self._ensure_conversation(datapack_id, "coordinator:gamelan")
        slug = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in title.lower())[:40]
        body = f"# {title}\nType: {doc_type}\nTags: {', '.join(tags or [])}\n\n{content}\n"
        tmp_path = os.path.join(tempfile.gettempdir(), f"gamelan_kb_{slug}_{uuid.uuid4().hex[:6]}.md")
        with open(tmp_path, "w", encoding="utf-8") as fh:
            fh.write(body)
        try:
            res = self._mcp(
                "knowledgebase_upload_file",
                {
                    "datapack_id": datapack_id,
                    "conversation_id": conv_id,
                    "agent_id": "coordinator:gamelan",
                    "path": tmp_path,
                },
            )
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

        doc = KnowledgeDoc(
            doc_id=res.get("document_key", f"kb-{uuid.uuid4().hex[:10]}"),
            datapack_id=datapack_id,
            title=title,
            content=content,
            doc_type=doc_type,
            tags=list(tags or []),
            created_at=utc_now(),
        )
        self._knowledge_cache.setdefault(datapack_id, []).append(doc)
        return doc

    def list_knowledge(self, datapack_id: str) -> list[KnowledgeDoc]:
        return list(self._knowledge_cache.get(datapack_id, []))

    def search_knowledge(
        self, datapack_id: str, query: str, limit: int = 5
    ) -> list[KnowledgeDoc]:
        conv_id = self._ensure_conversation(datapack_id)
        res = self._mcp(
            "knowledgebase_search",
            {
                "datapack_id": datapack_id,
                "conversation_id": conv_id,
                "query": query,
                "limit": limit,
            },
        )
        results: list[KnowledgeDoc] = []
        for item in res.get("results", []):
            meta = item.get("metadata_filters") or {}
            if meta.get("source") == "memory":
                continue
            results.append(
                KnowledgeDoc(
                    doc_id=str(item.get("document_id", item.get("id", ""))),
                    datapack_id=datapack_id,
                    title=str(meta.get("filename", "Knowledge Chunk")),
                    content=str(item.get("chunk_text", "")),
                    doc_type="standard",
                    score=round(float(item.get("rerank_score", 0.5)), 4),
                )
            )
        if results:
            return results[:limit]
        # While Meko's async KB indexer is still processing a freshly uploaded doc,
        # fall back to scoring cached docs uploaded in this session.
        scored: list[KnowledgeDoc] = []
        for doc in self._knowledge_cache.get(datapack_id, []):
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
        conv_id = conversation_id or self._ensure_conversation(datapack_id, agent_id)
        meta = dict(metadata or {})
        meta["title"] = title or content[:64]
        meta["tags"] = list(tags or [])
        res = self._mcp(
            "memory_add",
            {
                "datapack_id": datapack_id,
                "conversation_id": conv_id,
                "agent_id": agent_id,
                "text": content,
                "metadata": meta,
            },
        )
        items = res.get("results", [])
        mem_id = str(items[0]["id"]) if items else f"mem-{uuid.uuid4().hex[:10]}"
        self._memory_meta[mem_id] = {
            "title": meta["title"],
            "tags": meta["tags"],
            "metadata": meta,
        }
        return MemoryItem(
            memory_id=mem_id,
            datapack_id=datapack_id,
            agent_id=agent_id,
            title=meta["title"],
            content=content,
            status="private",
            tags=meta["tags"],
            metadata=meta,
            created_at=utc_now(),
        )

    def list_memories(
        self, datapack_id: str, status: str | None = None
    ) -> list[MemoryItem]:
        conv_id = self._ensure_conversation(datapack_id)
        items: list[MemoryItem] = []

        if status in (None, "private"):
            res = self._mcp(
                "memory_get_all",
                {"datapack_id": datapack_id, "conversation_id": conv_id, "promoted": False},
            )
            for m in res.get("memories", []):
                mid = str(m["id"])
                extra = self._memory_meta.get(mid, {})
                items.append(
                    MemoryItem(
                        memory_id=mid,
                        datapack_id=datapack_id,
                        agent_id=str(m.get("agent_id", "")),
                        title=extra.get("title", str(m.get("data", ""))[:64]),
                        content=str(m.get("data", "")),
                        status="private",
                        tags=list(extra.get("tags", [])),
                        metadata=dict(extra.get("metadata", {})),
                        created_at=str(m.get("created_at", utc_now())),
                    )
                )

        if status in (None, "shared"):
            res = self._mcp(
                "memory_get_all",
                {"datapack_id": datapack_id, "conversation_id": conv_id, "promoted": True},
            )
            for m in res.get("promoted_memories", []):
                mid = str(m["id"])
                extra = self._memory_meta.get(mid, {})
                items.append(
                    MemoryItem(
                        memory_id=mid,
                        datapack_id=datapack_id,
                        agent_id=str(m.get("agent_id", "")),
                        title=extra.get("title", str(m.get("data", ""))[:64]),
                        content=str(m.get("data", "")),
                        status="shared",
                        tags=list(extra.get("tags", [])),
                        metadata=dict(extra.get("metadata", {})),
                        created_at=str(m.get("created_at", utc_now())),
                        promoted_at=str(m.get("promoted_to_kb_at", "")),
                        promoted_by=extra.get("promoted_by"),
                        promotion_reason=extra.get("promotion_reason"),
                    )
                )

        return items

    def search_memories(
        self,
        datapack_id: str,
        query: str,
        scope: str = "shared",
        agent_id: str | None = None,
        limit: int = 5,
    ) -> list[MemoryItem]:
        conv_id = self._ensure_conversation(datapack_id, agent_id or "gamelan:search")
        results: list[MemoryItem] = []

        if scope in ("shared", "all"):
            res = self._mcp(
                "knowledgebase_search",
                {
                    "datapack_id": datapack_id,
                    "conversation_id": conv_id,
                    "agent_id": agent_id or "gamelan:search",
                    "query": query,
                    "limit": limit,
                },
            )
            for hit in res.get("results", []):
                meta = hit.get("metadata_filters") or {}
                if meta.get("source") != "memory":
                    continue
                mid = str(meta.get("memory_id", hit.get("id", "")))
                extra = self._memory_meta.get(mid, {})
                results.append(
                    MemoryItem(
                        memory_id=mid,
                        datapack_id=datapack_id,
                        agent_id=str(meta.get("agent_id", "")),
                        title=extra.get("title", str(hit.get("chunk_text", ""))[:64]),
                        content=str(hit.get("chunk_text", "")),
                        status="shared",
                        tags=list(extra.get("tags", [])),
                        metadata=dict(extra.get("metadata", {})),
                        promoted_by=extra.get("promoted_by"),
                        promotion_reason=extra.get("promotion_reason"),
                        score=round(float(hit.get("rerank_score", 0.5)), 4),
                    )
                )

        if scope in ("private", "all"):
            res = self._mcp(
                "memory_search",
                {
                    "datapack_id": datapack_id,
                    "conversation_id": conv_id,
                    "agent_id": agent_id or "gamelan:search",
                    "query": query,
                    "limit": limit,
                },
            )
            for hit in res.get("results", res.get("memories", [])):
                mid = str(hit.get("id", ""))
                hit_agent = str(hit.get("agent_id", ""))
                if agent_id and hit_agent and hit_agent != agent_id:
                    continue
                extra = self._memory_meta.get(mid, {})
                results.append(
                    MemoryItem(
                        memory_id=mid,
                        datapack_id=datapack_id,
                        agent_id=hit_agent,
                        title=extra.get("title", str(hit.get("memory", hit.get("data", "")))[:64]),
                        content=str(hit.get("memory", hit.get("data", ""))),
                        status="private",
                        tags=list(extra.get("tags", [])),
                        metadata=dict(extra.get("metadata", {})),
                        score=round(float(hit.get("score", 0.5)), 4),
                    )
                )

        results.sort(key=lambda m: m.score, reverse=True)
        return results[:limit]

    def promote_memory(
        self,
        datapack_id: str,
        memory_id: str,
        reviewer_id: str,
        reason: str = "",
    ) -> MemoryItem:
        conv_id = self._ensure_conversation(datapack_id, reviewer_id)
        res = self._mcp(
            "memory_promote",
            {
                "datapack_id": datapack_id,
                "conversation_id": conv_id,
                "agent_id": reviewer_id,
                "memory_ids": [memory_id],
            },
        )
        if memory_id in res.get("not_found_ids", []):
            raise KeyError(f"Memory {memory_id!r} not found in Meko datapack {datapack_id!r}")

        extra = self._memory_meta.setdefault(memory_id, {})
        extra["promoted_by"] = reviewer_id
        extra["promotion_reason"] = reason

        promoted = self.list_memories(datapack_id, status="shared")
        for mem in promoted:
            if mem.memory_id == memory_id:
                mem.promoted_by = reviewer_id
                mem.promotion_reason = reason
                return mem
        return MemoryItem(
            memory_id=memory_id,
            datapack_id=datapack_id,
            agent_id="",
            title=extra.get("title", ""),
            content="",
            status="shared",
            promoted_at=utc_now(),
            promoted_by=reviewer_id,
            promotion_reason=reason,
        )

    def create_conversation(
        self,
        datapack_id: str,
        agent_id: str,
        session_id: str,
        title: str,
    ) -> str:
        res = self._mcp(
            "conversation_create",
            {
                "datapack_id": datapack_id,
                "agent_id": agent_id,
                "session_id": session_id,
                "title": title,
            },
        )
        conv_id = str(res["id"])
        self._default_conv_by_dp.setdefault(datapack_id, conv_id)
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
        res = self._mcp(
            "conversation_add_message",
            {
                "datapack_id": datapack_id,
                "conversation_id": conversation_id,
                "agent_id": agent_id,
                "input": user_input,
                "output": agent_output,
                "reasoning": reasoning,
                "plan": list(plan or []),
                "metadata": dict(metadata or {}),
            },
        )
        turn = ConversationTurn(
            turn_id=str(res.get("message_id", f"turn-{uuid.uuid4().hex[:10]}")),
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
        self._turns_cache.setdefault(datapack_id, []).append(turn)
        return turn

    def search_conversations(
        self,
        datapack_id: str,
        query: str = "",
        agent_id: str | None = None,
        limit: int = 20,
    ) -> list[ConversationTurn]:
        turns = list(self._turns_cache.get(datapack_id, []))
        if agent_id:
            turns = [t for t in turns if t.agent_id == agent_id]
        if not query.strip():
            return turns[:limit]
        scored = [
            (score_text(query, f"{t.user_input}\n{t.agent_output}\n{t.reasoning}"), t)
            for t in turns
        ]
        scored = [(s, t) for s, t in scored if s > 0]
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [t for _, t in scored[:limit]]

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
        # Persist trace payload as a Meko artifact so it survives in the datapack.
        conv_id = self._ensure_conversation(datapack_id, agent_id)
        trace_json = json.dumps(trace.to_dict(), indent=2)
        self._mcp(
            "artifact_put",
            {
                "datapack_id": datapack_id,
                "conversation_id": conv_id,
                "agent_id": agent_id,
                "filename": f"trace_{trace.trace_id}.json",
                "content_type": "application/json",
                "content_base64": base64.b64encode(trace_json.encode("utf-8")).decode("ascii"),
            },
        )
        self._traces_cache.setdefault(datapack_id, []).append(trace)
        return trace

    def list_decision_traces(
        self, datapack_id: str, session_id: str | None = None
    ) -> list[DecisionTrace]:
        traces = list(self._traces_cache.get(datapack_id, []))
        if session_id:
            traces = [t for t in traces if t.session_id == session_id]
        return traces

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
        conv_id = self._ensure_conversation(datapack_id, agent_id)
        existing = [
            a for a in self._artifacts_cache.get(datapack_id, []) if a.name == name
        ]
        version = len(existing) + 1
        res = self._mcp(
            "artifact_put",
            {
                "datapack_id": datapack_id,
                "conversation_id": conv_id,
                "agent_id": agent_id,
                "filename": f"{name}.v{version}",
                "content_type": "text/plain",
                "content_base64": base64.b64encode(content.encode("utf-8")).decode("ascii"),
            },
        )
        art = Artifact(
            artifact_id=str(res.get("artifact_id", f"art-{uuid.uuid4().hex[:10]}")),
            datapack_id=datapack_id,
            name=name,
            artifact_type=artifact_type,
            version=version,
            content=content,
            content_hash=str(
                res.get(
                    "content_hash",
                    hashlib.sha256(content.encode("utf-8")).hexdigest(),
                )
            ),
            agent_id=agent_id,
            trace_id=trace_id,
            metadata=dict(metadata or {}),
            created_at=str(res.get("created_at", utc_now())),
        )
        self._artifacts_cache.setdefault(datapack_id, []).append(art)
        return art

    def list_artifacts(
        self, datapack_id: str, trace_id: str | None = None
    ) -> list[Artifact]:
        arts = list(self._artifacts_cache.get(datapack_id, []))
        if trace_id:
            arts = [a for a in arts if a.trace_id == trace_id]
        return arts

    def get_artifact(self, datapack_id: str, artifact_id: str) -> Artifact | None:
        for art in self._artifacts_cache.get(datapack_id, []):
            if art.artifact_id == artifact_id:
                return art
        return None
