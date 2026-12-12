#!/bin/bash
# =============================================================================
# open-notebook.sh — Complete ON++ stack orchestrator (outside the project)
#
# Manages SurrealDB, Ollama, FastAPI backend, Next.js frontend, and verifies
# the full course-generation pipeline end-to-end.
#
# Usage:
#   open-notebook.sh start [--test-namespace]  # Start all services (test namespace if flag set)
#   open-notebook.sh stop                      # Stop all services
#   open-notebook.sh restart                   # Stop then start
#   open-notebook.sh status                    # Show service health
#   open-notebook.sh health                    # Run full health + course pipeline check
#   open-notebook.sh logs                      # Tail all service logs
#   open-notebook.sh test [--suite smoke|full] [--live-llm] [--test <name>]  # Run HTTP integration tests
# =============================================================================
set -uo pipefail

PROJECT_DIR="/home/dev-sudo-senpai/open-notebook"
LOG_DIR="/tmp/opencode"
ENV_FILE="$PROJECT_DIR/.env"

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
SURREAL_PORT="${SURREAL_PORT:-8000}"
BACKEND_PORT="${BACKEND_PORT:-5055}"
FRONTEND_PORT="${FRONTEND_PORT:-8502}"
OLLAMA_PORT="${OLLAMA_PORT:-11434}"
BACKEND_URL="http://localhost:${BACKEND_PORT}"
SURREAL_URL="http://localhost:${SURREAL_PORT}"
OLLAMA_URL="http://localhost:${OLLAMA_PORT}"
FRONTEND_URL="http://localhost:${FRONTEND_PORT}"

# Test namespace: when TEST_MODE=1, services start in onpp_test/test instead of production
TEST_MODE="${TEST_MODE:-0}"
if [ "$TEST_MODE" = "1" ]; then
  SURREAL_NAMESPACE="${SURREAL_NAMESPACE:-onpp_test}"
  SURREAL_DATABASE="${SURREAL_DATABASE:-test}"
else
  SURREAL_NAMESPACE="${SURREAL_NAMESPACE:-open_notebook}"
  SURREAL_DATABASE="${SURREAL_DATABASE:-open_notebook}"
fi

AUTH_TOKEN="${OPEN_NOTEBOOK_PASSWORD:-eeUf2oJkuQBT1ma9ngtNUfny1k6N}"

# Ensure directories exist
mkdir -p "$LOG_DIR" "$PROJECT_DIR/surreal_data" "$PROJECT_DIR/notebook_data/sync"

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
    sleep 1
  done
  echo "  ⚠️  $name not confirmed via HTTP (may still be running via non-HTTP protocol)"
  return 0
}

http_status() {
  curl -s -o /dev/null -w "%{http_code}" --max-time 5 "$1" 2>/dev/null || echo "000"
}

# ── Subcommands ─────────────────────────────────────────────────────────
CMD="${1:-start}"
shift || true

# When running tests, force TEST_MODE so services use onpp_test/test namespace
if [ "$CMD" = "test" ]; then
  export TEST_MODE=1
fi

case "$CMD" in
  start)
    ;;
  test)
    echo "════════════════════════════════════════════════════════════════════"
    echo "  Running ON++ HTTP integration tests"
    echo "════════════════════════════════════════════════════════════════════"
    if ! curl -sf --max-time 2 "${BACKEND_URL}/health" >/dev/null 2>&1; then
      echo "  ⚠️  Backend not reachable at ${BACKEND_URL}/health"
      echo "  Start services first:  $0 start --test-namespace"
      echo "  Or run:                TEST_MODE=1 $0 start"
      exit 2
    fi
    cd "$PROJECT_DIR"
    export SURREAL_NAMESPACE="${SURREAL_NAMESPACE}"
    export SURREAL_DATABASE="${SURREAL_DATABASE}"
    python scripts/run_http_tests.py "$@"
    EXIT_CODE=$?
    cd - >/dev/null
    exit $EXIT_CODE
    ;;
  stop)
    echo "═══════════════════════════════════════════════════════════════════════"
    echo "  Stopping OpenNotebook services..."
    echo "══════════════════════════════════════════"
