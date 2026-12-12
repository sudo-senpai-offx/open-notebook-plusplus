#!/usr/bin/env python3
"""
Standalone scorched-earth test — validates the full ON++ pipeline at scale.

Uploads files via the HTTP API, then checks source status directly via
SurrealDB (repo_query) to avoid API server overload.

Usage:
    SURREAL_TEST_URL=ws://127.0.0.1:8000/rpc \
    SURREAL_USER=root SURREAL_PASSWORD=root \
    SURREAL_NAMESPACE=onpp_test SURREAL_DATABASE=test \
    OPEN_NOTEBOOK_PASSWORD="" OPEN_NOTEBOOK_REQUIRE_AUTH="false" \
    python tests/scorched/scorched_earth_cli.py [max_files]

Defaults to 50 files. Exits 0 on pass, 1 on fail.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

import httpx

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from open_notebook.database.repository import repo_query

MAX_FILES = int(sys.argv[1]) if len(sys.argv) > 1 else 50
API_BASE = os.environ.get("API_BASE", "http://127.0.0.1:5055")


async def upload_file(client: httpx.AsyncClient, file_path: Path) -> str | None:
    """Upload a single file source. Returns source id or None on failure."""
    files = {"file": (file_path.name, file_path.read_bytes(), "application/octet-stream")}
    data = {"type": "upload", "async_processing": "true"}
    delay = 0.5
    for attempt in range(20):
        try:
            r = await client.post(f"{API_BASE}/api/sources", files=files, data=data)
            if r.status_code == 200:
                return r.json()["id"]
            if r.status_code == 429:
                await asyncio.sleep(delay)
                delay = min(delay * 2, 8.0)
                continue
        except Exception:
            pass
        await asyncio.sleep(delay)
        delay = min(delay * 2, 10.0)
    return None


async def check_statuses(source_ids: list[str], batch_size: int = 50) -> dict[str, dict]:
    """Check status of all sources via batched SurrealDB queries.

    Uses IN $ids (parameterized) to avoid building huge OR chains that hit
    SurrealDB's expression depth limit (~100 OR clauses max).
    """
    if not source_ids:
        return {}
    result = {}
    for i in range(0, len(source_ids), batch_size):
        batch = source_ids[i : i + batch_size]
        rows = await repo_query(
            "SELECT id, status, warnings, errors, asset FROM source WHERE id IN $ids",
            {"ids": batch},
        )
        for row in rows or []:
            sid = str(row.get("id", ""))
            result[sid] = {
                "id": sid,
                "status": row.get("status"),
                "warnings": row.get("warnings", []),
                "errors": row.get("errors", []),
            }
    return result


async def main():
    fixtures_dir = Path("tests/scorched/fixtures/small")
    if not fixtures_dir.exists():
        print(f"ERROR: Fixtures dir not found: {fixtures_dir}")
        sys.exit(1)

    # Collect files (skip CSV/JSON — not supported by upload validation)
    files = sorted(
        f for f in fixtures_dir.iterdir()
        if f.is_file() and f.suffix.lower() not in (".csv", ".json")
    )[:MAX_FILES]

    print(f"Uploading {len(files)} files via HTTP API...")
    source_ids = []
    for i, fp in enumerate(files):
        sid = await upload_file(httpx.AsyncClient(), fp)
        if sid:
            source_ids.append(sid)
        if (i + 1) % 10 == 0:
            print(f"  Uploaded {i + 1}/{len(files)} ({len(source_ids)} succeeded)")
        await asyncio.sleep(0.2)  # Small delay to avoid rate limiting

    print(f"\nUploaded {len(source_ids)}/{len(files)} files successfully")

    if not source_ids:
        print("ERROR: No files uploaded successfully")
        sys.exit(1)

    # Poll SurrealDB for terminal status
    print(f"\nPolling SurrealDB for terminal status (timeout 600s)...")
    deadline = time.time() + 600
    pending = set(source_ids)
    results = {}

    while pending and time.time() < deadline:
        statuses = await check_statuses(list(pending))
        for sid, info in statuses.items():
            if info["status"] in ("ready", "extracting_failed"):
                results[sid] = info
                pending.discard(sid)
        if pending:
            await asyncio.sleep(5.0)

    for sid in pending:
        results[sid] = {"id": sid, "status": "timeout", "warnings": [], "errors": ["timeout"]}

    # Report
    ready = [r for r in results.values() if r["status"] == "ready"]
    failed = [r for r in results.values() if r["status"] == "extracting_failed"]
    timed_out = [r for r in results.values() if r["status"] == "timeout"]

    print(f"\n{'='*60}")
    print(f"SCORCHED-EARTH RESULTS ({len(files)} files)")
    print(f"{'='*60}")
    print(f"  Ready:     {len(ready)}")
    print(f"  Failed:    {len(failed)}")
    print(f"  Timed out: {len(timed_out)}")
    print(f"{'='*60}")

    # Check failed sources have specific warnings
    silent_failures = [
        r for r in failed
        if not r["warnings"] or not any(
            k in " ".join(str(w) for w in r["warnings"]).lower()
            for k in ["pandoc", "whisper", "trafilatura", "corrupt", "truncat",
                      "malformed", "zero-byte", "binary", "null", "empty",
                      "unsupported", "file type", "detected"]
        )
    ]
    if silent_failures:
        print(f"\nWARNING: {len(silent_failures)} failures have generic/no warnings:")
        for r in silent_failures[:5]:
            print(f"  {r['id']}: warnings={r['warnings']}")

    # Check timeouts
    if timed_out:
        print(f"\nWARNING: {len(timed_out)} sources timed out:")
        for r in timed_out[:5]:
            print(f"  {r['id']}")

    # Determine pass/fail
    ready_rate = len(ready) / len(source_ids) if source_ids else 0
    fail_rate = len(failed) / len(source_ids) if source_ids else 0

    print(f"\nReady rate: {ready_rate:.1%} (target: >85%)")
    print(f"Fail rate:  {fail_rate:.1%} (target: <15%)")

    if ready_rate < 0.85:
        print("\nFAIL: Ready rate below 85% threshold")
        sys.exit(1)
    if silent_failures:
        print("\nFAIL: Silent failures detected (failures without specific warnings)")
        sys.exit(1)
    if timed_out:
        print("\nFAIL: Timeouts detected — pipeline may be hung")
        sys.exit(1)

    print("\nPASS: Scorched-earth test passed")
    sys.exit(0)


if __name__ == "__main__":
    asyncio.run(main())
