"""Offline Nusantara Gamelan web dashboard (zero external CDN or pip dependencies).

Provides:
- render_dashboard_html(backend, datapack_id, benchmark_data): self-contained HTML
  with inline CSS, inline SVG gong/kawung motifs, inline SVG benchmark chart,
  client-side search, and interactive Promote button (when served via HTTP).
- serve_dashboard(backend, datapack_id, benchmark_data, host, port): stdlib
  ThreadingHTTPServer exposing:
    GET  /               -> Nusantara Gamelan dashboard HTML
    GET  /api/state      -> JSON snapshot of datapack, memories, traces, artifacts, benchmark
    POST /api/promote    -> Promotes a PRIVATE memory to SHARED with reviewer + reason
"""

from __future__ import annotations

import html
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .adapter import MemoryBackend
from .paths import resolve_safe_path


def _esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""))


def _collect_state(
    backend: MemoryBackend,
    datapack_id: str,
    benchmark_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    dp = backend.get_datapack(datapack_id)
    kb = [d.to_dict() for d in backend.list_knowledge(datapack_id)]
    private_mems = [m.to_dict() for m in backend.list_memories(datapack_id, status="private")]
    shared_mems = [m.to_dict() for m in backend.list_memories(datapack_id, status="shared")]
    traces = [t.to_dict() for t in backend.list_decision_traces(datapack_id)]
    artifacts = [a.to_dict() for a in backend.list_artifacts(datapack_id)]
    conversations = [c.to_dict() for c in backend.search_conversations(datapack_id, limit=100)]
    return {
        "backend": backend.backend_name,
        "datapack": dp.to_dict() if dp else {"datapack_id": datapack_id, "name": datapack_id},
        "knowledge": kb,
        "private_memories": private_mems,
        "shared_memories": shared_mems,
        "decision_traces": traces,
        "artifacts": artifacts,
        "conversations": conversations,
        "benchmark": benchmark_data or {},
    }


def _render_benchmark_svg(benchmark_data: dict[str, Any]) -> str:
    comp = benchmark_data.get("comparison") or {}
    if not comp:
        return "<p class='muted'>Run <code>python3 -m gamelan_memory benchmark</code> to generate benchmark metrics.</p>"

    metrics = [
        (
            "Repeat-Mistake Rate (%)",
            round(float(comp.get("repeat_mistake_rate_baseline", 0)) * 100, 1),
            round(float(comp.get("repeat_mistake_rate_shared_memory", 0)) * 100, 1),
            100.0,
            "%",
        ),
        (
            "Standards Violations",
            float(comp.get("violations_baseline", 0)),
            float(comp.get("violations_shared_memory", 0)),
            max(1.0, float(comp.get("violations_baseline", 20))),
            "",
        ),
        (
            "Est. Tokens (x100)",
            round(float(comp.get("tokens_baseline", 0)) / 100.0, 1),
            round(float(comp.get("tokens_shared_memory", 0)) / 100.0, 1),
            max(1.0, float(comp.get("tokens_baseline", 100)) / 100.0),
            "h",
        ),
    ]

    width = 680
    height = 230
    left = 190
    bar_max = 390
    rows_svg: list[str] = []
    for idx, (label, base_val, shared_val, max_v, suffix) in enumerate(metrics):
        y = 42 + idx * 62
        w_base = max(4, int((base_val / max_v) * bar_max))
        w_shared = max(4 if shared_val > 0 else 2, int((shared_val / max_v) * bar_max))
        rows_svg.append(
            f"""
            <text x="{left - 12}" y="{y + 18}" text-anchor="end" fill="#f4e8d1" font-size="13" font-family="Georgia, serif">{_esc(label)}</text>
            <rect x="{left}" y="{y}" width="{w_base}" height="16" rx="3" fill="#8d4b2d" stroke="#c07a4a" stroke-width="0.8"/>
            <text x="{left + w_base + 8}" y="{y + 12}" fill="#e8b896" font-size="11.5" font-family="monospace">{base_val}{suffix}</text>
            <rect x="{left}" y="{y + 21}" width="{w_shared}" height="16" rx="3" fill="#e0b15a" stroke="#f7dfa0" stroke-width="0.8"/>
            <text x="{left + w_shared + 8}" y="{y + 33}" fill="#f7dfa0" font-size="11.5" font-family="monospace">{shared_val}{suffix}</text>
            """
        )

    return f"""
    <svg viewBox="0 0 {width} {height}" width="100%" role="img" aria-label="Benchmark Comparison Chart">
      <rect x="0" y="0" width="{width}" height="{height}" rx="10" fill="#1a110a" stroke="#6c4926" stroke-width="1"/>
      <rect x="{left}" y="14" width="12" height="10" rx="2" fill="#8d4b2d"/>
      <text x="{left + 18}" y="23" fill="#e8b896" font-size="12" font-family="sans-serif">No-Memory Baseline (20 tasks)</text>
      <rect x="{left + 215}" y="14" width="12" height="10" rx="2" fill="#e0b15a"/>
      <text x="{left + 233}" y="23" fill="#f7dfa0" font-size="12" font-family="sans-serif">Gamelan Shared Memory (20 tasks)</text>
      {"".join(rows_svg)}
    </svg>
    """


def render_dashboard_html(
    backend: MemoryBackend,
    datapack_id: str,
    benchmark_data: dict[str, Any] | None = None,
    interactive: bool = True,
) -> str:
    """Render a complete, offline Nusantara Gamelan HTML dashboard."""
    state = _collect_state(backend, datapack_id, benchmark_data)
    dp = state["datapack"]
    comp = (benchmark_data or {}).get("comparison", {})

    kb_cards = []
    for doc in state["knowledge"]:
        tags_html = "".join(f"<span class='tag'>{_esc(t)}</span>" for t in doc.get("tags", []))
        kb_cards.append(
            f"""
            <article class="card searchable" data-search="{_esc((doc['title'] + ' ' + doc['content']).lower())}">
              <div class="card-head">
                <span class="badge badge-gold">{_esc(doc.get('doc_type', 'standard').upper())}</span>
                <strong>{_esc(doc['title'])}</strong>
              </div>
              <p class="card-body">{_esc(doc['content'])}</p>
              <div class="tags">{tags_html}</div>
            </article>
            """
        )

    private_cards = []
    for mem in state["private_memories"]:
        btn_html = (
            f"<button class='btn-promote' onclick=\"promoteMemory('{_esc(mem['memory_id'])}')\">Approve &amp; Promote to Shared</button>"
            if interactive
            else "<span class='muted'>Serve live via <code>python3 -m gamelan_memory ui</code> to approve</span>"
        )
        private_cards.append(
            f"""
            <article class="card card-private" id="mem-{_esc(mem['memory_id'])}">
              <div class="card-head">
                <span class="badge badge-bronze">PRIVATE</span>
                <strong>{_esc(mem['title'])}</strong>
              </div>
              <p class="card-body">{_esc(mem['content'])}</p>
              <div class="meta-row">
                <span>ID: <code>{_esc(mem['memory_id'])}</code></span>
                <span>Author: <code>{_esc(mem['agent_id'])}</code></span>
              </div>
              <div class="actions">{btn_html}</div>
            </article>
            """
        )
    if not private_cards:
        private_cards.append("<p class='muted'>No pending private memories in the promotion queue.</p>")

    shared_cards = []
    for mem in state["shared_memories"]:
        shared_cards.append(
            f"""
            <article class="card card-shared">
              <div class="card-head">
                <span class="badge badge-gold">SHARED &middot; APPROVED</span>
                <strong>{_esc(mem['title'])}</strong>
              </div>
              <p class="card-body">{_esc(mem['content'])}</p>
              <div class="meta-row">
                <span>ID: <code>{_esc(mem['memory_id'])}</code></span>
                <span>Author: <code>{_esc(mem['agent_id'])}</code></span>
                <span>Approved by: <code>{_esc(mem.get('promoted_by') or 'qc_reviewer')}</code></span>
              </div>
              <p class="reason"><strong>Promotion rationale:</strong> {_esc(mem.get('promotion_reason') or 'Verified against project standards.')}</p>
            </article>
            """
        )
    if not shared_cards:
        shared_cards.append("<p class='muted'>No memories promoted yet.</p>")

    artifacts_by_trace: dict[str, list[dict[str, Any]]] = {}
    for art in state["artifacts"]:
        if art.get("trace_id"):
            artifacts_by_trace.setdefault(str(art["trace_id"]), []).append(art)

    trace_cards = []
    for idx, tr in enumerate(state["decision_traces"], start=1):
        src_mems = tr.get("source_memory_ids") or []
        mem_badges = (
            "".join(f"<span class='badge badge-gold'>Source Memory: {_esc(mid)}</span>" for mid in src_mems)
            if src_mems
            else "<span class='badge badge-dim'>No Shared Memory Used</span>"
        )
        linked = artifacts_by_trace.get(tr["trace_id"], [])
        art_links = "".join(
            f"<span class='tag'>Artifact: {_esc(a['name'])} v{a['version']} ({_esc(a['artifact_type'])})</span>"
            for a in linked
        )
        ctx_items = "".join(f"<li>{_esc(c)}</li>" for c in (tr.get("context_used") or []))
        trace_cards.append(
            f"""
            <article class="card trace-card">
              <div class="card-head">
                <span class="step-num">#{idx}</span>
                <strong>{_esc(tr['action'])}</strong>
                <span class="badge badge-bronze">{_esc(tr['outcome'] or 'RECORDED')}</span>
              </div>
              <div class="meta-row">
                <span>Agent: <code>{_esc(tr['agent_id'])}</code></span>
                <span>Session: <code>{_esc(tr['session_id'])}</code></span>
                <span>Tokens (est.): <code>{int(tr['token_estimate'])}</code></span>
                <span>Trace: <code>{_esc(tr['trace_id'])}</code></span>
              </div>
              <div class="tags">{mem_badges} {art_links}</div>
              <p class="reason"><strong>Why did the agent do this?</strong> {_esc(tr['reason'])}</p>
              <details>
                <summary>Context retrieved ({len(tr.get('context_used') or [])} items)</summary>
                <ul class="ctx-list">{ctx_items}</ul>
              </details>
            </article>
            """
        )

    conv_rows = []
    for turn in state["conversations"]:
        searchable = f"{turn['agent_id']} {turn['user_input']} {turn['agent_output']} {turn['reasoning']}".lower()
        conv_rows.append(
            f"""
            <tr class="conv-row" data-search="{_esc(searchable)}">
              <td><code>{_esc(turn['agent_id'])}</code></td>
              <td>{_esc(turn['user_input'])}</td>
              <td>{_esc(turn['agent_output'])}</td>
              <td class="muted">{_esc(turn['reasoning'])}</td>
            </tr>
            """
        )

    art_cards = []
    for art in state["artifacts"]:
        art_cards.append(
            f"""
            <article class="card">
              <div class="card-head">
                <span class="badge badge-bronze">{_esc(art['artifact_type'].upper())} v{art['version']}</span>
                <strong>{_esc(art['name'])}</strong>
              </div>
              <div class="meta-row">
                <span>Agent: <code>{_esc(art['agent_id'])}</code></span>
                <span>Trace: <code>{_esc(art.get('trace_id') or '-')}</code></span>
                <span>SHA-256: <code>{_esc(art['content_hash'][:12])}</code></span>
              </div>
              <details>
                <summary>Inspect content</summary>
                <pre class="code-box">{_esc(art['content'])}</pre>
              </details>
            </article>
            """
        )

    repeat_base = round(float(comp.get("repeat_mistake_rate_baseline", 0)) * 100, 1)
    repeat_shared = round(float(comp.get("repeat_mistake_rate_shared_memory", 0)) * 100, 1)
    tok_save = comp.get("token_savings_pct", 0)
    viol_red = comp.get("violation_reduction_pct", 0)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Gamelan Memory &middot; Governed Crew Context</title>
<style>
  :root {{
    --teak-deep: #140d08;
    --teak-mid: #22160d;
    --teak-card: #2b1c11;
    --bronze: #8d5b2d;
    --bronze-soft: #b68148;
    --gold: #e0b15a;
    --gold-bright: #f5d896;
    --parchment: #f4e8d1;
    --muted: #cbb799;
    --rust: #8d4b2d;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    color: var(--parchment);
    background-color: var(--teak-deep);
    background-image:
      radial-gradient(circle at 20px 20px, rgba(224, 177, 90, 0.06) 2px, transparent 2.5px),
      radial-gradient(circle at 0px 0px, rgba(182, 129, 72, 0.05) 1.5px, transparent 2px);
    background-size: 40px 40px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    line-height: 1.5;
  }}
  header {{
    background: linear-gradient(135deg, #1d120a 0%, #322012 55%, #1a1008 100%);
    border-bottom: 2px solid var(--bronze);
    padding: 24px 28px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 20px;
    flex-wrap: wrap;
  }}
  .brand {{ display: flex; align-items: center; gap: 16px; }}
  .brand h1 {{
    margin: 0;
    font-family: Georgia, "Times New Roman", serif;
    font-size: 1.85rem;
    letter-spacing: 0.03em;
    color: var(--gold-bright);
  }}
  .brand p {{ margin: 2px 0 0; color: var(--muted); font-size: 0.95rem; }}
  .header-meta {{ text-align: right; font-size: 0.85rem; color: var(--muted); }}
  .header-meta code {{ color: var(--gold-bright); }}
  main {{ max-width: 1220px; margin: 0 auto; padding: 24px 20px 60px; }}
  .kpis {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 14px;
    margin-bottom: 26px;
  }}
  .kpi {{
    background: var(--teak-card);
    border: 1px solid var(--bronze);
    border-radius: 10px;
    padding: 14px 16px;
  }}
  .kpi-label {{ font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); }}
  .kpi-value {{ font-family: Georgia, serif; font-size: 1.55rem; color: var(--gold-bright); margin-top: 4px; }}
  section {{
    background: rgba(34, 22, 13, 0.92);
    border: 1px solid #593a1d;
    border-radius: 12px;
    padding: 20px 22px;
    margin-bottom: 22px;
  }}
  h2 {{
    margin: 0 0 14px;
    font-family: Georgia, serif;
    color: var(--gold);
    font-size: 1.3rem;
    border-bottom: 1px solid #4d3219;
    padding-bottom: 8px;
  }}
  h3 {{ margin: 0 0 10px; font-family: Georgia, serif; color: var(--gold-bright); font-size: 1.05rem; }}
  .two-col {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 18px; }}
  .card {{
    background: var(--teak-card);
    border: 1px solid #5c3c1e;
    border-radius: 9px;
    padding: 14px 16px;
    margin-bottom: 12px;
  }}
  .card-private {{ border-left: 4px solid var(--bronze-soft); }}
  .card-shared {{ border-left: 4px solid var(--gold); }}
  .trace-card {{ border-left: 4px solid var(--gold-bright); }}
  .card-head {{ display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 8px; }}
  .card-body {{ margin: 6px 0 10px; color: var(--parchment); }}
  .reason {{ margin: 8px 0; color: #f0dfb9; font-size: 0.92rem; }}
  .meta-row {{ display: flex; flex-wrap: wrap; gap: 14px; font-size: 0.82rem; color: var(--muted); margin-bottom: 6px; }}
  .tags {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }}
  .tag {{
    background: #3a2617;
    border: 1px solid #6c4926;
    color: var(--muted);
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 0.76rem;
  }}
  .badge {{
    padding: 2px 8px;
    border-radius: 4px;
    font-size: 0.74rem;
    font-weight: 700;
    letter-spacing: 0.04em;
  }}
  .badge-gold {{ background: rgba(224, 177, 90, 0.2); color: var(--gold-bright); border: 1px solid var(--gold); }}
  .badge-bronze {{ background: rgba(182, 129, 72, 0.2); color: #f0c99a; border: 1px solid var(--bronze-soft); }}
  .badge-dim {{ background: #2c1e13; color: var(--muted); border: 1px solid #5a3c20; }}
  .step-num {{
    display: inline-flex; align-items: center; justify-content: center;
    width: 26px; height: 26px; border-radius: 50%;
    background: var(--bronze); color: var(--teak-deep); font-weight: 700; font-size: 0.8rem;
  }}
  .btn-promote {{
    margin-top: 8px;
    background: linear-gradient(180deg, var(--gold) 0%, #b88332 100%);
    color: var(--teak-deep);
    border: none;
    border-radius: 6px;
    padding: 8px 14px;
    font-weight: 700;
    cursor: pointer;
  }}
  .btn-promote:hover {{ filter: brightness(1.08); }}
  .search-input {{
    width: 100%;
    max-width: 420px;
    padding: 8px 12px;
    margin-bottom: 14px;
    background: #170f09;
    border: 1px solid var(--bronze);
    border-radius: 6px;
    color: var(--parchment);
    font-size: 0.92rem;
  }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.88rem; }}
  th, td {{ text-align: left; padding: 9px 10px; border-bottom: 1px solid #4a3019; vertical-align: top; }}
  th {{ color: var(--gold); font-family: Georgia, serif; }}
  .code-box {{
    background: #120b06;
    border: 1px solid #4d3219;
    border-radius: 6px;
    padding: 12px;
    overflow-x: auto;
    color: #f3dfb6;
    font-size: 0.82rem;
  }}
  .ctx-list {{ margin: 8px 0 0 18px; color: var(--muted); font-size: 0.86rem; }}
  .muted {{ color: var(--muted); font-size: 0.88rem; }}
  code {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.85em; }}
  #toast {{
    position: fixed; bottom: 18px; right: 18px;
    background: var(--gold); color: var(--teak-deep);
    padding: 10px 16px; border-radius: 8px; font-weight: 700; display: none;
  }}
</style>
</head>
<body>
<header>
  <div class="brand">
    <svg width="48" height="48" viewBox="0 0 48 48" aria-hidden="true">
      <circle cx="24" cy="24" r="22" fill="#2c1b0f" stroke="#e0b15a" stroke-width="2.2"/>
      <circle cx="24" cy="24" r="15" fill="none" stroke="#b68148" stroke-width="1.4" stroke-dasharray="3 2"/>
      <circle cx="24" cy="24" r="7" fill="#e0b15a" stroke="#f7dfa0" stroke-width="1.5"/>
    </svg>
    <div>
      <h1>Gamelan Memory</h1>
      <p>One Governed Shared Memory for Every Coding Agent &middot; ContextCon Theme 1</p>
    </div>
  </div>
  <div class="header-meta">
    <div>Backend: <code>{_esc(state['backend'])}</code></div>
    <div>Datapack: <code>{_esc(dp.get('name'))}</code> (<code>{_esc(dp.get('datapack_id'))}</code>)</div>
  </div>
</header>

<main>
  <div class="kpis">
    <div class="kpi"><div class="kpi-label">Knowledge ADRs</div><div class="kpi-value">{len(state['knowledge'])}</div></div>
    <div class="kpi"><div class="kpi-label">Shared Memories</div><div class="kpi-value">{len(state['shared_memories'])}</div></div>
    <div class="kpi"><div class="kpi-label">Pending Promotion</div><div class="kpi-value">{len(state['private_memories'])}</div></div>
    <div class="kpi"><div class="kpi-label">Decision Traces</div><div class="kpi-value">{len(state['decision_traces'])}</div></div>
    <div class="kpi"><div class="kpi-label">Repeat Mistakes</div><div class="kpi-value">{repeat_base}% &rarr; {repeat_shared}%</div></div>
    <div class="kpi"><div class="kpi-label">Token Savings</div><div class="kpi-value">{tok_save}%</div></div>
  </div>

  <section>
    <h2>1. Governed Memory Promotion Gate (Private &rarr; QC Approval &rarr; Shared)</h2>
    <p class="muted">Agents write findings as <strong>PRIVATE</strong> memory. Unpromoted memories are isolated from other agents until QC or a human approves promotion into <strong>SHARED</strong> project memory.</p>
    <div class="two-col">
      <div>
        <h3>Promotion Queue (PRIVATE)</h3>
        {"".join(private_cards)}
      </div>
      <div>
        <h3>Crew Shared Memory (PROMOTED)</h3>
        {"".join(shared_cards)}
      </div>
    </div>
  </section>

  <section>
    <h2>2. Decision Trace Replay &mdash; &ldquo;Why did the agent do that?&rdquo;</h2>
    {"".join(trace_cards)}
  </section>

  <section>
    <h2>3. 20-Task Benchmark: No-Memory Baseline vs Gamelan Shared Memory</h2>
    <p class="muted">Deterministic scripted agents rotating across 4 coding tools (<code>claude_code</code>, <code>cursor</code>, <code>codex</code>, <code>opencode</code>). Violations reduced by <strong>{viol_red}%</strong>, estimated tokens reduced by <strong>{tok_save}%</strong>.</p>
    {_render_benchmark_svg(benchmark_data or {})}
  </section>

  <section>
    <h2>4. Knowledge Base (Project Standards &amp; ADRs)</h2>
    <input class="search-input" type="search" placeholder="Filter standards &amp; ADRs..." oninput="filterSelector('.searchable', this.value)">
    {"".join(kb_cards)}
  </section>

  <section>
    <h2>5. Cross-Agent Conversation Log</h2>
    <input class="search-input" type="search" placeholder="Search conversations across agents..." oninput="filterSelector('.conv-row', this.value)">
    <table>
      <thead><tr><th>Agent</th><th>Input</th><th>Output</th><th>Reasoning</th></tr></thead>
      <tbody>{"".join(conv_rows)}</tbody>
    </table>
  </section>

  <section>
    <h2>6. Versioned Artifacts Linked to Traces</h2>
    <div class="two-col">{"".join(art_cards)}</div>
  </section>
</main>
<div id="toast"></div>

<script>
function filterSelector(sel, q) {{
  const needle = (q || '').toLowerCase().trim();
  document.querySelectorAll(sel).forEach(el => {{
    const hay = el.getAttribute('data-search') || '';
    el.style.display = (!needle || hay.includes(needle)) ? '' : 'none';
  }});
}}
async function promoteMemory(memoryId) {{
  const reason = prompt('QC/Human approval reason:', 'Verified against project standards via dashboard');
  if (reason === null) return;
  const resp = await fetch('/api/promote', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json' }},
    body: JSON.stringify({{ memory_id: memoryId, reviewer_id: 'human_reviewer:dashboard', reason }})
  }});
  const data = await resp.json();
  if (!resp.ok) {{
    alert('Promotion failed: ' + (data.error || resp.status));
    return;
  }}
  const toast = document.getElementById('toast');
  toast.textContent = 'Promoted ' + memoryId + ' to SHARED memory!';
  toast.style.display = 'block';
  setTimeout(() => window.location.reload(), 650);
}}
</script>
</body>
</html>
"""


def create_dashboard_server(
    backend: MemoryBackend,
    datapack_id: str,
    benchmark_data: dict[str, Any] | None = None,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> ThreadingHTTPServer:
    """Build a ThreadingHTTPServer serving the Gamelan Memory dashboard."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path in ("/", "/index.html"):
                page = render_dashboard_html(
                    backend, datapack_id, benchmark_data=benchmark_data, interactive=True
                ).encode("utf-8")
                self._send(HTTPStatus.OK, "text/html; charset=utf-8", page)
            elif self.path == "/api/state":
                payload = json.dumps(
                    _collect_state(backend, datapack_id, benchmark_data), indent=2
                ).encode("utf-8")
                self._send(HTTPStatus.OK, "application/json", payload)
            else:
                self._send(HTTPStatus.NOT_FOUND, "application/json", b'{"error":"not_found"}')

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/api/promote":
                self._send(HTTPStatus.NOT_FOUND, "application/json", b'{"error":"not_found"}')
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            try:
                req = json.loads(raw or "{}")
                memory_id = str(req["memory_id"])
                reviewer_id = str(req.get("reviewer_id", "human_reviewer:dashboard"))
                reason = str(req.get("reason", "Approved in dashboard"))
                promoted = backend.promote_memory(
                    datapack_id=datapack_id,
                    memory_id=memory_id,
                    reviewer_id=reviewer_id,
                    reason=reason,
                )
                backend.record_decision_trace(
                    datapack_id=datapack_id,
                    agent_id=reviewer_id,
                    session_id="dashboard-review",
                    action=f"promote_memory:{memory_id}",
                    context_used=[f"[PRIVATE MEMORY {memory_id}] {promoted.content}"],
                    source_memory_ids=[memory_id],
                    reason=reason,
                    token_estimate=64,
                    outcome="PROMOTED_TO_SHARED",
                )
                self._send(
                    HTTPStatus.OK,
                    "application/json",
                    json.dumps({"promoted": promoted.to_dict()}).encode("utf-8"),
                )
            except Exception as exc:  # noqa: BLE001
                self._send(
                    HTTPStatus.BAD_REQUEST,
                    "application/json",
                    json.dumps({"error": str(exc)}).encode("utf-8"),
                )

    return ThreadingHTTPServer((host, port), Handler)


def export_dashboard_snapshot(
    backend: MemoryBackend,
    datapack_id: str,
    output_path: str,
    benchmark_data: dict[str, Any] | None = None,
) -> str:
    """Write a standalone offline HTML snapshot of the dashboard."""
    safe_output_path = resolve_safe_path(output_path)
    safe_output_path.parent.mkdir(parents=True, exist_ok=True)
    doc = render_dashboard_html(
        backend, datapack_id, benchmark_data=benchmark_data, interactive=False
    )
    with open(safe_output_path, "w", encoding="utf-8") as fh:
        fh.write(doc)
    return str(safe_output_path)