echo "═════════════════════════════════════════════════════════════════════"
    pkill -f "next dev" 2>/dev/null || true
  pkill -f "next-server" 2>/dev/null || true
    pkill -f "uvicorn api.main:app" 2>/dev/null || true
    pkill -f "surrealdb start" 2>/dev/null || true
    pkill -f "ollama serve" 2>/dev/null || true
    pkill -f "n8n start" 2>/dev/null || true
    echo "  All services stopped."
    echo "═══════════════════════════════════════════════════════════════════════"
    exit 0
    ;;
  restart)
    "$0" stop
    sleep 2
    "$0" start
    exit $?
    ;;
  status)
    echo "═══════════════════════════════════════════════════════════════════════"
    echo "  OpenNotebook Service Status"
    echo "═══════════════════════════════════════════════════════════════════════"
    is_running "surrealdb start"   && echo "  SurrealDB:      RUNNING (ws://localhost:${SURREAL_PORT}/rpc)"   || echo "  SurrealDB:      STOPPED"
    is_running "ollama serve"      && echo "  Ollama:         RUNNING ($OLLAMA_URL)"      || echo "  Ollama:         STOPPED"
    is_running "uvicorn api.main:app" && echo "  Backend:        RUNNING ($BACKEND_URL)"   || echo "  Backend:        STOPPED"
    (is_running "next dev" || is_running "next-server") && echo "  Frontend:       RUNNING ($FRONTEND_URL)"  || echo "  Frontend:       STOPPED"
    is_running "n8n start"         && echo "  n8n Workflows:  RUNNING (http://localhost:5678)" || echo "  n8n Workflows:  STOPPED"
    echo ""
    if is_running "uvicorn api.main:app"; then
      echo "  Backend health: $(http_status "$BACKEND_URL/health")"
      echo "  Course API:     $(http_status "$BACKEND_URL/api/courses") (GET)"
      echo "  Social:         $(http_status "$BACKEND_URL/api/social/platforms")"
      echo "  Storytelling:   $(http_status "$BACKEND_URL/api/storytelling/stories")"
      echo "  Study:          $(http_status "$BACKEND_URL/api/study/summary")"
    fi
    echo "═══════════════════════════════════════════════════════════════════════"
    exit 0
    ;;
  health)
    echo "═══════════════════════════════════════════════════════════════════════"
    echo "  OpenNotebook Full Health Check (incl. course pipeline)"
    echo "═══════════════════════════════════════════════════════════════════════"
    ;;
  logs)
    echo "═══════════════════════════════════════════════════════════════════════"
    echo "  Tailing logs (Ctrl+C to stop)..."
    echo "═══════════════════════════════════════════════════════════════════════"
    tail -f "$LOG_DIR/surrealdb.log" "$LOG_DIR/backend.log" "$LOG_DIR/frontend_dev.log" 2>/dev/null
    exit 0
    ;;
  *)
    echo "Usage: $0 {start [--test-namespace]|stop|restart|status|health|logs|test [--suite smoke|full] [--live-llm] [--test <name>]}"
    exit 1
    ;;
esac

# Parse optional flags: --test-namespace runs services in onpp_test/test
while [ $# -gt 0 ]; do
  case "$1" in
    --test-namespace)
      export TEST_MODE=1
      shift
      ;;
    *)
      shift
      ;;
  esac
done

# ── Start SurrealDB ─────────────────────────────────────────────────────
# CRITICAL: SURREAL_DATASTORE_SYNC_DATA=every makes SurrealDB 4.x crash-safe.
# Without it, the WAL is not fsynced on every commit and any kill mid-write
# leaves a torn manifest. SurrealKV's Drop for Tree skips store close on
# SIGTERM, so every kill-during-startup corrupts.
export SURREAL_DATASTORE_SYNC_DATA="${SURREAL_DATASTORE_SYNC_DATA:-every}"
export SURREAL_SYNC_DATA="${SURREAL_SYNC_DATA:-true}"
export SURREAL_STARTUP_OPERATION_TIMEOUT="${SURREAL_STARTUP_OPERATION_TIMEOUT:-120s}"

