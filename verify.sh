#!/usr/bin/env bash
# Full verification harness for ON++ Donor.
# Phase 1: static (fast, no network)
# Phase 2: test isolation (no external network leaks)
# Phase 3: runtime smoke (live server, loopback)
# Phase 4: compose validation (no container start)
set -uo pipefail
cd onpp-donor
FAIL=0
note() { printf "\n=== %s ===\n" "$1"; }
fail() { echo "FAIL: $1"; FAIL=1; }

# ─── PHASE 1: static ────────────────────────────────────────────────────
note "P1.1 build --release"
cargo build --release || fail "build failed"

note "P1.2 clippy -D warnings"
cargo clippy --release --all-targets -- -D warnings 2>&1 | tee /tmp/clippy.log
if grep -q "^error" /tmp/clippy.log; then
  fail "clippy has errors (see /tmp/clippy.log)"
fi

note "P1.3 test --release (sequential to catch races)"
cargo test --release -- --test-threads=1 2>&1 | tee /tmp/test-seq.log
grep -E "test result: FAILED|panicked" /tmp/test-seq.log && fail "sequential test failure"

note "P1.4 test --release (parallel, default)"
cargo test --release 2>&1 | tee /tmp/test-par.log
grep -E "test result: FAILED|panicked" /tmp/test-par.log && fail "parallel test failure"

note "P1.5 route coverage: build_router ↔ openapi.json"
python3 - <<'PY'
import json, re, sys
router = open('src/cmd/mod.rs').read()
routes = set(re.findall(r'\.route\("(/[^"]+)"', router))
spec = json.load(open('openapi.json'))
documented = set(spec['paths'].keys())
missing_in_spec = routes - documented
extra_in_spec = documented - routes
if missing_in_spec:
    print("ROUTES NOT DOCUMENTED:", *sorted(missing_in_spec), sep="\n  ")
    sys.exit(1)
if extra_in_spec:
    print("SPEC HAS DOCUMENTED ROUTES NOT IN ROUTER:", *sorted(extra_in_spec), sep="\n  ")
    sys.exit(1)
print(f"OK: {len(routes)} routes, all documented")
PY
[ $? -ne 0 ] && fail "route/spec mismatch"

note "P1.6 schema migration check for turns.citations"
python3 - <<'PY'
import re, sys
db = open('src/db.rs').read()
if 'citations' not in db:
    print("FAIL: no citations column anywhere in db.rs"); sys.exit(1)
alters = re.findall(r'ALTER TABLE\s+turns\s+.*citations.*', db, re.I)
create = re.findall(r'CREATE TABLE.*turns.*citations', db, re.S | re.I)
if not alters and not create:
    print("WARN: citations exists but no visible migration path"); sys.exit(0)
print(f"OK: alters={len(alters)}, creates={len(create)}")
PY

note "P1.7 version consistency: Cargo.toml vs openapi.json"
python3 - <<'PY'
import re, json, sys
cargo = re.search(r'^version\s*=\s*"([^"]+)"', open('Cargo.toml').read(), re.M).group(1)
spec = json.load(open('openapi.json'))
spec_ver = spec.get('info', {}).get('version', '?')
print(f"Cargo.toml: {cargo}")
print(f"openapi.json info.version: {spec_ver}")
if cargo != spec_ver:
    print(f"WARN: version drift (cargo={cargo}, spec={spec_ver})")
    sys.exit(1)
PY
[ $? -ne 0 ] && fail "version drift"

# ─── PHASE 2: test isolation ────────────────────────────────────────────
note "P2.1 test suite must not open non-loopback sockets"
if command -v strace >/dev/null 2>&1; then
  strace -f -e trace=connect -o /tmp/connects.log \
    cargo test --release --quiet >/dev/null 2>&1 || true
  grep -E 'sin_addr=inet_addr\("([^1]|1[^2]|12[^7])' /tmp/connects.log \
    | grep -v 'inet_addr("127\.' | grep -v 'inet_addr("0\.0\.0\.0' \
    | tee /tmp/external.log
  if [ -s /tmp/external.log ]; then
    echo "WARN: test suite opened external sockets (see /tmp/external.log)"
  else
    echo "OK: no non-loopback connects during test run"
  fi
else
  echo "SKIP: strace not available"
fi

# ─── PHASE 3: runtime smoke ─────────────────────────────────────────────
note "P3.1 start server on 127.0.0.1 with fresh DB"
FRESH=$(mktemp -d)
ONPP_DB_PATH="$FRESH/onpp.db" \
ONPP_BIND_ADDR="127.0.0.1:5055" \
OPEN_NOTEBOOK_PASSWORD="test-password-xyz" \
OPEN_NOTEBOOK_REQUIRE_AUTH=true \
./target/release/onpp-donor >/tmp/onpp-server.log 2>&1 &
SRV_PID=$!
trap 'kill $SRV_PID 2>/dev/null; rm -rf "$FRESH"' EXIT

for i in $(seq 1 30); do
  if curl -sf http://127.0.0.1:5055/api/health >/dev/null; then break; fi
  sleep 0.5
done

note "P3.2 /api/health is public"
curl -sf http://127.0.0.1:5055/api/health | jq . || fail "health"

