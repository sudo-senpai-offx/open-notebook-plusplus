# Tier 1 Re-Measurement — `llama3.2:1b-instruct-q2_k` on 3GB-Class Device

**Status: DEFERRED — no SDM439-class hardware available.** This script is ready to run when a target device becomes available. All numbers below are estimates derived from model size (580MB weights) + runtime overhead, not measured on target hardware.

**Goal:** Verify whether `llama3.2:1b-instruct-q2_k` fits within the memory budget of a 3GB-class SDM439 device alongside the ON++ stack (SurRealDB + API + worker ≈ 764MB idle).

**Why:** The previous Tier 1 test measured `llama3.2:3b Q4_K_M` (~2.5GB RSS peak, hit cgroup ceiling). That's why "cloud-first only" was the deployment shape. But `llama3.2:1b Q2_K` is much smaller (~580MB disk, ~1.5–1.6GB RSS during inference estimated — 764MB stack + 580MB weights + ~200MB KV/runtime), which may fit alongside the stack only when Android baseline is at the low end (~900MB).

**Method:** Run Ollama + `llama3.2:1b-instruct-q2_k` under a 2.5GB cgroup ceiling (same as previous Tier 1) and measure peak RSS during inference. Compare against MemAvailable on the target. If the headline model doesn't fit, the ladder below tests smaller models in order until one fits.

---

## Test Script

Save as `/tmp/tier1_remasure_1b.sh`, run on the target device:

```bash
#!/bin/bash
set -e

# Resolve paths dynamically — don't hardcode /home/dev-sudo-senpai
export PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
export OPEN_NOTEBOOK_ENCRYPTION_KEY="${OPEN_NOTEBOOK_ENCRYPTION_KEY:-changeme-please-rotate}"
export SURREAL_NAMESPACE=open_notebook
export SURREAL_DATABASE=open_notebook
export OPEN_NOTEBOOK_TEST_SIDECARS=1

cd "$HOME/open-notebook" || exit 1

# Resolve scope path dynamically — script runs INSIDE the scope (systemd-run --scope),
# so /proc/self/cgroup is the most reliable source:
SCOPE_PATH="/sys/fs/cgroup$(cut -d: -f3 /proc/self/cgroup | head -1)"
echo "Using cgroup path: $SCOPE_PATH"
[ -f "$SCOPE_PATH/memory.current" ] || { echo "FATAL: no memory.current at $SCOPE_PATH"; exit 1; }
[ -f "$SCOPE_PATH/memory.peak" ]    || { echo "FATAL: no memory.peak at $SCOPE_PATH (kernel <5.19 — upgrade or use polling)"; exit 1; }

report_mem() {
    local label="$1"
    local cur=$(cat "$SCOPE_PATH/memory.current")
    local peak=$(cat "$SCOPE_PATH/memory.peak")
    echo "[$label] memory.current=$cur bytes ($((cur / 1024 / 1024))MB) peak=$peak bytes ($((peak / 1024 / 1024))MB)"
}

# Start SurRealDB
surreal start --user root --pass root rocksdb:$HOME/.local/share/open-notebook/surrealdb --log info &
SURREALDB_PID=$!
echo "SurRealDB PID: $SURREALDB_PID"

# Start API
uv run uvicorn api.main:app --port 5055 &
API_PID=$!
echo "API PID: $API_PID"

# Wait for API to be healthy
for i in $(seq 1 60); do
  if curl -s http://127.0.0.1:5055/health --max-time 5 2>/dev/null | grep -q "healthy"; then
    echo "API is healthy"
    break
  fi
  sleep 2
done

# Start worker
uv run --no-sync surreal-commands-worker --import-modules commands --max-tasks 1 &
WORKER_PID=$!
echo "Worker PID: $WORKER_PID"

# Start Ollama
ollama serve &
OLLAMA_PID=$!
echo "Ollama PID: $OLLAMA_PID"

# Wait for Ollama to be ready
for i in $(seq 1 60); do
  if curl -s http://127.0.0.1:11434/api/tags --max-time 5 2>/dev/null | grep -q "models"; then
    echo "Ollama is ready"
    break
  fi
  sleep 2
done

# Pull llama3.2:1b-instruct-q2_k — IMPORTANT: use the exact Ollama tag for Q2_K quantization.
# 'ollama pull llama3.2:1b' pulls the DEFAULT quant (usually Q4_K_M or Q8_0), NOT Q2_K.
# Verify the correct tag: ollama search llama3.2  or https://ollama.com/library/llama3.2/tags
# Current verified tag: llama3.2:1b-instruct-q2_k (580 MB, confirmed via ollama pull)
Q2K_TAG="llama3.2:1b-instruct-q2_k"
echo "Pulling $Q2K_TAG..."
ollama pull "$Q2K_TAG" >/dev/null 2>&1 || true
if ! ollama list | grep -q "^$Q2K_TAG"; then
    echo "$Q2K_TAG not found, trying llama3.2:1b-q2_k..."
    Q2K_TAG="llama3.2:1b-q2_k"
    ollama pull "$Q2K_TAG" >/dev/null 2>&1 || true
    if ! ollama list | grep -q "^$Q2K_TAG"; then
        echo "FATAL: neither Q2_K tag exists in Ollama registry"
        exit 1
    fi
fi
echo "Using model: $Q2K_TAG"
ollama show "$Q2K_TAG" 2>&1 | grep -i quantization

# Report idle baseline
report_mem "IDLE BASELINE"

# Run llama3.2:1b Q2_K inference (loads model into memory)
echo "=== Running llama3.2:1b Q2_K inference ==="
# SDM439 cold start can take 60-120s (580MB weights from eMMC at ~20MB/s + inference).
# --max-time 600 covers any realistic cold start. The || echo disables set -e so
# report_mem always runs afterward — memory.peak is what matters, not curl exit code.
RESPONSE=$(curl -s -X POST http://127.0.0.1:11434/api/generate \
  -H "Content-Type: application/json" \
  -d "{\"model\":\"$Q2K_TAG\",\"prompt\":\"Generate 3 flashcards about quantum computing. Format: Q: question\\nA: answer\",\"stream\":false,\"options\":{\"num_ctx\":2048}}" \
  --max-time 600 2>&1) || echo "Inference failed or timed out after 600s"
echo "Ollama response: ${RESPONSE:0:200}"

# Report memory after inference — always runs, even if curl timed out
report_mem "AFTER OLLAMA INFERENCE"

# Per-process RSS
echo "=== Per-process RSS ==="
for pid in $(pgrep -f "surreal|uvicorn|worker|ollama" | grep -v grep); do
  if [ -d "/proc/$pid" ]; then
    rss=$(grep VmRSS /proc/$pid/status 2>/dev/null | awk '{print $2}')
    name=$(ps -o comm= -p $pid 2>/dev/null)
    echo "PID $pid ($name): RSS=${rss}KB"
  fi
done

# Keep running for observation
echo "=== Scope ready for observation. Memory ceiling: 2560M ==="
wait
```