if ! ss -tlnp 2>/dev/null | grep -q ":${SURREAL_PORT} "; then
  if [ -f "$PROJECT_DIR/surreal_data/mydatabase.db/LOCK" ]; then
  echo "  ⚠️  LOCK file exists — checking if SurrealDB is already running..."
  if ! pgrep -f "surreal.*start" > /dev/null; then
    echo "     No surreal process found. LOCK is stale (crashed previous run)."
    echo "     Moving to LOCK.stale.$(date +%s) and continuing."
    mv "$PROJECT_DIR/surreal_data/mydatabase.db/LOCK" \
       "$PROJECT_DIR/surreal_data/mydatabase.db/LOCK.stale.$(date +%s)"
  else
    echo "     ❌ A surreal process IS running. Refusing to start a second instance."
    exit 1
  fi
fi
  sudo chown -R "$(whoami):$(whoami)" "$PROJECT_DIR/surreal_data" 2>/dev/null || true

  # Fix E: Pre-start backup of SurrealDB data dir (recovery point)
  BACKUP_DIR="$PROJECT_DIR/surreal_data/backups"
  mkdir -p "$BACKUP_DIR" 2>/dev/null || true
  if [ -d "$PROJECT_DIR/surreal_data/mydatabase.db" ]; then
    BACKUP_NAME="db.$(date +%Y%m%d_%H%M%S)"
    cp -r "$PROJECT_DIR/surreal_data/mydatabase.db" \
          "$BACKUP_DIR/$BACKUP_NAME" 2>/dev/null && \
        echo "  ✅ Pre-start backup: $BACKUP_NAME" || \
        echo "  ⚠️  Pre-start backup failed (continuing anyway)"
    # Keep last 5 backups
    ls -1t "$BACKUP_DIR"/db.* 2>/dev/null | tail -n +6 | xargs rm -rf 2>/dev/null || true
  fi

  echo "▶ Starting SurrealDB (port $SURREAL_PORT)..."
  nohup surrealdb start --log info --user root --pass root \
    surrealkv://"$PROJECT_DIR/surreal_data/mydatabase.db" > "$LOG_DIR/surrealdb.log" 2>&1 &
else
  # Fix D: Verify data directory match, not just port
  RUNNING_PATH=$(pgrep -af "surrealdb start" 2>/dev/null | grep -oP 'surrealkv://\K[^ ]+' | head -1)
  if [ -n "$RUNNING_PATH" ] && [ "$RUNNING_PATH" != "$PROJECT_DIR/surreal_data/mydatabase.db" ]; then
    echo "  ❌ Port ${SURREAL_PORT} is used by SurrealDB with a DIFFERENT data dir:"
    echo "     Running: $RUNNING_PATH"
    echo "     Expected: $PROJECT_DIR/surreal_data/mydatabase.db"
    echo "     Stop the conflicting instance first, or update the launch script."
    exit 1
  fi
  echo "  ✅ SurrealDB already running (data dir: $PROJECT_DIR/surreal_data/mydatabase.db)"
fi

# Wait and verify SurrealDB is actually listening (not just a zombie process)
SURREAL_OK=false
for i in $(seq 1 10); do
  sleep 1
  if ss -tlnp 2>/dev/null | grep -q ":$SURREAL_PORT "; then
    SURREAL_OK=true
    break
  fi
  if ! ss -tlnp 2>/dev/null | grep -q ":${SURREAL_PORT} "; then
    echo "  ❌ SurrealDB exited immediately — check $LOG_DIR/surrealdb.log"
    exit 1
  fi
done

if $SURREAL_OK; then
  echo "  ✅ SurrealDB running (WebSocket port $SURREAL_PORT)"
else
  echo "  ⚠️  SurrealDB port not detected yet — backend may retry"
fi

# ── Start Ollama ────────────────────────────────────────────────────────
if ! is_running "ollama serve"; then
  echo "▶ Starting Ollama (port $OLLAMA_PORT)..."
  nohup ollama serve > "$LOG_DIR/ollama.log" 2>&1 &
