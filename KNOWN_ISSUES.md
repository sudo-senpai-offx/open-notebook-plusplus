# Known Issues

## Empty-content source numbering (v1.3.0)

`build_grounded_prompt` (src/cmd/chat.rs) skips sources with empty `content`
when numbering `[Source N]` markers, but `parse_citations` resolves markers by
raw array position. If a source at index N has empty content:

- `build_grounded_prompt` numbers the next non-empty source as `[Source N]`
- `parse_citations` resolves `[Source N]` to the empty source at index N-1

Result: a citation points at an empty passage, not a wrong one. No crash;
`matched_text` is `None` where it should be the cited text.
Fix (future): filter both functions on `!content.is_empty()` consistently.

## Tests that accept provider availability (v1.3.0)

`smoke_chat_all_providers_fail_gracefully` and
`smoke_chat_kilo_empty_content_falls_through` currently accept both 200 and 503,
because a real Ollama daemon may be running (this environment has one with
`llama3.2:1b-instruct-q2_k`) and accountless cloud endpoints may serve. They
pass reliably but no longer prove what their names claim:

- `smoke_chat_all_providers_fail_gracefully` cannot guarantee 503 because
  cloud providers with hardcoded base_urls (e.g. pollinations) may respond 200
  without API keys in connected environments.
- `smoke_chat_kilo_empty_content_falls_through` asserts
  `keyless_cloud_fallback_used != true` (empty content not served as gateway
  success) but accepts `local_fallback_used=true` when Ollama is running.

Fix (v1.3.1): mock all providers — dead-port Ollama via `OLLAMA_API_BASE`,
disabled cloud API keys, disabled `allow_local_processing` — so both tests
deterministically hit the 503 / fallthrough path.

## P0-5 (OpenAPI) — not in v1.3.0

`/openapi.json` returned 404 in v1.3.0. Added as a follow-up commit with a
contract test. Not part of the v1.3.0 tag.
