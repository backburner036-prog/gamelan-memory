# Meko Cloud Evidence — Datapack Creation Bug

Gamelan Memory is built on Meko primitives (datapacks, knowledge base,
`memory_add`, `memory_promote`, conversations, `artifact_put`, REST + MCP).
Our live evidence runs on the open-source self-hosted Meko
`1.20261215.0` because Meko Cloud datapack creation fails on our free
account. This page documents that failure so judges can verify it is an
upstream issue, not missing integration work.

## What we tried

- Account: Meko Cloud FREE, signed in 24 Dec 2026, no card/KYC requested.
- 24 Dec 2026 (first attempt): creating datapack
  `contextcon-coding-memory` failed with:
  > "Could not create the datapack. Please try again."
- 24 Dec 2026 21:49–21:52 WIB (retry): datapack list showed
  "Your datapacks 0" / "No datapacks yet." One creation attempt failed
  with the identical error. List stayed at 0.
- Usage quota was untouched (datapacks 0/10), so this is not a quota
  limit.

## Upstream bug

- GitHub issue: https://github.com/yugabyte/meko/issues/590
- Opened 23 Dec 2026, labelled Bug, in backlog at our last check
  (24 Dec 2026 21:49 WIB), no assignee, no linked fix.
- Another participant reported the identical failure on a free account
  on 24 Dec 2026.

## What works instead (same Meko, self-hosted)

All of these ran against self-hosted open-source Meko and are in
`results/`:

- Datapack creation (HTTP 201), knowledge-base seeding, private memory,
  promotion gate: 0 shared hits before `memory_promote`, 1 after
  (`results/demo_run_meko.json`).
- Live LLM sessions over Meko MCP: Session A learns a standard, fresh
  Session B retrieves and applies it (`results/live_llm_run.json`).
- Live benchmark, 20 tasks x 2 arms: 41,858 vs 21,840 tokens
  (47.8% fewer), 0/20 violations in both arms
  (`results/live_benchmark.json`).
- Named client: Gemini CLI fresh session retrieved SEC-SQL-001 via
  Meko MCP (`results/named_client_run.md`).

## Switching to Cloud

The adapter (`gamelan_memory/meko_adapter.py`) targets Meko Cloud via
environment variables (base URL + API key). The moment datapack
creation works on Cloud, the same code runs there with no changes;
we retry periodically and will update this page with the result.

## Update 28 Dec 2026 — Cloud datapack created

Retry on 28 Dec 2026 succeeded: datapack `contextcon-coding-memory`
created on Meko Cloud (FREE), list shows "1 Datapacks", created
28 Dec 2026. Upstream issue #590 is still open (backlog, unassigned)
as of the same check, so the fix appears to have landed server-side
without the issue being closed yet.

Seeded the same day: `seed-standards.md` uploaded to the Cloud
datapack, status INDEXED, 1 file / 3 vector chunks (SEC-SQL-001,
SEC-LOG-001, API-PAG-001). Portal list search filters files, so
chunk retrieval proof stays with the MCP runs in `results/`.
