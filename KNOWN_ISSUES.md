# Known Issues

## Tests that accept provider availability (v1.3.1)

`smoke_chat_all_providers_fail_gracefully` and
`smoke_chat_kilo_empty_content_falls_through` accept both 200 and 503 because
cloud providers with hardcoded base_urls (e.g. kilo at
`https://ai-gateway.kilo.ai/api/v1`) cannot be disabled via environment
variables — they always attempt to connect to their real endpoint. In connected
environments they may respond 200 without API keys.

Both tests pass reliably but use permissive assertions (200-or-503) rather than
proving a specific outcome:

- `smoke_chat_all_providers_fail_gracefully` — dead Ollama + dead gateway +
  no cloud keys; asserts 200-or-503 with meaningful per-outcome checks
- `smoke_chat_kilo_empty_content_falls_through` — mock gateway returns empty
  content; mock Ollama returns valid content; asserts empty content is NOT
  served as keyless gateway success (`keyless_cloud_fallback_used != true`)

Fix (v1.3.2): would require disabling cloud providers with hardcoded URLs,
which isn't possible via environment variables alone.

## OLLAMA_API_BASE (v1.3.1 — FIXED)

`OllamaProvider` previously hardcoded `http://localhost:11434` as its base
URL, ignoring the `OLLAMA_API_BASE` environment variable. This broke Ollama
fallback under `docker compose up` where the api container must reach Ollama
at `http://ollama:11434` (not `localhost`). Fixed by reading `OLLAMA_API_BASE`
env var in `state.rs` when registering the Ollama provider, defaulting to
`http://localhost:11434` for backward compatibility.

## Empty-content source numbering (v1.3.1 — FIXED)

`build_grounded_prompt` and `parse_citations` now both filter out sources and
notes with empty `content` before numbering `[Source N]` markers. Previously
`build_grounded_prompt` skipped empty entries while `parse_citations` used raw
array position, causing citation number mismatch when an empty-content source
existed between two non-empty ones.

## P0-5 (OpenAPI) — v1.3.1

`/openapi.json` now serves a full OpenAPI 3.0.3 spec documenting all 42
routes, with a contract test (`smoke_openapi_spec_parses_and_lists_routes`)
that verifies the schema parses, is OpenAPI 3.x, documents ≥30 paths, and
spot-checks core routes and multi-method routes.

## /openapi.json not proxied through frontend — v1.4.0

No frontend code calls `/openapi.json`. The Next.js proxy only rewrites
`/api/*` to the backend (`next.config.ts` rewrites), so
`/openapi.json` is only reachable directly on the backend port (5055),
not through the frontend (8502/3000). External tooling can read the spec
from the backend directly; the frontend never fetches it. If a future UI
needs it, add `/openapi.json` to the Next.js rewrite rules.

## Study dashboard streak reset — v1.4.1

The `reviews` table (review event log) was added in v1.4.1 to power
`reviewed_today` and `streak_days` on `GET /api/study/dashboard`. Existing
databases get the table via `CREATE TABLE IF NOT EXISTS reviews` on startup,
but historical reviews are **not backfilled** — existing reviewed cards have
no rows in `reviews`.

As a result, `streak_days` starts from the migration date (the first review
after upgrade) and will show `0` for existing users until they review a card
again. `reviewed_today` similarly only counts reviews recorded after the
migration. This is a one-time reset; once reviews are logged, streak and
today counts accrue normally.

Do not backfill `reviews` from `flashcards.updated_at` — `updated_at` is
metadata mtime (bumped by any card edit), not review time.
