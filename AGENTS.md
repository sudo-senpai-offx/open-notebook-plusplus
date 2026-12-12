# Open Notebook — Agent Rules (concise)

Open Notebook: Next.js (3000) → FastAPI (5055) → SurrealDB (8000).
Start order: `make database` → `make api` → `make worker-start` → `make frontend`.

## Fast check
Before any change, run `uv run pytest tests/` (or `npm run test` in `frontend/`) and confirm green. If red, fix first.

## Real check
Never claim fixed without saving an artifact: ephemeral store capture + one playwright-mcp flow exercising the changed path. Keep the artifact in `/tmp/oc-verify/` only; never commit it.

## Disposable fixtures
Fixtures for tests/verification are scratch-only. Generate them fresh per run; do not check in fixture data.

## Ingestion invariants
- Idempotent re-ingest: running ingestion twice yields identical output.
- Deterministic output: same input → same output every run.
- Explicit failure: ingestion fails loudly (non-zero exit + log) on bad input; never silently skip.

## Hard boundaries
- Never commit secrets. Credentials require `OPEN_NOTEBOOK_ENCRYPTION_KEY`.
- Async-first: every DB query, graph invocation, and AI call is `await`-ed.
- CORS wide-open / auth is password middleware — dev defaults only.

## Discovery
Skill selection is driven by frontmatter load/don't-load boundaries, not by a list here.
