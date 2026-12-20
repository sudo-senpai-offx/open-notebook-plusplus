# Tier 1 Re-Measurement — `llama3.2:1b-instruct-q2_k` on 3GB-Class Device

**Goal:** Verify whether `llama3.2:1b-instruct-q2_k` fits within the memory budget of a 3GB-class SDM439 device alongside the ON++ stack (SurRealDB + API + worker ≈ 764MB idle).

**Why:** The previous Tier 1 test measured `llama3.2:3b Q4_K_M` (~2.5GB RSS peak, hit cgroup ceiling). That's why "cloud-first only" was the deployment shape. But `llama3.2:1b Q2_K` is much smaller (~400MB disk, ~1.0–1.3GB RSS during inference estimated), which may fit alongside the stack.

**Method:** Run Ollama + `llama3.2:1b-instruct-q2_k` under a 2.5GB cgroup ceiling (same as previous Tier 1) and measure peak RSS during inference. Compare against MemAvailable on the target.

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

# Resolve scope path dynamically — systemd-run --user --scope --unit=<name>
# places the cgroup under app.slice by default on systemd user sessions,
# but this can vary. Detect it programmatically.
SCOPE_NAME="sim-sdm439-1b"
SCOPE_PATH=$(systemctl --user show "$SCOPE_NAME.scope" -p ControlGroup --value 2>/dev/null || echo "")
if [ -z "$SCOPE_PATH" ]; then
    SCOPE_PATH="/sys/fs/cgroup/user.slice/user-$(id -u).slice/app.slice/$SCOPE_NAME.scope"
fi
echo "Using cgroup path: $SCOPE_PATH"

report_mem() {
    local label="$1"
    if [ -f "$SCOPE_PATH/memory.current" ]; then
        local cur=$(cat "$SCOPE_PATH/memory.current")
        local peak=$(cat "$SCOPE_PATH/memory.peak")
        echo "[$label] memory.current=$cur bytes ($((cur / 1024 / 1024))MB) peak=$peak bytes ($((peak / 1024 / 1024))MB)"
    else
        echo "[$label] cgroup path not found: $SCOPE_PATH"
    fi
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
Q2K_TAG="llama3.2:1b-instruct-q2_k"
echo "Pulling $Q2K_TAG..."
if ! ollama pull "$Q2K_TAG" 2>&1 | tail -3 | grep -q "success\|pulled\|already exists"; then
    echo "$Q2K_TAG not found, trying llama3.2:1b-q2_k..."
    Q2K_TAG="llama3.2:1b-q2_k"
    ollama pull "$Q2K_TAG" 2>&1 | tail -5
fi

# Verify the model was pulled with the expected quantization
echo "Verifying pulled model:"
ollama list | grep "$Q2K_TAG" || echo "WARNING: $Q2K_TAG not found in ollama list"
ollama show "$Q2K_TAG" 2>&1 | grep -i quantization

# Report idle baseline
report_mem "IDLE BASELINE"

# Run llama3.2:1b Q2_K inference (loads model into memory)
echo "=== Running llama3.2:1b Q2_K inference ==="
RESPONSE=$(curl -s -X POST http://127.0.0.1:11434/api/generate \
  -H "Content-Type: application/json" \
  -d "{\"model\":\"$Q2K_TAG\",\"prompt\":\"Generate 3 flashcards about quantum computing. Format: Q: question\\nA: answer\",\"stream\":false,\"options\":{\"num_ctx\":2048}}" \
  --max-time 120 2>&1)
echo "Ollama response: ${RESPONSE:0:200}"

# Report memory after inference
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
| Peak RSS with llama3.2:1b loaded | ~1.0–1.3GB estimated | Must be < MemAvailable - 200MB safety |
| Swap during inference | 0 ideally, < 200MB acceptable | More than 500MB swap = tight |
| Inference latency | Unknown on SDM439 | Should be < 30s for flashcard prompt |

**Decision rule:**
- Peak RSS < MemAvailable - 200MB → **universal fallback is viable** → proceed with Option B
- Peak RSS > MemAvailable → **universal fallback not viable** → reconsider (smaller model or cloud-only)

---

## Relation to Q3

This re-measurement must complete **before** Q3 because it determines what Q3 tests:

- If 1b Q2_K fits → Q3 verifies local fallback works on actual SDM439 hardware
- If 1b Q2_K doesn't fit → Q3 tests cloud-first only (back to previous architecture) or requires trying Q2_0 quant

Run this re-measurement on the same SDM439-level hardware you plan to Q3 on — memory headroom depends on Android baseline which varies by device.
