#!/bin/bash
# =============================================================================
# open-notebook.sh — ON++ stack orchestrator (SDM439 optimized)
#
# Manages: Rust binary backend (port 5055), PseudoMedusa sidecar (port 8090),
#          Ollama (optional local LLM), Next.js frontend (port 8502).
#
# The Rust binary serves the API on port 5055. The Next.js frontend runs on
# port 8502 and proxies /api/* requests to the backend via next.config.ts.
# PseudoMedusa provides URL ingestion (POST /v1/ingest) and dense embeddings
# (POST /v1/embed) via Ollama; it is optional and the stack degrades
# gracefully when it is stopped.
#
# Usage:
#   open-notebook.sh start          # Start all services
#   open-notebook.sh stop           # Stop all services
#   open-notebook.sh restart        # Stop then start
#   open-notebook.sh status         # Show service health
#   open-notebook.sh health         # Run health check
#   open-notebook.sh logs           # Tail service logs
#   open-notebook.sh build          # Build frontend + Rust binary
# =============================================================================
set -uo pipefail

PROJECT_DIR="/home/dev-sudo-senpai/open-notebook"
DONOR_DIR="$PROJECT_DIR/onpp-donor"
PSEUDOMEDUSA_DIR="$PROJECT_DIR/services/pseudomedusa"
PSEUDOMEDUSA_BIN="$PSEUDOMEDUSA_DIR/target/release/pseudomedusa"
BINARY="$DONOR_DIR/target/release/onpp-donor"
FRONTEND_DIR="$PROJECT_DIR/frontend"
LOG_DIR="/tmp/opencode"
ENV_FILE="$PROJECT_DIR/.env"
PSEUDOMEDUSA_LOG="$LOG_DIR/pseudomedusa.log"
PSEUDOMEDUSA_PORT="${PSEUDOMEDUSA_PORT:-8090}"
PSEUDOMEDUSA_URL="http://127.0.0.1:${PSEUDOMEDUSA_PORT}"
export PSEUDOMEDUSA_URL

# ── Load environment ────────────────────────────────────────────────────
load_env() {
  if [ -f "$ENV_FILE" ]; then
    set -a
    . "$ENV_FILE"
    set +a
  fi
}
load_env

# Defaults (overridable via env / .env)
BACKEND_PORT="${BACKEND_PORT:-5055}"
FRONTEND_PORT="${FRONTEND_PORT:-8502}"
OLLAMA_PORT="${OLLAMA_PORT:-11434}"
BACKEND_URL="http://localhost:${BACKEND_PORT}"
FRONTEND_URL="http://localhost:${FRONTEND_PORT}"
OLLAMA_URL="http://localhost:${OLLAMA_PORT}"

# SQLite database path (embedded, no server)
ONPP_DB_PATH="${ONPP_DB_PATH:-$HOME/.local/share/onpp/onpp.db}"

AUTH_TOKEN="${OPEN_NOTEBOOK_PASSWORD:-eeUf2oJkuQBT1ma9ngtNUfny1k6N}"

# Ensure directories exist
mkdir -p "$LOG_DIR" "$(dirname "$ONPP_DB_PATH")"

# ── Helpers ─────────────────────────────────────────────────────────────
is_running() {
  pgrep -f "$1" >/dev/null 2>&1
}

wait_for() {
  local name="$1" url="$2" max="${3:-30}"
  for i in $(seq 1 "$max"); do
    if curl -sf --max-time 2 "$url" >/dev/null 2>&1; then
      echo "  ✅ $name ready"
      return 0
    fi
    sleep 0.5
  done
  echo "  ⚠️  $name not confirmed via HTTP"
  return 0
}

# ── Subcommands ─────────────────────────────────────────────────────────
CMD="${1:-start}"
shift || true

