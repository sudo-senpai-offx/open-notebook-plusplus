# Install ON++ on SDM439-Class Device (3GB ARM64)

**Target:** 3GB RAM ARM64 device (SDM439 or equivalent)
**Architecture:** Cloud-first with `llama3.2:1b Q2_K` local fallback — every feature works offline
**Platform paths:** This doc covers **both** Debian/Ubuntu ARM64 (SBC) and Android with Termux (phone). Pick your target platform at Step 0.

---

## Step 0 — Pick Your Platform

| Platform | Package Manager | Init System | Example Devices |
|----------|-----------------|-------------|-----------------|
| **Debian ARM64** | `apt` | systemd (`systemctl --user`) | Pi 4B, Orange Pi 5, RockPi 4, ROCK 5A |
| **Android + Termux** | `pkg` | termux-services (`sv`) or nohup | Any SDM439 phone with Termux |

**The commands below differ by platform.** Steps marked `[Debian]` or `[Android]` apply to that platform only.

**Recommended:** Debian ARM64 on an SBC — systemd services work as documented, and Ollama's official ARM64 install works out of the box. Android/Termux requires manual supervision setup.

---

## Step 1 — Install System Dependencies

**[Debian]**
```bash
sudo apt update && sudo apt install -y \
    tesseract-ocr poppler-utils ffmpeg \
    curl wget gnupg ca-certificates
```

**[Android/Termux]**
```bash
pkg update && pkg install -y \
    tesseract poppler ffmpeg \
    curl wget gnupg ca-certificates git
```

**Verify (both):**
```bash
which tesseract pdftoppm ffmpeg
# All three should print paths
```

---

## Step 2 — Install SurRealDB (ARM64)

**[Debian]**
```bash
# SurRealDB official packages support ARM64
curl -fsSL https://install.surrealdb.com | sh
```

**[Android/Termux]**
```bash
# Download ARM64 binary directly
curl -L -o surrealdb.tar.gz https://github.com/surrealdb/surrealdb/releases/latest/download/surrealdb-linux-aarch64.tar.gz
tar xzf surrealdb.tar.gz
cp surrealdb $PREFIX/bin/
chmod +x $PREFIX/bin/surrealdb
```

**Verify (both):**
```bash
surrealdb --version
```

---

## Step 3 — Install Ollama (ARM64)

Ollama publishes official ARM64 binaries:

**[Debian]**
```bash
curl -fsSL https://ollama.com/install.sh | sh
```

**[Android/Termux]**
```bash
# Ollama's install.sh requires systemd — not available on Termux
# Download the ARM64 binary directly instead
curl -L -o ollama-linux-arm64.zip https://github.com/ollama/ollama/releases/latest/download/ollama-linux-arm64.zip
unzip ollama-linux-arm64.zip
cp ollama $PREFIX/bin/
chmod +x $PREFIX/bin/ollama
```

**Verify (both):**
```bash
which ollama
ollama --version
```

---

## Step 4 — Install whisper.cpp CLI (ARM64)

**whisper.cpp releases are source-only** — no prebuilt binaries. See `docs/WHISPER_ARM64_COMPILE.md` for the full cross-compile recipe. Output: `whisper-cli` ARM64 binary (~5-15MB).

**[Debian]**
```bash
# On SDM439: cross-compiled binary shipped in release assets
sudo cp whisper-cli-aarch64 /usr/local/bin/whisper-cli
sudo chmod +x /usr/local/bin/whisper-cli
```

**[Android/Termux]**
```bash
# Cross-compile on x86 dev machine, push to device
adb push whisper-cli-aarch64 $PREFIX/bin/whisper-cli
# OR if compiling on-device:
cd whisper.cpp && mkdir build && cd build
cmake .. -DCMAKE_BUILD_TYPE=Release -DWHISPER_BUILD_TESTS=OFF -DGGML_STATIC=ON
make whisper-cli
cp bin/whisper-cli $PREFIX/bin/
chmod +x $PREFIX/bin/whisper-cli
```

**Verify (both):**
```bash
file $(which whisper-cli)
# Should show: aarch64
whisper-cli --help | head -5
# Should show usage, not "command not found" or architecture mismatch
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

**[Both]**
```bash
# Install uv if not present
curl -LsSf https://astral.sh/uv/install.sh | sh

# Restart shell or source env
. $HOME/.local/bin/env

cd "$HOME/open-notebook"  # or wherever you cloned the repo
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
# Encryption key — generates a random 43-char string
OPEN_NOTEBOOK_ENCRYPTION_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")

# Whisper model
OPEN_NOTEBOOK_WHISPER_MODEL=ggml-tiny-q5_1.bin

