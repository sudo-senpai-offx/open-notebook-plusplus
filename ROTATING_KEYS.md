# ON++ Donor — Credential Rotation Guide

## Where keys live

| Storage | Location | Format | Encrypted? |
|---------|----------|--------|------------|
| Environment variables | `.env` (project root) | Plaintext | No |
| Runtime database | `~/.local/share/onpp/onpp.db` | AES-256-GCM ciphertext in `processing_flags` table | **Yes** |

**Encryption:** All `*_api_key` columns in `processing_flags` are encrypted at rest with AES-256-GCM (SHA-256 derived key, random 96-bit nonce per field). `OPEN_NOTEBOOK_ENCRYPTION_KEY` derives the encryption key. Startup migration automatically re-encrypts any legacy plaintext keys found in the database.

**Mitigation:**
- `chmod 600 ~/.local/share/onpp/onpp.db` — restrict database file access (second layer of defense)
- `chmod 600 .env` — restrict env file access
- Rotate keys monthly on the provider side (you control the rotation)

## Rotating OPEN_NOTEBOOK_ENCRYPTION_KEY

If you rotate `OPEN_NOTEBOOK_ENCRYPTION_KEY` itself:

1. All `*_api_key` columns already in the database were encrypted with the *old* key and will fail to decrypt until re-encrypted.
2. To re-encrypt: set `OPEN_NOTEBOOK_ENCRYPTION_KEY` to your new key, then re-enter each provider key via the Settings → Models page (or PUT `/api/settings/processing-flags`). Each key will be encrypted with the new key immediately.
3. Old ciphertext that fails decryption is treated as missing; providers fall back to env vars if set.

## Monthly rotation workflow

### Step 1: Get new keys from providers

| Provider | Dashboard |
|----------|-----------|
| Groq | https://console.groq.com/keys |
| NVIDIA NIM | https://build.nvidia.com/ |
| OpenRouter | https://openrouter.ai/keys |
| Cloudflare Workers | https://dash.cloudflare.com/ |
| Gemini | https://aistudio.google.com/apikey |

### Step 2: Update `.env` (requires backend restart)

```bash
cd /home/dev-sudo-senpai/open-notebook

# Edit .env with your editor
$EDITOR .env

# Update the Tier 3 provider keys:
# GROQ_API_KEY=your-new-key
# NVIDIA_API_KEY=your-new-key
# OPENROUTER_API_KEY=your-new-key
# CLOUDFLARE_API_TOKEN=your-new-token
# GEMINI_API_KEY=your-new-key  (optional, not configured by default)
# CLOUDFLARE_ACCOUNT_ID=your-account-id  (required once for Cloudflare Workers AI; does not rotate)
```

> **Cloudflare Workers AI requires TWO env vars:**
> - `CLOUDFLARE_API_TOKEN` — rotates monthly, like other API keys
> - `CLOUDFLARE_ACCOUNT_ID` — does NOT rotate; set once from your Cloudflare dashboard (Workers AI page)
>
> Without `CLOUDFLARE_ACCOUNT_ID`, the base URL contains a literal `{account_id}` placeholder and all Cloudflare requests will 404.

### Step 3: Apply keys (choose one)

**Option A — Settings UI / API (no restart required):**  
Save each key via the Settings → Models page, or PUT `/api/settings/processing-flags`. Keys updated this way take effect immediately — the backend applies them through the live key map without restarting.

**Option B — `.env` (requires restart):**  
If you edit `.env`, restart the backend so the new keys load:

```bash
./open-notebook.sh restart
```

Or, if running the binary directly:

```bash
set -a; . .env; set +a
cd onpp-donor && ./target/release/onpp-donor
```

### Step 4: Verify rotation

```bash
curl -s http://localhost:5055/api/credentials/status | python3 -m json.tool
```

All four providers should show `"configured": true` and `"source": "environment"` (if set via `.env`) or `"source": "database"` (if set via Settings UI / API).

### Step 5: Revoke old keys

On each provider dashboard, revoke the old API keys so they can't be used if compromised.

## If `.env` is accidentally exposed

1. **Rotate all 4 keys immediately** on each provider dashboard
2. Revoke the old keys
3. Update `.env` with new keys
4. Restart the backend (if using `.env`) or re-enter keys via Settings UI / API
5. Check git history: `git log --all -- .env` — if `.env` was ever committed, the keys are in git history forever. Consider `git filter-repo` or BFG to scrub.

## Database file permissions

```bash
chmod 600 ~/.local/share/onpp/onpp.db
```

This is a second layer of defense — API keys are already AES-256-GCM encrypted in the database, but file permissions prevent other local users from reading the ciphertext.

## What `OPEN_NOTEBOOK_ENCRYPTION_KEY` does (and doesn't)

- **Does:** Derives the AES-256-GCM encryption key used to encrypt all `*_api_key` columns in `processing_flags`. Sets `encryption_configured: true` in `/api/auth/status` and `/api/credentials/status`.
- **Does not:** Protect keys stored in `.env` (those remain plaintext; use `chmod 600 .env`).
- **Rotation:** If you change `OPEN_NOTEBOOK_ENCRYPTION_KEY`, existing encrypted keys become unreadable until you re-enter each provider key via the Settings UI / PUT `/api/settings/processing-flags`, which re-encrypts with the new key.
