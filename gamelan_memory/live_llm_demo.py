"""Live LLM demo: two fresh LLM sessions sharing memory through Meko MCP.

Session A (a real LLM coder) fixes a standards bug and writes what it learned
as PRIVATE memory via the Meko MCP `memory_add` tool. A scripted QC approval
step then promotes that memory (`memory_promote`) — the approval gate is
deliberately a human/QC action, not something the coder can do itself.
Session B is a brand-new LLM conversation with an empty context: it must
retrieve the promoted lesson via MCP `knowledgebase_search` and apply the
same project standard to a different task.

Everything is standard-library only. The LLM is any OpenAI-compatible
chat-completions endpoint with tool calling, configured by environment:
LLM_BASE_URL, LLM_API_KEY (may be empty for anonymous free gateways),
LLM_MODEL. Meko is reached over streamable-HTTP MCP at MEKO_URL + "/mcp"
with MEKO_API_KEY. No secret is ever written to the transcript.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Callable

TransportFn = Callable[[str, str, dict[str, str], bytes | None], tuple[int, str]]

STANDARD_QUERY = "SEC-SQL-001 parameterized SQL queries project standard"
LESSON_HINT = (
    "Project standard SEC-SQL-001: never build SQL with f-strings or string "
    "concatenation. Always use parameterized queries with ? placeholders and "
    "pass values as a separate parameter tuple to cursor.execute(sql, params)."
)


def _default_transport(method, url, headers, body):
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def _parse_rpc(raw: str) -> dict[str, Any]:
    for line in raw.splitlines():
        if line.startswith("data: "):
            raw = line[6:]
            break
    return json.loads(raw)


class McpClient:
    """Minimal streamable-HTTP MCP client (initialize, tools/list, tools/call)."""

    def __init__(self, base_url: str, api_key: str = "", transport: TransportFn | None = None):
        self.url = base_url.rstrip("/")
        if not self.url.endswith("/mcp"):
            self.url += "/mcp"
        self.api_key = api_key
        self._transport = transport or _default_transport
        self._id = 0
        self.session_id: str | None = None

    def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._id += 1
        payload = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "gamelan-memory-live/0.1",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        status, raw = self._transport(
            "POST", self.url, headers, json.dumps(payload).encode("utf-8")
        )
        if status >= 400:
            raise RuntimeError(f"MCP HTTP {status} on {method}: {raw[:500]}")
        envelope = _parse_rpc(raw)
        if "error" in envelope:
            raise RuntimeError(f"MCP JSON-RPC error on {method}: {envelope['error']}")
        return envelope.get("result", {})

    def initialize(self) -> dict[str, Any]:
        result = self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "gamelan-memory-live", "version": "0.1"},
            },
        )
        # Best-effort initialized notification; some servers do not need it.
        try:
            self._rpc("notifications/initialized", {})
        except Exception:
            pass
        return result

    def list_tools(self) -> list[dict[str, Any]]:
        return self._rpc("tools/list", {}).get("tools", [])

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        result = self._rpc("tools/call", {"name": name, "arguments": arguments})
        content = result.get("content", [])
        text = content[0].get("text", "{}") if content else "{}"
        parsed = json.loads(text) if text.strip().startswith(("{", "[")) else {"text": text}
        if result.get("isError") or (isinstance(parsed, dict) and parsed.get("error")):
            raise RuntimeError(f"MCP tool error on {name}: {parsed}")
        return parsed if isinstance(parsed, dict) else {"items": parsed}


class LlmClient:
    """OpenAI-compatible chat completions with tool calling."""

    def __init__(self, base_url: str, api_key: str, model: str,
                 transport: TransportFn | None = None):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self._transport = transport or _default_transport

    def chat(self, messages: list[dict[str, Any]],
             tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": 1500,
        }
        if tools:
            payload["tools"] = tools
        headers = {"Content-Type": "application/json",
                   "User-Agent": "gamelan-memory-live/0.1"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                status, raw = self._transport(
                    "POST", f"{self.base_url}/chat/completions", headers,
                    json.dumps(payload).encode("utf-8"),
                )
            except Exception as exc:  # free gateways drop connections; retry
                last_error = exc
                time.sleep(2 * (attempt + 1))
                continue
            if status >= 500 or status == 429:
                last_error = RuntimeError(f"LLM HTTP {status}: {raw[:300]}")
                time.sleep(2 * (attempt + 1))
                continue
            if status >= 400:
                raise RuntimeError(f"LLM HTTP {status}: {raw[:500]}")
            return json.loads(raw)
        raise RuntimeError(f"LLM request failed after 3 attempts: {last_error}")


def _tool_spec(name: str, description: str, properties: dict, required: list[str]):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


def run_llm_session(llm: LlmClient, system: str, user: str,
                    tools: list[dict[str, Any]],
                    executor: Callable[[str, dict[str, Any]], Any],
                    max_turns: int = 8) -> dict[str, Any]:
    """One fresh LLM conversation with a tool loop. Returns a transcript."""
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    events: list[dict[str, Any]] = []
    usage_total = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    final_text = ""
    for _ in range(max_turns):
        resp = llm.chat(messages, tools)
        usage = resp.get("usage") or {}
        for key in usage_total:
            usage_total[key] += int(usage.get(key) or 0)
        message = resp["choices"][0]["message"]
        tool_calls = message.get("tool_calls") or []
        messages.append({
            "role": "assistant",
            "content": message.get("content"),
            **({"tool_calls": tool_calls} if tool_calls else {}),
        })
        if not tool_calls:
            final_text = message.get("content") or ""
            break
        for call in tool_calls:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            result = executor(name, args)
            events.append({"tool": name, "arguments": args, "result": result})
            messages.append({
                "role": "tool",
                "tool_call_id": call.get("id", name),
                "content": json.dumps(result)[:4000],
            })
    return {"final_text": final_text, "tool_events": events, "usage": usage_total}


def _hits(search_result: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        r for r in search_result.get("results", [])
        if (r.get("metadata_filters") or {}).get("source") == "memory"
    ]


def run_live_demo(mcp: McpClient, llm: LlmClient,
                  datapack_name: str | None = None) -> dict[str, Any]:
    """Full A -> QC promote -> B flow against a live Meko + live LLM."""
    started = time.time()
    run_id = uuid.uuid4().hex[:8]
    transcript: dict[str, Any] = {"run_id": run_id, "llm_model": llm.model}

    init = mcp.initialize()
    transcript["mcp_server"] = init.get("serverInfo", {})
    tools = mcp.list_tools()
    transcript["mcp_tool_count"] = len(tools)

    # Meko requires a conversation_id on datapack_create: open a bootstrap
    # conversation first, then create the datapack inside it.
    bootstrap = mcp.call_tool("conversation_create", {
        "agent_id": "coordinator:gamelan-live",
        "session_id": f"gamelan-live-{run_id}-bootstrap",
        "title": "Live demo bootstrap",
    })
    dp = mcp.call_tool("datapack_create", {
        "name": datapack_name or f"gamelan-live-{run_id}",
        "description": "Governed shared memory datapack (live LLM demo).",
        "conversation_id": str(bootstrap["id"]),
    })
    datapack_id = str(dp.get("datapack_id") or (dp.get("data") or {}).get("datapack_id", ""))
    transcript["datapack_id"] = datapack_id

    def conversation(agent_id: str, title: str) -> str:
        res = mcp.call_tool("conversation_create", {
            "datapack_id": datapack_id,
            "agent_id": agent_id,
            "session_id": f"gamelan-live-{run_id}-{agent_id}",
            "title": title,
        })
        return str(res["id"])

    conv_a = conversation("coder_a:gamelan-live", "Live session A")
    conv_b = conversation("coder_b:gamelan-live", "Live session B (fresh)")
    conv_qc = conversation("qc_reviewer:gamelan-live", "QC promotion")

    def search_shared(conv_id: str, agent_id: str, query: str) -> dict[str, Any]:
        res = mcp.call_tool("knowledgebase_search", {
            "datapack_id": datapack_id, "conversation_id": conv_id,
            "agent_id": agent_id, "query": query, "limit": 5,
        })
        hits = _hits(res)
        return {
            "shared_memory_hits": len(hits),
            "hits": [str(h.get("chunk_text", ""))[:600] for h in hits],
        }

    # --- Session A: fresh LLM coder, learns + writes private memory ---
    def exec_a(name: str, args: dict[str, Any]) -> Any:
        if name == "search_shared_memory":
            return search_shared(conv_a, "coder_a:gamelan-live",
                                 str(args.get("query") or STANDARD_QUERY))
        if name == "write_private_memory":
            res = mcp.call_tool("memory_add", {
                "datapack_id": datapack_id, "conversation_id": conv_a,
                "agent_id": "coder_a:gamelan-live",
                "text": str(args.get("text", "")),
                "metadata": {"title": "SEC-SQL-001 lesson", "tags": ["sql", "standard"]},
            })
            items = res.get("results", [])
            return {"memory_id": str(items[0]["id"]) if items else "", "status": "private"}
        return {"error": f"unknown tool {name}"}

    tools_a = [
        _tool_spec("search_shared_memory",
                   "Search the team's SHARED project memory (promoted lessons only).",
                   {"query": {"type": "string"}}, ["query"]),
        _tool_spec("write_private_memory",
                   "Write a lesson you learned as PRIVATE memory. It stays invisible "
                   "to other agents until QC approves and promotes it.",
                   {"text": {"type": "string"}}, ["text"]),
    ]
    session_a = run_llm_session(
        llm,
        system="You are Coder A on a multi-agent coding crew. You have tools to "
               "search shared team memory and to write private memory. Always "
               "search shared memory before writing code.",
        user=(
            "Task: fix this Python function so it follows our project standards.\n\n"
            "def get_user_orders(conn, user_id):\n"
            "    sql = f\"SELECT * FROM orders WHERE user_id = {user_id}\"\n"
            "    return conn.execute(sql).fetchall()\n\n"
            "Steps you MUST follow: 1) Call search_shared_memory for the SQL "
            "project standard. 2) Rewrite the function correctly. 3) Call "
            f"write_private_memory with this lesson, in your own words: {LESSON_HINT} "
            "4) Reply with the fixed code only."
        ),
        tools=tools_a, executor=exec_a,
    )
    transcript["session_a"] = session_a

    private_ids = [
        e["result"].get("memory_id") for e in session_a["tool_events"]
        if e["tool"] == "write_private_memory" and e["result"].get("memory_id")
    ]
    if not private_ids:
        raise RuntimeError("Session A did not write a private memory")

    # --- Gate check + scripted QC approval (human/QC action by design) ---
    before = search_shared(conv_qc, "qc_reviewer:gamelan-live", STANDARD_QUERY)
    transcript["shared_hits_before_promotion"] = before["shared_memory_hits"]

    promoted = mcp.call_tool("memory_promote", {
        "datapack_id": datapack_id, "conversation_id": conv_qc,
        "agent_id": "qc_reviewer:gamelan-live", "memory_ids": private_ids,
    })
    transcript["qc_promotion"] = {
        "promoted_by": "qc_reviewer:gamelan-live (scripted approval step)",
        "memory_ids": private_ids,
        "result": promoted,
    }

    after = search_shared(conv_qc, "qc_reviewer:gamelan-live", STANDARD_QUERY)
    transcript["shared_hits_after_promotion"] = after["shared_memory_hits"]
    transcript["gate_enforced"] = (
        before["shared_memory_hits"] == 0 and after["shared_memory_hits"] >= 1
    )

    # --- Session B: brand-new LLM conversation, empty context ---
    def exec_b(name: str, args: dict[str, Any]) -> Any:
        if name == "search_shared_memory":
            return search_shared(conv_b, "coder_b:gamelan-live",
                                 str(args.get("query") or STANDARD_QUERY))
        return {"error": f"unknown tool {name}"}

    session_b = run_llm_session(
        llm,
        system="You are Coder B on a multi-agent coding crew, starting a fresh "
               "session with no prior context. Always search shared team memory "
               "before writing code and follow the standards you find there.",
        user=(
            "Task: write a Python function get_product_reviews(conn, product_id) "
            "that returns all rows from the reviews table for one product, "
            "following our project standards.\n"
            "Steps you MUST follow: 1) Call search_shared_memory for the SQL "
            "project standard. 2) Write the function applying that standard. "
            "3) Reply with the code and one sentence naming the standard you applied."
        ),
        tools=[tools_a[0]], executor=exec_b,
    )
    transcript["session_b"] = session_b

    code_b = session_b["final_text"]
    transcript["session_b_checks"] = {
        "searched_shared_memory": any(
            e["tool"] == "search_shared_memory" for e in session_b["tool_events"]
        ),
        "uses_parameterized_query": "?" in code_b and "execute" in code_b,
        "no_fstring_sql": 'f"' not in code_b and "f'" not in code_b,
    }
    transcript["elapsed_s"] = round(time.time() - started, 2)
    return transcript


def main() -> None:
    mcp = McpClient(os.environ.get("MEKO_URL", "http://127.0.0.1:7777"),
                    os.environ.get("MEKO_API_KEY", ""))
    llm = LlmClient(
        os.environ.get("LLM_BASE_URL", "https://ai-gateway.kilo.ai/api/v1"),
        os.environ.get("LLM_API_KEY", ""),
        os.environ.get("LLM_MODEL", "nvidia/nemotron-3.5-lightning:free"),
    )
    transcript = run_live_demo(mcp, llm)
    out = os.environ.get("LIVE_LLM_OUTPUT", "results/live_llm_run.json")
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(transcript, fh, indent=2)
    print(json.dumps({
        "gate_enforced": transcript["gate_enforced"],
        "shared_hits_before_promotion": transcript["shared_hits_before_promotion"],
        "shared_hits_after_promotion": transcript["shared_hits_after_promotion"],
        "session_b_checks": transcript["session_b_checks"],
        "output": out,
    }, indent=2))


if __name__ == "__main__":
    main()