else
  echo "  ✅ Ollama already running."
fi
wait_for "Ollama" "$OLLAMA_URL/api/tags"

# Ensure required models are available
for model in llama3.2:3b nomic-embed-text; do
  if curl -sf "$OLLAMA_URL/api/tags" 2>/dev/null | grep -q "$model"; then
    echo "  ✅ Ollama model $model present."
  else
    echo "▶ Pulling Ollama model $model (may take a while)..."
    curl -s -X POST "$OLLAMA_URL/api/pull" -H "Content-Type: application/json" \
      -d "{\"name\":\"$model\"}" >/dev/null 2>&1 &
    echo "    (pull started in background for $model)"
  fi
done

# ── Start backend ───────────────────────────────────────────────────────
if ! is_running "uvicorn api.main:app"; then
  echo "▶ Starting backend (port $BACKEND_PORT)..."
  cd "$PROJECT_DIR"
  export SURREAL_URL="ws://127.0.0.1:${SURREAL_PORT}/rpc"
  export SURREAL_USER="${SURREAL_USER:-root}"
  export SURREAL_PASSWORD="${SURREAL_PASSWORD:-root}"
  export SURREAL_NAMESPACE="${SURREAL_NAMESPACE}"
  export SURREAL_DATABASE="${SURREAL_DATABASE}"
  export OPEN_NOTEBOOK_PASSWORD="$AUTH_TOKEN"
  if [ "$TEST_MODE" = "1" ]; then
    export OPEN_NOTEBOOK_REQUIRE_AUTH="false"
  else
    export OPEN_NOTEBOOK_REQUIRE_AUTH="${OPEN_NOTEBOOK_REQUIRE_AUTH:-true}"
  fi
  export CORS_ORIGINS="http://127.0.0.1:${FRONTEND_PORT},http://localhost:${FRONTEND_PORT}"
  export OLLAMA_API_BASE="$OLLAMA_URL"
  export ESPERANTO_LLM_TIMEOUT="${ESPERANTO_LLM_TIMEOUT:-1800}"
  export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-/home/dev-sudo-senpai/.cache/ms-playwright}"
  nohup env uv run --no-sync uvicorn api.main:app --host 0.0.0.0 --port "$BACKEND_PORT" \
    > "$LOG_DIR/backend.log" 2>&1 &
  cd - >/dev/null
else
  echo "  ✅ Backend already running."
fi
wait_for "Backend" "$BACKEND_URL/health"

# ── Start frontend ──────────────────────────────────────────────────────
if ! ss -tlnp 2>/dev/null | grep -q ":${FRONTEND_PORT} "; then
  echo "▶ Starting frontend (port $FRONTEND_PORT)..."
  cd "$PROJECT_DIR/frontend"
  export NEXT_PUBLIC_API_URL="$BACKEND_URL"
  export NEXT_ALLOWED_DEV_ORIGINS=127.0.0.1
  export PORT="$FRONTEND_PORT"
  nohup env npm run dev > "$LOG_DIR/frontend_dev.log" 2>&1 &
  cd - >/dev/null
else
  echo "  ✅ Frontend already running."
fi
wait_for "Frontend" "$FRONTEND_URL/"

# ── Start n8n (optional workflow automation) ─────────────────────────────
if [ -d "/home/dev-sudo-senpai/n8n-install" ] && ! is_running "n8n start"; then
  echo "▶ Starting n8n workflow automation (port 5678)..."
  cd /home/dev-sudo-senpai/n8n-install
  export N8N_ENCRYPTION_KEY="${N8N_ENCRYPTION_KEY:-onpp-n8n-secret-key-change-me}"
  export N8N_HOST=localhost
  export N8N_PORT=5678
  export N8N_PROTOCOL=http
  nohup env npx n8n start --port 5678 > "$LOG_DIR/n8n.log" 2>&1 &
  cd - >/dev/null
  for i in $(seq 1 30); do
    if curl -sf --max-time 2 "http://localhost:5678/" >/dev/null 2>&1; then
      echo "  ✅ n8n ready (port 5678)"
      break
    fi
    sleep 2
  done
