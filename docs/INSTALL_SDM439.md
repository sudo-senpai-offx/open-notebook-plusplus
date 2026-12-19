# Install ON++ on SDM439-Class Device (3GB ARM64)

**Target:** 3GB RAM Android-class device (SDM439 or equivalent ARM64)
**Architecture:** Cloud-first with `llama3.2:1b Q2_K` local fallback — every feature works offline
**Prerequisites:** ARM64 Linux (Android with Termux, Debian ARM64, Ubuntu ARM64, etc.)

---

## Overview

ON++ runs as a self-hosted stack: SurRealDB (database), FastAPI API, and a background worker. Cloud providers handle LLM/chat/flashcard generation when online; `llama3.2:1b Q2_K` (Ollama) provides offline fallback for flashcards/chat. Audio STT uses whisper.cpp (local) or Groq Whisper (cloud). OCR uses tesseract (local). Image captioning uses NVIDIA VL (cloud) or SmolVLM-256M (local fallback).

---

## Step 1 — Install System Dependencies

```bash
sudo apt update && sudo apt install -y \
    tesseract-ocr poppler-utils ffmpeg \
    curl wget gnupg ca-certificates
```

**Verify:**
```bash
which tesseract pdftoppm ffmpeg
# All three should print paths
```

---

## Step 2 — Install SurRealDB

**Option A — Debian/Ubuntu package (recommended):**
```bash
# SurRealDB official packages support ARM64
curl -fsSL https://install.surrealdb.com | sh
```

**Option B — Download binary:**
```bash
# Check https://github.com/surrealdb/surrealdb/releases for ARM64 binary
curl -L -o surrealdb.tar.gz https://github.com/surrealdb/surrealdb/releases/latest/download/surrealdb-linux-arm64.tar.gz
tar xzf surrealdb.tar.gz
sudo cp surrealdb /usr/local/bin/
```

**Verify:**
```bash
surrealdb --version
```

---

## Step 3 — Install Ollama (ARM64)

Ollama publishes official ARM64 binaries:

```bash
curl -fsSL https://ollama.com/install.sh | sh
```

**Verify:**
```bash
which ollama
ollama --version
```

---

## Step 4 — Install whisper.cpp CLI (ARM64)

**whisper.cpp releases are source-only — no prebuilt binaries.** Cross-compile on an x86 dev machine or compile on-device:

**Path A — Cross-compile from x86 dev (recommended):**

See `docs/WHISPER_ARM64_COMPILE.md` for the full recipe. Output: `whisper-cli` ARM64 binary (~5-15MB).

```bash
# On SDM439:
sudo cp whisper-cli-aarch64 /usr/local/bin/whisper-cli
sudo chmod +x /usr/local/bin/whisper-cli
```

**Path B — Compile on-device:**

```bash
sudo apt install -y build-essential cmake
git clone https://github.com/ggml-org/whisper.cpp
cd whisper.cpp && git checkout v1.9.6
mkdir build && cd build
cmake .. -DCMAKE_BUILD_TYPE=Release -DWHISPER_BUILD_TESTS=OFF -DGGML_STATIC=ON
make whisper-cli -j$(nproc)
sudo cp bin/whisper-cli /usr/local/bin/
sudo chmod +x /usr/local/bin/whisper-cli
```

**Verify:**
```bash
file $(which whisper-cli)
# Should show: aarch64
whisper-cli --help | head -5
# Should show usage, not "command not found"
```

---

## Step 5 — Download Models

Create the models directory and download fallback models:

```bash
mkdir -p ~/.onpp/models

# Whisper-tiny (~32MB disk, ~500MB RAM during inference) — small enough to bundle
curl -L -o ~/.onpp/models/ggml-tiny-q5_1.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny-q5_1.bin

# llama3.2:1b Q2_K via Ollama (~400MB disk, ~500MB RAM during inference)
ollama pull llama3.2:1b-instruct-q2_k
# OR if that tag doesn't exist:
# ollama pull llama3.2:1b-q2_k
# Verify tag: ollama search llama3.2
```

**Verify:**
```bash
ollama list
# Should show llama3.2:1b with q2_k quant
```

**SmolVLM-256M (optional, for offline image captioning):**
- If you want offline image captioning, download SmolVLM-256M from HuggingFace
- Without it, image captioning falls back to NVIDIA VL (cloud only)
- `mkdir -p ~/.onpp/models/smolvlm && ...` — see HuggingFace for the exact model URL

---

## Step 6 — Install Python Dependencies

```bash
cd /home/dev-sudo-senpai/open-notebook  # or wherever you cloned the repo
uv sync --frozen
```

**Verify:**
```bash
uv run python -c "import open_notebook"  # should not error
```

---

## Step 7 — Configure Environment

