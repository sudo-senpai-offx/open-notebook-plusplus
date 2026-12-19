# Rotating Keys — Encryption Key & API Key Lifecycle

ON++ uses two distinct keys that rotate on different schedules:

| Key | What it protects | Rotates |
|-----|-----------------|---------|
| `OPEN_NOTEBOOK_ENCRYPTION_KEY` | API keys stored in SurRealDB `ProcessingFlags` (Fernet-encrypted) | Never, unless compromised |
| Groq / NVIDIA / OpenRouter / Gemini / Cloudflare API keys | Third-party LLM/STT/OCR provider credentials | Monthly (user-planned) |

---

## 1. Encryption Key (`OPEN_NOTEBOOK_ENCRYPTION_KEY`)

### What it protects

Every API key stored in `ProcessingFlags` is encrypted with Fernet (AES-128-CBC + HMAC-SHA256, derived via PBKDF2-HMAC-SHA256 with 600k iterations). If the encryption key is lost, **every stored API key becomes undecryptable** — all providers immediately return 401, the circuit breaker trips after 5 failures per provider, and ON++ stops generating flashcards/captions/transcripts until the keys are re-entered.

### Where it lives

| Priority | Source | Typical deployment |
|----------|--------|-------------------|
| 1 | `OPEN_NOTEBOOK_ENCRYPTION_KEY_FILE` (Docker secrets / file) | `docker run --env-file ...` or Docker secret mount |
| 2 | `OPEN_NOTEBOOK_ENCRYPTION_KEY` environment variable | `systemd unit Environment=` line or `.env` |

It is read lazily on first use and cached in memory for the process lifetime. It is **never stored in SurRealDB**.

### Backup & restore

The encryption key is **not** part of `surreal export`. If your SurRealDB disk dies and you restore from backup on a new machine, you must supply the same `OPEN_NOTEBOOK_ENCRYPTION_KEY` — otherwise the restored API keys cannot be decrypted.

**Store the encryption key in your backup repository, separate from the database backup.** Losing both the DB and the key means permanent credential loss.

### Rotation

**Do not rotate the encryption key on a schedule.** It is not an API key — it's a key-encrypting-key. Rotate it only if:
- You suspect it was compromised
- You're decommissioning a deployment and re-encrypting for a new one

There is no in-app key-rotation UI for the encryption key. To change it:
1. Set the new `OPEN_NOTEBOOK_ENCRYPTION_KEY`
2. Delete the old encrypted API key values from `ProcessingFlags`
3. Re-enter all 5 provider API keys via the API/settings UI

---

## 2. API Key Rotation (Monthly)

Each provider key is stored encrypted in SurRealDB `ProcessingFlags`. The user rotates these monthly:

| Provider | Field | Rotation trigger |
|----------|-------|-----------------|
| Gemini | `gemini_api_key` | Monthly |
| Groq | `groq_api_key` | Monthly |
| NVIDIA | `nvidia_api_key` | Monthly |
| OpenRouter | `openrouter_api_key` | Monthly |
| Cloudflare Workers AI | `cloudflare_api_key` | Monthly |
| Cloudflare base URL | `cloudflare_base_url` | Only if changed |

### Rotation procedure

1. Log into the provider dashboard
2. Revoke/generate a new API key
3. Update `ProcessingFlags` via the API settings UI (or `surreal sql` UPDATE)
4. Verify the provider still works: `POST /api/study/generate-flashcards` or equivalent
5. Update the provider's expiry reminder for next month

### Backup restore rollback warning (critical)

**If you restore SurRealDB from a backup taken before a key rotation, the restored database contains the old API keys.** The provider will return 401 (key revoked/rotated), the circuit breaker will trip after 5 failures per provider, and flashcard/cloud generation stops until you re-enter the current keys.

**After any `surreal import` restore:**
1. Check `ProcessingFlags` for each provider key
2. Compare against your current key rotation schedule
3. Re-enter any keys that were rotated after the backup was taken

This is not a bug — it's expected behavior of restoring historical state. Always verify keys after a restore.

---

## 3. What to Do If the Encryption Key Is Lost

1. All API keys in `ProcessingFlags` are undecryptable
2. Every provider returns 401 → circuit breaker trips → generation stops
3. Set a new `OPEN_NOTEBOOK_ENCRYPTION_KEY`
4. Re-enter all 5 provider API keys via the API/settings UI
5. There is **no** recovery path for the old encrypted values — they are permanently lost

---

## 4. Monthly Rotation Checklist

```
[ ] Log into each provider dashboard
[ ] Revoke old key, generate new key
[ ] Update ProcessingFlags via API/settings UI
[ ] Verify each provider: generate one flashcard / caption / transcript
[ ] Note next rotation date (30 days out)
[ ] After any SurRealDB restore, re-verify keys against current set
```
