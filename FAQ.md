# FAQ

**What is this?**
One governed shared memory for every coding agent. A Coordinator / Coder
/ QC crew shares one project memory datapack, but new findings start as
PRIVATE memory and only become SHARED after QC or human approval — so one
agent's unreviewed guess never silently becomes every agent's truth.
Built for ContextCon, Theme 1.

**Why not just a shared notes file?**
Because ungoverned shared memory drifts: standards scatter across rules
files, decisions get lost, and a bug fixed by Agent A is repeated by
Agent B. The promotion gate, searchable knowledge base (standards + ADRs),
cross-agent session logs, decision trace replay, and versioned artifacts
are the difference.

**How do I run it?**
Offline with zero external dependencies:
`python3 -m gamelan_memory demo`, then `benchmark` and `ui` for the
local dashboard. Tests: `python3 -m unittest discover -s tests -v`.

**Is there a hosted demo?**
No. The dashboard is an offline local web UI (zero CDN) with an
Approve & Promote queue, trace replay, and benchmark charts. Homepage
links point to Aksara Labs, not a live demo.

**What is Meko's role?**
The datapack backend. The same demo can run against a self-hosted
open-source Meko instance; the token stays in an environment variable,
never committed. Live LLM sessions via Meko MCP were verified
24 Dec 2026 — see the evidence files in the repo.

**What licence?**
MIT.

**The README shows `<your-meko-api-key>` — where does my key go?**
That placeholder replaced an example value. Put your own Meko token in
the environment variable named in the README, never in a committed file.
If you ever committed a real token anywhere, rotate it: git history keeps
old versions even after the file is fixed.