# Provider API keys — get these from each provider dashboard
NVIDIA_API_KEY=<your-nvidia-key>
GROQ_API_KEY=<your-groq-key>
OPENROUTER_API_KEY=<your-openrouter-key>
GEMINI_API_KEY=<your-gemini-key>
CLOUDFLARE_API_KEY=<your-cloudflare-key>
CLOUDFLARE_BASE_URL=<your-cloudflare-base-url-with-account-id>
```

**Critical:** `OPEN_NOTEBOOK_ENCRYPTION_KEY` encrypts all stored API keys in SurRealDB. **Back it up separately** — losing it means all stored API keys are permanently undecryptable.

See `docs/ROTATING_KEYS.md` for monthly key rotation procedure.

**[Android/Termux]** — save to `$PREFIX/etc/open-notebook.env` or add to your termux-services run script.

**[Debian]** — add to systemd unit `Environment=` line or source from `.env`.

---

## Step 8 — Start Services

**[Debian — systemd user units]**

The systemd unit files are not bundled in the repo. Create them manually:

`~/.config/systemd/user/open-notebook-surrealdb.service`:
```ini
[Unit]
Description=Open Notebook SurRealDB
After=network.target

[Service]
Type=simple
ExecStart=/usr/local/bin/surrealdb start --user root --pass root rocksdb:$HOME/.local/share/open-notebook/surrealdb --log info
Restart=always
RestartSec=2
WorkingDirectory=$HOME/open-notebook

[Install]
WantedBy=default.target
```

`~/.config/systemd/user/open-notebook-api.service`:
```ini
[Unit]
Description=Open Notebook API Server
After=open-notebook-surrealdb.service
Requires=open-notebook-surrealdb.service

[Service]
Type=simple
Environment=PATH=/usr/local/bin:/usr/bin:/bin
Environment=OPEN_NOTEBOOK_ENCRYPTION_KEY=<your-encryption-key>
ExecStart=$HOME/.local/bin/uv run uvicorn api.main:app --port 5055
WorkingDirectory=$HOME/open-notebook
Restart=always
RestartSec=2

[Install]
WantedBy=default.target
```

`~/.config/systemd/user/open-notebook-worker.service`:
```ini
[Unit]
Description=Open Notebook Commands Worker
After=open-notebook-surrealdb.service open-notebook-api.service
Requires=open-notebook-surrealdb.service open-notebook-api.service

[Service]
Type=simple
Environment=PATH=/usr/local/bin:/usr/bin:/bin
Environment=OPEN_NOTEBOOK_ENCRYPTION_KEY=<your-encryption-key>
Environment=SURREAL_NAMESPACE=open_notebook
Environment=SURREAL_DATABASE=open_notebook
ExecStart=$HOME/.local/bin/uv run --no-sync surreal-commands-worker --import-modules commands --max-tasks 1
WorkingDirectory=$HOME/open-notebook
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
```

Then:

```bash
systemctl --user daemon-reload
systemctl --user enable open-notebook-surrealdb.service
systemctl --user enable open-notebook-api.service
systemctl --user enable open-notebook-worker.service
systemctl --user start open-notebook-surrealdb.service
systemctl --user start open-notebook-api.service
systemctl --user start open-notebook-worker.service
```

**[Android/Termux — no systemd]**

Use `termux-services` (runit) or `nohup`:

```bash
# SurRealDB
surrealdb start --user root --pass root rocksdb:$HOME/.local/share/open-notebook/surrealdb --log info &

# API (in background)
cd $HOME/open-notebook
uv run uvicorn api.main:app --port 5055 &

# Worker
uv run --no-sync surreal-commands-worker --import-modules commands --max-tasks 1 &
```

Or use `termux-services` (install via `pkg install termux-services`) with run scripts in `~/.service/`.

---

## Step 9 — Verify Installation

**[Both]**
```bash
# Check API is running
curl http://localhost:5055/health
# Should return {"status":"healthy","database":"reachable",...}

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
| SurRealDB | `systemctl --user status open-notebook-surrealdb.service` (Debian) | Active (running) |
| API | `curl http://localhost:5055/health` | `{"status":"healthy"}` |
| Worker | `systemctl --user status open-notebook-worker.service` (Debian) | Active (running) |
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

**systemd not available (Android/Termux):** Use termux-services or nohup — see step 8 above.

---

## What This Installs

| Component | Source | Size |
|-----------|--------|------|
| SurRealDB | Official package or binary | ~50MB |
| Ollama | Official install script | ~100MB |
| whisper-cli | Cross-compiled ARM64 binary | ~10MB |
| whisper-tiny model | HuggingFace download | ~32MB |
| llama3.2:1b Q2_K | Ollama pull | ~400MB |
| tesseract + poppler-utils | apt/pkg package | ~50MB |
| ffmpeg | apt/pkg package | ~50MB |
| ON++ (Python + deps) | `uv sync` | ~200MB |
| **Total** | | **~950MB** |

This leaves ~1.8GB of a 3GB device for Android baseline + workload peaks — sufficient for cloud-first + local fallback operation.
