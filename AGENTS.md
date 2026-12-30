# AGENTS.md — instructions for AI agents and bots

Gamelan Memory: one governed shared memory for every coding agent — a
Meko datapack with a private-to-shared QC promotion gate. Built by AKAS —
Aksara Labs for ContextCon (Theme 1: One Memory, Every Coding Agent).

## The promotion gate is the product — do not bypass it

- Agents write findings as **PRIVATE** memory. Nothing becomes **SHARED**
  project memory without QC or human approval. Never add a shortcut that
  auto-promotes, and never treat unpromoted memory as shared truth.
- Every action logs a decision trace (context used, source memory IDs,
  rationale, estimated tokens). Keep traces intact; they are how "why did
  the agent do that?" gets answered.
- Do not invent benchmark results. Numbers in `results/` come from the
  recorded runs (verified 24 Dec 2026); rerun the benchmark if you change
  the code, and say so honestly if results move.

## Setup and tests

Offline, zero external dependencies for the local demo:

```sh
python3 -m gamelan_memory demo
python3 -m gamelan_memory benchmark
python3 -m gamelan_memory ui
python3 -m unittest discover -s tests -v
```

CI compiles `gamelan_memory` and `tests` on Python 3.12. Run the unit
tests locally before finishing; CI alone does not run them.

Running against self-hosted Meko is optional: point the demo at a local
Meko instance with the token in an environment variable — never commit a
token, and never paste one into chat.

Note: there is no hosted public demo; the dashboard is an offline local
web UI (zero CDN). Do not claim a live demo URL.

## Sponsor credits — do not remove

Keep the AKAS — Aksara Labs credit and any sponsor/attribution lines in
the README exactly as they are.

## Secrets and safety

- Never commit secrets: no API keys, tokens, passwords, private keys, or
  `.env` files. Keep them in environment variables or a local untracked
  `.env` (mode 600). Never paste a secret into chat, an issue, or a log.
- If you find a secret in this repo or its history, stop, do not copy it
  anywhere, and tell the maintainer privately (see `SECURITY.md`).
- Do not weaken safety defaults, disclaimers, or sponsor credits to make a
  change "look cleaner". Sponsor and attribution lines in the README stay
  exactly as they are unless the maintainer says otherwise.

## Before you finish

- Run the tests above and make sure CI would pass.
- Scan your diff for secrets (keys, tokens, passwords, private data).
- Keep changes small and describe what you verified, not just what you edited.