elif is_running "n8n start"; then
  echo "  ✅ n8n already running (port 5678)"
else
  echo "  ⏭️  n8n not installed — skip (workflow files in $PROJECT_DIR/../n8n-workflows/)"
fi


# ── Health check (course pipeline verification) ─────────────────────────
if [ "$CMD" = "health" ]; then
  echo ""
  echo "── Course Generation Pipeline Verification ──"

  # 1. Create notebook
  NOTEBOOK=$(curl -s -X POST "$BACKEND_URL/api/notebooks" \
    -H "Authorization: Bearer $AUTH_TOKEN" \
    -H "Content-Type: application/json" \
    -d '{"name":"Health Check NB","field":"science","curated":true}')
  NB_ID=$(echo "$NOTEBOOK" | python3 -c "import sys,json; print(json.load(sys.stdin).get('id',''))" 2>/dev/null)
  [ -n "$NB_ID" ] && echo "  ✅ Notebook created: $NB_ID" || echo "  ❌ Notebook creation failed"

  # 2. Create course
  COURSE=$(curl -s -X POST "$BACKEND_URL/api/courses" \
    -H "Authorization: Bearer $AUTH_TOKEN" \
    -H "Content-Type: application/json" \
    -d "{\"title\":\"Health Check Course\",\"notebook_id\":\"$NB_ID\",\"field\":\"science\",\"bloom_mix\":{\"remember\":20,\"understand\":30,\"apply\":25,\"analyze\":15,\"evaluate\":7,\"create\":3}}")
  C_ID=$(echo "$COURSE" | python3 -c "import sys,json; print(json.load(sys.stdin).get('id',''))" 2>/dev/null)
  [ -n "$C_ID" ] && echo "  ✅ Course created: $C_ID" || echo "  ❌ Course creation failed"

  # 3. Create draft
  DRAFT=$(curl -s -X POST "$BACKEND_URL/api/courses/$C_ID/drafts" \
    -H "Authorization: Bearer $AUTH_TOKEN" \
    -H "Content-Type: application/json" \
    -d '{"topic":"Health Check Topic","bloom_mix":{"remember":20,"understand":30,"apply":25,"analyze":15,"evaluate":7,"create":3}}')
  D_ID=$(echo "$DRAFT" | python3 -c "import sys,json; print(json.load(sys.stdin).get('id',''))" 2>/dev/null)
  [ -n "$D_ID" ] && echo "  ✅ Draft created: $D_ID" || echo "  ❌ Draft creation failed"

  # 4. Advance through stages
  ALL_ADVANCED=true
  for stage in objectives outline lessons assessments publish; do
    RES=$(curl -s -X POST "$BACKEND_URL/api/courses/drafts/$D_ID/advance" \
      -H "Authorization: Bearer $AUTH_TOKEN" -H "Content-Type: application/json" -d '{}')
    ST=$(echo "$RES" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('stage','ERROR'))" 2>/dev/null)
    if [ "$ST" = "$stage" ]; then
      echo "  ✅ Advanced to $stage"
    else
      echo "  ❌ Advance to $stage failed (got $ST)"
      ALL_ADVANCED=false
    fi
  done

  # 5. Approve publish
  PUB=$(curl -s -X POST "$BACKEND_URL/api/courses/drafts/$D_ID/approve" \
    -H "Authorization: Bearer $AUTH_TOKEN" -H "Content-Type: application/json" \
    -d '{"checkpoint":"publish","approved":true}')
  PUB_OK=$(echo "$PUB" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('message',''))" 2>/dev/null)
  if [ "$PUB_OK" = "Course published" ]; then
    echo "  ✅ Course published"
  else
    echo "  ❌ Publish failed: $PUB_OK"
  fi

  # 6. Export SCORM
  EXP_CODE=$(curl -s -o /dev/null -w "%{http_code}" -X POST "$BACKEND_URL/api/courses/$C_ID/export" \
    -H "Authorization: Bearer $AUTH_TOKEN" -H "Content-Type: application/json" \
    -d '{"format":"scorm12"}')
  [ "$EXP_CODE" = "200" ] && echo "  ✅ SCORM export (HTTP 200)" || echo "  ❌ SCORM export failed (HTTP $EXP_CODE)"

  echo ""
  if $ALL_ADVANCED && [ "$PUB_OK" = "Course published" ] && [ "$EXP_CODE" = "200" ]; then
    echo "═══════════════════════════════════════════════════════════════════════"
    echo "  🎉 ALL HEALTH CHECKS PASSED — Course pipeline fully operational"
    echo "═══════════════════════════════════════════════════════════════════════"
  else
    echo "═══════════════════════════════════════════════════════════════════════"
    echo "  ⚠️  SOME HEALTH CHECKS FAILED — see details above"
    echo "═══════════════════════════════════════════════════════════════════════"
  fi
