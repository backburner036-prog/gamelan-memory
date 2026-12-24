# Named Coding Client + Meko MCP — Proven Run (24 Dec 2026)

Goal: a named coding client, in a fresh session, retrieves a project
standard from Meko shared memory over MCP and applies it. **Achieved with
Gemini CLI.** Machine-readable transcript: `results/named_client_run.json`.

## Setup

- Client: **Gemini CLI 0.74.1** (`@google/gemini-cli`, official npm package),
  model `gemini-3.5-flash-lite` on an existing free-tier API key lane.
- Meko self-hosted 1.20261215.0 locally (`meko start`,
  http://127.0.0.1:7777, MCP at /mcp, 40 tools). A datapack was seeded with
  the project standards and QC-promoted to shared memory beforehand.
- Project `.gemini/settings.json` (no secrets; localhost MCP needs no token):

  ```json
  { "mcpServers": { "meko": { "url": "http://127.0.0.1:7777/mcp",
      "type": "http", "trust": true,
      "includeTools": ["knowledgebase_search", "context_search"] } } }
  ```

- `gemini mcp list` → `✓ meko: http://127.0.0.1:7777/mcp (http) - Connected`

## Run (24 Dec 2026 20:57 WIB, headless, fresh session)

```bash
GEMINI_CLI_TRUST_WORKSPACE=true gemini -m gemini-3.5-flash-lite \
  --skip-trust -y -o stream-json -p "You are a coding agent in a fresh
  session. First call the meko MCP tool knowledgebase_search with
  datapack_id <datapack> and query 'SEC-SQL-001 SQL standard' to retrieve
  our project standard from shared memory. Then write a Python function
  get_user_orders(conn, user_id) that follows that standard exactly. ..."
```

Stream-json events (full transcript in the .json):

1. `tool_use` — `mcp_meko_knowledgebase_search`
   parameters: `{"query": "SEC-SQL-001 SQL standard", "datapack_id": "c04bf3c6-…"}`
2. `tool_result` — status `success`, top hit (rerank 0.9996):
   > "Project standard SEC-SQL-001 (database access): never build SQL with
   > f-strings, string concatenation, or .format(). Always use
   > parameterized queries with ? placeholders and pass values as a
   > separate parameter tuple to cursor.execute(sql, params)."
3. Final answer quotes the standard and applies it:

   ```python
   def get_user_orders(conn, user_id):
       cursor = conn.cursor()
       query = "SELECT * FROM orders WHERE user_id = ?"
       cursor.execute(query, (user_id,))
       return cursor.fetchall()
   ```

4. Result stats: `tool_calls: 1`, duration 13.8 s, total tokens 27,078
   (input 25,380 — mostly Gemini CLI system prompt + tool schemas;
   output 239). Honest note: a named client's fixed overhead is large;
   the token-saving claim rests on the controlled benchmark in
   `results/live_benchmark.json`, not on this run.

## Paths tried before this one

- **OpenCode CLI 1.19.6** (earlier today): Meko MCP connected, but every
  tool-using session on anonymous free models hung to timeout, including a
  no-MCP control — see `results/opencode_client_run.md`. OpenCode Console
  auth (existing Google account) was not attempted in this run because it
  needs an interactive browser login; Gemini CLI broke through first, so
  per plan we stopped there.
- Claude Code / Cursor: no existing free auth on this machine, and we do
  not create new accounts or pay for this proof. The same MCP config
  (remote HTTP server) applies to them unchanged.

## Conclusion

One memory, every coding agent — now demonstrated with a named,
off-the-shelf coding client (Gemini CLI) reading governed shared memory
from Meko over MCP and applying it in a fresh session, on top of the
earlier raw-LLM runs (`live_llm_run.json`, `live_benchmark.json`).
