# Two Clients, One Datapack — Evidence

Claim: different coding clients read the same promoted standard from
one Meko datapack, with no re-teaching.

## Client 1 — Live LLM sessions over Meko MCP (24 Dec 2026)

`results/live_llm_run.json`: Session A searched shared memory
(0 hits), fixed an SQL f-string bug, wrote a private memory.
After QC approval (`memory_promote`), shared search returned
1 hit. Fresh Session B retrieved SEC-SQL-001 via
`knowledgebase_search` and wrote parameterized SQL.

## Client 2 — Gemini CLI, fresh session (24 Dec 2026)

`results/named_client_run.md`: Gemini CLI 0.74.1, Meko MCP
connected, fresh session called `mcp_meko_knowledgebase_search`,
SEC-SQL-001 was the top hit (rerank 0.9996), answer used
parameterized SQL. One tool call, 13.8s.

## Client 3 — OpenCode (honest blocker)

OpenCode 1.19.6 connected to the same Meko MCP server and the
standard was searchable, but tool-using sessions hung, including
a no-MCP control — a free-model tool-calling blocker, not Meko.
Logged in `results/opencode_client_run.md`; not claimed as success.

## Meko Cloud datapack (28 Dec 2026)

The same standards are seeded in Meko Cloud datapack
`contextcon-coding-memory` (`seed-standards.md`, INDEXED,
1 file / 3 chunks). See `MEKO-CLOUD-EVIDENCE.md`. Cloud MCP
client runs need an API key; key creation is pending a secure
storage path, so Cloud client proof is not claimed yet.
