# OpenCode Client + Meko MCP — Attempt Log (24 Dec 2026)

Goal: a named coding client (OpenCode CLI) in a fresh session retrieves the
SEC-SQL-001 standard from Meko shared memory over MCP and applies it.

## What is proven

- OpenCode CLI 1.19.6 installed from the official opencode.ai installer.
- Meko self-hosted 1.20261215.0 running locally (`meko start`,
  http://127.0.0.1:7777, MCP at /mcp, 40 tools).
- Project `opencode.json` registers Meko as a remote MCP server
  (token via `{env:MEKO_CLIENT_TOKEN}`, never written to a file):

  ```json
  "mcp": { "meko": { "type": "remote", "url": "http://127.0.0.1:7777/mcp",
                     "enabled": true,
                     "headers": { "Authorization": "Bearer {env:MEKO_CLIENT_TOKEN}" } } }
  ```

- `opencode mcp list` output: `✓ meko connected  http://127.0.0.1:7777/mcp`
  (1 server).
- Default datapack seeded with the 4 target standards and QC-promoted to
  shared; `knowledgebase_search` for the SQL standard returns SEC-SQL-001
  as the top hit (verified through the MCP client in `live_llm_demo.py`).
- OpenCode free-model ping works: `kilo/nvidia/nemotron-3.5-lightning:free`
  replied `OK` in ~11 s (session export: cost 0, 19,062 input tokens —
  mostly tool schemas).

## What blocked the full session

Every tool-using OpenCode session hung with zero output until timeout,
across models and providers, including a control task that used only
OpenCode's built-in file-write tool and no MCP at all:

| Attempt | Model | Task | Result |
| --- | --- | --- | --- |
| 1 | opencode/deepseek-v4.1-flash-free | MCP search + write orders.py | timeout 420 s, 0 bytes |
| 2 | opencode/nemotron-3.5-lightning-free | ping "OK" | timeout 180 s |
| 3 | opencode/big-pickle | ping "OK" | timeout 240 s |
| 4 | kilo/nvidia/nemotron-3.5-lightning:free | ping "OK" | **OK in ~11 s, cost 0** |
| 5 | kilo/nvidia/nemotron-3.5-lightning:free | MCP search + write orders.py | timeout 600 s, 0 bytes |
| 6 | kilo/scaledown/toolcall:free | MCP search only | timeout 300 s, 0 bytes |
| 7 | kilo/nvidia/nemotron-3.5-lightning:free | MCP search + write (short prompt) | timeout 300 s, 0 bytes |
| 8 | kilo/nvidia/nemotron-3-ultra-550b-a55b:free | MCP search + write | timeout 300 s, 0 bytes |
| 9 | kilo/nvidia/nemotron-3.5-lightning:free | built-in write tool only, no MCP | timeout 180 s |
| 10 | kilodirect/nvidia/nemotron-3.5-lightning:free (custom OpenAI-compatible provider, anonymous Kilo gateway) | MCP search + write | timeout 300 s, 0 bytes |

Also: `meko agent connect opencode` fails against OpenCode 1.19.6's CLI
flags, so the MCP config above was written by hand — same end state,
verified by `opencode mcp list`.

## Honest conclusion

The Meko side is ready and verified (server up, MCP connected in OpenCode,
standards seeded + promoted + searchable). The blocker is free-model
tool-calling inside OpenCode on the lanes available without a paid key:
plain chat answers, any tool task hangs. No transcript of an OpenCode MCP
tool call exists yet, so we do not claim one. Next angles: a model lane
with reliable tool calling reachable from OpenCode config (e.g. an
OpenCode Console login session), or Claude Code / Cursor with the same
MCP config. The governed-memory behaviour itself is already proven with a
real LLM over the same MCP endpoint in `results/live_llm_run.json` and
`results/live_benchmark.json`.
