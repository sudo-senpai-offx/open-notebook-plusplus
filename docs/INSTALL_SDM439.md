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
# SurRealDB official packages support ARM64 — pin a specific version to avoid breaking changes
curl -fsSL https://install.surrealdb.com | sh -s -- --version v2.1.4

# Verify the binary name (surreal, not surrealdb in v2.x)
which surreal
```

**[Android/Termux]**
```bash
# Download ARM64 binary directly (pin to v2.1.4 to match Debian)
curl -L -o surrealdb.tar.gz https://github.com/surrealdb/surrealdb/releases/download/v2.1.4/surreal-linux-aarch64.tar.gz
tar xzf surrealdb.tar.gz
cp surreal $PREFIX/bin/
chmod +x $PREFIX/bin/surreal
```

**Verify (both):**
```bash
surreal --version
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
curl -L -o ollama-linux-arm64.tar.gz https://github.com/ollama/ollama/releases/latest/download/ollama-linux-arm64.tar.gz
tar xzf ollama-linux-arm64.tar.gz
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
# Cross-compiled on dev machine — push to SDM439:
scp whisper-cli-aarch64 user@sdm439:/tmp/whisper-cli-aarch64

# On SDM439:
sudo cp /tmp/whisper-cli-aarch64 /usr/local/bin/whisper-cli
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

**DEFERRED:** No SDM439 hardware available to cross-compile or test the whisper ARM64 binary. The cross-compile recipe exists in `docs/WHISPER_ARM64_COMPILE.md`, but the binary cannot be produced or verified as functional without target hardware. Audio STT on SDM439 is deferred until hardware is available.

---

## Step 5 — Download Models

Create the models directory and download fallback models:

```bash
mkdir -p ~/.onpp/models

# Whisper-tiny (~32MB disk, ~500MB RAM during inference) — small enough to bundle
curl -L -o ~/.onpp/models/ggml-tiny-q5_1.bin \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny-q5_1.bin

# llama3.2:1b Q2_K via Ollama (~580MB disk, ~1.5–1.6GB RAM during inference — 764MB stack + 580MB weights + ~200MB KV/runtime)
# Verified tag: llama3.2:1b-instruct-q2_k (580 MB, confirmed via ollama pull)
ollama pull llama3.2:1b-instruct-q2_k
```

**Verify:**
```bash
ollama list
# Should show llama3.2:1b with q2_k quant
```

**SmolVLM-256M (optional, NOT yet wired):**

Offline image captioning via SmolVLM-256M is NOT yet wired into the codebase. The `_preprocess_image()` caption path calls NVIDIA VL (cloud API) — there is no local SmolVLM integration yet.

If you want to experiment with offline image captioning:
```bash
mkdir -p ~/.onpp/models/smolvlm
# Download SmolVLM-256M GGUF from HuggingFace (search "SmolVLM-256M" on huggingface.co)
# Place the .gguf file in ~/.onpp/models/smolvlm/
```

Without this, image captioning works only when online (NVIDIA VL API). Offline image captioning requires additional code integration — not yet implemented.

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

Create the encrypted environment file:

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

# SurRealDB namespace/database — must match what SurRealDB expects
SURREAL_NAMESPACE=open_notebook
SURREAL_DATABASE=open_notebook
```

**Critical:** `OPEN_NOTEBOOK_ENCRYPTION_KEY` encrypts all stored API keys in SurRealDB. **Back it up separately** — losing it means all stored API keys are permanently undecryptable.

**On Debian/Ubuntu:** Write to `~/.config/open-notebook/api.env`:

```bash
mkdir -p ~/.config/open-notebook
# Replace any existing file with current values
install -m 0600 /dev/null ~/.config/open-notebook/api.env
cat >> ~/.config/open-notebook/api.env << 'EOF'
OPEN_NOTEBOOK_ENCRYPTION_KEY=<paste-the-key-from-above>
OPEN_NOTEBOOK_WHISPER_MODEL=ggml-tiny-q5_1.bin
NVIDIA_API_KEY=<your-nvidia-key>
GROQ_API_KEY=<your-groq-key>
OPENROUTER_API_KEY=<your-openrouter-key>
GEMINI_API_KEY=<your-gemini-key>
CLOUDFLARE_API_KEY=<your-cloudflare-key>
CLOUDFLARE_BASE_URL=<your-cloudflare-base-url-with-account-id>
SURREAL_NAMESPACE=open_notebook
SURREAL_DATABASE=open_notebook
EOF
```

Step 7 and Step 8 must contain the SAME values — especially `OPEN_NOTEBOOK_ENCRYPTION_KEY`. If they differ, the API will decrypt keys with one key and SurRealDB stored them with another, causing 401 errors on every provider call.

**On Android/Termux:** Save to `$PREFIX/etc/open-notebook.env` or add to your termux-services run script.

**For development:** Copy to `$HOME/.env` if running `uv run` directly instead of systemd.

The Step 7 and Step 8 env files must contain the SAME values — especially `OPEN_NOTEBOOK_ENCRYPTION_KEY`. If they differ, the API will decrypt keys with one key and SurRealDB stored them with another, causing 401 errors on every provider call.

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
ExecStart=%h/.local/bin/surreal start --user root --pass root rocksdb:%h/.local/share/open-notebook/surrealdb --log info
Restart=always
RestartSec=2
WorkingDirectory=%h/open-notebook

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
EnvironmentFile=%h/.config/open-notebook/api.env
ExecStart=%h/.local/bin/uv run uvicorn api.main:app --port 5055
WorkingDirectory=%h/open-notebook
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
EnvironmentFile=%h/.config/open-notebook/api.env
Environment=SURREAL_NAMESPACE=open_notebook
Environment=SURREAL_DATABASE=open_notebook
ExecStart=%h/.local/bin/uv run --no-sync surreal-commands-worker --import-modules commands --max-tasks 1
WorkingDirectory=%h/open-notebook
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
```

