# Changelog

All notable changes to this project are documented here. The format
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased] — 2026-12-30

### Added

- `AGENTS.md` (instructions for AI agents and bots, including the
  promotion-gate rule), `FAQ.md`, and this changelog; README now links
  all three under Docs.
- Security docs fix: the README example now uses a
  `<your-meko-api-key>` placeholder; tokens belong in environment
  variables only, never committed.

## [1.0.0] — 2026-12-30

- First tagged release of the ContextCon build: governed shared memory
  datapack with Private -> QC/Human Approval -> Shared promotion gate,
  searchable knowledge base, cross-agent session logs, decision trace
  replay, versioned artifacts, and the offline Nusantara gamelan
  dashboard.
- Evidence recorded in the repo: benchmark results, local and Meko demo
  runs, live LLM sessions via Meko MCP verified 24 Dec 2026.
