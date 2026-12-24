# Prototype Engineering Notes (`NOTES.md`)

## 1. Meko Self-Host Verification

We researched the official open-source Meko self-host path (`github.com/yugabyte/meko`, `docs.mekodata.ai/quick-start/`, `docs.mekodata.ai/reference/datapack-api/`, `docs.mekodata.ai/reference/mcp-server/`) and installed and ran Meko live in the sandbox.

### Exact Commands Run

```bash
curl -fsSL https://mekodata.ai/install.sh | sh -s -- --no-service --non-interactive
export PATH="$HOME/.local/bin:$PATH"
meko start
meko status
```

### Observed Output

- Installed release: `meko 1.20261215.0` (Linux x64, checksum verified, installed into `~/.local/bin`, data in `~/.meko`, no root or account required).
- Server started at `http://127.0.0.1:7777` with `Context engine: ready in 0.4s`.
- Endpoints verified live:
  - REST API: `http://127.0.0.1:7777/api/v1`
  - MCP Server: `http://127.0.0.1:7777/mcp` (returned **40 MCP tools** via `tools/list`, including `memory_add`, `memory_get_all`, `memory_promote`, `memory_search`, `knowledgebase_upload_file`, `knowledgebase_search`, `conversation_create`, `conversation_add_message`, `artifact_put`, `artifact_get`).
- Live end-to-end demo run against self-hosted Meko (`results/demo_run_meko.json`):
  - Created real Meko datapack via `POST /api/v1/datapacks` (`201 Created`).
  - Uploaded 5 ADR documents via `knowledgebase_upload_file`.
  - Coder Session 1 (`claude_code:gamelan-api`) wrote PRIVATE memory via `memory_add`.
  - Pre-promotion gate check via `knowledgebase_search` returned `0` shared memory hits.
  - QC Agent promoted the memory via `memory_promote` (`inserted_ids` confirmed).
  - Fresh Coder Session 2 (`cursor:gamelan-api`) retrieved the promoted memory via `knowledgebase_search` (`source=memory`, hybrid rerank score > 0.99) and completed `task_sql_payment` with `0` violations.
  - Stored versioned patches, QC report, and decision traces via `artifact_put`.
  - Cleaned up the temporary test datapack afterward via `DELETE /api/v1/datapacks/{id}`.

---

## 2. What Was Verified

1. **Local SQLite fallback (`LocalSQLiteAdapter`)**: Full end-to-end demo (`results/demo_run_local.json`), promotion gate isolation, decision trace replay, versioned artifacts, and CLI commands (`demo`, `benchmark`, `replay`, `ui`).
2. **Live self-hosted Meko (`MekoAdapter`)**: Full end-to-end demo (`results/demo_run_meko.json`) executed against local Meko `1.20261215.0` on `127.0.0.1:7777`.
3. **20-Task Benchmark (`benchmark.py`)**: Executed both `no_memory` and `shared_memory` conditions; raw outputs saved in `results/benchmark_results.json` and `results/benchmark_results.csv`.
4. **Offline Dashboard (`dashboard.py`)**: Verified zero external CDN references, valid inline SVG benchmark chart, live `GET /`, `GET /api/state`, and interactive `POST /api/promote` endpoint; exported standalone snapshot to `results/dashboard_snapshot.html`.
5. **Automated Tests**: `python3 -m unittest discover -s tests -v` — 11 tests passed (`OK`).
6. **Secret & PII Scan**: Verified no API keys, Meko tokens (`mko_tkn_`), bearer tokens, or personal emails are present in the repository or ZIP archive.

---

## 3. What Is Mocked / Simulated