Then:

```bash
# Enable lingering so user services survive session logout
loginctl enable-linger $USER

# Create the encrypted env file BEFORE starting services —
# systemd units read EnvironmentFile= at start; if the file is missing,
# the service fails immediately.
mkdir -p ~/.config/open-notebook
# Replace any existing api.env with current values (same as `> file` but sets permissions)
install -m 0600 /dev/null ~/.config/open-notebook/api.env
cat >> ~/.config/open-notebook/api.env << 'EOF'
OPEN_NOTEBOOK_ENCRYPTION_KEY=<paste-the-key-from-above>
OPEN_NOTEBOOK_WHISPER_MODEL=ggml-tiny-q5_1.bin
NVIDIA_API_KEY=<your-nvidia-key>
GROQ_API_KEY=<your-groq-key>
OPENROUTER_API_KEY=<your-openrouter-key>
GEMINI_API_KEY=<your-gemini-key>
CLOUDFLARE_API_KEY=<your-cloudflare-key>
CLOUDFLARE_BASE_URL=<your-cloudflare-base-url-with-account-id>
SURREAL_NAMESPACE=open_notebook
SURREAL_DATABASE=open_notebook
EOF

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
# Acquire wake-lock so Android doesn't freeze background processes
termux-wake-lock

# SurRealDB
nohup surreal start --user root --pass root rocksdb:$HOME/.local/share/open-notebook/surrealdb --log info > ~/surrealdb.log 2>&1 &

# API (in background)
cd $HOME/open-notebook
nohup uv run uvicorn api.main:app --port 5055 > ~/api.log 2>&1 &

# Worker
nohup uv run --no-sync surreal-commands-worker --import-modules commands --max-tasks 1 > ~/worker.log 2>&1 &
```

Or use `termux-services` (install via `pkg install termux-services`) with run scripts in `~/.service/` — this is the only supervised option that survives reboots; `nohup` survives shell-close but not reboot.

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
| Cloud parse | `GET http://localhost:5055/api/processing-flags` | `cloud_parse_enabled: true`, `cloud_parse_provider: vlm-run` |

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
| llama3.2:1b Q2_K | Ollama pull | ~580MB |
| tesseract + poppler-utils | apt/pkg package | ~50MB |
| ffmpeg | apt/pkg package | ~50MB |
| Cloud parse (VLM Run / MinerU / hardparse) | HTTP-only, no install | 0MB |
| ON++ (Python + deps) | `uv sync` | ~200MB |
| **Total** | | **~1.1GB** |

Runtime RAM budget: 3.0GB total − ~764MB ON++ stack (idle) − ~900MB–1.4GB Android baseline = ~0.84GB–1.34GB free for workloads. `llama3.2:1b Q2_K` peak (~1.5–1.6GB estimated) is borderline — verify with `docs/TIER1_REMEASURE_1B.md` before assuming it fits. Do not ship local fallback on this hardware until Tier 1 re-measurement confirms peak RSS < MemAvailable − 200MB safety margin.

---

## Hardware Verification — DEFERRED

No SDM439-class device is available for physical verification. The following cannot be confirmed:

- `llama3.2:1b-instruct-q2_k` peak RSS on 3GB device (estimated 1.5–1.6GB, unmeasured)
- Whisper ARM64 binary functionality (cross-compile recipe exists, binary untested on target)
- Android LMKD behavior under memory pressure
- Thermal throttling under sustained load

**Install proceeds on design assumption only.** The `llama3.2:1b-instruct-q2_k` local fallback may not fit if Android baseline exceeds ~900MB. If `MemAvailable - 764MB (stack) < 1.6GB`, local fallback will OOM. In that case, run with `pause_on_cloud_fail` mode (cloud-only, no local LLM) or reduce Android baseline.
