# Troubleshooting — gamelan-memory

One governed shared memory for every coding agent — Meko datapack with a private-to-shared QC promotion gate. ContextCon Theme 1.

## First checks

- Confirm you are on the default branch (`main`) and have the latest changes.
- Read the README setup section end to end before changing code; most failures are a skipped setup step.
- Never paste secrets, tokens, private keys, or `.env` contents into an issue, log, or chat. Redact them first.

## Stack notes

- Python — use a fresh virtual environment and the Python version named in CI/README.
- Static HTML — serve the folder over HTTP instead of opening files directly, so relative assets and fetch calls behave as in production.

## Reproduce CI locally

CI in this repository runs:

No workflow run commands were found; run the checks documented in the README.

If a check fails locally and in CI with the same output, fix that first. If it only fails in CI, compare versions (runtime, OS, dependency lockfile) between your machine and the workflow file under `.github/workflows/`.

## Repository layout

- `.github`
- `.gitignore`
- `AGENTS.md`
- `CHANGELOG.md`
- `CODE_OF_CONDUCT.md`
- `CONTRIBUTING.md`
- `FAQ.md`
- `LICENSE`
- `MEKO-CLOUD-EVIDENCE.md`
- `NOTES.md`
- `README.md`
- `SECURITY.md`
- `TWO-CLIENT-EVIDENCE.md`
- `docs`
- `gamelan_memory`
- `results`
- `tests`

## Still stuck?

Open an issue with: what you ran, what you expected, the exact error output (secrets redacted), and your OS/runtime versions. Small, reproducible reports get fixed fastest.

## Documentation

- [README](../README.md)
- [FAQ](../FAQ.md)
- [Agent guide](../AGENTS.md)
- [Changelog](../CHANGELOG.md)