Create `/home/dev-sudo-senpai/.env` or add to systemd unit Environment:

```bash
OPEN_NOTEBOOK_ENCRYPTION_KEY=<any-secret-string>
OPEN_NOTEBOOK_WHISPER_MODEL=ggml-tiny-q5_1.bin
NVIDIA_API_KEY=<your-nvidia-key>
GROQ_API_KEY=<your-groq-key>
OPENROUTER_API_KEY=<your-openrouter-key>
GEMINI_API_KEY=<your-gemini-key>
CLOUDFLARE_API_KEY=<your-cloudflare-key>
CLOUDFLARE_BASE_URL=<your-cloudflare-base-url-with-account-id>
```

**Critical:** `OPEN_NOTEBOOK_ENCRYPTION_KEY` encrypts all stored API keys in SurRealDB. **Back it up separately** — losing it means all stored API keys are permanently undecryptable.

See `docs/ROTATING_KEYS.md` for monthly key rotation procedure.

---

## Step 8 — Start Services

```bash
# Install systemd user units
# The units live in the repo or are created during setup:
# ~/.config/systemd/user/open-notebook-surrealdb.service
# ~/.config/systemd/user/open-notebook-api.service
# ~/.config/systemd/user/open-notebook-worker.service

systemctl --user daemon-reload
systemctl --user enable open-notebook-surrealdb.service
systemctl --user enable open-notebook-api.service
systemctl --user enable open-notebook-worker.service
systemctl --user start open-notebook-surrealdb.service
systemctl --user start open-notebook-api.service
systemctl --user start open-notebook-worker.service
```

**Verify:**
```bash
systemctl --user status open-notebook-surrealdb.service
systemctl --user status open-notebook-api.service
systemctl --user status open-notebook-worker.service
curl http://localhost:5055/health
# Should return {"status":"healthy","database":"reachable",...}
```

---

## Step 8 — Verify Installation

```bash
# Check all capabilities are available
curl http://localhost:5055/health

# Check whisper-cli is ARM64
file $(which whisper-cli)

# Check whisper model exists
ls -la ~/.onpp/models/ggml-tiny-q5_1.bin

# Check Ollama model is pulled
ollama list | grep llama3.2:1b

# Test audio STT (should fail loudly if whisper-cli missing, transcribe if present)
curl -X POST http://localhost:5055/api/sources \
  -F "file=@test.mp3" \
  -F "type=audio"
```

---

## Verification Checklist

| Component | Check | Pass criterion |
|-----------|-------|---------------|
| SurRealDB | `systemctl --user status open-notebook-surrealdb.service` | Active (running) |
| API | `curl http://localhost:5055/health` | `{"status":"healthy"}` |
| Worker | `systemctl --user status open-notebook-worker.service` | Active (running) |
| whisper-cli ARM64 | `file $(which whisper-cli)` | `aarch64` |
| Whisper model | `ls ~/.onpp/models/ggml-tiny-q5_1.bin` | File exists (~32MB) |
| Ollama model | `ollama list | grep llama3.2:1b` | Shows q2_k quant |
| tesseract | `which tesseract` | Path found |
| pdftoppm | `which pdftoppm` | Path found |
| ffmpeg | `which ffmpeg` | Path found |

---

## Troubleshooting

**whisper-cli not found:** Install via cross-compile (`docs/WHISPER_ARM64_COMPILE.md`) or compile on-device.

**llama3.2:1b not found in ollama list:** Run `ollama pull llama3.2:1b-instruct-q2_k` — verify tag exists with `ollama search llama3.2`.

**API returns 401 for all providers:** `OPEN_NOTEBOOK_ENCRYPTION_KEY` may be wrong or missing — all stored API keys are encrypted with it. Set it correctly or re-enter API keys via settings UI.

**Audio STT fails loudly:** `require_capability("whisper-cli")` fails if binary missing — install whisper-cli ARM64 or verify `WHISPER_BINARY` path.

**Memory pressure during OCR:** tesseract spikes ~300-500MB — ensure `MemAvailable` > 1.5GB before processing large documents.

---

## What This Installs

| Component | Source | Size |
|-----------|--------|------|
| SurRealDB | Official package or binary | ~50MB |
| Ollama | Official install script | ~100MB |
| whisper-cli | Cross-compiled ARM64 binary | ~10MB |
| whisper-tiny model | HuggingFace download | ~32MB |
| llama3.2:1b Q2_K | Ollama pull | ~400MB |
| tesseract + poppler-utils | apt package | ~50MB |
| ffmpeg | apt package | ~50MB |
| ON++ (Python + deps) | `uv sync` | ~200MB |
| **Total** | | **~950MB** |

This leaves ~1.8GB of a 3GB device for Android baseline + workload peaks — sufficient for cloud-first + local fallback operation.