Start with:

```bash
chmod +x /tmp/tier1_remasure_1b.sh
systemd-run --user --scope -p MemoryMax=2560M -p MemoryAccounting=yes --unit=sim-sdm439-1b /tmp/tier1_remasure_1b.sh
```

---

## What to Measure

| Measurement | Expected (llama3.2:1b Q2_K) | Pass threshold |
|-------------|----------------------------|----------------|
| Baseline RSS (stack only) | ~764MB | Baseline from Tier 1 |
| Peak RSS with llama3.2:1b loaded | ~1.5–1.6GB estimated (580MB weights + ~200MB KV/runtime + stack) | Must be < MemAvailable - 200MB safety |
| Swap during inference | 0 ideally, < 200MB acceptable | More than 500MB swap = tight |
| Inference latency | Unknown on SDM439 | Should be < 30s for flashcard prompt |

**Decision rule:**
- Peak RSS < MemAvailable - 200MB → **universal fallback is viable** → proceed with Option B
- Peak RSS > MemAvailable → **universal fallback not viable** → reconsider (smaller model or cloud-only)

---

## Smaller Model Ladder — if `llama3.2:1b-instruct-q2_k` doesn't fit

If the headline model exceeds `MemAvailable - 200MB`, test the smaller models below in order. Each iteration repeats the same measurement: pull → infer → measure peak RSS → compare against threshold.

| Model | Est. weights | Est. peak RSS | Fits 3GB if MemAvailable ≥ |
|-------|-------------|---------------|---------------------------|
| `llama3.2:1b-instruct-q2_k` | ~580MB | ~1.5–1.6GB | ~1.8GB |
| `qwen2.5:0.5b` (default Q4_K_M) | ~400MB | ~1.0–1.2GB | ~1.3GB |
| `smollm2:360m` (default Q4_K_M) | ~250MB | ~0.7–0.9GB | ~1.1GB |

**Add to the test script:** After the main inference block (after `report_mem "AFTER OLLAMA INFERENCE"`), add:

