# HTTPS & Reverse-Proxy Deployment Guide (SDM439 / Low-RAM)

ON++ Donor binds to `127.0.0.1:5055` (Rust API) and `127.0.0.1:8502` (Next.js UI) over plain HTTP. When accessing ON++ over a local Wi-Fi network (e.g., from a phone or tablet to an SDM439 device) or exposing it on a private VPN/Tailscale network, put **Caddy** in front of both services so `Authorization: Bearer` tokens and API keys are never transmitted in cleartext.

## 1. Memory Footprint on SDM439 (3GB RAM)

| Component | Idle RSS | Role |
| :--- | :--- | :--- |
| `onpp-donor` (Rust Axum) | ~13 MB | API backend + SQLite (`127.0.0.1:5055`) |
| Next.js Frontend (`next start`) | ~120–180 MB | Production UI (`127.0.0.1:8502`) |
| `caddy` | ~18 MB | TLS termination + unified origin (`:8443` or `:443`) |
| **Total Stack (excluding Ollama)** | **~150–210 MB** | Leaves >2.5 GB free on a 3GB device |

## 2. Configure `.env` for Reverse-Proxy Origins

Because Caddy serves both the UI and `/api/*` under a single HTTPS origin, update `.env` so CORS and Bearer auth match your proxy URL:

```env
# Required: protects all non-public /api/* routes
OPEN_NOTEBOOK_PASSWORD=replace-with-strong-random-password

# Required: encrypts *_api_key columns in SQLite via AES-256-GCM
OPEN_NOTEBOOK_ENCRYPTION_KEY=replace-with-32-char-secret-key

# Restrict CORS strictly to your HTTPS origin(s)
ALLOWED_ORIGINS=https://localhost:8443,https://onpp.local:8443
```

## 3. Minimal Caddyfile (LAN / Self-Signed TLS)

Save this as `/etc/caddy/Caddyfile` (or `./Caddyfile` for user-space execution):

```caddyfile
# Local / LAN deployment using Caddy's internal local CA
https://localhost:8443, https://onpp.local:8443 {
    tls internal

    # Forward API requests directly to the Rust Axum binary
    handle /api/* {
        reverse_proxy 127.0.0.1:5055
    }

    # Forward all UI routes to Next.js
    handle {
        reverse_proxy 127.0.0.1:8502
    }
}
```

• Public domain with automatic Let's Encrypt: Replace the first line with `yourdomain.com {` and remove `tls internal`. Caddy will provision and renew TLS certificates automatically.
• Client trust on mobile/LAN: For `tls internal`, copy Caddy's root certificate (`~/.local/share/caddy/pki/authorities/local/root.crt`) to your client device once to eliminate browser certificate warnings.

## 4. Production Startup Sequence

Run Next.js in production mode (`npm run build && npm run start -- -p 8502`) rather than `npm run dev` to avoid Turbopack memory overhead (~400+ MB savings on SDM439):

```bash
# 1. Start Rust API backend
cd /home/dev-sudo-senpai/open-notebook/onpp-donor
./target/release/onpp-donor &

# 2. Start Next.js production server
cd /home/dev-sudo-senpai/open-notebook/frontend
npm run start -- -p 8502 &

# 3. Start Caddy reverse proxy
caddy run --config /home/dev-sudo-senpai/open-notebook/Caddyfile
```
