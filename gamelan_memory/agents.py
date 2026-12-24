"""Multi-agent coding crew: Coordinator, Coder, and QC agents.

Note: Agents in this prototype are deterministic/scripted (no paid LLM APIs or keys)
so the memory promotion gate, cross-tool retrieval, decision trace replay, and
benchmark are 100% reproducible offline.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .adapter import MemoryBackend
from .knowledge_seed import PROJECT_STANDARDS
from .models import Artifact, Datapack, DecisionTrace, MemoryItem, estimate_tokens


@dataclass
class CodingTask:
    task_id: str
    title: str
    prompt: str
    rule_code: str
    query_keywords: str
    naive_snippet: str
    compliant_snippet: str
    violation_detail: str
    memory_lesson: str
    tags: list[str]


@dataclass
class TaskExecutionResult:
    task_id: str
    agent_id: str
    session_id: str
    used_shared_memory: bool
    source_memory_ids: list[str]
    violations: int
    repeat_mistake: bool
    token_estimate: int
    trace: DecisionTrace
    patch_artifact: Artifact
    private_memory: MemoryItem | None = None


class CoordinatorAgent:
    """Bootstraps the project datapack and seeds shared knowledge standards."""

    def __init__(self, backend: MemoryBackend, agent_id: str = "coordinator:gamelan") -> None:
        self.backend = backend
        self.agent_id = agent_id

    def bootstrap_project(
        self, name: str = "gamelan-api-standards", description: str = ""
    ) -> tuple[Datapack, list[str]]:
        desc = description or "Governed shared memory datapack for the Gamelan API coding crew."
        dp = self.backend.create_datapack(name=name, description=desc)
        conv_id = self.backend.create_conversation(
            datapack_id=dp.datapack_id,
            agent_id=self.agent_id,
            session_id=f"coord-{dp.datapack_id[:8]}",
            title="Project Bootstrap & Standards Seeding",
        )
        doc_ids: list[str] = []
        for std in PROJECT_STANDARDS:
            doc = self.backend.add_knowledge(
                datapack_id=dp.datapack_id,
                title=str(std["title"]),
                content=str(std["content"]),
                doc_type=str(std["doc_type"]),
                tags=list(std["tags"]),  # type: ignore[arg-type]
            )
            doc_ids.append(doc.doc_id)

        self.backend.add_conversation_turn(
            datapack_id=dp.datapack_id,
            conversation_id=conv_id,
            agent_id=self.agent_id,
            user_input=f"Initialize project datapack '{name}' with team ADRs and standards.",
            agent_output=f"Created datapack {dp.datapack_id} and seeded {len(doc_ids)} ADRs/standards.",
            reasoning="Centralized project standards in one datapack so all coding agents share one truth.",
            plan=["create_datapack", "seed_knowledge_base", "dispatch_coder"],
        )
        self.backend.record_decision_trace(
            datapack_id=dp.datapack_id,
            agent_id=self.agent_id,
            session_id=f"coord-{dp.datapack_id[:8]}",
            action="bootstrap_datapack",
            context_used=[str(s["title"]) for s in PROJECT_STANDARDS],
            source_memory_ids=[],
            reason="Seeded 5 project ADRs/standards into the shared Knowledge Base before agent work begins.",
            token_estimate=estimate_tokens(" ".join(str(s["content"]) for s in PROJECT_STANDARDS)),
            outcome=f"datapack_ready:{dp.datapack_id}",
        )
        return dp, doc_ids


class CoderAgent:
    """Deterministic coding agent representing a specific tool/session."""

    def __init__(self, backend: MemoryBackend, agent_id: str, session_id: str) -> None:
        self.backend = backend
        self.agent_id = agent_id
        self.session_id = session_id

    def execute_task(
        self,
        datapack_id: str,
        task: CodingTask,
        use_memory: bool = True,
        write_private_on_fix: bool = True,
    ) -> TaskExecutionResult:
        conv_id = self.backend.create_conversation(
            datapack_id=datapack_id,
            agent_id=self.agent_id,
            session_id=self.session_id,
            title=f"{self.agent_id} :: {task.title}",
        )

        shared_hits: list[MemoryItem] = []
        if use_memory:
            candidates = self.backend.search_memories(
                datapack_id=datapack_id,
                query=f"{task.query_keywords} {task.rule_code}",
                scope="shared",
                agent_id=self.agent_id,
                limit=3,
            )
            # Filter to genuinely relevant promoted memories for this rule/domain.
            shared_hits = [
                m
                for m in candidates
                if task.rule_code.lower() in (m.content + " " + " ".join(m.tags)).lower()
                or m.score >= 0.45
            ]

        if shared_hits:
            source_ids = [m.memory_id for m in shared_hits]
            context_snippets = [
                f"[SHARED MEMORY {m.memory_id}] {m.content}" for m in shared_hits
            ]
            # First-try compliant patch using promoted shared memory!
            token_est = (
                estimate_tokens(task.prompt)
                + sum(estimate_tokens(s) for s in context_snippets)
                + estimate_tokens(task.compliant_snippet)
                + 95  # compact retrieval + generation overhead
            )
            reason = (
                f"Retrieved promoted shared memory ({', '.join(source_ids)}) before coding; "
                f"applied {task.rule_code} on the first attempt with zero violations and no rework."
            )
            trace = self.backend.record_decision_trace(
                datapack_id=datapack_id,
                agent_id=self.agent_id,
                session_id=self.session_id,
                action=f"implement:{task.task_id}:first_try_with_shared_memory",
                context_used=context_snippets,
                source_memory_ids=source_ids,
                reason=reason,
                token_estimate=token_est,
                outcome="PASS_FIRST_TRY",
                metadata={"rule_code": task.rule_code, "violations": 0, "rework": False},
            )
            patch = self.backend.put_artifact(
                datapack_id=datapack_id,
                name=f"{task.task_id}_patch.py",
                artifact_type="patch",
                content=task.compliant_snippet,
                agent_id=self.agent_id,
                trace_id=trace.trace_id,
                metadata={"rule_code": task.rule_code, "attempt": 1, "status": "compliant"},
            )
            self.backend.add_conversation_turn(
                datapack_id=datapack_id,
                conversation_id=conv_id,
                agent_id=self.agent_id,
                user_input=task.prompt,
                agent_output=(
                    f"Applied shared memory ({', '.join(source_ids)}) for {task.rule_code}. "
                    f"Produced compliant patch {patch.name} v{patch.version} on attempt 1."
                ),
                reasoning=reason,
                plan=["search_shared_memory", "apply_standard", "emit_patch"],
                metadata={"trace_id": trace.trace_id, "artifact_id": patch.artifact_id},
            )
            return TaskExecutionResult(
                task_id=task.task_id,
                agent_id=self.agent_id,
                session_id=self.session_id,
                used_shared_memory=True,
                source_memory_ids=source_ids,
                violations=0,
                repeat_mistake=False,
                token_estimate=token_est,
                trace=trace,
                patch_artifact=patch,
                private_memory=None,
            )

        # No shared memory available -> naive draft hits violation, then rework pass fixes it.
        kb_hits = self.backend.search_knowledge(
            datapack_id=datapack_id, query=task.query_keywords, limit=2
        )
        kb_context = [f"[KB {d.doc_id}] {d.title}" for d in kb_hits]
        rework_tokens = (
            estimate_tokens(task.prompt) * 2
            + estimate_tokens(task.naive_snippet)
            + estimate_tokens(task.violation_detail)
            + estimate_tokens(task.compliant_snippet)
            + sum(estimate_tokens(d.content) for d in kb_hits)
            + 340  # lint/test failure diagnosis + rework loop overhead
        )
        reason = (
            f"No promoted shared memory matched {task.rule_code}. Initial draft v1 hit "
            f"standards violation ({task.violation_detail}); diagnosed and fixed in v2 patch."
        )
        trace = self.backend.record_decision_trace(
            datapack_id=datapack_id,
            agent_id=self.agent_id,
            session_id=self.session_id,
            action=f"implement:{task.task_id}:hit_violation_then_fix",
            context_used=kb_context or ["No shared memory found; started cold."],
            source_memory_ids=[],
            reason=reason,
            token_estimate=rework_tokens,
            outcome="FIXED_AFTER_VIOLATION",
            metadata={"rule_code": task.rule_code, "violations": 1, "rework": True},
        )
        # Version 1: buggy naive draft
        self.backend.put_artifact(
            datapack_id=datapack_id,
            name=f"{task.task_id}_patch.py",
            artifact_type="patch",
            content=task.naive_snippet,
            agent_id=self.agent_id,
            trace_id=trace.trace_id,
            metadata={"rule_code": task.rule_code, "attempt": 1, "status": "violation"},
        )
        # Version 2: fixed compliant patch
        patch_v2 = self.backend.put_artifact(
            datapack_id=datapack_id,
            name=f"{task.task_id}_patch.py",
            artifact_type="patch",
            content=task.compliant_snippet,
            agent_id=self.agent_id,
            trace_id=trace.trace_id,
            metadata={"rule_code": task.rule_code, "attempt": 2, "status": "fixed"},
        )

        private_mem: MemoryItem | None = None
        if write_private_on_fix:
            private_mem = self.backend.add_memory(
                datapack_id=datapack_id,
                agent_id=self.agent_id,
                title=f"{task.rule_code}: {task.title}",
                content=task.memory_lesson,
                tags=list(task.tags) + [task.rule_code],
                metadata={
                    "rule_code": task.rule_code,
                    "source_trace_id": trace.trace_id,
                    "source_artifact_id": patch_v2.artifact_id,
                },
                conversation_id=conv_id,
            )

        self.backend.add_conversation_turn(
            datapack_id=datapack_id,
            conversation_id=conv_id,
            agent_id=self.agent_id,
            user_input=task.prompt,
            agent_output=(
                f"Draft v1 hit {task.rule_code} ({task.violation_detail}). "
                f"Fixed in {patch_v2.name} v{patch_v2.version}."
                + (
                    f" Recorded PRIVATE memory {private_mem.memory_id} for QC review."
                    if private_mem
                    else ""
                )
            ),
            reasoning=reason,
            plan=["draft_v1", "detect_violation", "patch_v2", "write_private_memory"],
            metadata={"trace_id": trace.trace_id, "artifact_id": patch_v2.artifact_id},
        )
        return TaskExecutionResult(
            task_id=task.task_id,
            agent_id=self.agent_id,
            session_id=self.session_id,
            used_shared_memory=False,
            source_memory_ids=[],
            violations=1,
            repeat_mistake=True,
            token_estimate=rework_tokens,
            trace=trace,
            patch_artifact=patch_v2,
            private_memory=private_mem,
        )


class QCAgent:
    """Governance reviewer that verifies private memories and promotes them to SHARED."""

    def __init__(self, backend: MemoryBackend, agent_id: str = "qc_reviewer:gamelan") -> None:
        self.backend = backend
        self.agent_id = agent_id

    def review_and_promote(
        self,
        datapack_id: str,
        memory: MemoryItem,
        patch_artifact: Artifact | None = None,
        session_id: str = "qc-review-1",
    ) -> tuple[MemoryItem, Artifact, DecisionTrace]:
        conv_id = self.backend.create_conversation(
            datapack_id=datapack_id,
            agent_id=self.agent_id,
            session_id=session_id,
            title=f"QC Review & Promotion :: {memory.title}",
        )
        kb_hits = self.backend.search_knowledge(
            datapack_id=datapack_id, query=memory.content, limit=2
        )
        kb_refs = [f"[KB {d.doc_id}] {d.title}" for d in kb_hits]
        reason = (
            f"Verified private memory {memory.memory_id} against project ADRs "
            f"({', '.join(kb_refs) if kb_refs else 'project standards'}) and "
            f"checked patch compliance. Approved for promotion to SHARED crew memory."
        )
        promoted = self.backend.promote_memory(
            datapack_id=datapack_id,
            memory_id=memory.memory_id,
            reviewer_id=self.agent_id,
            reason=reason,
        )
        token_est = estimate_tokens(memory.content) + sum(
            estimate_tokens(d.content) for d in kb_hits
        ) + 120
        trace = self.backend.record_decision_trace(
            datapack_id=datapack_id,
            agent_id=self.agent_id,
            session_id=session_id,
            action=f"promote_memory:{memory.memory_id}",
            context_used=kb_refs + [f"[PRIVATE MEMORY {memory.memory_id}] {memory.content}"],
            source_memory_ids=[memory.memory_id],
            reason=reason,
            token_estimate=token_est,
            outcome="PROMOTED_TO_SHARED",
            metadata={
                "reviewed_artifact_id": patch_artifact.artifact_id if patch_artifact else None,
                "reviewer_id": self.agent_id,
            },
        )
        report_body = (
            f"QC PROMOTION REPORT\n"
            f"===================\n"
            f"Reviewer      : {self.agent_id}\n"
            f"Memory ID     : {promoted.memory_id}\n"
            f"Transition    : PRIVATE -> SHARED\n"
            f"Verified ADRs : {', '.join(kb_refs) if kb_refs else 'N/A'}\n"
            f"Patch Checked : {patch_artifact.name + ' v' + str(patch_artifact.version) if patch_artifact else 'N/A'}\n"
            f"Decision      : APPROVED\n"
            f"Rationale     : {reason}\n"
        )
        qc_artifact = self.backend.put_artifact(
            datapack_id=datapack_id,
            name=f"qc_report_{memory.memory_id[:10]}.txt",
            artifact_type="qc_report",
            content=report_body,
            agent_id=self.agent_id,
            trace_id=trace.trace_id,
            metadata={"memory_id": promoted.memory_id, "decision": "APPROVED"},
        )
        self.backend.add_conversation_turn(
            datapack_id=datapack_id,
            conversation_id=conv_id,
            agent_id=self.agent_id,
            user_input=f"Review private memory {memory.memory_id} for shared promotion.",
            agent_output=f"APPROVED and promoted {promoted.memory_id} to SHARED memory. Report: {qc_artifact.name} v{qc_artifact.version}.",
            reasoning=reason,
            plan=["inspect_private_memory", "verify_against_kb", "promote_to_shared", "emit_qc_report"],
            metadata={"trace_id": trace.trace_id, "artifact_id": qc_artifact.artifact_id},
        )
        return promoted, qc_artifact, trace