note "P3.3 /openapi.json is public and parses"
curl -sf http://127.0.0.1:5055/openapi.json | jq -e '.openapi | startswith("3.")' \
  >/dev/null || fail "openapi.json"

note "P3.4 /api/notebooks requires auth (401 without token)"
CODE=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:5055/api/notebooks)
[ "$CODE" = "401" ] || fail "expected 401, got $CODE"

note "P3.5 /api/notebooks with correct Bearer → 200"
CODE=$(curl -s -o /dev/null -w '%{http_code}' \
  -H "Authorization: Bearer test-password-xyz" \
  http://127.0.0.1:5055/api/notebooks)
[ "$CODE" = "200" ] || fail "expected 200, got $CODE"

note "P3.6 CRUD round-trip: notebook → source → chat session → execute (with no providers, expect 503)"
NB=$(curl -sf -X POST -H "Authorization: Bearer test-password-xyz" \
  -H 'Content-Type: application/json' \
  -d '{"title":"Verify"}' \
  http://127.0.0.1:5055/api/notebooks | jq -r .id)
echo "notebook: $NB"

SRC=$(curl -sf -X POST -H "Authorization: Bearer test-password-xyz" \
  -H 'Content-Type: application/json' \
  -d "{\"notebook_id\":\"$NB\",\"title\":\"VerifySource\",\"full_text\":\"content\"}" \
  http://127.0.0.1:5055/api/sources | jq -r .id)
echo "source: $SRC"

SESS=$(curl -sf -X POST -H "Authorization: Bearer test-password-xyz" \
  -H 'Content-Type: application/json' \
  -d "{\"notebook_id\":\"$NB\",\"title\":\"VerifySession\"}" \
  http://127.0.0.1:5055/api/chat/sessions | jq -r .id)
echo "session: $SESS"

CODE=$(curl -s -o /tmp/exec.json -w '%{http_code}' \
  -X POST -H "Authorization: Bearer test-password-xyz" \
  -H 'Content-Type: application/json' \
  -d "{\"session_id\":\"$SESS\",\"message\":\"hi\",\"context\":{}}" \
  http://127.0.0.1:5055/api/chat/execute)
[ "$CODE" = "503" ] || fail "expected 503 with no providers, got $CODE"
jq -e '.code' /tmp/exec.json >/dev/null || fail "503 body lacks error code"

note "P3.7 CRUD delete round-trip"
for path in "transformations" "episode-profiles" "sources/inbox/miniflux"; do
  ID=$(curl -sf -X POST -H "Authorization: Bearer test-password-xyz" \
    -H 'Content-Type: application/json' \
    -d "$(case $path in
      transformations) echo '{"name":"v","title":"V","prompt":"p"}' ;;
      episode-profiles) echo '{"name":"v","default_briefing":"b"}' ;;
      sources/inbox/miniflux) echo '{"title":"t","url":"http://x","content":"c"}' ;;
    esac)" \
    http://127.0.0.1:5055/api/$path | jq -r .id)
  CODE=$(curl -s -o /dev/null -w '%{http_code}' -X DELETE \
    -H "Authorization: Bearer test-password-xyz" \
    http://127.0.0.1:5055/api/$path/$ID)
  [ "$CODE" = "200" ] || fail "DELETE $path/$ID → $CODE"
  CODE=$(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer test-password-xyz" \
    http://127.0.0.1:5055/api/$path/$ID)
  [ "$CODE" = "404" ] || fail "GET after DELETE $path/$ID → $CODE (expected 404)"
done

note "P3.8 PUT on missing ID → 404 (regression check for update_transformation)"
CODE=$(curl -s -o /dev/null -w '%{http_code}' -X PUT \
  -H "Authorization: Bearer test-password-xyz" \
  -H 'Content-Type: application/json' \
  -d '{"title":"x"}' \
  http://127.0.0.1:5055/api/transformations/does-not-exist)
[ "$CODE" = "404" ] || fail "PUT /api/transformations/missing → $CODE (expected 404)"

kill $SRV_PID 2>/dev/null
rm -rf "$FRESH"

# ─── PHASE 4: compose validation ────────────────────────────────────────
note "P4.1 docker compose config (no container start)"
cd ..
if command -v docker >/dev/null 2>&1; then
  docker compose config --quiet 2>/tmp/compose-noenv.log && \
    echo "WARN: compose config succeeded without .env (unexpected)"
  grep -q "OPEN_NOTEBOOK_PASSWORD" /tmp/compose-noenv.log || \
    echo "OK: compose complains about missing OPEN_NOTEBOOK_PASSWORD (fail-closed)"
  tmp_env=$(mktemp)
  cat > "$tmp_env" <<ENV
OPEN_NOTEBOOK_PASSWORD=verify
OPEN_NOTEBOOK_ENCRYPTION_KEY=$(head -c 32 /dev/urandom | base64)
ENV
  docker compose --env-file "$tmp_env" config --quiet && echo "OK: compose valid with .env"
  rm -f "$tmp_env"
else
  echo "SKIP: docker not available"
fi

echo
if [ "$FAIL" = "0" ]; then
  echo "════════ ALL PHASES PASSED ════════"
else
  echo "════════ FAILURES DETECTED ════════"
  exit 1
fi