case "$CMD" in
  start)
    ;;
  stop)
    echo "═════════════════════════════════════════════════════════════════════════"
    echo "  Stopping ON++ services..."
    echo "═════════════════════════════════════════════════════════════════════════"
    pkill -f "onpp-donor" 2>/dev/null || true
    pkill -f "next dev" 2>/dev/null || true
    pkill -f "next-server" 2>/dev/null || true
    pkill -f "ollama serve" 2>/dev/null || true
    pkill -f "services/pseudomedusa/target/release/pseudomedusa" 2>/dev/null || true
    echo "  All services stopped."
    echo "═════════════════════════════════════════════════════════════════════════"
    exit 0
    ;;
  restart)
    "$0" stop
    sleep 2
    "$0" start
    exit $?
    ;;
  status)
    echo "═════════════════════════════════════════════════════════════════════════"
    echo "  ON++ Service Status"
    echo "═════════════════════════════════════════════════════════════════════════"
    is_running "onpp-donor" && echo "  Backend:    RUNNING ($BACKEND_URL)"   || echo "  Backend:    STOPPED"
    is_running "next dev" && echo "  Frontend:   RUNNING ($FRONTEND_URL)"  || echo "  Frontend:   STOPPED"
    pgrep -x ollama >/dev/null 2>&1 && echo "  Ollama:     RUNNING ($OLLAMA_URL)"   || echo "  Ollama:     STOPPED (optional)"
    if is_running "services/pseudomedusa/target/release/pseudomedusa"; then
      PM_HEALTH=$(curl -sf -H "X-Service-Token: ${PSEUDOMEDUSA_API_KEY:-}" "http://127.0.0.1:${PSEUDOMEDUSA_PORT}/v1/health" 2>/dev/null || echo "")
      PM_EMBED=$(echo "$PM_HEALTH" | python3 -c "import sys,json; d=json.load(sys.stdin); print('embeddings='+str(d.get('capabilities',{}).get('embeddings',False)))" 2>/dev/null || echo "embeddings=unknown")
      echo "  PseudoMedusa: RUNNING (port $PSEUDOMEDUSA_PORT, $PM_EMBED)"
    else
      echo "  PseudoMedusa: STOPPED (optional)"
    fi
    echo ""
    if is_running "onpp-donor"; then
      echo "  Health:     $(curl -s -o /dev/null -w "%{http_code}" "$BACKEND_URL/api/health" 2>/dev/null || echo "000")"
      echo "  Providers:  $(curl -s -o /dev/null -w "%{http_code}" "$BACKEND_URL/api/providers" 2>/dev/null || echo "000")"
    fi
    if is_running "services/pseudomedusa/target/release/pseudomedusa"; then
      echo "  PseudoMedusa Health: $(curl -s -o /dev/null -w "%{http_code}" -H "X-Service-Token: ${PSEUDOMEDUSA_API_KEY:-}" "http://127.0.0.1:${PSEUDOMEDUSA_PORT}/v1/health" 2>/dev/null || echo "000")"
    fi
    echo ""
    echo "  SQLite DB:  $ONPP_DB_PATH (embedded, no server)"
    echo "═════════════════════════════════════════════════════════════════════════"
    exit 0
    ;;
  health)
    echo "═════════════════════════════════════════════════════════════════════════"
    echo "  ON++ Health Check"
    echo "═════════════════════════════════════════════════════════════════════════"
    ;;
  logs)
    echo "═════════════════════════════════════════════════════════════════════════"
    echo "  Tailing logs (Ctrl+C to stop)..."
    echo "═════════════════════════════════════════════════════════════════════════"
    tail -f "$LOG_DIR/backend.log" "$LOG_DIR/frontend_dev.log" "$LOG_DIR/ollama.log" "$LOG_DIR/pseudomedusa.log" 2>/dev/null
    exit 0
    ;;
  build)
    echo "═════════════════════════════════════════════════════════════════════════"
    echo "  Building ON++ stack"
    echo "═════════════════════════════════════════════════════════════════════════"
    echo ""
    echo "▶ Building Rust binary..."
    cd "$DONOR_DIR" && cargo build --release
    echo "  ✅ Binary: $BINARY"
    echo ""

    echo "▶ Building PseudoMedusa sidecar..."
    cd "$PSEUDOMEDUSA_DIR" && cargo build --release
    echo "  ✅ Binary: $PSEUDOMEDUSA_BIN"
    echo ""

    echo "▶ Frontend uses 'npm run dev' (no build step needed for dev)"
    echo ""
    echo "═════════════════════════════════════════════════════════════════════════"
    echo "  Build complete."
    echo "═════════════════════════════════════════════════════════════════════════"
    exit 0
    ;;
  *)
    echo "Usage: $0 {start|stop|restart|status|health|logs|build}"
    exit 1
    ;;
esac

# ── Build binary if missing ─────────────────────────────────────────────
if [ ! -f "$BINARY" ]; then
  echo "▶ Binary not found — building Rust backend..."
  cd "$DONOR_DIR" && cargo build --release
fi

# ── Start Ollama (optional local LLM) ───────────────────────────────────
if ! pgrep -x ollama >/dev/null 2>&1; then
  echo "▶ Starting Ollama (port $OLLAMA_PORT)..."
  nohup ollama serve > "$LOG_DIR/ollama.log" 2>&1 &
else
  echo "  ✅ Ollama already running."
fi
wait_for "Ollama" "$OLLAMA_URL/api/tags"

