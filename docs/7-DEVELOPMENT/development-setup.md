# Local Development Setup

This guide walks you through setting up ON++ Donor for local development. The stack is split: a Rust Axum + SQLite API backend (port 5055) plus a Next.js frontend (port 8502) that proxies `/api/*` to the backend.

No SurRealDB, no Python uvicorn, no Tauri. SQLite is embedded in the binary — no separate database process.

## Prerequisites

Before you start, ensure you have the following installed:

- **Rust toolchain** (`cargo`, `rustc`) - Install from: https://rustup.rs/
- **Node.js 18+** - For frontend development
- **Ollama** (optional) - For local LLM fallback: https://ollama.com/
- **Git** - For version control

## Step 1: Clone and Initial Setup

```bash
# Clone the repository
git clone https://github.com/lfnovo/open-notebook.git
cd open-notebook

# Add upstream remote for keeping your fork updated
git remote add upstream https://github.com/lfnovo/open-notebook.git
```

## Step 2: Environment Variables

Create a `.env` file in the project root with your configuration:

```bash
# Copy from example
cp .env.example .env
```

Edit `.env` with your settings:

```bash
# Database path (embedded SQLite, created automatically)
ONPP_DB_PATH=$HOME/.local/share/onpp/onpp.db

# Credential encryption (required for storing API keys)
OPEN_NOTEBOOK_ENCRYPTION_KEY=my-dev-secret-key

# Application password (optional, for auth)
OPEN_NOTEBOOK_PASSWORD=  # Optional password protection

# Ollama URL
OLLAMA_API_BASE=http://localhost:11434

# CORS
CORS_ORIGINS=*
```

### AI Provider Configuration

After starting the API and frontend, configure your AI provider via the Settings UI:

1. Open **http://localhost:8502** → **Settings** → **Models**
2. Add credentials for your provider (Groq, NVIDIA, OpenRouter, Gemini, Cloudflare, etc.)
3. Tier 1 providers (ai-horde, pollinations, ovhcloud, kilo, blockrun, meganova) require no API keys
4. Tier 4 (Ollama) runs locally without API keys

## Step 3: Build the Backend

```bash
cd /home/dev-sudo-senpai/open-notebook/onpp-donor
cargo build --release
```

The binary will be at `onpp-donor/target/release/onpp-donor` (~4.1 MB).

## Step 4: Start All Services

The easiest way is to use the orchestrator script:

```bash
cd /home/dev-sudo-senpai/open-notebook
./open-notebook.sh start
```

This starts:
1. **Ollama** (optional, port 11434) — if installed
2. **Rust backend** (port 5055) — `onpp-donor/target/release/onpp-donor`
3. **Next.js frontend** (port 8502) — proxies `/api/*` to port 5055

### Or start individually:

**Terminal 1 — Backend:**
```bash
cd /home/dev-sudo-senpai/open-notebook/onpp-donor
ONPP_DB_PATH="$HOME/.local/share/onpp/onpp.db" \
OPEN_NOTEBOOK_ENCRYPTION_KEY=my-dev-secret-key \
./target/release/onpp-donor
```

**Terminal 2 — Frontend:**
```bash
cd /home/dev-sudo-senpai/open-notebook/frontend
NEXT_PUBLIC_API_URL=http://localhost:5055 \
PORT=8502 \
npm run dev
```

**Terminal 3 — Ollama (optional):**
```bash
ollama serve
ollama pull llama3.2:1b-instruct-q2_k
```

## Step 5: Verify Everything

```bash
# Backend health
curl http://localhost:5055/api/health
# → {"status":"ok","version":"0.1.0","database":"sqlite",...}

# Frontend
curl -sf http://localhost:8502/ && echo "Frontend: OK"

# Providers
curl http://localhost:5055/api/providers | python3 -m json.tool

# Auth status
curl http://localhost:5055/api/auth/status

# Settings
curl http://localhost:5055/api/settings
```

## Verification Checklist

After setup, verify everything is working:

- [ ] **Backend**: `curl http://localhost:5055/api/health` returns `{"status": "ok", ...}`
- [ ] **Frontend**: `curl http://localhost:8502/` returns HTML
- [ ] **Providers**: `curl http://localhost:5055/api/providers` returns 15 providers
- [ ] **Auth**: `curl http://localhost:5055/api/auth/status` returns `{"auth_enabled": false}`
- [ ] **Settings**: `curl http://localhost:5055/api/settings` returns real settings from SQLite
- [ ] **Notebooks**: `curl http://localhost:5055/api/notebooks` returns notebook list
- [ ] **Ollama** (optional): `curl http://localhost:11434/api/tags` returns model list

## Database

SQLite is embedded — no separate installation or server process needed. The database file is created automatically at `~/.local/share/onpp/onpp.db` on first startup. Schema (16 tables) is initialized by `db_path.init()` on backend startup.

### Wipe the database (for fresh start):

```bash
rm -f ~/.local/share/onpp/onpp.db ~/.local/share/onpp/onpp.db-wal ~/.local/share/onpp/onpp.db-shm
```

Then restart the backend — it will recreate the schema.

## Missing Endpoints

The following frontend-called endpoints are **not yet implemented** in the Rust backend (they will 404):

- `POST /api/chat/context` — context building for chat
- `GET /api/providers/health` — provider health summary
- `GET /api/providers/current-state` — provider current-state singleton
- `GET /api/session` — session status
- `POST /api/session/refresh` — session refresh

These follow the same `spawn_blocking` + SQLite pattern as existing endpoints.

## Stopping Services

```bash
./open-notebook.sh stop
```

Or manually:
```bash
pkill -f onpp-donor
pkill -f "next dev"
pkill -f "ollama serve"
```