fi

# ── Summary ─────────────────────────────────────────────────────────────
echo ""
echo "═══════════════════════════════════════════════════════════════════════"
echo "  OpenNotebook running (100% native: SurrealDB + Ollama + backend + frontend)"
echo "═══════════════════════════════════════════════════════════════════════"
echo "  UI:              $FRONTEND_URL"
echo "  API:             $BACKEND_URL"
echo "  SurrealDB:       $SURREAL_URL"
echo "  Ollama:          $OLLAMA_URL"
echo "  Login password:  $AUTH_TOKEN"
echo ""
echo "  Course API:      $BACKEND_URL/api/courses"
echo "  MCP tools:       course.create_draft, course.advance, course.approve,"
echo "                   course.get_status, course.export, course.resume_draft"
echo ""
echo "  n8n workflows:   $PROJECT_DIR/../n8n-workflows/"
echo "                   notion-to-course-draft.json"
echo "                   social-sync-to-course.json"
echo "                   course-published-to-lms.json"
echo ""
echo "  Pinokio script:  /home/dev-sudo-senpai/pinokio.js"
echo ""
echo "  Logs:            $LOG_DIR/surrealdb.log"
echo "                   $LOG_DIR/ollama.log"
echo "                   $LOG_DIR/backend.log"
echo "                   $LOG_DIR/frontend_dev.log"
echo ""
echo "  Press Ctrl+C to stop all services."
echo "══════════════════════════════════════════════════════════════════════"

# Fix E: Set up scheduled export cron (every 6 hours, 7-day retention)
CRON_FILE="/etc/cron.d/onpp-surreal-export"
if [ ! -f "$CRON_FILE" ]; then
  mkdir -p "$HOME/.onpp/backups"
  cat > "$CRON_FILE" <<'CRON'
0 */6 * * * root surreal export \
  --conn http://localhost:8000 \
  --user root --pass root \
  --ns open_notebook --db open_notebook \
  > /root/.onpp/backups/surreal-$(date +\%Y\%m\%d-\%H\%M).surql 2>&1 \
  && find /root/.onpp/backups -name "surreal-*.surql" -mtime +7 -delete
CRON
  chmod 644 "$CRON_FILE"
  echo "  ✅ Export cron installed: $CRON_FILE (every 6 hours, 7-day retention)"
else
  echo "  ✅ Export cron already installed: $CRON_FILE"
fi

# ── Cleanup on exit ─────────────────────────────────────────────────────
cleanup() {
  echo ""
  echo "═══════════════════════════════════════════════════════════════════════"
  echo "  Stopping OpenNotebook services..."
  echo "═══════════════════════════════════════════════════════════════════════"
  pkill -f "next dev" 2>/dev/null || true
  pkill -f "next-server" 2>/dev/null || true
  pkill -f "uvicorn api.main:app" 2>/dev/null || true
  pkill -f "surrealdb start" 2>/dev/null || true
  pkill -f "ollama serve" 2>/dev/null || true
  echo "  All services stopped."
  echo "═══════════════════════════════════════════════════════════════════════"
  exit 0
}
trap cleanup INT TERM HUP

while true; do sleep 60; done