# ── Start PseudoMedusa sidecar (port 8090) ────────────────────────────────
# Only start if PSEUDOMEDUSA_URL is configured in .env or binary exists.
PSEUDOMEDUSA_ENABLED="${ENABLE_PSEUDOMEDUSA:-true}"
if [ "$PSEUDOMEDUSA_ENABLED" != "false" ] && [ -x "$PSEUDOMEDUSA_BIN" ]; then
  if ! is_running "services/pseudomedusa/target/release/pseudomedusa"; then
    echo "▶ Starting PseudoMedusa (port $PSEUDOMEDUSA_PORT)..."
    PSEUDOMEDUSA_BIND_ADDR="127.0.0.1:${PSEUDOMEDUSA_PORT}" nohup "$PSEUDOMEDUSA_BIN" > "$PSEUDOMEDUSA_LOG" 2>&1 &
    # Wait up to 3s for /v1/health (optional sidecar — warn, never abort startup)
    for i in $(seq 1 15); do
      if curl -sf -H "X-Service-Token: ${PSEUDOMEDUSA_API_KEY:-}" "http://127.0.0.1:${PSEUDOMEDUSA_PORT}/v1/health" >/dev/null 2>&1; then
        echo "  ✅ PseudoMedusa ready"
        break
      fi
      sleep 0.2
    done
  else
    echo "  ✅ PseudoMedusa already running."
  fi
else
  echo "  ⏭️  PseudoMedusa skipped (ENABLE_PSEUDOMEDUSA=false or binary missing)"
fi

# ── Start backend (Rust binary on port 5055) ────────────────────────────
if ! is_running "onpp-donor"; then
  echo "▶ Starting backend (port $BACKEND_PORT)..."
  cd "$PROJECT_DIR"
  export ONPP_DB_PATH="$ONPP_DB_PATH"
  export OLLAMA_API_BASE="$OLLAMA_URL"
  export PSEUDOMEDUSA_URL="$PSEUDOMEDUSA_URL"
  export OPEN_NOTEBOOK_PASSWORD="$AUTH_TOKEN"
  export OPEN_NOTEBOOK_REQUIRE_AUTH="${OPEN_NOTEBOOK_REQUIRE_AUTH:-true}"
  export CORS_ORIGINS="*"
  nohup "$BINARY" > "$LOG_DIR/backend.log" 2>&1 &
  wait_for "Backend" "$BACKEND_URL/api/health"
else
  echo "  ✅ Backend already running."
fi

# ── Start frontend (Next.js on port 8502) ───────────────────────────────
if ! is_running "next dev"; then
  echo "▶ Starting frontend (port $FRONTEND_PORT)..."
  cd "$FRONTEND_DIR"
  export NEXT_PUBLIC_API_URL="$BACKEND_URL"
  export NEXT_ALLOWED_DEV_ORIGINS=127.0.0.1
  export PORT="$FRONTEND_PORT"
  nohup env npm run dev > "$LOG_DIR/frontend_dev.log" 2>&1 &
  wait_for "Frontend" "$FRONTEND_URL/"
else
  echo "  ✅ Frontend already running."
fi

# ── Summary ─────────────────────────────────────────────────────────────
echo ""
echo "═════════════════════════════════════════════════════════════════════════"
echo "  ON++ running"
echo "═════════════════════════════════════════════════════════════════════════"
echo "  API:    $BACKEND_URL"
echo "  UI:     $FRONTEND_URL"
echo "  Health: $BACKEND_URL/api/health"
echo "  Ollama: $OLLAMA_URL (optional local LLM)"
if is_running "services/pseudomedusa/target/release/pseudomedusa"; then
  echo "  PseudoMedusa: $PSEUDOMEDUSA_URL (URL ingest + embeddings via Ollama)"
fi
echo "  DB:     $ONPP_DB_PATH (embedded SQLite)"
echo ""
echo "  Logs:   $LOG_DIR/backend.log"
echo "          $LOG_DIR/frontend_dev.log"
echo "          $LOG_DIR/ollama.log"
if [ -f "$PSEUDOMEDUSA_LOG" ]; then
  echo "          $LOG_DIR/pseudomedusa.log"
fi
echo ""
echo "  Press Ctrl+C to stop all services."
echo "═════════════════════════════════════════════════════════════════════════"

# ── Cleanup on exit ─────────────────────────────────────────────────────
cleanup() {
  echo ""
  echo "═════════════════════════════════════════════════════════════════════════"
  echo "  Stopping ON++ services..."
  echo "═════════════════════════════════════════════════════════════════════════"
  pkill -f "onpp-donor" 2>/dev/null || true
  pkill -f "next dev" 2>/dev/null || true
  pkill -f "next-server" 2>/dev/null || true
  pkill -f "ollama serve" 2>/dev/null || true
  pkill -f "services/pseudomedusa/target/release/pseudomedusa" 2>/dev/null || true
  echo "  All services stopped."
  echo "═════════════════════════════════════════════════════════════════════════"
  exit 0
}
trap cleanup INT TERM HUP

while true; do sleep 60; done