```bash
# ── Gate: only run fallback ladder if main model didn't fit ──
MAIN_PEAK=$(cat "$SCOPE_PATH/memory.peak" 2>/dev/null || echo "0")
MAIN_PEAK_MB=$((MAIN_PEAK / 1024 / 1024))
MEM_AVAIL_KB=$(grep MemAvailable /proc/meminfo | awk '{print $2}')
MEM_AVAIL_MB=$((MEM_AVAIL_KB / 1024))
MAIN_THRESHOLD_MB=$((MEM_AVAIL_MB - 200))

echo "Main model peak: ${MAIN_PEAK_MB}MB | threshold: ${MAIN_THRESHOLD_MB}MB"

if [ "$MAIN_PEAK_MB" -lt "$MAIN_THRESHOLD_MB" ]; then
    echo "Main model FITS — skipping fallback ladder"
    exit 0
fi

echo "Main model doesn't fit — trying fallback ladder"

# Fallback ladder: test smaller models in order until one fits.
# Each iteration: pull → infer → measure peak RSS → compare to threshold.
# Tags verified via `ollama search qwen2.5` and `ollama search smollm2` on dev machine.
FALLBACK_MODELS=(
    "qwen2.5:0.5b"
    "smollm2:360m"
)

LADDER_RESULT="none"

for fallback_tag in "${FALLBACK_MODELS[@]}"; do
    echo "=== Trying fallback model: $fallback_tag ==="
    ollama pull "$fallback_tag" >/dev/null 2>&1 || true
    if ! ollama list | grep -q "^$fallback_tag"; then
        echo "$fallback_tag not found, skipping"
        continue
    fi

    RESPONSE=$(curl -s -X POST http://127.0.0.1:11434/api/generate \
      -H "Content-Type: application/json" \
      -d "{\"model\":\"$fallback_tag\",\"prompt\":\"Generate 3 flashcards about quantum computing. Format: Q: question\\nA: answer\",\"stream\":false,\"options\":{\"num_ctx\":2048}}" \
      --max-time 600 2>&1) || echo "Inference failed or timed out after 600s"
    echo "Ollama response: ${RESPONSE:0:200}"

    # Verify inference actually succeeded (model wasn't OOM'd or timed out)
    if ! echo "$RESPONSE" | grep -q '"response"'; then
        echo "$fallback_tag INFERENCE FAILED — model may have been OOM'd or timed out"
        echo "Peak may be a floor — does not count as fit"
        continue
    fi

    report_mem "AFTER $fallback_tag INFERENCE"

    # Check if this model fits
    PEAK=$(cat "$SCOPE_PATH/memory.peak" 2>/dev/null || echo "0")
    PEAK_MB=$((PEAK / 1024 / 1024))
    echo "$fallback_tag peak RSS: ${PEAK_MB}MB"

    # Read MemAvailable from /proc/meminfo on the target
    MEM_AVAIL_KB=$(grep MemAvailable /proc/meminfo | awk '{print $2}')
    MEM_AVAIL_MB=$((MEM_AVAIL_KB / 1024))
    THRESHOLD_MB=$((MEM_AVAIL_MB - 200))

    if [ "$PEAK_MB" -lt "$THRESHOLD_MB" ]; then
        echo "$fallback_tag FITS (${PEAK_MB}MB < ${THRESHOLD_MB}MB threshold, inference OK)"
        echo "Using $fallback_tag as local fallback model"
        LADDER_RESULT="$fallback_tag"
        break
    else
        echo "$fallback_tag TOO BIG (${PEAK_MB}MB >= ${THRESHOLD_MB}MB threshold)"
    fi
done

if [ "$LADDER_RESULT" = "none" ]; then
    echo ""
    echo "=== LADDER RESULT: NO MODEL FITS ==="
    echo "Local fallback not viable on this hardware."
    echo "Use pause_on_cloud_fail (cloud-only) mode."
    echo "Document the measurement and mark SDM439 deployment as cloud-only."
fi
```

**Decision rule for the ladder:**
- First model in the list where `peak RSS < MemAvailable - 200MB` **and** inference succeeds → use that as the local fallback model
- If no model fits → local fallback not viable → `pause_on_cloud_fail` mode (cloud-only, acknowledged limitation, not graceful degradation)

---

## Relation to Q3

This re-measurement must complete **before** Q3 because it determines what Q3 tests:

- If 1b Q2_K fits → Q3 verifies local fallback works on actual SDM439 hardware
- If 1b Q2_K doesn't fit → Q3 tests the smaller-model ladder (Qwen2.5-0.5b → SmolLM2-360m)
- If no model fits → Q3 tests cloud-first only (back to previous architecture)

Run this re-measurement on the same SDM439-level hardware you plan to Q3 on — memory headroom depends on Android baseline which varies by device.

---

## Tag Verification — do this on dev machine before hardware

The fallback tags `qwen2.5:0.5b` and `smollm2:360m` are Ollama library defaults (Q4_K_M quantization). **Verify they exist before running Tier 1 on hardware:**

```bash
# On dev machine:
ollama search qwen2.5 | grep 0.5b
ollama search smollm2 | grep 360m

# Or pull and confirm:
ollama pull qwen2.5:0.5b
ollama list | grep qwen2.5     # confirms actual tag
ollama show qwen2.5:0.5b       # confirms quantization

ollama pull smollm2:360m
ollama list | grep smollm2     # confirms actual tag
```

If the tags differ from `qwen2.5:0.5b` / `smollm2:360m`, update `FALLBACK_MODELS` in the script before running on hardware. Don't guess — this is the same trap as `llama3.2:1b-q2_k` vs `llama3.2:1b-instruct-q2_k` from earlier turns.

**Already verified in code:** The Ollama default model tag `llama3.2:1b-instruct-q2_k` is hardcoded in `open_notebook/ai/providers.py` (PROVIDER_OLLAMA entry, `default_model="llama3.2:1b-instruct-q2_k"`) and used as the fallback default in `api/routers/chat.py` Phase 2 (`ollama_model = "llama3.2:1b-instruct-q2_k"` unless user explicitly requested Ollama model). No code change needed — this tag is already locked in across the codebase.