- **Coding Agents (`agents.py`)**: `CoordinatorAgent`, `CoderAgent`, and `QCAgent` are deterministic/scripted Python classes with no LLM API calls or keys. This keeps the prototype offline, free, and 100% reproducible while exercising real memory storage, promotion gates, retrieval, and trace logging.
- **Token Estimates (`models.py`)**: Estimated deterministically via `ceil(len(text) / 4)` plus fixed retrieval/rework overhead constants rather than a billable LLM tokenizer.
- **Unit Test Transport (`tests/test_meko_adapter.py`)**: Uses an in-memory mock HTTP transport so `unittest` passes offline even on machines where Meko is not running.
- **Meko Adapter Local Metadata Index (`meko_adapter.py`)**: While Meko stores the actual datapack, memories, promotion state, conversations, KB files, and content-addressed artifacts, `MekoAdapter` keeps a lightweight in-process cache for governance extras (`promoted_by`, `promotion_reason`, artifact version numbers, and immediate KB fallback while Meko's async file indexer processes freshly uploaded `.md` files).

---

## 4. Blockers & Caveats

- **No hard blockers**: Self-hosted Meko installed and ran cleanly in the sandbox on the first attempt.
- **Caveat for fresh KB file uploads on Meko**: `knowledgebase_upload_file` returns `"state": "indexing"` asynchronously; promoted memories via `memory_promote`, however, were immediately searchable via `knowledgebase_search` in our live run. `MekoAdapter.search_knowledge` falls back to its session upload cache if Meko's async file indexer has not finished chunking a brand-new upload yet.


---

## 5. Live LLM + Meko MCP Run (24 Dec 2026)

- `gamelan_memory/live_llm_demo.py`: streamable-HTTP MCP client (initialize,
  tools/list, tools/call) + OpenAI-compatible LLM tool loop, stdlib only.
- Live run transcript: `results/live_llm_run.json`. Meko self-hosted
  1.20261215.0 ran in an ephemeral Sandcovery box (inbound ports closed, so
  MCP POSTs were proxied through the box exec API; the Meko client token was
  read inside the box and never left it; box destroyed after the run).
  LLM calls were made from the VM on a free lane (Groq `openai/gpt-oss-20b`;
  the anonymous Kilo lane was dropping connections that day).
- Evidence: 40 MCP tools listed, Session A searched (0 shared hits) then
  wrote private memory, QC promotion gate 0 -> 1 shared hits, fresh
  Session B retrieved the lesson and produced parameterized SQL applying
  SEC-SQL-001. Real usage: A 1,894 tokens, B 1,094 tokens, elapsed ~107 s
  (includes sandbox exec-proxy latency).
- Still simulated: the deterministic benchmark agents and token estimator
  (Section 3), and the QC approval click itself, which is a scripted
  human/QC step by design.
- Gotchas found: `datapack_create` requires a `conversation_id` (open a
  bootstrap conversation first); some free LLM gateways need a browser-like
  User-Agent and retry on dropped connections (both handled in the module).
- Tests: 12 unittest tests pass, including mock-transport coverage of the
  live demo gate flow (`tests/test_live_llm_demo.py`).

---

## 6. Live Benchmark + Coding Client (24 Dec 2026)

- `gamelan_memory/live_benchmark.py`: 20 tasks x 2 arms, same real LLM
  (Groq `openai/gpt-oss-20b` free lane, key via Vault surrogate, never in
  repo/results), live self-hosted Meko 1.20261215.0 on the VM
  (127.0.0.1:7777, MCP no key needed on localhost). Baseline arm carries the
  full 24-standard handbook (6,976 chars) in every prompt; shared arm gets a
  slim prompt + `search_shared_memory` tool backed by MCP
  `knowledgebase_search` over a datapack seeded with all 24 standards and
  QC-promoted to shared. Agent searched in 20/20 shared tasks.
- Verified results (`results/live_benchmark.json`, run 069fe6c6, elapsed
  543.7 s incl. pacing + two Groq 429 waits retried, 0 failed calls):
  baseline 41,858 API-usage tokens, shared 21,840, saving 47.8%;
  violations 0/20 in BOTH arms (deterministic regex checkers, same both
  arms). Honest read: handbook-in-prompt also achieves compliance; shared
  memory matches quality at ~half the tokens and retrieval cost stays flat
  as the handbook grows. Prompt tokens 30,463 -> 14,071; completion
  11,395 -> 7,769.
- Tests: 15 unittest tests pass (3 new mock tests for checkers + both arms).
- Coding client: OpenCode CLI 1.19.6 installed from opencode.ai; Meko added
  as remote MCP server in project `opencode.json`
  (http://127.0.0.1:7777/mcp, token via env var, never in file);
  `opencode mcp list` shows meko connected. `meko agent connect opencode`
  itself failed against this OpenCode version's CLI flags, so the config was
  written by hand (documented in README). Free-model session attempts are
  recorded in `results/opencode_client_run.md`.

## 7. Named Client Proven: Gemini CLI (24 Dec 2026 20:57 WIB)

- Gemini CLI 0.74.1 (official @google/gemini-cli), model
  gemini-3.5-flash-lite on an existing free-tier key lane (key via env
  surrogate, never written to repo/logs). Meko self-hosted locally,
  datapack seeded with the 24 standards + QC-promoted (benchmark seeder).
- `.gemini/settings.json`: meko remote HTTP MCP, trust, includeTools
  knowledgebase_search + context_search. `gemini mcp list`: meko Connected.
  Gotcha: workspace must be trusted (GEMINI_CLI_TRUST_WORKSPACE=true /
  --skip-trust) before project settings can be modified.
- Headless fresh session: tool_use mcp_meko_knowledgebase_search ->
  tool_result success, SEC-SQL-001 top hit rerank 0.9996 -> final answer
  quotes the standard and writes parameterized SQL. tool_calls=1,
  13.8 s, 27,078 tokens total (25,380 input = CLI system prompt + tool
  schemas; the saving claim rests on the controlled benchmark, not this).
- Evidence: results/named_client_run.md + .json. OpenCode Console auth was
  not attempted (needs interactive browser login); Gemini CLI broke
  through first so we stopped, per plan. Claude Code/Cursor: no existing
  free auth here; same MCP config applies.
